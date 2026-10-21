"""User-written checks (ticket 011).

Each test gives some machines' fixture homes a file, ~/out, and runs a
[[check]] whose snippet prints it, so each machine can print something of its
own. anvil is the main machine.
"""

import re
import tomllib
import unittest
from pathlib import Path

from fleetdoctor import run
from fleetdoctor.checks import for_config
from fleetdoctor.checks import user as user_check
from fleetdoctor.checks.user import judge
from fleetdoctor.config import Check as Rule
from fleetdoctor.config import Config, Machine
from fleetdoctor.findings import Fix
from tests.fleet import FleetTest

NAMES = ("anvil", "bench", "crate")
PRINT = 'cat ~/out 2>/dev/null; [ -e ~/fail ] && { echo "it failed" >&2; exit 3; }; true'


def spec_checks() -> list[dict]:
    """The [[check]] examples in SPEC.md, so a broken example fails here."""
    spec = (Path(__file__).resolve().parent.parent / "SPEC.md").read_text()
    blocks = re.findall(r"```toml\n(\[\[check\]\].*?)```", spec, re.DOTALL)
    return [tomllib.loads(b)["check"][0] for b in blocks]


def rule(name="nvim version", run=PRINT, compare=False, machines=NAMES, **kw):
    return Rule(name=name, run=run, machines=machines, compare=compare, **kw)


class UserTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"

    def out(self, text, *machines):
        for machine in machines or self.names:
            self.fleet.write(machine, "out", text)

    def fail(self, machine):
        self.fleet.write(machine, "fail")

    def run_(self, r):
        return run.run(self.fleet.machines, [user_check.check(r)], state_dir=self.state)

    def found(self, r):
        return {f.id: f for f in r.findings}

    def states(self, r):
        return {n: m.state for n, m in r.machines.items()}


class CompareTest(UserTest):
    def test_the_same_value_everywhere_is_clean(self):
        self.out("0.10.2\n")
        r = self.run_(rule(compare=True))
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1)

    def test_one_machine_that_differs_is_a_finding(self):
        self.out("0.10.2\n", "anvil", "bench")
        self.out("0.9.5\n", "crate")
        r = self.run_(rule(compare=True))
        [f] = r.findings
        self.assertEqual(f.id, "user.nvim version:crate:nvim version")
        self.assertEqual(f.summary,
                         "nvim version is 0.9.5 here and 0.10.2 on anvil, bench")
        self.assertEqual(f.facts, {"value": "0.9.5", "reference": "0.10.2"})
        self.assertIsNone(f.fix)
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "drift"})

    def test_three_values_are_one_finding_across_machines(self):
        for machine, value in zip(self.names, ("1", "2", "3")):
            self.out(value, machine)
        [f] = self.run_(rule(compare=True)).findings
        self.assertEqual(f.id, "user.nvim version:*:nvim version")
        self.assertEqual(f.machines, self.names)

    def test_the_whole_output_is_the_value(self):
        self.out("a\nb\n")
        self.out("a\nc\n", "crate")
        [f] = self.run_(rule(compare=True)).findings
        self.assertEqual(f.facts, {"value": "a\nc", "reference": "a\nb"})
        self.assertIn("a\\x0ac here", f.summary)

    def test_empty_output_is_unknown(self):
        self.out("0.10.2\n", "anvil", "bench")
        self.out("", "crate")
        r = self.run_(rule(compare=True))
        self.assertEqual(self.found(r), {})
        self.assertEqual(self.states(r)["crate"], "unknown")
        self.assertEqual(r.machines["crate"].unknown["user.nvim version"],
                         "printed nothing")

    def test_blank_output_is_unknown(self):
        self.out(" \n\n")
        r = self.run_(rule(compare=True))
        self.assertEqual(set(self.states(r).values()), {"unknown"})

    def test_a_non_zero_exit_is_unknown(self):
        self.out("0.10.2\n")
        self.fail("crate")
        r = self.run_(rule(compare=True))
        self.assertEqual(self.found(r), {})
        self.assertEqual(self.states(r)["crate"], "unknown")
        self.assertEqual(r.machines["crate"].unknown["user.nvim version"],
                         "exit 3: it failed")

    def test_unknown_machines_are_left_out_of_the_comparison(self):
        # Two machines left to compare, with no largest group between them.
        self.out("1", "anvil")
        self.out("2", "bench")
        self.fail("crate")
        [f] = self.run_(rule(compare=True)).findings
        self.assertEqual(f.machines, ("anvil", "bench"))

    def test_it_runs_only_on_its_machines(self):
        self.out("1", "anvil", "bench")
        self.out("2", "crate")
        r = self.run_(rule(compare=True, machines=("anvil", "bench")))
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})
        self.assertNotIn("user.nvim version", r.machines["crate"].unknown)

    def test_a_fix_is_offered_on_a_machine_that_differs(self):
        self.out("1")
        self.out("2", "crate")
        [f] = self.run_(rule(compare=True, fix="mise install", fix_class="normal")).findings
        self.assertEqual(f.fix, Fix("user.nvim version", "normal",
                                    "run the fix of check nvim version"))


class ReportTest(UserTest):
    def test_ok_is_clean(self):
        self.out("ok\n")
        r = self.run_(rule())
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})

    def test_finding_lines_are_findings_with_their_subjects(self):
        self.out("ok\n")
        self.out("finding\t~/Projects/a/build-tmp\tleftover build dir\n"
                 "finding\t~/Projects/b/build-tmp\tleftover build dir\n", "bench")
        r = self.run_(rule(name="build dirs"))
        found = self.found(r)
        self.assertEqual(set(found), {"user.build dirs:bench:~/Projects/a/build-tmp",
                                      "user.build dirs:bench:~/Projects/b/build-tmp"})
        f = found["user.build dirs:bench:~/Projects/a/build-tmp"]
        self.assertEqual(f.check, "user.build dirs")
        self.assertEqual(f.subject, "~/Projects/a/build-tmp")
        self.assertEqual(f.summary, "leftover build dir")
        self.assertEqual(f.facts, {"messages": ["leftover build dir"]})
        self.assertIsNone(f.fix)
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "drift",
                                          "crate": "clean"})

    def test_lines_sharing_a_subject_are_one_finding(self):
        self.out("finding\tx\tone\nfinding\tx\ttwo\n", "anvil")
        self.out("ok", "bench", "crate")
        [f] = self.run_(rule()).findings
        self.assertEqual(f.summary, "one; two")
        self.assertEqual(f.facts, {"messages": ["one", "two"]})

    def test_a_message_may_hold_a_tab(self):
        self.out("ok", "bench", "crate")
        self.out("finding\tx\tone\ttwo\n", "anvil")
        [f] = self.run_(rule()).findings
        self.assertEqual(f.facts, {"messages": ["one\ttwo"]})
        self.assertEqual(f.summary, "one\\x09two")

    def test_printing_nothing_is_unknown(self):
        self.out("ok", "anvil", "bench")
        r = self.run_(rule())
        self.assertEqual(self.states(r)["crate"], "unknown")
        self.assertEqual(r.machines["crate"].unknown["user.nvim version"],
                         "printed nothing")

    def test_a_non_zero_exit_is_unknown(self):
        self.out("ok")
        self.fail("bench")
        r = self.run_(rule())
        self.assertEqual(self.states(r)["bench"], "unknown")

    def test_a_malformed_line_is_unknown_and_drops_the_findings(self):
        self.out("ok", "anvil", "crate")
        self.out("finding\tx\tleftover\nall good\n", "bench")
        r = self.run_(rule())
        self.assertEqual(self.found(r), {})
        self.assertEqual(self.states(r)["bench"], "unknown")
        self.assertEqual(
            r.machines["bench"].unknown["user.nvim version"],
            "line 2 is 'all good', not 'ok' or 'finding<TAB><subject><TAB><message>'",
        )

    def test_lines_that_do_not_read_right_are_unknown(self):
        for lines in (["OK"], ["ok "], ["ok", "ok"], ["ok", "finding\tx\ty"],
                      ["finding\tx\ty", "ok"], ["finding\tx\ty", ""],
                      ["finding\tx"], ["finding\t\ty"], ["finding\tx\t"],
                      ["Finding\tx\ty"], ["finding x y"], ["finding\tx\x1b[31m\ty"],
                      ["finding\tx\x85\ty"]):
            verdict = judge.judge(rule(), {"anvil": lines})
            self.assertEqual(verdict.findings, [], lines)
            self.assertIn("anvil", verdict.unknown, lines)

    def test_a_bad_line_is_quoted_escaped_and_cut_short(self):
        verdict = judge.judge(rule(), {"anvil": ["\x1b[2J" + "x" * 200]})
        reason = verdict.unknown["anvil"]
        self.assertTrue(reason.startswith("line 1 is '\\x1b[2Jxxx"), reason)
        self.assertIn("...', not 'ok'", reason)
        self.assertNotIn("\x1b", reason)

    def test_control_characters_in_a_message_are_shown_escaped(self):
        verdict = judge.judge(rule(), {"anvil": ["finding\tx\tbad\x1b[31m"]})
        [f] = verdict.findings
        self.assertEqual(f.summary, "bad\\x1b[31m")
        self.assertEqual(f.facts, {"messages": ["bad\x1b[31m"]})

    def test_the_spec_example_reports_and_says_ok(self):
        [example] = [c for c in spec_checks() if c["name"] == "no leftover build dirs"]
        self.fleet.mkdir("bench", "Projects/a/build-tmp")
        self.fleet.mkdir("crate", "Projects/a/src")
        r = self.run_(rule(name=example["name"], run=example["run"]))
        [f] = r.findings
        self.assertEqual(f.machine, "bench")
        self.assertEqual(f.subject, str(self.fleet.path("bench", "Projects/a/build-tmp")))
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "drift",
                                          "crate": "clean"})

    def test_a_fix_is_offered_on_each_finding(self):
        r = rule(name="build dirs", fix='rm -rf -- "$FD_SUBJECT"', fix_class="destructive")
        verdict = judge.judge(r, {"anvil": ["finding\ta\tx", "finding\tb\tx"],
                                  "bench": ["ok"]})
        self.assertEqual({f.fix for f in verdict.findings},
                         {Fix("user.build dirs", "destructive",
                              "run the fix of check build dirs")})


class ForConfigTest(unittest.TestCase):
    def test_each_check_rule_is_a_check(self):
        config = Config(
            path=Path("x"), machines=(Machine("anvil", local=True), Machine("bench")),
            checks=(rule(machines=("anvil", "bench")),
                    rule(name="build dirs", run="echo ok", machines=("bench",))),
        )
        checks = {c.id: c for c in for_config(config)}
        version, dirs = checks["user.nvim version"], checks["user.build dirs"]
        self.assertEqual(version.collector, PRINT)
        self.assertEqual(version.machines, ("anvil", "bench"))
        self.assertEqual(dirs.collector, "echo ok")
        self.assertEqual(dirs.machines, ("bench",))
        self.assertEqual(dirs.variables, {})
