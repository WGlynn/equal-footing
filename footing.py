#!/usr/bin/env python3
"""Equal Footing: pay what you're built on. It never moves money.

  footing.py inspect REPO --name NAME --budget 1000 --mine OWNER   check a Rust project, write NAME.anchor.json
  footing.py pay A.anchor.json B.anchor.json ...                   who gets what; writes NAME.payout.json for each
  footing.py proof NAME.payout.json OWNER                          print the proof of one owner's share
  footing.py check PROOF.json ROOT                                 check a proof against the published root

An anchor is a project that puts its own money behind what it runs on. Every anchor goes through the same rules.
  1. An anchor only gives away its own budget. Nothing is minted, so anchoring yourself earns nothing.
  2. A direct dependency counts only if the project stops compiling without it. If the tool cannot tell, its share is held.
  3. Anything new starts at nothing and reaches full weight after --full-after days of staying in the project.
  4. Shapley splits each dependency's worth among the owners it needs, weighted by rule 3."""
import argparse
import datetime as dt
import json
import random
import re
import secrets
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from collections import defaultdict
from io import BytesIO
from pathlib import Path

from core import APP, cents, check, dollars, fair, github_repo, leaf, path_for, to_cents, tree
from claim import look_up
from ledger import claim, deadline, mark, record, released, share_out, state

DAY = 86400
KEPT = "(kept)"


# ============ Reading a Rust project ============

def run(cmd, cwd, **kw):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, encoding="utf-8", errors="replace", **kw)


def system_of(repo):
    """The system rustc builds for here, such as x86_64-unknown-linux-gnu."""
    host = re.search(r"^host: (\S+)", run(["rustc", "-vV"], repo).stdout, re.M)
    if not host:
        raise ValueError("rustc did not say which platform this is")
    return host.group(1)


def cargo_graph(repo):
    """(edges, owner of each package, [(manifest path, name in that manifest, package)]) for this computer's platform."""
    r = run(["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", system_of(repo)], repo)
    if r.returncode:
        raise ValueError("cargo metadata failed: " + r.stderr.strip()[-300:])
    meta = json.loads(r.stdout)
    packages, own = {p["id"]: p for p in meta["packages"]}, set(meta["workspace_members"])
    base = Path(meta["workspace_root"])

    def name(i):
        return APP if i in own else packages[i]["name"]

    edges, lines = defaultdict(set), set()
    for node in meta["resolve"]["nodes"]:
        for d in node["deps"]:
            if not any(k["kind"] is None for k in d["dep_kinds"]) or name(node["id"]) == name(d["pkg"]):
                continue
            edges[name(node["id"])].add(name(d["pkg"]))
            if node["id"] in own:
                me, real = packages[node["id"]], name(d["pkg"])
                path = Path(me["manifest_path"]).relative_to(base).as_posix()
                for x in me["dependencies"]:
                    if x["kind"] is None and x["name"] == real:
                        lines.add((path, x["rename"] or real, real))
    owner = {}
    for i, p in packages.items():
        if i not in own:
            owner[p["name"]] = github_repo(p.get("repository"))[0] or github_repo(p.get("homepage"))[0] \
                or f"unclaimed:{p['name'].lower()}"
    return dict(edges), owner, sorted(lines)


DEPS = re.compile(r"""^\[(?:target\..+\.)?dependencies(?:\.["']?([\w-]+)["']?)?\]\s*(?:#.*)?$""")


def unmentioned(text, key):
    """The manifest with the dependency `key` taken out of [features]. Every feature stays on, or code that uses the
    dependency would be left out of the build and it would look like nothing needs it."""
    m = re.search(r"^\[features\][^\n]*\n(.*?)(?=^\s*\[|\Z)", text, re.M | re.S)
    if not m:
        return text
    k, body = re.escape(key), m.group(1)
    # An optional dependency is also a feature of that name, unless there is a real one or `dep:` is used.
    if not re.search(rf"""^\s*["']?{k}["']?\s*=|["']dep:{k}["']""", body, re.M):
        body = f"{key} = []\n" + re.sub(rf"""(["']){k}/[^"']*\1""", f'"{key}"', body)
    return text[: m.start(1)] + re.sub(rf"""(["'])(?:dep:{k}|{k}\??/[^"']*)\1\s*,?""", "", body) + text[m.end(1):]


def without(text, key):
    """The manifest with every [dependencies] entry called `key` taken out, or None if there is none.

    Reads one-line and many-line entries, [dependencies.key] tables, and the same under [target...]."""
    rows, out, i, inside, skipping, cut = text.splitlines(keepends=True), [], 0, False, False, 0
    entry = re.compile(rf"""^\s*["']?{re.escape(key)}["']?\s*[=.]""")
    while i < len(rows):
        row = rows[i]
        if row.lstrip().startswith("["):
            m = DEPS.match(row.strip())
            inside, skipping = bool(m and not m.group(1)), bool(m and m.group(1) == key)
            cut += skipping
        if inside and entry.match(row):
            end = i + 1
            while end <= len(rows):  # an entry is as many rows as it takes to be valid TOML
                try:
                    tomllib.loads("".join(rows[i:end]))
                    break
                except tomllib.TOMLDecodeError:
                    end += 1
            else:
                return None
            i, cut = end, cut + 1
            continue
        if not skipping:
            out.append(row)
        i += 1
    return unmentioned("".join(out), key) if cut else None


def necessary(repo, lines, say=print):
    """{package: True needed, False not needed, None could not tell}, by taking each entry out of a copy."""
    tar = subprocess.run(["git", "archive", "HEAD"], cwd=repo, capture_output=True, check=True).stdout
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        with tarfile.open(fileobj=BytesIO(tar)) as t:
            t.extractall(tmp, filter="data")

        errors = []

        def builds():
            r = run(["cargo", "check", "--workspace", "--offline", "--quiet"], tmp)
            errors[:] = r.stderr.strip().splitlines()[-12:]
            return True if r.returncode == 0 else False if "could not compile" in r.stderr else None

        if builds() is not True:
            raise ValueError("the untouched copy does not build, so removals would prove nothing. Cargo said:\n"
                             + "\n".join(errors))
        found = defaultdict(list)
        for path, key, package in lines:
            m = Path(tmp, path)
            before = m.read_bytes()
            after = without(before.decode("utf-8"), key)
            result = None
            if after is not None:
                m.write_bytes(after.encode("utf-8"))
                ok = builds()
                result = None if ok is None else not ok
                m.write_bytes(before)
            say(f"  {package:24} {path:40} {({True: 'needed', False: 'NOT NEEDED', None: 'could not tell'})[result]}",
                flush=True)
            found[package].append(result)
        return {p: True if True in v else None if None in v else False for p, v in found.items()}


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
        """Package names in one file, or None if it is not valid TOML."""
        if sha not in seen:
            try:
                data = tomllib.loads(git("cat-file", "blob", sha))
                if lock:
                    seen[sha] = {p["name"] for p in data.get("package", [])}
                else:
                    tables = [data, *data.get("target", {}).values()]
                    seen[sha] = {v.get("package", k) if isinstance(v, dict) else k
                                 for t in tables for k, v in t.get("dependencies", {}).items()}
            except tomllib.TOMLDecodeError:
                seen[sha] = None
        return seen[sha]

    if git("rev-parse", "--is-shallow-repository").strip() != "false":
        raise ValueError("this is a shallow clone, so ages would be wrong; run git fetch --unshallow")

    log = git("log", "--reverse", "--first-parent", "--format=%H %ct", "--", "*Cargo.toml", "*Cargo.lock")
    for row in log.split("\n"):
        if not row:
            continue
        commit, when = row.split()
        files = [x.split(None, 3) for x in git("ls-tree", "-r", commit).splitlines() if x.endswith(("Cargo.toml", "Cargo.lock"))]
        for out, end in ((lines, "Cargo.toml"), (locked, "Cargo.lock")):
            sets = [names(f[2], end == "Cargo.lock") for f in files if f[3].endswith(end)]
            if None not in sets:  # a broken file says nothing about what the project used
                out.append((int(when), set().union(*sets)))
    return kept_since(lines), kept_since(locked)


# ============ The rules ============

def ramp(since, now, full_after):
    """0 when new, 1 after `full_after` days in the project without a break."""
    return min(1.0, max(0.0, (now - since) / (full_after * DAY)))


def reach(edges, first):
    """Every package `first` needs, itself included."""
    seen, todo = {first}, [first]
    while todo:
        for b in edges.get(todo.pop(), ()):
            if b not in seen and b != APP:
                seen.add(b)
                todo.append(b)
    return seen


def anchor_pays(a, now, full_after):
    """(cents per owner, cents the anchor keeps) for one anchor. Same rules for every anchor.

    Each direct dependency has an equal slot. Inside it, owners split by age; then each share is also cut down by age,
    and what is cut stays with the anchor. An owner's age is that of their oldest package inside the same slot."""
    mine, shares = {m.lower() for m in a["mine"]}, defaultdict(float)
    slots = {}
    for p in a["edges"].get(APP, ()):
        packages = {q for q in reach(a["edges"], p) if a["owner"][q] not in mine}
        if packages and a["needed"].get(p) is not False:
            slots[p] = packages
    for p, packages in slots.items():
        if a["needed"].get(p) is not True:
            continue
        line, age = ramp(a["line_since"].get(p, now), now, full_after), defaultdict(float)
        for q in packages:
            since = max(a["locked_since"].get(q, now), a["owner_since"].get(q, 0))
            age[a["owner"][q]] = max(age[a["owner"][q]], ramp(since, now, full_after))
        age = {o: v for o, v in age.items() if v > 0}
        if age:
            for o, v in fair({p: set(age)}, hardness=age).items():
                shares[o] += v * min(line, age[o]) / len(slots)
    shares[KEPT] = max(0.0, 1 - sum(shares.values()))
    pay = to_cents(a["budget"], shares)
    kept = pay.pop(KEPT)
    return {k: v for k, v in pay.items() if v}, kept


def combine(anchors, now, full_after):
    """{owner: {anchor: cents}} over all anchors, and {anchor: cents kept}.

    Files with the same name are one anchor looked at on several systems. Each system gets an equal part of its budget."""
    total, kept, files = defaultdict(dict), {}, defaultdict(dict)
    for a in anchors:
        system = a.get("system", "")
        if system in files[a["name"]]:
            raise ValueError(f"{a['name']} is there twice for the same system")
        files[a["name"]][system] = a
    for name, by in files.items():
        if len({(a["budget"], a.get("commit"), tuple(sorted(a["mine"]))) for a in by.values()}) > 1:
            raise ValueError(f"the files for {name} differ in budget, commit or --mine")
        kept[name] = 0
        for system, part in to_cents(next(iter(by.values()))["budget"], dict.fromkeys(by, 1)).items():
            pay, k = anchor_pays({**by[system], "budget": part}, now, full_after)
            kept[name] += k
            for o, c in pay.items():
                total[o][name] = total[o].get(name, 0) + c
    return dict(total), kept


def payout(name, commit, pay, kept, on=None, rolled=0):
    """The rows in random order, so a proof's neighbour cannot be guessed from the alphabet, and the root over them."""
    rows = [[o, c, secrets.token_hex(16)] for o, c in {**pay, KEPT: kept}.items()]
    random.SystemRandom().shuffle(rows)
    root, total = tree([(leaf(*x), x[1]) for x in rows])[-1][0]
    return {"anchor": name, "commit": commit, "on": on, "rolled": rolled, "root": root, "total": total, "rows": rows}


def proof(out, owner):
    i = next((i for i, x in enumerate(out["rows"]) if x[0].lower() == owner.lower()), None)
    if i is None:
        raise ValueError(f"{owner} is not in this payout")
    name, amount, salt = out["rows"][i]
    return {"owner": name, "cents": amount, "salt": salt, "total": out["total"],
            "path": path_for(tree([(leaf(*x), x[1]) for x in out["rows"]]), i)}


# ============ Commands ============

def rows_of(name):
    if not re.fullmatch(r"[\w-]+", name):
        raise ValueError("an anchor has a bad name")
    path = Path(f"{name}.ledger.json")
    return json.loads(path.read_text("utf-8")) if path.exists() else []


def show(rows, on):
    for x in sorted(rows, key=lambda x: (x["owner"], x["made"])):
        s = state(x, on)
        until = f", until {deadline(x['told']['on'])}" if s == "waiting" else ""
        to = f", pay to {x['claimed']['pay_to']}" if s == "claimed" else ""
        print(f"{dollars(x['cents']):>10}  {x['owner']}  {x['made']}  {s}{until}{to}")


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
    a.add_argument("--full-after", type=int, default=180, help="days until something new has full weight (default 180)")
    a.add_argument("--on", type=dt.date.fromisoformat, default=dt.date.today(), help="ages as of YYYY-MM-DD (default today)")
    a = s.add_parser("proof")
    a.add_argument("payout")
    a.add_argument("owner")
    a = s.add_parser("check")
    a.add_argument("proof")
    a.add_argument("root")
    a = s.add_parser("record", help="set the shares of a payout aside in NAME.ledger.json")
    a.add_argument("payout")
    a = s.add_parser("mark", help="note that an owner was told, was paid or declined")
    a.add_argument("name")
    a.add_argument("owner")
    a.add_argument("what", choices=["told", "paid", "declined"])
    a.add_argument("--where", required=True, help="a link others can check")
    a.add_argument("--on", type=dt.date.fromisoformat, default=dt.date.today())
    a = s.add_parser("claim", help="read where an owner wants to be paid, from their own GitHub account")
    a.add_argument("name")
    a.add_argument("owner")
    a.set_defaults(on=dt.date.today())
    a = s.add_parser("ledger", help="show every share and its deadline")
    a.add_argument("name")
    a.add_argument("--on", type=dt.date.fromisoformat, default=dt.date.today())
    args = p.parse_args(argv)
    if args.cmd in ("record", "mark", "claim", "ledger"):
        if args.cmd == "record":
            out = json.loads(Path(args.payout).read_text("utf-8"))
            name, on = out["anchor"], dt.date.fromisoformat(out["on"])
            rows = record(rows_of(name), out, KEPT)
        else:
            name, on, rows = args.name, args.on, rows_of(args.name)
            if args.cmd == "mark":
                rows = mark(rows, args.owner, args.what, args.where, on)
            elif args.cmd == "claim":
                rows = claim(rows, args.owner, look_up(args.owner), on)
        if args.cmd != "ledger":
            Path(f"{name}.ledger.json").write_text(json.dumps(rows, indent=1), encoding="utf-8", newline="")
        show(rows, on)
        return 0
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
        path = Path(f"{args.name}.anchor.json")
        old = json.loads(path.read_text("utf-8")) if path.exists() else None
        today = int(dt.datetime.now().timestamp())
        owner_since = {p: old["owner_since"].get(p, 0) if old["owner"].get(p, o) == o else today
                       for p, o in owner.items()} if old else {}
        print(f"{len(lines)} direct entries; taking each one out of a copy:", flush=True)
        needed = necessary(args.repo, lines)
        out = {"name": args.name, "budget": args.budget, "mine": args.mine, "owner": owner, "needed": needed,
               "edges": {k: sorted(v) for k, v in edges.items()}, "line_since": line_since, "locked_since": locked_since,
               "owner_since": owner_since, "system": system_of(args.repo),
               "commit": run(["git", "rev-parse", "HEAD"], args.repo).stdout.strip()}
        path.write_text(json.dumps(out, indent=1), encoding="utf-8", newline="")
        print(f"wrote {path}")
    else:
        if args.full_after < 1:
            raise ValueError("--full-after must be at least 1 day")
        anchors = [json.loads(Path(f).read_text("utf-8")) for f in args.anchors]
        total, kept = combine(anchors, dt.datetime(*args.on.timetuple()[:3], tzinfo=dt.UTC).timestamp(), args.full_after)
        rolled = {}
        names = {x["name"]: x for x in anchors}
        for name in names:
            mine = {o: v[name] for o, v in total.items() if name in v}
            rows = rows_of(name)
            rolled[name] = released(rows, args.on) if mine else 0
            for o, c in share_out(mine, rolled[name]).items():
                total[o][name] = c
        for o in sorted(total, key=lambda o: (-sum(total[o].values()), o)):
            print(f"{dollars(sum(total[o].values())):>10}  {o}  from {len(total[o])} of {len(names)} anchors")
        for name, c in kept.items():
            print(f"{dollars(c):>10}  kept by {name}")
            if rolled[name]:
                print(f"{'':12}{name}: includes {dollars(rolled[name])} unclaimed or declined from earlier rounds")
        for x in anchors:
            for p, v in sorted(x["needed"].items()):
                if v is None:
                    print(f"{'':12}{x['name']} {x.get('system', '')}: could not tell if {p} is needed, so its share is held")
                elif v is False:
                    print(f"{'':12}{x['name']} {x.get('system', '')}: {p} is not needed, so it has no share")
        print(f"{dollars(sum(sum(v.values()) for v in total.values()) + sum(kept.values())):>10}  total")
        for name, x in names.items():
            out = payout(name, x.get("commit"), {o: v[name] for o, v in total.items() if name in v}, kept[name],
                         args.on.isoformat(), rolled[name])
            Path(f"{name}.payout.json").write_text(json.dumps(out, indent=1), encoding="utf-8", newline="")
            print(f"{name} publishes: total {dollars(out['total'])}, root {out['root']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as e:
        sys.exit(f"error: {e}")
