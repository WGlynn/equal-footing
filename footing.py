#!/usr/bin/env python3
"""Equal Footing: pay what you're built on. It never moves money.

  footing.py inspect REPO --name NAME --budget 1000 --mine OWNER   check a Rust project, write NAME.anchor.json
  footing.py pay A.anchor.json B.anchor.json ...                   who gets what; writes NAME.payout.json for each
  footing.py proof NAME.payout.json OWNER                          print the proof of one owner's share
  footing.py check PROOF.json ROOT                                 check a proof against the published root

An anchor is a project that puts its own money behind what it runs on. Every anchor goes through the same rules.
  1. An anchor only gives away its own budget. Nothing is minted, so anchoring yourself earns nothing.
  2. A direct dependency counts only if the project stops compiling without it.
  3. Anything new starts at nothing and reaches full weight after --full-after days of staying in the project.
  4. Shapley splits each dependency's worth among the owners it needs, weighted by rule 3."""
import argparse
import json
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from collections import defaultdict
from io import BytesIO
from pathlib import Path

from core import APP, cents, check, dollars, fair, github_repo, leaf, needs, path_for, to_cents, tree

DAY = 86400


# ============ Reading a Rust project ============

def run(cmd, cwd, **kw):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", **kw)


def cargo_graph(repo):
    """(edges, owner of each package, [(manifest path, package)] for each direct dependency)."""
    r = run(["cargo", "metadata", "--format-version", "1", "--locked"], repo)
    if r.returncode:
        raise ValueError("cargo metadata failed: " + r.stderr.strip()[-300:])
    meta = json.loads(r.stdout)
    packages, own = {p["id"]: p for p in meta["packages"]}, set(meta["workspace_members"])
    base = Path(meta["workspace_root"])

    def name(i):
        return APP if i in own else packages[i]["name"]

    edges, lines = defaultdict(set), []
    for node in meta["resolve"]["nodes"]:
        for d in node["deps"]:
            if any(k["kind"] is None for k in d["dep_kinds"]) and name(node["id"]) != name(d["pkg"]):
                edges[name(node["id"])].add(name(d["pkg"]))
                if node["id"] in own:
                    path = Path(packages[node["id"]]["manifest_path"]).relative_to(base).as_posix()
                    lines.append((path, name(d["pkg"])))
    owner = {p["name"]: github_repo(p.get("repository"))[0] or f"unclaimed:{p['name']}"
             for i, p in packages.items() if i not in own}
    return dict(edges), owner, sorted(lines)


def without(text, package):
    """The manifest with the package's one line taken out of [dependencies]. None if it is not a single line there."""
    out, inside, cut = [], False, 0
    for line in text.splitlines(keepends=True):
        if line.startswith("["):
            inside = line.strip() == "[dependencies]"
        if inside and re.match(rf'"?{re.escape(package)}"?\s*(=|\.workspace)', line):
            cut += 1
            continue
        out.append(line)
    try:
        tomllib.loads("".join(out))
    except tomllib.TOMLDecodeError:
        return None
    return "".join(out) if cut == 1 else None


def necessary(repo, lines, extra=None, say=print):
    """{package: True needed, False not needed, None could not tell}, by removing each line from a copy.

    `extra` = (manifest, line) plants a line, as a control."""
    tar = subprocess.run(["git", "archive", "HEAD"], cwd=repo, capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        with tarfile.open(fileobj=BytesIO(tar)) as t:
            t.extractall(tmp, filter="data")

        def builds():
            r = run(["cargo", "check", "--workspace", "--offline", "--quiet"], tmp)
            return True if r.returncode == 0 else False if "could not compile" in r.stderr else None

        if extra:
            m = Path(tmp, extra[0])
            m.write_text(m.read_text("utf-8").replace("[dependencies]\n", f"[dependencies]\n{extra[1]}\n", 1),
                         encoding="utf-8", newline="")
        if builds() is not True:
            raise ValueError("the untouched copy does not build, so removals would prove nothing")
        out = {}
        for path, package in lines:
            m, start = Path(tmp, path), time.time()
            before = m.read_text("utf-8")
            after = without(before, package)
            result = None
            if after is not None:
                m.write_text(after, encoding="utf-8", newline="")
                ok = builds()
                result = None if ok is None else not ok
                m.write_text(before, encoding="utf-8", newline="")
            say(f"  {package:24} {path:32} {({True: 'needed', False: 'NOT NEEDED', None: 'could not tell'})[result]}"
                f"  {time.time() - start:.0f}s", flush=True)
            old = out.get(package)
            out[package] = True if True in (old, result) else None if None in (result, old if package in out else result) \
                else False
        return out


def kept_since(history):
    """{name: time of the first snapshot in its current unbroken run}, from [(time, names)] oldest first."""
    since = {}
    for when, names in history:
        since = {n: since.get(n, when) for n in names}
    return since


def git_history(repo):
    """Two histories: names in [dependencies] of any manifest, and packages in any lockfile, at each commit."""
    def git(*a):
        r = run(["git", *a], repo)
        if r.returncode:
            raise ValueError("git: " + r.stderr[-200:])
        return r.stdout

    seen, lines, locked = {}, [], []

    def names(sha, lock):
        if sha not in seen:
            try:
                data = tomllib.loads(git("cat-file", "blob", sha))
            except tomllib.TOMLDecodeError:
                data = {}
            seen[sha] = {p["name"] for p in data.get("package", [])} if lock else set(data.get("dependencies", {}))
        return seen[sha]

    log = git("log", "--reverse", "--first-parent", "--format=%H %ct", "--", "*Cargo.toml", "*Cargo.lock")
    for row in log.split("\n"):
        if not row:
            continue
        commit, when = row.split()
        files = [x.split(None, 3) for x in git("ls-tree", "-r", commit).splitlines() if x.endswith(("Cargo.toml", "Cargo.lock"))]
        for out, end in ((lines, "Cargo.toml"), (locked, "Cargo.lock")):
            out.append((int(when), set().union(*(names(f[2], end == "Cargo.lock") for f in files if f[3].endswith(end)))))
    return kept_since(lines), kept_since(locked)


# ============ The rules ============

def ramp(since, now, full_after):
    """0 when new, 1 after `full_after` days in the project without a break."""
    return min(1.0, max(0.0, (now - since) / (full_after * DAY)))


def anchor_pays(a, now, full_after):
    """(cents per owner, cents the anchor keeps) for one anchor. Same rules for every anchor."""
    owner, mine = a["owner"], {m.lower() for m in a["mine"]}
    edges = {k: set(v) for k, v in a["edges"].items()}
    edges[APP] = {p for p in edges.get(APP, ()) if a["needed"].get(p) is True}
    owner = {p: APP if o in mine else o for p, o in owner.items()}
    needed = needs(edges, owner)
    if not needed:
        return {}, a["budget"]
    hard = defaultdict(float)
    for p, o in owner.items():
        hard[o] = max(hard[o], ramp(a["locked_since"].get(p, now), now, full_after), 1e-9)
    shares, worth = defaultdict(float), 1 / len(needed)
    for p, who in needed.items():
        slow = ramp(a["line_since"].get(p, now), now, full_after)
        for o, v in fair({p: who}, hardness=hard).items():
            shares[o] += worth * slow * v
    shares["(kept)"] = max(0.0, 1 - sum(shares.values()))
    pay = to_cents(a["budget"], shares)
    kept = pay.pop("(kept)")
    return {k: v for k, v in pay.items() if v}, kept


def combine(anchors, now, full_after):
    """{owner: {anchor: cents}} over all anchors, and {anchor: cents kept}."""
    if len({a["name"] for a in anchors}) != len(anchors):
        raise ValueError("two anchors have the same name")
    total, kept = defaultdict(dict), {}
    for a in anchors:
        pay, kept[a["name"]] = anchor_pays(a, now, full_after)
        for o, c in pay.items():
            total[o][a["name"]] = c
    return dict(total), kept


def payout(name, commit, pay, kept):
    """What an anchor publishes: only `root`, `total` and `commit`. The rows stay private; each owner gets their own proof."""
    rows = [[o, c, secrets.token_hex(16)] for o, c in sorted({**pay, "(kept)": kept}.items())]
    root, total = tree([(leaf(*x), x[1]) for x in rows])[-1][0]
    return {"anchor": name, "commit": commit, "root": root, "total": total, "rows": rows}


def proof(out, owner):
    i = next((i for i, x in enumerate(out["rows"]) if x[0] == owner.lower()), None)
    if i is None:
        raise ValueError(f"{owner} is not in this payout")
    name, amount, salt = out["rows"][i]
    return {"owner": name, "cents": amount, "salt": salt, "total": out["total"],
            "path": path_for(tree([(leaf(*x), x[1]) for x in out["rows"]]), i)}


# ============ Commands ============

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    a = s.add_parser("inspect")
    a.add_argument("repo")
    a.add_argument("--name", required=True)
    a.add_argument("--budget", required=True, type=cents)
    a.add_argument("--mine", action="append", default=[], help="your own GitHub owner names; they are never paid")
    a = s.add_parser("pay")
    a.add_argument("anchors", nargs="+")
    a.add_argument("--full-after", type=int, default=180, help="days until a new line has full weight (default 180)")
    a = s.add_parser("proof")
    a.add_argument("payout")
    a.add_argument("owner")
    a = s.add_parser("check")
    a.add_argument("proof")
    a.add_argument("root")
    args = p.parse_args(argv)
    if args.cmd == "proof":
        print(json.dumps(proof(json.loads(Path(args.payout).read_text("utf-8")), args.owner)))
        return 0
    if args.cmd == "check":
        x = json.loads(Path(args.proof).read_text("utf-8"))
        ok = check(x, args.root, x["total"])
        print(f"{'OK' if ok else 'DOES NOT MATCH'}: {x['owner']} {dollars(x['cents'])} of {dollars(x['total'])}")
        return 0 if ok else 1
    if args.cmd == "inspect":
        if not re.fullmatch(r"[\w-]+", args.name):
            raise ValueError("the name may hold letters, digits, - and _")
        edges, owner, lines = cargo_graph(args.repo)
        line_since, locked_since = git_history(args.repo)
        print(f"{len(lines)} direct lines; removing each one from a copy:", flush=True)
        needed = necessary(args.repo, lines)
        out = {"name": args.name, "budget": args.budget, "mine": args.mine, "owner": owner, "needed": needed,
               "edges": {k: sorted(v) for k, v in edges.items()}, "line_since": line_since, "locked_since": locked_since,
               "commit": run(["git", "rev-parse", "HEAD"], args.repo).stdout.strip()}
        path = Path(f"{args.name}.anchor.json")
        path.write_text(json.dumps(out, indent=1), encoding="utf-8", newline="")
        print(f"wrote {path}")
    else:
        if args.full_after < 1:
            raise ValueError("--full-after must be at least 1 day")
        anchors = [json.loads(Path(f).read_text("utf-8")) for f in args.anchors]
        total, kept = combine(anchors, time.time(), args.full_after)
        for o in sorted(total, key=lambda o: (-sum(total[o].values()), o)):
            print(f"{dollars(sum(total[o].values())):>10}  {o}  from {len(total[o])} of {len(anchors)} anchors")
        for name, c in kept.items():
            print(f"{dollars(c):>10}  kept by {name} (new lines have not reached full weight)")
        print(f"{dollars(sum(sum(v.values()) for v in total.values()) + sum(kept.values())):>10}  total")
        for x in anchors:
            name = x["name"]
            if not re.fullmatch(r"[\w-]+", name):
                raise ValueError("an anchor has a bad name")
            out = payout(name, x.get("commit"), {o: v[name] for o, v in total.items() if name in v}, kept[name])
            Path(f"{name}.payout.json").write_text(json.dumps(out, indent=1), encoding="utf-8", newline="")
            print(f"{name} publishes: total {dollars(out['total'])}, root {out['root']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as e:
        sys.exit(f"error: {e}")
