import copy
import itertools
import random
import unittest

import core as f
import footing as a
from core import APP

NOW = 1000 * a.DAY
OLD, NEW = 0, NOW


def anchor(name="one", budget=100_000, **kw):
    """App uses x and y; both stand on base."""
    base = {"name": name, "budget": budget, "mine": [name], "needed": {"x": True, "y": True},
            "edges": {APP: ["x", "y"], "x": ["base"], "y": ["base"]},
            "owner": {"x": "xo", "y": "yo", "base": "vol"},
            "line_since": {"x": OLD, "y": OLD}, "locked_since": {"x": OLD, "y": OLD, "base": OLD}}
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
        for verdict in (False, None):
            x["needed"]["junk"] = verdict
            self.assertEqual(pay(x), pay(anchor()))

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
    def test_taking_out_one_line(self):
        text = '[dependencies]\nhex = "1"\nhex-lit = "1"\n[dev-dependencies]\nhex = "1"\n'
        self.assertEqual(a.without(text, "hex"), '[dependencies]\nhex-lit = "1"\n[dev-dependencies]\nhex = "1"\n')
        self.assertIsNone(a.without(text, "serde"))
        self.assertIsNone(a.without('[dependencies]\nx = { version = "1", features = [\n "a"] }\n', "x"))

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
        edges = {f.APP: {"a", "b", "c"}, "a": {"base"}, "b": {"base"}, "c": {"base"}}
        got = f.fair(f.needs(edges, {}))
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
    def test_amounts(self):
        self.assertEqual((f.cents("100"), f.cents("0.01")), (10000, 1))
        for bad in ("0", "-5", "1.005", "abc", "NaN", "Infinity"):
            with self.assertRaises(ValueError):
                f.cents(bad)

    def test_owner_from_url(self):
        for url in ("git+https://github.com/Foo/bar.git", "git@github.com:foo/bar.git"):
            self.assertEqual(f.github_repo(url), ("foo", "bar"))
        for url in (None, "", "https://gitlab.com/foo/bar"):
            self.assertEqual(f.github_repo(url), (None, None), url)

    def test_a_payout_proves_each_share_and_the_part_kept(self):
        out = a.payout("one", "abc", {"ann": 700, "bob": 200}, 100)
        for o, c in (("Ann", 700), ("bob", 200), ("(kept)", 100)):
            x = a.proof(out, o)
            self.assertEqual(x["cents"], c)
            self.assertTrue(f.check(x, out["root"], 1000))


if __name__ == "__main__":
    unittest.main()
