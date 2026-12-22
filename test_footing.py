import contextlib
import copy
import datetime as dt
import http.server
import io
import itertools
import json
import os
import random
import shutil
import subprocess
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import core as f
import claim
import footing as a
import ledger
from core import APP

NOW = 1000 * a.DAY
OLD, NEW = 0, NOW


def anchor(name="one", budget=100_000, **kw):
    """App uses x and y; both stand on base."""
    base = {"name": name, "budget": budget, "mine": [name], "needed": {"x": True, "y": True},
            "edges": {APP: ["x", "y"], "x": ["base"], "y": ["base"]},
            "owner": {"x": "xo", "y": "yo", "base": "vol"},
            "line_since": {"x": OLD, "y": OLD}, "locked_since": {"x": OLD, "y": OLD, "base": OLD}, "owner_since": {}}
    base.update(kw)
    return copy.deepcopy(base)


def pay(x):
    return a.anchor_pays(x, NOW, 180)


class Rules(unittest.TestCase):
    def test_the_foundation_gets_the_most_and_it_adds_up(self):
        self.assertEqual(pay(anchor()), ({"xo": 25000, "yo": 25000, "vol": 50000}, 0))

    def test_a_line_nothing_needs_is_not_paid(self):
        x = anchor()
        x["edges"][APP].append("junk")
        x["owner"]["junk"], x["line_since"]["junk"], x["locked_since"]["junk"] = "eve", OLD, OLD
        x["needed"]["junk"] = False
        self.assertEqual(pay(x), pay(anchor()))

    def test_when_it_cannot_tell_the_share_is_held_and_not_given_to_others(self):
        x = anchor()
        x["needed"]["y"] = None
        self.assertEqual(pay(x), ({"xo": 25000, "vol": 25000}, 50000))

    def test_a_growing_helper_is_held_back_and_the_rest_stays_with_the_anchor(self):
        for days, eve, kept in ((0, 0, 0), (90, 5000, 5000), (180, 16667, 0)):
            x = anchor()
            x["edges"]["x"].append("h")
            x["owner"]["h"], x["locked_since"]["h"] = "eve", NOW - days * a.DAY
            out, k = pay(x)
            self.assertEqual((out.get("eve", 0), k), (eve, kept))

    def test_when_everything_below_is_new_nothing_is_paid(self):
        x = anchor()
        x["locked_since"] = {}
        self.assertEqual(pay(x), ({}, 100_000))

    def test_age_cannot_be_borrowed_from_a_package_outside_the_slot(self):
        x = anchor()
        x["edges"]["x"].append("h")
        x["owner"].update(h="eve", old_dev_only="eve")
        x["locked_since"].update(h=NEW, old_dev_only=OLD)
        self.assertNotIn("eve", pay(x)[0])

    def test_a_package_that_changes_owner_starts_over(self):
        x = anchor(owner_since={"x": NEW})
        self.assertNotIn("xo", pay(x)[0])

    def test_a_new_needed_line_starts_at_nothing_and_grows(self):
        got = []
        for days in (0, 90, 180):
            x = anchor()
            x["edges"][APP].append("z")
            x["owner"]["z"], x["needed"]["z"] = "eve", True
            x["line_since"]["z"] = x["locked_since"]["z"] = NOW - days * a.DAY
            out, kept = pay(x)
            self.assertEqual(sum(out.values()) + kept, 100_000)
            got.append(out.get("eve", 0))
        self.assertEqual(got, [0, 16667, 33333])

    def test_new_fake_helpers_take_nothing_from_anyone(self):
        x = anchor()
        for i in range(5):
            x["edges"]["x"].append(f"fake{i}")
            x["owner"][f"fake{i}"], x["locked_since"][f"fake{i}"] = f"eve{i}", NEW
        self.assertEqual(pay(x), pay(anchor()))

    def test_patient_fake_helpers_do_win_in_the_end(self):
        """Known gap: rule 3 only slows a cheat inside a real dependency. After 180 days it is paid."""
        x = anchor()
        x["edges"]["x"].append("fake")
        x["owner"]["fake"], x["locked_since"]["fake"] = "eve", OLD
        self.assertGreater(pay(x)[0]["eve"], 0)

    def test_an_anchor_never_pays_itself(self):
        x = anchor(mine=["XO"])
        self.assertEqual(pay(x)[0], {"yo": 25000, "vol": 75000})


class Many(unittest.TestCase):
    def test_no_anchor_is_special(self):
        one, two = anchor("noesis"), anchor("other")
        t1, _ = a.combine([one, two], NOW, 180)
        t2, _ = a.combine([two, one], NOW, 180)
        self.assertEqual(t1, t2)
        self.assertTrue(all(v["noesis"] == v["other"] for v in t1.values()))

    def test_a_made_up_anchor_changes_nobody_elses_pay_and_only_spends_its_own(self):
        fake = anchor("eve", 500, owner={"x": "sock1", "y": "sock2", "base": "sock3"})
        alone, _ = a.combine([anchor()], NOW, 180)
        both, kept = a.combine([anchor(), fake], NOW, 180)
        for o, v in alone.items():
            self.assertEqual(both[o], v)
        self.assertEqual(sum(sum(v.values()) for k, v in both.items() if k.startswith("sock")) + kept["eve"], 500)


class Systems(unittest.TestCase):
    """One project can depend on different people on Linux, Mac and Windows."""

    def setUp(self):
        self.linux = anchor(system="linux")
        self.windows = anchor(system="windows", edges={APP: ["x", "y"], "x": ["win"], "y": ["win"]},
                              owner={"x": "xo", "y": "yo", "win": "bigco"},
                              locked_since={"x": OLD, "y": OLD, "win": OLD})

    def test_each_system_gets_an_equal_part(self):
        total, kept = a.combine([self.linux, self.windows], NOW, 180)
        self.assertEqual(total, {"xo": {"one": 25000}, "yo": {"one": 25000}, "vol": {"one": 25000}, "bigco": {"one": 25000}})
        self.assertEqual(kept, {"one": 0})

    def test_the_same_result_on_two_systems_changes_nothing(self):
        same = {**self.linux, "system": "mac"}
        self.assertEqual(a.combine([self.linux, same], NOW, 180), a.combine([self.linux], NOW, 180))

    def test_files_that_do_not_belong_together_are_refused(self):
        for other in (self.linux, {**self.windows, "budget": 5}, {**self.windows, "commit": "b"}, {**self.windows, "mine": []}):
            with self.assertRaises(ValueError):
                a.combine([self.linux, other], NOW, 180)


class NoSpecialPowers(unittest.TestCase):
    """A big anchor adds money and nothing else."""

    def test_a_giant_adds_money_and_changes_nothing_else(self):
        small = [anchor(f"small{i}", 1000 + i) for i in range(20)]
        giant = anchor("giant", 10**12, edges={APP: ["x"], "x": ["base"]}, needed={"x": True})
        before, kept = a.combine(small, NOW, 180)
        after, kept_after = a.combine([giant, *small], NOW, 180)
        for s in small:
            n = s["name"]
            self.assertEqual({o: v[n] for o, v in before.items()}, {o: v[n] for o, v in after.items() if n in v})
            self.assertEqual(kept[n], kept_after[n])
        self.assertTrue(all(sum(after[o].values()) >= sum(before[o].values()) for o in before))

    def test_size_does_not_change_the_split(self):
        little, big = pay(anchor(budget=400))[0], pay(anchor(budget=400 * 10**9))[0]
        self.assertEqual({o: c * 10**9 for o, c in little.items()}, big)


class Reading(unittest.TestCase):
    def test_every_way_of_writing_an_entry_is_taken_out(self):
        rest = '[package]\nname = "a"\n[dependencies]\nhex-lit = "1"\n[dev-dependencies]\nhex = "1"\n'
        for entry in ('hex = "1"\n', '"hex" = "1"\n', "hex.workspace = true\n",
                      'hex = { version = "1", features = [\n  "a", # ]\n  "b"\n] }\n'):
            text = rest.replace("[dependencies]\n", "[dependencies]\n" + entry)
            self.assertEqual(a.without(text, "hex"), rest, entry)
            crlf = text.replace("\n", "\r\n")
            self.assertEqual(a.without(crlf, "hex"), rest.replace("\n", "\r\n"), entry)
        for table in ('[dependencies.hex]\nversion = "1"\n', "[target.'cfg(windows)'.dependencies.hex]\nversion = '1'\n"):
            self.assertEqual(a.without(rest + table, "hex"), rest)
        self.assertEqual(a.without("[target.'cfg(unix)'.dependencies]\nhex = '1'\n", "hex"), "[target.'cfg(unix)'.dependencies]\n")
        self.assertIsNone(a.without(rest, "hex"))

    def test_an_optional_entry_is_taken_out_and_its_features_stay_on(self):
        end = '[dependencies]\nhex = { version = "1", optional = true }\n'
        for before, after in (
                ('d = ["hex", "x"]\nx = ["hex?/std", "hex-lit"]\n', {"hex": [], "d": ["hex", "x"], "x": ["hex-lit"]}),
                ('d = ["x"]\nx = [\n  "hex/std",\n  "y"\n]\ny = []\n', {"hex": [], "d": ["x"], "x": ["hex", "y"], "y": []}),
                ('d = ["x"]\nx = ["dep:hex", "hex/std"]\n', {"d": ["x"], "x": []}),
                ('d = ["hex"]\nhex = ["dep:hex", "y"]\ny = []\n', {"d": ["hex"], "hex": ["y"], "y": []})):
            self.assertEqual(tomllib.loads(a.without("[features]\n" + before + end, "hex"))["features"], after)

    def test_leaving_and_coming_back_starts_over(self):
        self.assertEqual(a.kept_since([(1, {"a", "b"}), (2, {"a"}), (3, {"a", "b"})]), {"a": 1, "b": 3})


def by_arrival(needed, worth):
    """Shapley the slow way: average what each owner adds over every order of arrival."""
    who = sorted(set().union(*needed.values()))
    got, orders = dict.fromkeys(who, 0), list(itertools.permutations(who))
    for order in orders:
        here, before = set(), 0
        for o in order:
            here.add(o)
            now = sum(worth[k] for k, need in needed.items() if need <= here)
            got[o] += now - before
            before = now
    return {o: v / len(orders) / sum(worth.values()) for o, v in got.items()}


class Fair(unittest.TestCase):
    def test_matches_shapley_worked_out_over_every_order(self):
        rng = random.Random(5)
        for _ in range(60):
            names = "abcdef"[: rng.randint(1, 6)]
            needed = {i: set(rng.sample(names, rng.randint(1, len(names)))) for i in range(rng.randint(1, 5))}
            worth = {i: rng.randint(1, 9) for i in needed}
            quick, slow = f.fair(needed, worth), by_arrival(needed, worth)
            for o in slow:
                self.assertAlmostEqual(quick[o], slow[o], places=9)

    def test_a_foundation_under_everything_gets_the_most(self):
        got = f.fair({k: {k, "base"} for k in "abc"})
        self.assertAlmostEqual(got["base"], 1 / 2)
        self.assertAlmostEqual(got["a"], 1 / 6)

    def test_a_fake_helper_pays_under_plain_shapley_and_not_with_hardness(self):
        honest, padded = {"x": {"ann", "bob"}}, {"x": {"ann", "bob", "ann-fake"}}
        plain = f.fair(padded)
        self.assertGreater(plain["ann"] + plain["ann-fake"], f.fair(honest)["ann"] + .1)
        hard = {"ann": 100, "bob": 100, "ann-fake": 1}
        self.assertLess(sum(f.fair(padded, hardness=hard)[k] for k in ("ann", "ann-fake")),
                        f.fair(honest, hardness=hard)["ann"] + .01)

    def test_zero_hardness_is_refused(self):
        with self.assertRaises(ValueError):
            f.fair({"x": {"a"}}, hardness={"a": 0})


class Proof(unittest.TestCase):
    def test_every_share_proves_and_any_change_fails(self):
        for n in range(1, 18):
            rows = [(f"o{i}", i * 7, f"s{i}") for i in range(n)]
            levels = f.tree([(f.leaf(*r), r[1]) for r in rows])
            root, total = levels[-1][0]
            for i, (o, c, s) in enumerate(rows):
                p = {"owner": o, "cents": c, "salt": s, "path": f.path_for(levels, i)}
                self.assertTrue(f.check(p, root, total))
                self.assertFalse(f.check({**p, "cents": c + 1}, root, total))
                self.assertFalse(f.check({**p, "owner": "eve"}, root, total))
                self.assertFalse(f.check(p, root, total + 1))
                self.assertFalse(f.check({**p, "cents": -1}, root, total))


class Money(unittest.TestCase):
    def test_huge_amounts_still_add_up(self):
        self.assertEqual(sum(f.to_cents(10**17, {i: 1 / 7 for i in range(7)}).values()), 10**17)

    def test_amounts(self):
        self.assertEqual((f.cents("100"), f.cents("0.01")), (10000, 1))
        for bad in ("0", "-5", "1.005", "abc", "NaN", "Infinity"):
            with self.assertRaises(ValueError):
                f.cents(bad)

    def test_owner_from_url(self):
        for url in ("git+https://github.com/Foo/bar.git", "git@github.com:foo/bar.git", "ssh://git@github.com/foo/bar"):
            self.assertEqual(f.github_repo(url), ("foo", "bar"))
        for url in (None, "", "https://gitlab.com/foo/bar", "https://notgithub.com/foo/bar",
                    "https://evil.com/https://github.com/foo/bar"):
            self.assertEqual(f.github_repo(url), (None, None), url)

    def test_a_payout_proves_each_share_and_the_part_kept(self):
        out = a.payout("one", "abc", {"ann": 700, "bob": 200}, 100)
        for o, c in (("Ann", 700), ("bob", 200), ("(kept)", 100)):
            x = a.proof(out, o)
            self.assertEqual(x["cents"], c)
            self.assertTrue(f.check(x, out["root"], 1000))


class Unclaimed(unittest.TestCase):
    """One year from being told, then the money goes to the next round."""

    def round(self, rows, pay, kept, on):
        rolled = ledger.released(rows, dt.date.fromisoformat(on)) if pay else 0
        out = a.payout("one", None, ledger.share_out(pay, rolled), kept, on, rolled)
        return ledger.record(rows, out, a.KEPT), out

    def states(self, rows, on):
        return {(r["owner"], r["made"]): ledger.state(r, dt.date.fromisoformat(on)) for r in rows}

    def mark(self, rows, owner, what, on):
        return ledger.mark(rows, owner, what, "https://example.com/1", dt.date.fromisoformat(on))

    def test_the_clock_starts_when_they_are_told(self):
        rows, _ = self.round([], {"x": 100, "y": 100}, 0, "2027-01-01")
        rows = self.mark(rows, "X", "told", "2028-02-29")
        self.assertEqual(self.states(rows, "2029-02-28"), {("x", "2027-01-01"): "waiting", ("y", "2027-01-01"): "not told"})
        self.assertEqual(self.states(rows, "2029-03-01")["x", "2027-01-01"], "released")
        self.assertEqual(self.states(rows, "2099-01-01")["y", "2027-01-01"], "not told")

    def test_telling_someone_twice_does_not_move_the_deadline(self):
        rows, _ = self.round([], {"x": 100}, 0, "2027-01-01")
        rows = self.mark(rows, "x", "told", "2027-01-02")
        with self.assertRaises(ValueError):
            self.mark(rows, "x", "told", "2027-12-01")

    def test_released_money_goes_to_owners_once_and_never_to_the_anchor(self):
        rows, _ = self.round([], {"x": 100, "y": 300}, 600, "2027-01-01")
        rows = self.mark(self.mark(rows, "x", "told", "2027-01-02"), "y", "declined", "2027-01-02")
        rows, out = self.round(rows, {"y": 100, "z": 300}, 600, "2028-01-02")
        self.assertEqual({o: c for o, c, _ in out["rows"]}, {"y": 200, "z": 600, a.KEPT: 600})
        self.assertEqual((out["rolled"], ledger.released(rows, dt.date(2028, 1, 3))), (400, 0))

    def test_a_late_claimer_loses_only_the_old_share(self):
        rows, _ = self.round([], {"x": 100}, 0, "2027-01-01")
        rows = self.mark(rows, "x", "told", "2027-01-01")
        rows, _ = self.round(rows, {"x": 100}, 0, "2027-07-01")
        rows = self.mark(rows, "x", "told", "2027-07-01")
        rows, _ = self.round(rows, {"y": 100}, 0, "2028-01-01")
        rows = self.mark(rows, "x", "paid", "2028-01-02")
        self.assertEqual(self.states(rows, "2030-01-01"), {
            ("x", "2027-01-01"): "rolled", ("x", "2027-07-01"): "paid", ("y", "2028-01-01"): "not told"})

    def test_released_money_waits_when_the_round_pays_nobody(self):
        rows, _ = self.round([], {"x": 100}, 0, "2027-01-01")
        rows = self.mark(rows, "x", "declined", "2027-01-01")
        rows, _ = self.round(rows, {}, 1000, "2027-02-01")
        self.assertEqual(ledger.released(rows, dt.date(2027, 2, 1)), 100)

    def test_a_stale_or_repeated_payout_is_refused(self):
        rows, first = self.round([], {"x": 100}, 0, "2027-01-01")
        with self.assertRaises(ValueError):
            ledger.record(rows, first, a.KEPT)
        declined = self.mark(rows, "x", "declined", "2027-01-02")
        _, out = self.round(declined, {"y": 100}, 0, "2027-02-01")
        with self.assertRaises(ValueError):  # x was paid after the payout was worked out
            ledger.record(self.mark(declined, "x", "paid", "2027-01-03"), out, a.KEPT)

    def test_a_claim_stops_the_clock_and_a_change_of_mind_counts(self):
        day = dt.date(2027, 6, 1)
        rows, _ = self.round([], {"x": 100}, 0, "2027-01-01")
        rows = self.mark(rows, "x", "told", "2027-01-01")
        yes = {"pay_to": "addr", "where": "w", "created": "2020-01-01"}
        claimed = ledger.claim(rows, "X", yes, day)
        self.assertEqual(self.states(claimed, "2099-01-01"), {("x", "2027-01-01"): "claimed"})
        self.assertEqual(claimed[0]["claimed"]["pay_to"], "addr")
        no = ledger.claim(claimed, "x", {**yes, "pay_to": None}, day)
        self.assertEqual(ledger.released(no, day), 100)
        self.assertEqual(ledger.released(ledger.claim(no, "x", yes, day), day), 0)

    def test_an_account_newer_than_the_share_cannot_claim_it(self):
        rows, _ = self.round([], {"x": 100}, 0, "2027-01-01")
        with self.assertRaises(ValueError):
            ledger.claim(rows, "x", {"pay_to": "addr", "where": "w", "created": "2027-01-02"}, dt.date(2027, 6, 1))

    def test_the_commands_from_payout_to_next_round(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp), contextlib.redirect_stdout(io.StringIO()):
            Path("one.anchor.json").write_text(json.dumps(anchor()), encoding="utf-8")
            pay_on = lambda d: a.main(["pay", "one.anchor.json", "--on", d])
            pay_on("2040-01-01")
            a.main(["record", "one.payout.json"])
            a.main(["mark", "one", "vol", "told", "--where", "https://example.com/1", "--on", "2040-01-01"])
            pay_on("2040-12-31")
            self.assertEqual(json.loads(Path("one.payout.json").read_text("utf-8"))["total"], 100_000)
            pay_on("2041-01-01")
            out = json.loads(Path("one.payout.json").read_text("utf-8"))
            self.assertEqual((out["total"], out["rolled"]), (150_000, 50_000))
            a.main(["record", "one.payout.json"])
            a.main(["ledger", "one"])
            self.assertEqual(len(json.loads(Path("one.ledger.json").read_text("utf-8"))), 6)


class Claiming(unittest.TestCase):
    def github(self, login="Vol", text=b"pay-to: https://github.com/sponsors/vol\n", commits=b'[{"sha": "abc"}]'):
        asked = []

        def get(path, kind=None):
            asked.append(path)
            if path.startswith("/users/"):
                return json.dumps({"login": login, "created_at": "2015-05-05T01:02:03Z"}).encode()
            return commits if "/commits?" in path else text
        return get, asked

    def test_it_reads_the_exact_version_it_links_to(self):
        get, asked = self.github()
        self.assertEqual(claim.look_up("vol", get), {
            "pay_to": "https://github.com/sponsors/vol", "created": "2015-05-05",
            "where": "https://github.com/vol/.github/blob/abc/equal-footing.txt"})
        self.assertTrue(asked[-1].endswith("?ref=abc"))

    def test_what_is_refused(self):
        for case in ({"login": "other"}, {"commits": b"[]"}, {"commits": None}, {"text": None}):
            with self.assertRaises(ValueError):
                claim.look_up("vol", self.github(**case)[0])
        for name in ("unclaimed:thing", "a/b", "", "-x", "a?b"):
            with self.assertRaises(ValueError):
                claim.look_up(name, self.github(login=name)[0])

    def test_the_file(self):
        self.assertIsNone(claim.read("decline\n"))
        self.assertEqual(claim.read("\r\npay-to: bc1 q\r\n"), "bc1 q")
        for bad in ("", "pay-to:", "pay-to: ", "pay-to: a\npay-to: b", "decline\npay-to: a", "pay-to: \x1b[2J", "pay-to: \u0430",
                    "pay-to: " + "a" * 201):
            with self.assertRaises(ValueError):
                claim.read(bad)

    def test_a_redirect_is_never_followed(self):
        class Moved(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(301 if self.path == "/moved" else 200)
                self.send_header("Location", "/other")
                self.end_headers()

            def log_message(self, *args):
                pass

        with http.server.HTTPServer(("127.0.0.1", 0), Moved) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with mock.patch.object(claim, "API", f"http://127.0.0.1:{server.server_port}"):
                self.assertEqual(claim.fetch("/here"), b"")
                with self.assertRaises(ValueError):
                    claim.fetch("/moved")
            server.shutdown()


@unittest.skipUnless(shutil.which("cargo") and shutil.which("git"), "needs cargo and git")
class RealProject(unittest.TestCase):
    """A small project that writes its dependencies in the forms people really use. Local crates, so no network."""

    def test_from_source_to_payout(self):
        crates = ["plain", "table", "long", "renamed", "here", "elsewhere", "unused", "deep", "maybe", "quiet"]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            def put(path, text):
                Path(tmp, path).parent.mkdir(parents=True, exist_ok=True)
                Path(tmp, path).write_text(text, encoding="utf-8", newline="")

            def do(*cmd, **env):
                r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, env={**os.environ, **env})
                self.assertEqual(r.returncode, 0, r.stderr)

            for c in crates:
                put(f"vendor/{c}/Cargo.toml", f'[package]\nname = "{c}"\nversion = "1.0.0"\nedition = "2021"\n'
                    f'repository = "https://github.com/{c}-owner/{c}"\n[features]\nextra = []\n'
                    + ('[dependencies]\ndeep = { path = "../deep" }\n' if c == "plain" else ""))
                put(f"vendor/{c}/src/lib.rs", "pub fn f() {}\n")
            manifest = """[package]
name = "app"
version = "1.0.0"
edition = "2021"
[workspace]
exclude = ["vendor"]
[features]
default = ["extras", "quiet"]
extras = ["dep:maybe"]
[dependencies]
plain = { path = "vendor/plain" }
long = { path = "vendor/long", features = [
  "extra",
] }
alias = { package = "renamed", path = "vendor/renamed" }
unused = { path = "vendor/unused" }
maybe = { path = "vendor/maybe", optional = true }
quiet = { path = "vendor/quiet", optional = true }
[dependencies.table]
path = "vendor/table"
[target.'cfg(any(unix, windows))'.dependencies]
here = { path = "vendor/here" }
[target.'cfg(target_os = "none")'.dependencies]
elsewhere = { path = "vendor/elsewhere" }
"""
            put("Cargo.toml", manifest)
            put("src/lib.rs", "pub fn g() { plain::f(); long::f(); alias::f(); table::f(); here::f(); }\n"
                "#[cfg(feature = \"extras\")]\npub fn h() { maybe::f(); }\n"
                "#[cfg(feature = \"quiet\")]\npub fn i() { quiet::f(); }\n")
            put(".gitignore", "target\n")
            do("cargo", "generate-lockfile", "--offline")
            do("git", "init", "-q")

            def commit(day):
                do("git", "add", "-A")
                do("git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                   "-c", "core.hooksPath=none", "commit", "-q", "--allow-empty", "-m", "x",
                   GIT_COMMITTER_DATE=f"@{day * a.DAY} +0000")

            commit(100)
            put("Cargo.toml", "this is [not toml")
            commit(200)
            put("Cargo.toml", manifest)
            commit(300)
            edges, owner, lines = a.cargo_graph(tmp)
            self.assertNotIn("elsewhere", edges[APP])
            self.assertIn(("Cargo.toml", "alias", "renamed"), lines)
            needed = a.necessary(tmp, lines, say=lambda *x, **k: None)
            self.assertEqual(needed, {"plain": True, "long": True, "renamed": True, "table": True, "here": True,
                                      "maybe": True, "quiet": True, "unused": False})
            line_since, locked_since = a.git_history(tmp)
            with mock.patch.object(a, "run", return_value=mock.Mock(returncode=101, stderr="needs rustc 9.9")):
                with self.assertRaisesRegex(ValueError, "needs rustc 9.9"):
                    a.necessary(tmp, lines)
            self.assertEqual({p: line_since[p] // a.DAY for p in needed}, dict.fromkeys(needed, 100))
            out, kept = a.anchor_pays(
                {"budget": 140_000, "mine": [], "edges": edges, "owner": owner, "needed": needed, "owner_since": {},
                 "line_since": line_since, "locked_since": locked_since}, 1000 * a.DAY, 180)
            self.assertEqual((out, kept), ({"plain-owner": 10000, "deep-owner": 10000, "long-owner": 20000, "maybe-owner": 20000, "quiet-owner": 20000,
                                            "renamed-owner": 20000, "table-owner": 20000, "here-owner": 20000}, 0))


if __name__ == "__main__":
    unittest.main()
