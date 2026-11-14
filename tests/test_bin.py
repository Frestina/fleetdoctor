"""The dangling commands check (ticket 032).

The command tests run cli.main against fixture homes with the real checks
from each test's config. anvil is the main machine. A dangling link is one
in ~/.local/bin whose target is gone, such as a link into a /tmp that a
reboot wiped.
"""

import dataclasses
import io
import os
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import config, results
from fleetdoctor.checks import for_config
from fleetdoctor.checks import bin as bin_check
from fleetdoctor.checks.bin import judge
from fleetdoctor.config import Config
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import Refused
from tests.test_approve import NoOneThere, approval
from tests.test_show import CommandTest

KIND = "bin.remove-dangling-link"
GONE = "/tmp/fleetdoctor-test-gone/python3.12"
ODD = "a\tb\nc\\d"  # a tab, a newline and a backslash


def bin_id(machine, name):
    return f"bin:{machine}:{judge.subject(name)}"


class BinTest(CommandTest):
    names = ("anvil", "bench", "crate")
    config_text = ""

    def setUp(self):
        super().setUp()
        self.use(self.config_text)

    def use(self, text):
        """Write the config and check with the checks it asks for."""
        self.config = self.write_config(text=text)
        self.checks[:] = for_config(config.load(self.config))

    def dangle(self, machine, name="python3.12", target=GONE):
        return self.fleet.link(machine, f".local/bin/{name}", target)

    def check(self):
        """Finding id to its fixes as (kind, class), and machine to state."""
        code, data = self.json("check")
        self.assertIn(code, (0, 1))
        return ({f["id"]: [(x["kind"], x["class"])
                           for x in ([f["fix"]] if f["fix"] else []) + f["alternatives"]]
                 for f in data["findings"]},
                {m["name"]: m["state"] for m in data["machines"]})

    def finding(self, id_):
        return next(f for f in self.json()[1]["findings"] if f["id"] == id_)

    def fix(self, *ids):
        with mock.patch("sys.stdin", io.StringIO("y\n" * len(ids))):
            return self.main("fix", *ids)


class FindingTest(BinTest):
    def test_a_link_to_a_missing_target(self):
        self.dangle("bench")
        found, machines = self.check()
        id_ = bin_id("bench", "python3.12")
        self.assertEqual(found, {id_: [(KIND, "normal")]})
        self.assertEqual(machines, {"anvil": "clean", "bench": "drift", "crate": "clean"})
        f = self.finding(id_)
        self.assertEqual(f["subject"], "~/.local/bin/python3.12")
        self.assertEqual(f["summary"], f"~/.local/bin/python3.12 leads to nothing: it "
                                       f"points at {GONE}")

    def test_the_same_link_everywhere_is_a_finding_on_each(self):
        for name in self.names:
            self.dangle(name)
        found, machines = self.check()
        self.assertEqual(set(found), {bin_id(n, "python3.12") for n in self.names})
        self.assertEqual(set(machines.values()), {"drift"})

    def test_a_loop(self):
        self.dangle("bench", "self", "self")
        self.dangle("bench", "ping", "pong")
        self.dangle("bench", "pong", "ping")
        found, _ = self.check()
        self.assertEqual(set(found), {bin_id("bench", n) for n in ("self", "ping", "pong")})

    def test_a_file_where_a_directory_should_be_on_the_way(self):
        self.fleet.write("bench", "plain", "x")
        self.dangle("bench", "under", "../../plain/under")
        self.assertEqual(set(self.check()[0]), {bin_id("bench", "under")})

    def test_what_is_not_a_dangling_link_directly_there_is_clean(self):
        for name in self.names:
            self.fleet.write(name, "tools/real", "#!/bin/sh\n", mode=0o755)
            self.dangle(name, "real", "../../tools/real")
            self.fleet.write(name, ".local/bin/plain", "#!/bin/sh\n", mode=0o755)
            self.fleet.mkdir(name, ".local/bin/sub")
            self.dangle(name, "sub/deep", GONE)
            self.fleet.mkdir(name, "tools/dir")
            self.dangle(name, "todir", "../../tools/dir")
        self.assertEqual(self.check(), ({}, dict.fromkeys(self.names, "clean")))

    def test_no_local_bin_is_clean(self):
        self.fleet.mkdir("bench", ".local")
        self.fleet.write("crate", ".local/bin", "not a directory\n")
        self.assertEqual(self.check(), ({}, dict.fromkeys(self.names, "clean")))

    def test_a_local_bin_linked_elsewhere_is_looked_in(self):
        self.fleet.mkdir("bench", "elsewhere")
        self.fleet.link("bench", "elsewhere/gone", GONE)
        self.fleet.link("bench", ".local/bin", "../elsewhere")
        self.assertEqual(self.check()[0], {bin_id("bench", "gone"): [(KIND, "normal")]})

    @unittest.skipIf(os.geteuid() == 0, "root enters every directory")
    def test_a_target_that_cannot_be_looked_at_is_unknown(self):
        self.fleet.mkdir("bench", "locked/inner")
        self.dangle("bench", "hidden", "../../locked/inner/tool")
        self.dangle("bench", "python3.12")
        locked = self.fleet.path("bench", "locked")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        code, data = self.json("check")
        self.assertEqual(code, 1)
        self.assertEqual(data["unknowns"], [{
            "check": "bin", "machine": "bench",
            "reason": "cannot look at where ~/.local/bin/hidden leads: Permission denied"}])
        # No finding for it; the link that does lead to nothing still reports.
        self.assertEqual([f["id"] for f in data["findings"]], [bin_id("bench", "python3.12")])
        # Alone, it is unknown, never clean.
        self.fleet.path("bench", ".local/bin/python3.12").unlink()
        self.assertEqual(self.check()[1]["bench"], "unknown")

    @unittest.skipIf(os.geteuid() == 0, "root reads every directory")
    def test_a_local_bin_that_cannot_be_listed_is_unknown(self):
        bin_ = self.fleet.mkdir("bench", ".local/bin")
        bin_.chmod(0o300)
        self.addCleanup(bin_.chmod, 0o755)
        machines = self.check()[1]
        self.assertEqual(machines["bench"], "unknown")

    def test_with_no_rule_at_all_the_check_runs(self):
        self.assertEqual([c.id for c in for_config(Config(path=Path("x")))], ["bin"])
        self.assertEqual(config.load(self.config).tools, ())
        self.dangle("crate")
        self.assertEqual(set(self.check()[0]), {bin_id("crate", "python3.12")})

    def test_an_odd_name_reads_right(self):
        self.dangle("bench", ODD)
        found, _ = self.check()
        id_ = r"bin:bench:~/.local/bin/a\x09b\x0ac\\d"
        self.assertEqual(found, {id_: [(KIND, "normal")]})
        self.assertEqual(id_, bin_id("bench", ODD))

    def test_two_names_never_share_a_subject(self):
        self.dangle("bench", "x\ty")
        self.dangle("bench", r"x\x09y")
        found, _ = self.check()
        self.assertEqual(set(found), {r"bin:bench:~/.local/bin/x\x09y",
                                      r"bin:bench:~/.local/bin/x\\x09y"})

    def test_a_target_ending_in_a_newline_is_kept(self):
        self.dangle("bench", "nl", GONE + "\n")
        self.check()
        [f] = self.stored().findings
        self.assertEqual(f.facts, {"target": GONE + "\n"})
        self.assertNotIn("\n", f.summary)


class ToolRuleTest(BinTest):
    config_text = """\
[[tool]]
name = "widget"
command = "widget"
machines = ["anvil", "bench"]
"""

    def test_a_command_a_tool_rule_covers_is_the_tool_checks(self):
        for name in self.names:
            self.dangle(name, "widget")
        found, _ = self.check()
        self.assertEqual(set(found), {"tool:anvil:command:widget",
                                      "tool:bench:command:widget",
                                      bin_id("crate", "widget")})


STOW = """\
[stow]
dir = "~/dotfiles"
"""


class StowTest(BinTest):
    config_text = STOW

    def setUp(self):
        super().setUp()
        for name in self.names:
            self.fleet.write(name, "dotfiles/tools/.local/bin/tool", "#!/bin/sh\n",
                             mode=0o755)

    def stow_tools(self, machine):
        self.fleet.link(machine, ".local/bin/tool", "../../dotfiles/tools/.local/bin/tool")

    def test_a_stale_stow_link_is_the_stow_checks(self):
        self.stow_tools("bench")
        self.dangle("bench", "old", "../../dotfiles/old/.local/bin/old")
        self.dangle("bench")
        found, _ = self.check()
        self.assertEqual({i: x for i, x in found.items() if ":bench:" in i}, {
            "stow:bench:~/.local/bin/old": [("stow.remove-stale-link", "normal")],
            bin_id("bench", "python3.12"): [(KIND, "normal")],
        })

    @unittest.skipIf(os.geteuid() == 0, "root searches every directory")
    def test_a_stow_dir_it_cannot_search_is_unknown(self):
        """Which links are the dotfiles' cannot be told (ticket 059)."""
        self.stow_tools("bench")
        self.dangle("bench")
        dotfiles = self.fleet.path("bench", "dotfiles")
        self.addCleanup(dotfiles.chmod, dotfiles.stat().st_mode)
        dotfiles.chmod(0o600)
        code, data = self.json("check")
        self.assertEqual(code, 1)
        self.assertEqual({u["check"] for u in data["unknowns"] if u["machine"] == "bench"},
                         {"bin", "stow"})
        self.assertEqual([f["id"] for f in data["findings"] if ":bench:" in f["id"]], [])

    def test_where_the_stow_scan_does_not_reach_it_reports_too(self):
        self.use(STOW + "scan_depth = 1\n")
        self.stow_tools("bench")
        self.dangle("bench", "old", "../../dotfiles/old/.local/bin/old")
        found, _ = self.check()
        # The stow check sees ~/.local/bin through the tools package; the bin
        # check cannot tell, so reports it too: twice, never missed.
        self.assertIn(bin_id("bench", "old"), found)

    def test_without_the_stow_dir_on_a_machine_it_is_the_bin_checks(self):
        # The stow check's one finding there is the missing stow dir.
        for name in ("bench", "crate"):
            self.dangle(name, "old", "../../dotfiles/old/.local/bin/old")
        (self.fleet.path("crate", "dotfiles/tools/.local/bin/tool")).unlink()
        for d in ("dotfiles/tools/.local/bin", "dotfiles/tools/.local",
                  "dotfiles/tools", "dotfiles"):
            self.fleet.path("crate", d).rmdir()
        found, _ = self.check()
        self.assertIn("stow:bench:~/.local/bin/old", found)
        self.assertNotIn(bin_id("bench", "old"), found)
        self.assertIn("stow:crate:~/dotfiles", found)
        self.assertEqual(found[bin_id("crate", "old")], [(KIND, "normal")])

    def own_dangling_link(self, target):
        """bench's tools package holds .local/bin/gone, a link to nothing,
        and every machine has tools stowed."""
        self.fleet.link("bench", "dotfiles/tools/.local/bin/gone", target)
        for m in self.names:
            self.stow_tools(m)
        return self.fleet.link("bench", ".local/bin/gone",
                               "../../dotfiles/tools/.local/bin/gone")

    def test_a_stow_link_to_a_packages_own_dangling_link_has_no_fix(self):
        for depth in ("", "scan_depth = 1\n"):
            for target in ("../../../../Projects/widget/bin/gone", GONE):
                with self.subTest(depth=depth, target=target):
                    self.use(STOW + depth)
                    link = self.own_dangling_link(target)
                    found, _ = self.check()
                    id_ = bin_id("bench", "gone")
                    self.assertEqual({i: x for i, x in found.items() if ":bench:" in i},
                                     {id_: []})
                    self.assertEqual(
                        self.finding(id_)["summary"],
                        "~/.local/bin/gone leads to nothing: it points at "
                        "../../dotfiles/tools/.local/bin/gone, through a link in "
                        "~/dotfiles, so it is the dotfiles' to remove")
                    link.unlink()
                    self.fleet.path("bench", "dotfiles/tools/.local/bin/gone").unlink()
                    for m in self.names:
                        self.fleet.path(m, ".local/bin/tool").unlink()

    def test_the_fix_refuses_the_dotfiles_link(self):
        link = self.own_dangling_link(GONE)
        id_ = bin_id("bench", "gone")
        self.check()
        # As if a finding with the fix were stored, from before the link was stowed.
        stored = self.stored()
        stored.findings = [dataclasses.replace(f, fix=Fix(KIND, "normal", "remove the link"))
                           if f.id == id_ else f for f in stored.findings]
        results.save(stored, self.state / results.FILE)
        code, out, _ = self.fix(id_)
        self.assertEqual(code, 1)
        self.assertIn("~/.local/bin/gone is the dotfiles' link; left alone", out)
        self.assertTrue(link.is_symlink())
        self.assertNotIn("stow:bench:tools", self.check()[0])

    def test_a_local_bin_in_the_stow_dir_has_no_fix(self):
        self.fleet.link("bench", "dotfiles/tools/.local/bin/gone", GONE)
        self.fleet.link("bench", ".local/bin", "../dotfiles/tools/.local/bin")
        found, _ = self.check()
        self.assertEqual(found[bin_id("bench", "gone")], [])
        self.assertNotIn("stow:bench:~/.local/bin/gone", found)
        self.assertEqual(
            self.finding(bin_id("bench", "gone"))["summary"],
            f"~/.local/bin/gone leads to nothing: it points at {GONE}, and "
            "~/.local/bin is in ~/dotfiles, so it is the dotfiles' to remove")


class FixTest(BinTest):
    def test_the_link_is_removed_and_fixed(self):
        link = self.dangle("bench")
        self.dangle("bench", "other")
        id_ = bin_id("bench", "python3.12")
        self.check()
        calls = len(self.fleet.calls("bench"))
        code, out, err = self.fix(id_)
        self.assertEqual(code, 0, err)
        self.assertTrue(out.endswith(f"fixed {id_}\n"), out)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(self.fleet.path("bench", ".local/bin/other").is_symlink())
        # The fix and its re-check, in one call.
        self.assertEqual(len(self.fleet.calls("bench")), calls + 1)
        self.assertEqual(self.finding(id_)["state"], "fixed")

    def test_a_link_that_resolves_again_is_left_as_it_is(self):
        link = self.dangle("bench", target="../../back")
        id_ = bin_id("bench", "python3.12")
        self.check()
        self.fleet.write("bench", "back", "here\n")
        code, out, _ = self.fix(id_)
        self.assertEqual(code, 1)
        self.assertIn("leads to something again; left alone", out)
        self.assertTrue(link.is_symlink())

    def test_a_link_replaced_by_a_plain_file_is_left_as_it_is(self):
        link = self.dangle("bench")
        id_ = bin_id("bench", "python3.12")
        self.check()
        link.unlink()
        link.write_text("mine\n")
        code, out, _ = self.fix(id_)
        self.assertEqual(code, 1)
        self.assertIn("is no longer a link; left alone", out)
        self.assertEqual(link.read_text(), "mine\n")

    def test_a_link_already_gone_is_nothing_to_do(self):
        link = self.dangle("bench")
        id_ = bin_id("bench", "python3.12")
        self.check()
        link.unlink()
        code, out, err = self.fix(id_)
        self.assertEqual(code, 0, err)
        self.assertTrue(out.endswith(f"fixed {id_}\n"), out)

    def test_an_odd_name_removes_that_link_and_nothing_else(self):
        odd = self.dangle("bench", ODD)
        near = [self.dangle("bench", n) for n in ("a", "a\tb", r"a\x09b\x0ac\\d", "c\\d")]
        self.check()
        code, out, err = self.fix(bin_id("bench", ODD))
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.lexists(odd))
        self.assertTrue(all(n.is_symlink() for n in near))
        self.assertEqual(self.finding(bin_id("bench", ODD))["state"], "fixed")

    def test_a_subject_that_is_not_a_name_there_is_refused(self):
        for subject in ("~/.local/bin/..", "~/.local/bin/a/b", "~/.local/bin/",
                        "~/.local/binx", r"~/.local/bin/\x41", r"~/.local/bin/a\b",
                        r"~/.local/bin/\x2f"):
            with self.subTest(subject=subject):
                finding = Finding("bin", "bench", subject, "s", {"target": GONE},
                                  fix=Fix(KIND, "normal", "remove the link"))
                with self.assertRaises(Refused):
                    bin_check.fix(finding, finding.fix, config.load(self.config))

    def test_the_diff_says_it_in_words(self):
        self.dangle("bench")
        id_ = bin_id("bench", "python3.12")
        self.check()
        calls = len(self.fleet.calls("bench"))
        code, out, err = self.main("diff", id_)
        self.assertEqual(code, 0, err)
        self.assertIn(f"{KIND} removes the link ~/.local/bin/python3.12, to {GONE}; "
                      "no file's content changes", out)
        self.assertEqual(len(self.fleet.calls("bench")), calls)


class ApprovedTest(BinTest):
    config_text = 'mode = "auto"\n' + approval("bench", kind=KIND)

    def test_an_approval_loads_and_auto_mode_applies_it(self):
        self.assertEqual(config.load(self.config).approvals[0].fix, KIND)
        links = [self.dangle(n) for n in ("bench", "crate")]
        with mock.patch("sys.stdin", NoOneThere()):
            code, out, err = self.main("check")
        self.assertEqual(code, 1, err)  # crate is still drift
        self.assertTrue(out.startswith(f"fixed {bin_id('bench', 'python3.12')}\n"), out)
        self.assertFalse(os.path.lexists(links[0]))
        self.assertTrue(links[1].is_symlink())


class LeaveTest(BinTest):
    def test_as_is_reports_again_when_the_target_changes(self):
        link = self.dangle("bench")
        id_ = bin_id("bench", "python3.12")
        self.check()
        self.assertEqual(self.main("leave", id_)[0], 0)
        self.use(self.config.read_text())
        self.check()
        self.assertEqual(self.finding(id_)["state"], "left")
        link.unlink()
        self.dangle("bench", target=GONE + "-other")
        self.check()
        self.assertEqual(self.finding(id_)["state"], "open")


class SubjectTest(unittest.TestCase):
    def test_a_name_and_its_subject_read_back(self):
        for name in ("python3", ODD, "\x7f\x85", "back\\slash", "é", "x\\x41"):
            with self.subTest(name=name):
                self.assertEqual(judge.name(judge.subject(name)), name)


class FactsTest(unittest.TestCase):
    def verdict(self, *lines, tools=()):
        return judge.judge(tools, None, {"bench": lines})

    def test_facts_that_do_not_read_are_unknown(self):
        for lines in ((), ("link\tx\ty\tnothing\t\t",),
                      ("bin\tmissing\t", "link\tx\ty\tnothing\t\t"),
                      ("bin\tthere\t", "link\ta/b\ty\tnothing\t\t"),
                      ("bin\tthere\t", "link\t..\ty\tnothing\t\t"),
                      ("bin\tthere\t", "link\tx\ty\tgone\t\t"),
                      ("bin\tthere\t", "link\tx\ty\tresolves\tstale\t"),
                      ("bin\tthere\tmaybe",)):
            with self.subTest(lines=lines):
                v = self.verdict(*lines)
                self.assertEqual(v.findings, [])
                self.assertIn("bench", v.unknown)


class ForConfigTest(unittest.TestCase):
    def test_it_runs_on_every_machine(self):
        check = bin_check.check(Config(path=Path("x")))
        self.assertIsNone(check.machines)
        self.assertEqual(check.variables, {"FD_STOW": "", "FD_DEPTH": ""})


if __name__ == "__main__":
    unittest.main()
