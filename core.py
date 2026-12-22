"""The arithmetic: whole cents, Shapley shares, and the sum tree that lets each owner check a payout."""
import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation

APP = "(app)"
OWNER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
GITHUB = re.compile(r"(?:github\.com[/:]|^github:|^)([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)")


def cents(text):
    """Dollars as typed, to integer cents. Refuses fractions of a cent, zero and negatives."""
    try:
        value = Decimal(str(text)) * 100
    except InvalidOperation:
        raise ValueError(f"not an amount: {text}")
    if not value.is_finite() or value != value.to_integral_value() or value <= 0:
        raise ValueError(f"not a positive amount in whole cents: {text}")
    return int(value)


def dollars(c):
    return f"${c // 100:,}.{c % 100:02d}"


def github_repo(url):
    """(owner, repo) from a repository link, or (None, None)."""
    m = GITHUB.search(url or "")
    if not m or not OWNER.fullmatch(m.group(1)):
        return None, None
    return m.group(1).lower(), re.sub(r"\.git$", "", m.group(2))


def needs(edges, owner):
    """{direct dependency: every owner it needs in order to work}, itself included, the app's own packages left out."""
    out = {}
    for first in edges.get(APP, ()):
        seen, todo = {first}, [first]
        while todo:
            for b in edges.get(todo.pop(), ()):
                if b not in seen and b != APP:
                    seen.add(b)
                    todo.append(b)
        who = {owner.get(p, p) for p in seen} - {APP}
        if who:
            out[first] = who
    return out


def fair(needed, worth=None, hardness=None):
    """Weighted Shapley shares, exact. Shares add up to 1.

    The game: each direct dependency is worth `worth` to the app (1 each unless the payer says otherwise), and works
    only if every owner it needs is there. Shapley then splits each one's worth among the owners it needs: equally, or
    in proportion to `hardness` when that is given."""
    worth = worth or {k: 1 for k in needed}
    whole = sum(worth[k] for k in needed)
    if not whole > 0:
        raise ValueError("nothing here is worth anything to the app")
    out = defaultdict(float)
    for k, who in needed.items():
        w = {o: hardness[o] if hardness else 1 for o in who}
        if not all(v > 0 for v in w.values()):
            raise ValueError("hardness must be above 0 for every owner")
        for o, v in w.items():
            out[o] += worth[k] / whole * v / sum(w.values())
    return dict(out)


def to_cents(total, shares):
    """Whole cents that add up exactly. Leftover cents go to the largest remainders, ties by name."""
    whole = sum(shares.values())
    raw = {k: total * v / whole for k, v in shares.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: (out[k] - raw[k], k))[: total - sum(out.values())]:
        out[k] += 1
    return out


def leaf(owner, amount, salt):
    return hashlib.sha256(b"leaf" + json.dumps([owner, amount, salt]).encode()).hexdigest()


def join(a, b):
    (ha, sa), (hb, sb) = a, b
    return hashlib.sha256(b"node" + json.dumps([ha, sa, hb, sb]).encode()).hexdigest(), sa + sb


def tree(leaves):
    """Levels of (hash, sum), leaves first. An odd one out moves up unchanged."""
    levels = [leaves]
    while len(levels[-1]) > 1:
        row = levels[-1]
        levels.append([join(row[i], row[i + 1]) if i + 1 < len(row) else row[i] for i in range(0, len(row), 2)])
    return levels


def path_for(levels, i):
    path = []
    for row in levels[:-1]:
        if i ^ 1 < len(row):
            path.append(["left" if i & 1 else "right", *row[i ^ 1]])
        i //= 2
    return path


def check(proof, root, total):
    """True if this owner and amount are inside the published root, and the amounts add up to the published total."""
    def whole(n):
        return type(n) is int and n >= 0
    if not whole(proof["cents"]):
        return False
    at = leaf(proof["owner"], proof["cents"], proof["salt"]), proof["cents"]
    for side, h, s in proof["path"]:
        if side not in ("left", "right") or not whole(s):
            return False
        at = join((h, s), at) if side == "left" else join(at, (h, s))
    return at == (root, total)
