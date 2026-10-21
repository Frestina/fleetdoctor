"""The machine list against Fleetwatch hosts check (ticket 010).

Each test writes a Fleetwatch hosts file into some machines' fixture homes and
runs the check through the fake fleet. anvil is the main machine. Every fake
machine runs here, so they all share this machine's hostname.
"""

import os
import socket
import unittest
from pathlib import Path

from fleetdoctor import run
from fleetdoctor.checks import fleetwatch as fleetwatch_check
from fleetdoctor.checks import for_config
from fleetdoctor.checks.fleetwatch import judge
from fleetdoctor.config import Config, Machine
from tests.fleet import FleetTest

REL = ".config/fleetwatch/hosts"
ID = "fleetwatch"
# The same file on every machine, so no line says local.
HOSTS = """\
# Machines watched by Fleetwatch
anvil    anvil
bench    bench
crate    me@192.0.2.12   # reached by address, matched by label
"""


class FleetwatchTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"

    def write(self, *machines, text=HOSTS):
        for machine in machines:
            self.fleet.write(machine, REL, text)

    def run_(self):
        return run.run(self.fleet.machines, [fleetwatch_check.check(self.names)],
                       state_dir=self.state)

    def found(self, r):
        return {f.id: f for f in r.findings}

    def states(self, r):
        return {n: m.state for n, m in r.machines.items()}


class MatchTest(FleetwatchTest):
    def test_matching_lists_are_clean(self):
        self.write(*self.names)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1)

    def test_local_is_the_machine_the_file_is_on(self):
        # Copied to bench, "anvil local" is bench, so anvil is not watched.
        self.write("anvil", "bench", text="anvil local\nbench bench\ncrate crate\n")
        self.assertEqual(set(self.found(self.run_())), {"fleetwatch:bench:missing:anvil"})

    def test_target_with_a_user_matches(self):
        self.write("anvil", text="Main local\nBench me@bench\nCrate crate\n")
        self.assertEqual(self.found(self.run_()), {})

    def test_the_line_with_this_machines_hostname_is_this_machine(self):
        # Fleetwatch checks that line locally, whatever its label and target.
        self.write("bench", text=f"Workstation 192.0.2.11 {socket.gethostname()}\n"
                                 "anvil anvil\ncrate crate\n")
        self.assertEqual(self.found(self.run_()), {})

    def test_a_hostname_of_another_machine_is_not_this_one(self):
        self.write("anvil", text="anvil local\nbench bench\nOld 192.0.2.20 oldbox\n")
        self.assertEqual(set(self.found(self.run_())),
                         {"fleetwatch:anvil:missing:crate", "fleetwatch:anvil:extra:Old"})

    def test_comments_and_blank_lines_are_skipped(self):
        self.write("anvil", text="\n  # crate crate\nanvil local # here\n\nbench bench\n")
        self.assertEqual(set(self.found(self.run_())), {"fleetwatch:anvil:missing:crate"})


class FindingTest(FleetwatchTest):
    def test_a_missing_machine_and_an_extra_line_are_one_finding_each(self):
        self.write("anvil", "crate")
        self.write("bench", text="anvil anvil\nbench local\noldbox 192.0.2.20\n")
        r = self.run_()
        found = self.found(r)
        self.assertEqual(set(found), {"fleetwatch:bench:missing:crate",
                                      "fleetwatch:bench:extra:oldbox"})
        missing = found["fleetwatch:bench:missing:crate"]
        self.assertIsNone(missing.fix)
        self.assertEqual(missing.facts, {"state": "missing", "machine": "crate"})
        self.assertIn("no line for crate", missing.summary)
        extra = found["fleetwatch:bench:extra:oldbox"]
        self.assertIsNone(extra.fix)
        self.assertEqual(extra.facts, {"state": "extra", "label": "oldbox",
                                       "lines": [{"target": "192.0.2.20",
                                                  "hostname": None}]})
        self.assertIn("oldbox (192.0.2.20)", extra.summary)
        self.assertEqual(self.states(r), {"anvil": "clean", "bench": "drift",
                                          "crate": "clean"})

    def test_extra_lines_sharing_a_label_are_one_finding(self):
        self.write("anvil", text=HOSTS + "old 192.0.2.20\nold 192.0.2.21 oldbox\n")
        [f] = self.run_().findings
        self.assertEqual(f.id, "fleetwatch:anvil:extra:old")
        self.assertEqual([x["target"] for x in f.facts["lines"]],
                         ["192.0.2.20", "192.0.2.21"])

    def test_a_file_fleetwatch_refuses_is_one_finding(self):
        self.write("anvil", text="anvil local\nbench bench\ncrate\n")
        r = self.run_()
        [f] = r.findings
        self.assertEqual(f.id, "fleetwatch:anvil:hosts")
        self.assertIsNone(f.fix)
        self.assertIn("'crate' has no ssh target, so Fleetwatch reads none", f.summary)
        self.assertEqual(f.facts, {"state": "refused", "label": "crate"})
        self.assertEqual(self.states(r), {"anvil": "drift", "bench": "clean",
                                          "crate": "clean"})

    def test_a_label_with_only_a_comment_after_it_is_refused(self):
        self.write("anvil", text="oldbox # 192.0.2.20\n" + HOSTS)
        self.assertEqual(set(self.found(self.run_())), {"fleetwatch:anvil:hosts"})

    def test_an_empty_hosts_file_misses_every_machine(self):
        self.write("crate", text="")
        self.assertEqual(set(self.found(self.run_())),
                         {f"fleetwatch:crate:missing:{n}" for n in self.names})


class AbsentTest(FleetwatchTest):
    def test_no_hosts_file_is_no_finding_and_not_unknown(self):
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})
        for m in r.machines.values():
            self.assertNotIn(ID, m.unknown)

    def test_only_machines_with_the_file_are_judged(self):
        self.write("anvil")
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(self.states(r).values()), {"clean"})

    def test_xdg_config_home_is_where_fleetwatch_looks(self):
        xdg = self.fleet.mkdir("anvil", "xdg")
        self.fleet.write("anvil", "xdg/fleetwatch/hosts", "anvil local\n")
        self.enterContext(unittest.mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(xdg)}))
        self.assertIn("fleetwatch:anvil:missing:bench", self.found(self.run_()))


class UnknownTest(FleetwatchTest):
    def test_an_unreadable_hosts_file_is_unknown(self):
        if os.getuid() == 0:
            self.skipTest("root reads any file")
        self.fleet.write("bench", REL, HOSTS, mode=0)
        r = self.run_()
        self.assertEqual(self.states(r)["bench"], "unknown")
        self.assertIn("cannot read", r.machines["bench"].unknown[ID])

    def test_a_directory_is_unknown(self):
        self.fleet.mkdir("bench", REL)
        self.assertEqual(self.states(self.run_())["bench"], "unknown")

    def test_a_link_to_nothing_is_unknown(self):
        self.fleet.link("bench", REL, "gone")
        self.assertEqual(self.states(self.run_())["bench"], "unknown")

    def test_a_directory_it_cannot_enter_is_unknown(self):
        if os.getuid() == 0:
            self.skipTest("root enters any directory")
        self.write("bench")
        d = self.fleet.path("bench", ".config/fleetwatch")
        d.chmod(0)
        self.addCleanup(d.chmod, 0o755)
        self.assertEqual(self.states(self.run_())["bench"], "unknown")

    def test_an_unreachable_machine_is_not_clean(self):
        self.write(*self.names)
        self.fleet.unreachable("crate")
        r = self.run_()
        self.assertEqual(self.states(r)["crate"], "unreachable")
        self.assertEqual(self.found(r), {})

    def test_facts_that_do_not_read_right_are_unknown(self):
        for lines in ([], ["hosts\tfile"], ["hostname\t"], ["hostname\tx"],
                      ["hostname\tx", "hosts\tmissing", "line\tanvil local"],
                      ["hostname\tx", "hosts\tfile", "line\ta\tb"],
                      ["hostname\tx\x1b", "hosts\tmissing"]):
            verdict = judge.judge(self.names, {"anvil": lines})
            self.assertEqual(verdict.findings, [], lines)
            self.assertIn("unreadable facts", verdict.unknown["anvil"], lines)

    def test_control_characters_in_a_label_are_shown_escaped(self):
        verdict = judge.judge(self.names, {"anvil": [
            "hostname\tx", "hosts\tfile", "line\tanvil local",
            "line\tbench bench", "line\tcrate crate", "line\told\x1b[31m 192.0.2.20",
        ]})
        [f] = verdict.findings
        self.assertEqual(f.subject, "extra:old\\x1b[31m")
        self.assertNotIn("\x1b", f.summary)
        self.assertEqual(f.facts["label"], "old\x1b[31m")


class ForConfigTest(unittest.TestCase):
    def test_the_check_comes_with_a_machine_list(self):
        config = Config(path=Path("x"),
                        machines=(Machine("bench"), Machine("anvil", local=True)))
        [check] = [c for c in for_config(config) if c.id == ID]
        self.assertEqual(check.judge.args, (("bench", "anvil"),))
        self.assertIsNone(check.machines)
        self.assertEqual(for_config(Config(path=Path("x"))), [])
