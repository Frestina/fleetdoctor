"""Findings, fingerprints and comparing machines (ticket 004)."""

import unittest

from fleetdoctor.findings import (
    ACROSS, Finding, Fix, Judgement, canonical, compare, fingerprint, group,
)


class FindingTest(unittest.TestCase):
    def test_id(self):
        f = Finding("file", "bench", "~/.config/x/hosts", "differs", {"sha": "ab"})
        self.assertEqual(f.id, "file:bench:~/.config/x/hosts")
        self.assertEqual(f.machines, ("bench",))
        self.assertEqual(f.state, "open")

    def test_across_machines(self):
        f = Finding("file", ACROSS, "~/a", "differs", {}, machines=("anvil", "bench"))
        self.assertEqual(f.id, "file:*:~/a")
        self.assertEqual(f.machines, ("anvil", "bench"))

    def test_same_facts_same_fingerprint(self):
        a = Finding("stow", "bench", "pkg", "one", {"links": ["a", "b"], "n": 2})
        b = Finding("stow", "bench", "pkg", "other words", {"n": 2, "links": ("a", "b")})
        self.assertEqual(a.fingerprint, b.fingerprint)
        self.assertRegex(a.fingerprint, r"^sha256:[0-9a-f]{64}$")

    def test_fingerprint_changes_with_the_facts(self):
        a = Finding("stow", "bench", "pkg", "s", {"links": ["a", "b"]})
        for facts in ({"links": ["a"]}, {"links": ["b", "a"]}, {"links": ["a", "b"], "x": 1}):
            with self.subTest(facts=facts):
                self.assertNotEqual(Finding("stow", "bench", "pkg", "s", facts).fingerprint,
                                    a.fingerprint)

    def test_fingerprint_is_sha256_of_canonical_json(self):
        self.assertEqual(canonical({"b": [1, "é"], "a": None}), '{"a":null,"b":[1,"é"]}')
        self.assertEqual(
            fingerprint({}),
            "sha256:44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
        )

    def test_bad_findings_are_refused(self):
        for kwargs in (
            {"check": "repo:x"},
            {"check": ""},
            {"machine": "a:b"},
            {"subject": ""},
            {"subject": "a\nb"},
            {"subject": "a\x1b[31m"},
            {"state": "gone"},
            {"machine": ACROSS},
            {"machines": ("crate",)},
            {"facts": {"x": object()}},
            {"facts": float("nan")},
        ):
            with self.subTest(**{k: repr(v) for k, v in kwargs.items()}):
                with self.assertRaises((ValueError, TypeError)):
                    Finding(**{"check": "file", "machine": "bench", "subject": "s",
                               "summary": "x", "facts": {}, **kwargs})

    def test_fix(self):
        Fix("stow.link", "normal", "link it")
        Fix("user.cleanup", "destructive", "remove it")
        with self.assertRaises(ValueError):
            Fix("stow.nope", "normal", "x")
        with self.assertRaises(ValueError):
            Fix("stow.link", "risky", "x")

    def test_alternatives(self):
        replace = Fix("stow.replace", "destructive", "replace it")
        adopt = Fix("stow.adopt", "destructive", "adopt it")
        f = Finding("stow", "bench", "~/a", "x", {}, fix=replace, alternatives=(adopt,))
        self.assertEqual(f.fixes, (replace, adopt))
        self.assertEqual(Finding("stow", "bench", "~/a", "x", {}).fixes, ())
        with self.assertRaises(ValueError):
            Finding("stow", "bench", "~/a", "x", {}, alternatives=(adopt,))
        with self.assertRaises(ValueError):
            Finding("stow", "bench", "~/a", "x", {}, fix=adopt, alternatives=(adopt,))


class GroupTest(unittest.TestCase):
    def test_largest_group_is_the_reference(self):
        c = group({"anvil": "x", "bench": "y", "crate": "x"})
        self.assertEqual(c.reference.machines, ("anvil", "crate"))
        self.assertEqual(c.outside, (("bench", "y"),))
        self.assertFalse(c.split)

    def test_all_the_same(self):
        c = group({"anvil": "x", "bench": "x"})
        self.assertEqual(c.outside, ())
        self.assertFalse(c.split)

    def test_ties_have_no_reference(self):
        for values in ({"a": 1, "b": 2}, {"a": 1, "b": 1, "c": 2, "d": 2}):
            with self.subTest(values=values):
                c = group(values)
                self.assertIsNone(c.reference)
                self.assertTrue(c.split)
                self.assertEqual(c.outside, ())

    def test_values_compare_as_canonical_json(self):
        c = group({"a": {"x": 1, "y": [1]}, "b": {"y": (1,), "x": 1}, "c": {"x": 2}})
        self.assertEqual(c.reference.machines, ("a", "b"))

    def test_no_values_is_not_split(self):
        c = group({})
        self.assertEqual((c.groups, c.reference, c.outside), ((), None, ()))
        self.assertFalse(c.split)

    def test_named_reference_without_a_value(self):
        c = group({"a": 1, "b": 1}, reference="c")
        self.assertIsNone(c.reference)
        self.assertFalse(c.split)


class CompareTest(unittest.TestCase):
    def test_reference_given(self):
        j = compare("file", "~/a", {"anvil": "x", "bench": "y", "crate": "x"},
                    reference="bench")
        self.assertEqual(j.unknown, {})
        self.assertEqual([f.id for f in j.findings], ["file:anvil:~/a", "file:crate:~/a"])
        f = j.findings[0]
        self.assertEqual(f.facts, {"value": "x", "reference": "y"})
        self.assertEqual(f.summary, "~/a is x here and y on bench (the reference)")

    def test_reference_given_wins_over_the_majority(self):
        j = compare("file", "~/a", {"anvil": "x", "bench": "x", "crate": "y"},
                    reference="crate")
        self.assertEqual([f.machine for f in j.findings], ["anvil", "bench"])

    def test_reference_without_a_result_is_unknown_not_clean(self):
        j = compare("file", "~/a", {"anvil": "x", "bench": "x"}, reference="crate")
        self.assertEqual(j.findings, [])
        self.assertEqual(j.unknown, {
            "anvil": "reference machine crate has no result",
            "bench": "reference machine crate has no result",
        })

    def test_two_against_one(self):
        j = compare("file", "~/a", {"anvil": "x", "bench": "x", "crate": "y"},
                    show=lambda v: f"<{v}>")
        self.assertEqual(j.unknown, {})
        [f] = j.findings
        self.assertEqual(f.id, "file:crate:~/a")
        self.assertEqual(f.facts, {"value": "y", "reference": "x"})
        self.assertEqual(f.summary, "~/a is <y> here and <x> on anvil, bench")

    def test_three_different_values(self):
        j = compare("file", "~/a", {"anvil": "x", "bench": "y", "crate": "z"})
        [f] = j.findings
        self.assertEqual(f.id, "file:*:~/a")
        self.assertEqual(f.machines, ("anvil", "bench", "crate"))
        self.assertEqual(f.facts, {"groups": [
            {"machines": ["anvil"], "value": "x"},
            {"machines": ["bench"], "value": "y"},
            {"machines": ["crate"], "value": "z"},
        ]})
        self.assertEqual(f.summary,
                         "~/a differs with no majority (anvil: x; bench: y; crate: z)")
        self.assertIsNone(f.fix)

    def test_all_the_same_finds_nothing(self):
        self.assertEqual(compare("file", "~/a", {"anvil": 1, "bench": 1}), Judgement())

    def test_no_values_finds_nothing(self):
        self.assertEqual(compare("file", "~/a", {}), Judgement())

    def test_fix_is_given_the_machine_value_and_reference(self):
        seen = []

        def fix(machine, value, ref):
            seen.append((machine, value, ref.machines))
            return Fix("file.copy", "destructive", f"copy from {ref.machines[0]}")

        j = compare("file", "~/a", {"anvil": "x", "bench": "x", "crate": "y"}, fix=fix)
        self.assertEqual(seen, [("crate", "y", ("anvil", "bench"))])
        self.assertEqual(j.findings[0].fix, Fix("file.copy", "destructive", "copy from anvil"))

    def test_judgements_add_up(self):
        j = Judgement(unknown={"anvil": "a"})
        j.add(Judgement(findings=[Finding("c", "bench", "s", "x", {})],
                        unknown={"anvil": "b", "crate": "c"}))
        self.assertEqual(j.unknown, {"anvil": "a; b", "crate": "c"})
        self.assertEqual(len(j.findings), 1)


if __name__ == "__main__":
    unittest.main()
