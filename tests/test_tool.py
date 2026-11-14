"""The tool and plugin locations check (ticket 009).

Each test installs a plugin, fleetwidget, into every machine's fixture home:
a directory with bin/fleetwidget and VERSION, and a link to its command in
~/.local/bin. anvil is the main machine. The machines share this machine's
/proc, so a process a test starts is seen on all of them.
"""

import os
import shutil
import signal
import subprocess
import unittest
from unittest import mock
from pathlib import Path

from fleetdoctor import collect, run
from fleetdoctor.checks import for_config
from fleetdoctor.checks import tool as tool_check
from fleetdoctor.checks.tool import judge
from fleetdoctor.config import Config, Machine, Tool
from tests.fleet import FleetTest, machine_states

NAME = "fleetwidget"
PLUGIN = "~/.config/omarchy/plugins/fleetwidget"
REL = ".config/omarchy/plugins/fleetwidget"
ID = f"tool:{NAME}"
SCRIPT = "#!/usr/bin/env bash\nsleep 60\n"


class ToolTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"

    def plugin(self, machine, rel=REL, version="1.0.0"):
        """A plugin directory at rel, with its command and VERSION."""
        self.fleet.write(machine, f"{rel}/bin/{NAME}", SCRIPT, mode=0o755)
        self.fleet.write(machine, f"{rel}/VERSION", f"{version}\n")

    def install(self, *machines, version="1.0.0"):
        for machine in machines:
            self.plugin(machine, version=version)
            self.fleet.link(machine, f".local/bin/{NAME}", f"../../{REL}/bin/{NAME}")

    def run_(self, rule=None, **kw):
        rule = rule or Tool(NAME, **{"command": NAME, "path": PLUGIN,
                                     "version_file": "VERSION", **kw})
        return run.run(self.fleet.machines, [tool_check.check(rule)],
                       state_dir=self.state)

    def found(self, r):
        """Finding id to its fixes, as (kind, class)."""
        return {f.id: [(x.kind, x.fix_class) for x in f.fixes] for f in r.findings}

    def finding(self, r, id_):
        return next(f for f in r.findings if f.id == id_)

    def start(self, path, *args):
        """A process started from path, ended with all it started at cleanup."""
        proc = subprocess.Popen([path, *args], start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def end():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        self.addCleanup(end)
        return proc


class CommandTest(ToolTest):
    def test_installed_alike_everywhere_is_clean(self):
        self.install(*self.names)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1)

    def test_a_command_link_into_an_old_checkout(self):
        # Scenario 3a.
        self.install(*self.names)
        old = f"Projects/old-{NAME}/bin/{NAME}"
        self.fleet.write("crate", old, SCRIPT, mode=0o755)
        self.fleet.path("crate", f".local/bin/{NAME}").unlink()
        self.fleet.link("crate", f".local/bin/{NAME}", self.fleet.path("crate", old))
        r = self.run_()
        self.assertEqual(self.found(r), {f"tool:crate:command:{NAME}": []})
        f = self.finding(r, f"tool:crate:command:{NAME}")
        self.assertEqual(
            f.summary, f"~/.local/bin/{NAME} resolves to ~/{old}, outside {PLUGIN}")
        self.assertEqual(f.facts["resolves"], f"~/{old}")
        self.assertEqual(f.facts["path"], PLUGIN)
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "drift"})

    def test_without_a_path_commands_are_compared(self):
        self.install(*self.names)
        old = f"Projects/old-{NAME}/bin/{NAME}"
        self.fleet.write("crate", old, SCRIPT, mode=0o755)
        self.fleet.path("crate", f".local/bin/{NAME}").unlink()
        self.fleet.link("crate", f".local/bin/{NAME}", f"../../{old}")
        r = self.run_(Tool(NAME, command=NAME))
        self.assertEqual(self.found(r), {f"tool:crate:command:{NAME}": []})
        self.assertEqual(
            self.finding(r, f"tool:crate:command:{NAME}").summary,
            f"{NAME} resolves to ~/{old} here and to ~/{REL}/bin/{NAME} on anvil, bench",
        )

    def test_three_places_is_one_finding_listing_them(self):
        for name in self.names:
            self.fleet.write(name, f"{name}/{NAME}", SCRIPT, mode=0o755)
            self.fleet.link(name, f".local/bin/{NAME}", f"../../{name}/{NAME}")
        r = self.run_(Tool(NAME, command=NAME))
        self.assertEqual(self.found(r), {f"tool:*:command:{NAME}": []})
        f = self.finding(r, f"tool:*:command:{NAME}")
        self.assertEqual(f.machines, self.names)
        self.assertIn(f"anvil: ~/anvil/{NAME}", f.summary)

    def test_found_on_the_path_when_not_in_local_bin(self):
        for name in self.names:
            self.plugin(name)
        bin_ = self.fleet.path("anvil", f"{REL}/bin")
        with mock.patch.dict(os.environ, {"PATH": f"{bin_}:{os.environ['PATH']}"}):
            facts = collect.collect(self.fleet.machine("anvil"),
                                    [tool_check.check(Tool(NAME, command=NAME))])
        self.assertIn(f"command\tfound\t~/{REL}/bin/{NAME}\t~/{REL}/bin/{NAME}",
                      facts.facts[ID])

    def test_missing_and_dangling(self):
        self.install("anvil")
        self.fleet.link("bench", f".local/bin/{NAME}", "../../gone/fleetwidget")
        r = self.run_(Tool(NAME, command=NAME))
        self.assertEqual(self.found(r), {f"tool:bench:command:{NAME}": [],
                                         f"tool:crate:command:{NAME}": []})
        self.assertEqual(self.finding(r, f"tool:bench:command:{NAME}").summary,
                         f"~/.local/bin/{NAME} leads to ~/gone/fleetwidget, "
                         "which is not there")
        self.assertEqual(self.finding(r, f"tool:crate:command:{NAME}").summary,
                         f"{NAME} is not in ~/.local/bin or on the PATH here")


class PathTest(ToolTest):
    def link_dir(self, machine, to):
        self.plugin(machine, rel=to)
        self.fleet.link(machine, REL, self.fleet.path(machine, to))
        self.fleet.link(machine, f".local/bin/{NAME}", f"../../{REL}/bin/{NAME}")

    def test_a_plugin_directory_linked_to_an_old_dev_path(self):
        # Scenario 3b, on the only machine with the tool.
        self.link_dir("anvil", f"Projects/old-{NAME}")
        r = self.run_(machines=("anvil",))
        self.assertEqual(self.found(r), {f"tool:anvil:path:{NAME}": []})
        f = self.finding(r, f"tool:anvil:path:{NAME}")
        self.assertEqual(f.summary, f"{PLUGIN} is a link to ~/Projects/old-{NAME}, "
                                    "not a directory of its own")
        self.assertEqual(f.facts, {"resolves": f"~/Projects/old-{NAME}", "own": PLUGIN})
        self.assertEqual(machine_states(r)["anvil"], "drift")

    def test_every_machine_linked_to_the_same_old_path(self):
        for name in self.names:
            self.link_dir(name, f"Projects/old-{NAME}")
        r = self.run_()
        self.assertEqual(self.found(r), {f"tool:{n}:path:{NAME}": [] for n in self.names})
        self.assertEqual(set(machine_states(r).values()), {"drift"})

    def test_one_linked_elsewhere_is_one_finding_saying_both(self):
        self.install("anvil", "bench")
        self.link_dir("crate", f"Projects/old-{NAME}")
        r = self.run_()
        self.assertEqual(self.found(r), {f"tool:crate:path:{NAME}": []})
        f = self.finding(r, f"tool:crate:path:{NAME}")
        self.assertEqual(
            f.summary,
            f"{PLUGIN} is a link to ~/Projects/old-{NAME}, not a directory of its "
            f"own; {PLUGIN} resolves to ~/Projects/old-{NAME} here and to {PLUGIN} "
            "on anvil, bench",
        )
        self.assertEqual(f.facts, {"resolves": f"~/Projects/old-{NAME}", "own": PLUGIN,
                                   "value": f"~/Projects/old-{NAME}", "reference": PLUGIN})

    def test_a_linked_parent_directory_is_its_own_place(self):
        # ~/.config folded by stow: the plugin is still a directory of its own.
        self.install("anvil", "bench")
        self.plugin("crate", rel=f"dotfiles/config/.config/{REL[len('.config/'):]}")
        self.fleet.link("crate", ".config", "dotfiles/config/.config")
        self.fleet.link("crate", f".local/bin/{NAME}", f"../../{REL}/bin/{NAME}")
        r = self.run_(machines=("crate",))
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["crate"], "clean")

    def test_missing_dangling_and_not_a_directory(self):
        self.install("anvil")
        self.fleet.link("bench", REL, "../../../gone")
        self.fleet.write("crate", REL, "not a plugin\n")
        r = self.run_(Tool(NAME, path=PLUGIN))
        self.assertEqual(self.found(r), {f"tool:bench:path:{NAME}": []})
        self.assertEqual(self.finding(r, f"tool:bench:path:{NAME}").summary,
                         f"{PLUGIN} leads to ~/gone, which is not there")
        self.assertEqual(r.machines["crate"].unknown,
                         {ID: f"{PLUGIN} is not a directory"})
        self.assertEqual(machine_states(r)["crate"], "unknown")
        self.fleet.path("crate", REL).unlink()
        r = self.run_(Tool(NAME, path=PLUGIN))
        self.assertEqual(self.finding(r, f"tool:crate:path:{NAME}").summary,
                         f"{PLUGIN} is not here")

    def test_a_command_where_the_directory_is_missing(self):
        self.install("anvil", "bench")
        self.fleet.write("crate", f"elsewhere/{NAME}", SCRIPT, mode=0o755)
        self.fleet.link("crate", f".local/bin/{NAME}", f"../../elsewhere/{NAME}")
        r = self.run_()
        self.assertEqual(set(self.found(r)), {f"tool:crate:path:{NAME}",
                                              f"tool:crate:command:{NAME}"})
        self.assertEqual(self.finding(r, f"tool:crate:command:{NAME}").summary,
                         f"~/.local/bin/{NAME} resolves to ~/elsewhere/{NAME}, "
                         f"outside {PLUGIN}, which is not a directory here")


class VersionTest(ToolTest):
    def test_versions_differ_across_machines(self):
        self.install("anvil", "bench")
        self.install("crate", version="0.9.0")
        r = self.run_()
        self.assertEqual(self.found(r), {f"tool:crate:version:{NAME}": []})
        f = self.finding(r, f"tool:crate:version:{NAME}")
        self.assertEqual(f.summary, f"{NAME} is version 0.9.0 here and 1.0.0 on anvil, bench")
        self.assertEqual(f.facts, {"value": "0.9.0", "reference": "1.0.0"})

    def test_three_versions_is_one_finding(self):
        for name, version in zip(self.names, ("1", "2", "3")):
            self.install(name, version=version)
        r = self.run_()
        self.assertEqual(self.found(r), {f"tool:*:version:{NAME}": []})

    def test_a_missing_version_file(self):
        self.install(*self.names)
        self.fleet.path("bench", f"{REL}/VERSION").unlink()
        r = self.run_()
        self.assertEqual(self.found(r), {f"tool:bench:version:{NAME}": []})
        self.assertEqual(self.finding(r, f"tool:bench:version:{NAME}").summary,
                         f"{PLUGIN}/VERSION is not here")

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_version_file_is_unknown(self):
        self.install(*self.names)
        self.fleet.path("bench", f"{REL}/VERSION").chmod(0)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["bench"], "unknown")
        self.assertIn(f"cannot read {PLUGIN}/VERSION: ", r.machines["bench"].unknown[ID])

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_version_file_beside_one_other_leaves_it_unknown(self):
        self.install("bench", "crate")
        self.fleet.path("crate", f"{REL}/VERSION").chmod(0)
        r = self.run_(machines=("bench", "crate"))
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["bench"], "unknown")
        self.assertEqual(r.machines["bench"].unknown,
                         {ID: f"cannot compare with crate: cannot read {PLUGIN}/VERSION there"})


class ProcessTest(ToolTest):
    def setUp(self):
        super().setUp()
        self.install(*self.names)
        self.tmp = self.fleet.root / "tmp"
        self.tmp.mkdir()

    def test_a_process_started_from_a_copy_in_a_temp_dir(self):
        # Scenario 3c, a script run by its interpreter.
        copy = self.tmp / NAME
        copy.write_text(SCRIPT)
        copy.chmod(0o755)
        proc = self.start(copy)
        r = self.run_(process=NAME)
        self.assertEqual(self.found(r), {f"tool:{n}:process:{NAME}": [] for n in self.names})
        f = self.finding(r, f"tool:bench:process:{NAME}")
        self.assertEqual(f.summary, f"{NAME} is running from {copy} "
                                    f"(pid {proc.pid}, outside {PLUGIN})")
        self.assertEqual(f.facts, {"processes": [{"path": str(copy), "state": "running"}],
                                   "path": PLUGIN})
        self.assertIsNone(proc.poll(), "the process must still be running")

    def binary(self):
        """A binary copied to the temp dir as the tool, started. bash, not
        sleep: where coreutils is one multi-call binary (Ubuntu 26.04) a
        copy of sleep goes by its new name and exits at once. The `:` keeps
        bash from replacing itself with sleep."""
        copy = self.tmp / NAME
        shutil.copy(shutil.which("bash"), copy)
        return copy, self.start(copy, "-c", "sleep 60; :")

    def test_a_binary_started_from_a_copy(self):
        copy, proc = self.binary()
        r = self.run_(process=NAME)
        self.assertIn(f"{copy} (pid {proc.pid}",
                      self.finding(r, f"tool:anvil:process:{NAME}").summary)
        self.assertIsNone(proc.poll())

    def test_a_process_running_from_the_plugin_is_clean(self):
        proc = self.start(self.fleet.path("anvil", f".local/bin/{NAME}"))
        r = self.run_(process=NAME)
        # Seen from anvil's home only: the others' plugins are elsewhere.
        self.assertNotIn(f"tool:anvil:process:{NAME}", self.found(r))
        self.assertIn(f"process\t{proc.pid}\trunning\t~/{REL}/bin/{NAME}",
                      r.machines["anvil"].facts[ID])

    def test_a_process_whose_file_was_replaced(self):
        copy, proc = self.binary()
        copy.unlink()
        r = self.run_(Tool(NAME, process=NAME))
        self.assertEqual(self.found(r), {f"tool:{n}:process:{NAME}": [] for n in self.names})
        self.assertEqual(self.finding(r, f"tool:crate:process:{NAME}").summary,
                         f"{NAME} is running from {copy} "
                         f"(pid {proc.pid}, since removed or replaced)")
        self.assertIsNone(proc.poll())

    def test_a_viewer_on_the_tools_file_is_not_the_tool_running(self):
        checkout = self.fleet.path("anvil", f"Projects/{NAME}/bin")
        self.fleet.write("anvil", f"Projects/{NAME}/bin/{NAME}", SCRIPT, mode=0o755)
        tail = subprocess.Popen(["tail", "-f", NAME], cwd=checkout, start_new_session=True,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(tail.wait)
        self.addCleanup(tail.kill)
        r = self.run_(process=NAME)
        self.assertEqual(self.found(r), {})
        self.assertNotIn(str(tail.pid), "\n".join(r.machines["anvil"].facts[ID]))
        self.assertIsNone(tail.poll())

    def test_nothing_running_is_clean(self):
        r = self.run_(process=NAME)
        self.assertEqual(self.found(r), {})
        self.assertEqual(r.machines["bench"].facts[ID][0], f"tool\t{NAME}")


class MachinesTest(ToolTest):
    def test_not_checked_where_the_rule_does_not_expect_it(self):
        self.install("anvil", "bench")
        r = self.run_(machines=("anvil", "bench"))
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})
        self.assertNotIn(ID, r.machines["crate"].facts)
        self.assertNotIn(ID, r.machines["crate"].unknown)

    def test_missing_where_the_rule_expects_it(self):
        self.install("anvil")
        r = self.run_(machines=("anvil", "bench"))
        self.assertEqual(set(self.found(r)), {f"tool:bench:command:{NAME}",
                                              f"tool:bench:path:{NAME}"})


class JudgeTest(unittest.TestCase):
    """Process comparisons need different /proc on each machine: recorded facts."""

    RULE = Tool(NAME, process=NAME)

    def facts(self, *processes):
        return ["tool\tfleetwidget", *(f"process\t{i + 100}\t{state}\t{where}"
                                       for i, (state, where) in enumerate(processes))]

    def test_processes_compared_across_machines(self):
        here = ("running", f"~/{REL}/bin/{NAME}")
        old = ("running", f"~/old/{NAME}")
        verdict = judge.judge(self.RULE, {
            "anvil": self.facts(here), "bench": self.facts(here, here),
            "crate": self.facts(old), "dock": self.facts(),
        })
        self.assertEqual(verdict.unknown, {})
        self.assertEqual([f.id for f in verdict.findings], [f"tool:crate:process:{NAME}"])
        f = verdict.findings[0]
        self.assertEqual(f.summary, f"{NAME} runs from ~/old/{NAME} here and from "
                                    f"~/{REL}/bin/{NAME} on anvil, bench")
        self.assertEqual(f.fixes, ())

    def test_a_deleted_file_and_a_different_place_are_one_finding(self):
        here = ("running", f"~/{REL}/bin/{NAME}")
        verdict = judge.judge(self.RULE, {
            "anvil": self.facts(here), "bench": self.facts(here),
            "crate": self.facts(("deleted", f"~/old/{NAME}")),
        })
        self.assertEqual([f.id for f in verdict.findings], [f"tool:crate:process:{NAME}"])
        self.assertEqual(verdict.findings[0].summary,
                         f"{NAME} is running from ~/old/{NAME} (pid 100, since removed "
                         f"or replaced); {NAME} runs from ~/old/{NAME} here and from "
                         f"~/{REL}/bin/{NAME} on anvil, bench")

    def test_the_pid_is_not_in_the_fingerprint(self):
        rule = Tool(NAME, path=PLUGIN, process=NAME)
        path = f"path\tdir\t{PLUGIN}\t{PLUGIN}\t{PLUGIN}"
        one = judge.judge(rule, {"a": ["tool\tfleetwidget", path,
                                       "process\t100\trunning\t/tmp/x/fleetwidget"]})
        two = judge.judge(rule, {"a": ["tool\tfleetwidget", path,
                                       "process\t200\trunning\t/tmp/x/fleetwidget"]})
        self.assertEqual(one.findings[0].fingerprint, two.findings[0].fingerprint)

    def test_a_process_it_cannot_place_is_unknown(self):
        verdict = judge.judge(self.RULE, {"a": self.facts(("unplaced", NAME))})
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown,
                         {"a": f"cannot tell where process 100 ({NAME}) runs from"})

    def test_facts_that_do_not_read_right_are_unknown(self):
        rule = Tool(NAME, command=NAME, path=PLUGIN, version_file="VERSION", process=NAME)
        good = ["tool\tfleetwidget", "command\tmissing", f"path\tmissing\t{PLUGIN}"]
        dir_ = ["tool\tfleetwidget", "command\tmissing",
                f"path\tdir\t{PLUGIN}\t{PLUGIN}\t{PLUGIN}"]
        bad = {
            "empty": [],
            "other tool": ["tool\tother", *good[1:]],
            "no command": [good[0], good[2]],
            "no path": good[:2],
            "two commands": [*good, "command\tmissing"],
            "command state": [good[0], "command\tfound\tx", good[2]],
            "relative": [good[0], "command\tfound\tbin/x\t/x", good[2]],
            "path kind": [*good[:2], f"path\tfifo\t{PLUGIN}\t{PLUGIN}"],
            "dir fields": [*good[:2], f"path\tdir\t{PLUGIN}\t{PLUGIN}"],
            "no version": dir_,
            "version, no dir": [*good, "version\t1"],
            "version fields": [*dir_, "version\t1\t2"],
            "pid": [*good, "process\tx\trunning\t/x"],
            "process state": [*good, "process\t1\tzombie\t/x"],
            "process path": [*good, "process\t1\trunning\tx"],
            "unknown line": [*good, "nonsense"],
        }
        verdict = judge.judge(rule, {"good": good, **bad})
        self.assertEqual(set(verdict.unknown), set(bad))
        for reason in verdict.unknown.values():
            self.assertTrue(reason.startswith("unreadable facts: "), reason)
        self.assertEqual({f.machine for f in verdict.findings}, {"good"})


class UnreadTest(unittest.TestCase):
    """A machine whose facts do not read, beside machines whose facts do."""

    REASON = "cannot compare with crate: its facts do not read"
    BAD = ["tool\tother"]

    def judge(self, rule, lines):
        verdict = judge.judge(rule, {"anvil": lines, "bench": lines, "crate": self.BAD})
        self.assertTrue(verdict.unknown.pop("crate").startswith("unreadable facts: "))
        return verdict

    def test_each_comparison_is_unknown_beside_one_that_does_not_read(self):
        here = f"~/{REL}/bin/{NAME}"
        rules = {
            "path": (Tool(NAME, path=PLUGIN, version_file="VERSION"),
                     [f"path\tdir\t{PLUGIN}\t{PLUGIN}\t{PLUGIN}", "version\t1.0.0"]),
            "command": (Tool(NAME, command=NAME),
                        [f"command\tfound\t~/.local/bin/{NAME}\t{here}"]),
            "process": (Tool(NAME, process=NAME), [f"process\t100\trunning\t{here}"]),
        }
        for what, (rule, lines) in rules.items():
            with self.subTest(what):
                verdict = self.judge(rule, ["tool\tfleetwidget", *lines])
                self.assertEqual(verdict.findings, [])
                # The path and the version are two comparisons, one reason.
                self.assertEqual(verdict.unknown, {"anvil": self.REASON,
                                                   "bench": self.REASON})

    def test_findings_of_its_own_still_report(self):
        old = f"~/old/{NAME}"
        rule = Tool(NAME, command=NAME, path=PLUGIN, process=NAME)
        verdict = self.judge(rule, [
            "tool\tfleetwidget", f"command\tfound\t~/.local/bin/{NAME}\t{old}",
            f"path\tdir\t{PLUGIN}\t~/dev/fleetwidget\t{PLUGIN}",
            f"process\t100\tdeleted\t{old}",
        ])
        self.assertEqual(sorted(f.id for f in verdict.findings), [
            f"tool:{m}:{s}:{NAME}" for m in ("anvil", "bench")
            for s in ("command", "path", "process")])
        path = next(f for f in verdict.findings if f.id == f"tool:anvil:path:{NAME}")
        self.assertEqual(path.summary, f"{PLUGIN} is a link to ~/dev/fleetwidget, "
                                       "not a directory of its own")
        self.assertEqual(verdict.unknown, {"anvil": self.REASON, "bench": self.REASON})

    def test_a_machine_in_no_comparison_is_not_unknown(self):
        # Not running the process, anvil is in no comparison crate could change.
        rule = Tool(NAME, process=NAME)
        verdict = judge.judge(rule, {
            "anvil": ["tool\tfleetwidget"], "bench": ["tool\tfleetwidget",
                                                      f"process\t1\trunning\t/x/{NAME}"],
            "crate": self.BAD})
        self.assertEqual(set(verdict.unknown), {"bench", "crate"})


class TipTest(unittest.TestCase):
    """A version file that cannot be read, or a directory that is not one,
    where it could change the outcome."""

    RULE = Tool(NAME, path=PLUGIN, version_file="VERSION")
    DIR = f"path\tdir\t{PLUGIN}\t{PLUGIN}\t{PLUGIN}"
    LOCKED = ["tool\tfleetwidget", DIR, "version-unreadable\tpermission denied"]
    MISSING = ["tool\tfleetwidget", DIR, "version-missing"]
    REASON = f"cannot compare with crate: cannot read {PLUGIN}/VERSION there"

    def version(self, v):
        return ["tool\tfleetwidget", self.DIR, f"version\t{v}"]

    def judge(self, rule=RULE, **facts):
        return judge.judge(rule, facts)

    def test_two_that_agree_beside_one_unreadable_still_compare(self):
        verdict = self.judge(anvil=self.version("1"), bench=self.version("1"),
                             crate=self.LOCKED)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown,
                         {"crate": f"cannot read {PLUGIN}/VERSION: permission denied"})

    def test_one_beside_one_unreadable_is_unknown(self):
        verdict = self.judge(anvil=self.version("1"), crate=self.LOCKED)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown["anvil"], self.REASON)

    def test_a_two_one_split_beside_one_unreadable_is_unknown(self):
        verdict = self.judge(anvil=self.version("1"), bench=self.version("1"),
                             crate=self.LOCKED, dock=self.version("2"), edge=self.MISSING)
        for machine in ("anvil", "bench", "dock"):
            self.assertEqual(verdict.unknown[machine], self.REASON)
        self.assertEqual([(f.id, f.fixes) for f in verdict.findings],
                         [(f"tool:edge:version:{NAME}", ())])
        self.assertEqual(verdict.findings[0].summary, f"{PLUGIN}/VERSION is not here")

    def test_a_directory_that_is_not_one_counts_in_the_path_comparison(self):
        rule = Tool(NAME, path=PLUGIN)
        other = ["tool\tfleetwidget", f"path\tother\t{PLUGIN}\t{PLUGIN}"]
        verdict = self.judge(rule, anvil=["tool\tfleetwidget", self.DIR], crate=other)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown, {
            "anvil": f"cannot compare with crate: {PLUGIN} is not a directory there",
            "crate": f"{PLUGIN} is not a directory",
        })
        dir_ = ["tool\tfleetwidget", self.DIR]
        verdict = self.judge(rule, anvil=dir_, bench=dir_, crate=other)
        self.assertEqual(set(verdict.unknown), {"crate"})


class ForConfigTest(unittest.TestCase):
    def test_one_check_per_tool_rule(self):
        config = Config(
            path=Path("x"), machines=(Machine("bench"), Machine("anvil", local=True)),
            tools=(Tool(NAME, command=NAME, path=PLUGIN, version_file="VERSION",
                        process=NAME),
                   Tool("dropper", command="dropper", machines=("bench",))),
        )
        checks = [c for c in for_config(config) if c.id.startswith("tool:")]
        self.assertEqual([c.id for c in checks], [ID, "tool:dropper"])
        self.assertEqual(checks[0].variables, {
            "FD_NAME": NAME, "FD_COMMAND": NAME, "FD_PATH": PLUGIN,
            "FD_VERSION_FILE": "VERSION", "FD_PROCESS": NAME,
        })
        self.assertEqual(checks[1].variables["FD_PATH"], "")
        self.assertIsNone(checks[0].machines)
        self.assertEqual(checks[1].machines, ("bench",))


class CollectTest(ToolTest):
    def test_the_facts(self):
        self.install("anvil")
        rule = Tool(NAME, command=NAME, path=PLUGIN, version_file="VERSION")
        facts = collect.collect(self.fleet.machine("anvil"), [tool_check.check(rule)])
        self.assertEqual(facts.unknown, {})
        self.assertEqual(facts.facts[ID], (
            f"tool\t{NAME}",
            f"command\tfound\t~/.local/bin/{NAME}\t~/{REL}/bin/{NAME}",
            f"path\tdir\t~/{REL}\t~/{REL}\t~/{REL}",
            "version\t1.0.0",
        ))

    def test_odd_names_travel_escaped_and_stay_inert(self):
        rel = "a b $(touch pwned) 'c\" \\d"
        self.plugin("anvil", rel=rel, version="1\t$(touch pwned)")
        rule = Tool(NAME, path=f"~/{rel}", version_file="VERSION", process="$(touch pwned)")
        facts = collect.collect(self.fleet.machine("anvil"), [tool_check.check(rule)])
        self.assertEqual(facts.unknown, {})
        self.assertFalse(self.fleet.path("anvil", "pwned").exists())
        verdict = judge.judge(rule, {"anvil": facts.facts[ID]})
        self.assertEqual((verdict.findings, verdict.unknown), ([], {}))
        self.assertIn("version\t1\\t$(touch pwned)", facts.facts[ID])

    @unittest.skipIf(os.geteuid() == 0, "root enters every directory")
    def test_a_directory_it_cannot_enter_is_unknown_not_missing(self):
        self.install(*self.names)
        parent = self.fleet.path("crate", ".config/omarchy")
        parent.chmod(0)
        self.addCleanup(parent.chmod, 0o755)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["crate"], "unknown")
        self.assertIn("Permission denied", r.machines["crate"].unknown[ID])

    def test_checking_changes_nothing(self):
        self.install(*self.names)
        before = {p: p.stat().st_mtime_ns for p in self.fleet.root.joinpath("homes").rglob("*")}
        self.run_(process=NAME)
        after = {p: p.stat().st_mtime_ns for p in self.fleet.root.joinpath("homes").rglob("*")}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
