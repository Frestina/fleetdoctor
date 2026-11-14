"""The config files check (ticket 008).

Each test writes a file, or a link to one, into every machine's fixture home
and runs the check through the fake fleet. anvil is the main machine. Paths
stow owns get a ~/dotfiles stow dir, linked the way stow does.
"""

import os
import unittest
from pathlib import Path

from fleetdoctor import collect, run
from fleetdoctor.checks import file as file_check
from fleetdoctor.checks import for_config
from fleetdoctor.checks import stow as stow_check
from fleetdoctor.checks.file import judge
from fleetdoctor.config import Config, File, Machine, Stow
from tests.fleet import FleetTest, machine_states

HOSTS = "192.0.2.10 anvil\n192.0.2.11 bench\n192.0.2.12 crate\n"
PATH = "~/.config/fleetdrop/hosts"
REL = ".config/fleetdrop/hosts"
ID = f"file:{PATH}"


class FileTest(FleetTest):
    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"

    def write(self, *machines, text=HOSTS, rel=REL):
        for machine in machines:
            self.fleet.write(machine, rel, text)

    def run_(self, *checks, path=PATH, machines=None, same=True, stow=None):
        rule = File(path, machines or self.names, same)
        return run.run(self.fleet.machines,
                       [*checks, file_check.check(rule, stow, "anvil")],
                       state_dir=self.state)

    def found(self, r):
        """Finding id to its fixes, as (kind, class)."""
        return {f.id: [(x.kind, x.fix_class) for x in f.fixes] for f in r.findings}

    def finding(self, r, id_):
        return next(f for f in r.findings if f.id == id_)


class ExistenceTest(FileTest):
    def test_identical_everywhere_is_clean(self):
        self.write(*self.names)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})
        for name in ("bench", "crate"):
            self.assertEqual(len(self.fleet.calls(name)), 1)

    def test_missing_on_one_of_three(self):
        self.write("anvil", "bench")
        r = self.run_()
        self.assertEqual(self.found(r), {
            f"file:crate:{PATH}": [("file.copy", "normal")],
        })
        f = self.finding(r, f"file:crate:{PATH}")
        self.assertEqual(f.fix.description, f"copy {PATH} from anvil")
        self.assertEqual(f.facts["source"], "anvil")
        self.assertIn("anvil, bench have it", f.summary)
        self.assertEqual(machine_states(r), {"anvil": "clean", "bench": "clean",
                                          "crate": "drift"})

    def test_missing_on_one_of_two(self):
        self.write("bench")
        r = self.run_(machines=("anvil", "bench"))
        self.assertEqual(self.found(r), {
            f"file:anvil:{PATH}": [("file.copy", "normal")],
        })
        self.assertEqual(self.finding(r, f"file:anvil:{PATH}").facts["source"], "bench")

    def test_missing_everywhere_is_never_clean(self):
        r = self.run_()
        self.assertEqual(self.found(r), {f"file:{n}:{PATH}": [] for n in self.names})
        self.assertEqual(set(machine_states(r).values()), {"drift"})
        self.assertIn("on every machine", self.finding(r, f"file:bench:{PATH}").summary)

    def test_a_link_to_nothing(self):
        self.write("anvil", "bench")
        self.fleet.link("crate", REL, "../../gone/hosts")
        r = self.run_()
        self.assertEqual(self.found(r), {f"file:crate:{PATH}": []})
        self.assertIn("../../gone/hosts, which is not there",
                      self.finding(r, f"file:crate:{PATH}").summary)


class ContentTest(FileTest):
    def test_two_match_one_differs(self):
        self.write("anvil", "bench")
        self.write("crate", text="192.0.2.10 anvil\n")
        r = self.run_()
        self.assertEqual(self.found(r), {
            f"file:crate:{PATH}": [("file.copy", "destructive")],
        })
        f = self.finding(r, f"file:crate:{PATH}")
        self.assertEqual(f.facts["source"], "anvil")
        self.assertEqual(f.fix.description, f"copy {PATH} from anvil over the one here")
        self.assertIn("from anvil, bench", f.summary)

    def test_the_source_is_the_main_machine_when_it_agrees(self):
        self.write("bench", "crate")
        self.write("anvil", text="old\n")
        r = self.run_()
        f = self.finding(r, f"file:anvil:{PATH}")
        self.assertEqual(f.facts["source"], "bench")
        self.write("anvil", "crate")
        self.write("bench", text="old\n")
        r = self.run_()
        self.assertEqual(self.finding(r, f"file:bench:{PATH}").facts["source"], "anvil")

    def test_three_different_is_one_finding_listing_the_groups(self):
        for name in self.names:
            self.write(name, text=f"{name}\n")
        r = self.run_()
        self.assertEqual(self.found(r), {f"file:*:{PATH}": []})
        f = self.finding(r, f"file:*:{PATH}")
        self.assertEqual(f.machines, self.names)
        self.assertEqual([g["machines"] for g in f.facts["groups"]],
                         [["anvil"], ["bench"], ["crate"]])
        self.assertIn("anvil: 6 bytes, sha256 ", f.summary)

    def test_missing_where_the_others_do_not_agree(self):
        self.write("anvil", text="a\n")
        self.write("bench", text="b\n")
        r = self.run_()
        self.assertEqual(self.found(r), {f"file:*:{PATH}": [],
                                         f"file:crate:{PATH}": []})
        self.assertEqual(self.finding(r, f"file:*:{PATH}").machines, ("anvil", "bench"))

    def test_links_differing_only_by_home_are_clean(self):
        for name in self.names:
            self.fleet.write(name, "shared/hosts", HOSTS)
            self.fleet.link(name, REL, self.fleet.path(name, "shared/hosts"))
        r = self.run_()
        self.assertEqual(self.found(r), {})
        facts = r.machines["bench"].facts[ID]
        self.assertIn("link\t~/shared/hosts\tfile", facts)

    def test_link_on_one_plain_file_on_the_others(self):
        self.write("anvil", "bench")
        self.fleet.write("crate", "shared/hosts", HOSTS)
        self.fleet.link("crate", REL, "../../shared/hosts")
        r = self.run_()
        self.assertEqual(self.found(r), {f"file:crate:{PATH}": []})
        self.assertEqual(
            self.finding(r, f"file:crate:{PATH}").summary,
            f"{PATH} is a link to ../../shared/hosts here and a plain file on anvil, bench",
        )

    def test_link_on_one_plain_file_on_the_other(self):
        self.write("anvil")
        self.fleet.write("bench", "shared/hosts", HOSTS)
        self.fleet.link("bench", REL, "../../shared/hosts")
        r = self.run_(machines=("anvil", "bench"))
        self.assertEqual(self.found(r), {f"file:*:{PATH}": []})

    def test_a_different_link_target_with_the_same_content_is_clean(self):
        for name, where in (("anvil", "a"), ("bench", "b"), ("crate", "a")):
            self.fleet.write(name, f"{where}/hosts", HOSTS)
            self.fleet.link(name, REL, f"../../{where}/hosts")
        self.assertEqual(self.found(self.run_()), {})


class UnknownTest(FileTest):
    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_file_is_unknown_there(self):
        self.write(*self.names)
        self.fleet.path("crate", REL).chmod(0)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["crate"], "unknown")
        self.assertEqual(r.machines["crate"].unknown,
                         {ID: f"cannot read {PATH}: permission denied"})
        self.assertEqual(machine_states(r)["bench"], "clean")

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_file_beside_one_other_leaves_it_unknown(self):
        self.write("bench", "crate")
        self.fleet.path("crate", REL).chmod(0)
        r = self.run_(machines=("bench", "crate"))
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["bench"], "unknown")
        self.assertEqual(r.machines["bench"].unknown,
                         {ID: f"cannot compare with crate: cannot read {PATH} there"})

    @unittest.skipIf(os.geteuid() == 0, "root enters every directory")
    def test_a_directory_it_cannot_enter_is_unknown_not_missing(self):
        self.write(*self.names)
        parent = self.fleet.path("crate", ".config/fleetdrop")
        parent.chmod(0)
        self.addCleanup(parent.chmod, 0o755)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["crate"], "unknown")
        self.assertIn("Permission denied", r.machines["crate"].unknown[ID])

    @unittest.skipIf(os.geteuid() == 0, "root enters every directory")
    def test_a_link_into_a_directory_it_cannot_enter_is_unknown_not_dangling(self):
        self.write("anvil", "bench")
        self.fleet.write("crate", "locked/hosts", HOSTS)
        self.fleet.link("crate", REL, "../../locked/hosts")
        locked = self.fleet.path("crate", "locked")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["crate"], "unknown")
        self.assertIn("Permission denied", r.machines["crate"].unknown[ID])

    def test_a_directory_or_a_fifo_is_unknown(self):
        self.write("anvil")
        self.fleet.mkdir("bench", REL)
        self.fleet.mkdir("crate", ".config/fleetdrop")
        os.mkfifo(self.fleet.path("crate", REL))
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(r.machines["bench"].unknown, {ID: f"{PATH} is a directory, not a file"})
        self.assertEqual(r.machines["crate"].unknown,
                         {ID: f"{PATH} is a special file, not a file"})

    def test_facts_that_do_not_read_right_are_unknown(self):
        sha = "a" * 64
        good = ["path\tfile\t/x", f"content\t{sha}\t3"]
        bad = {
            "empty": [],
            "first": [f"content\t{sha}\t3"],
            "kind": ["path\tfifo\t/x"],
            "no content": good[:1],
            "two contents": [*good, f"content\t{sha}\t3"],
            "sha": ["path\tfile\t/x", "content\tABC\t3"],
            "size": ["path\tfile\t/x", f"content\t{sha}\t-1"],
            "link target": ["path\tlink\t/x"],
            "resolves": ["path\tlink\t/x", "link\t~/y\tfifo", f"content\t{sha}\t3"],
            "content of a dir": ["path\tdir\t/x", f"content\t{sha}\t3"],
            "unknown line": [*good, "nonsense"],
            "control": ["path\tlink\t/x", "link\t~/y\x1b\tfile", f"content\t{sha}\t3"],
            "package first": [*good, "package\tfleetdrop\tlinked"],
            "package name": [*good, f"stow\t{REL}", "package\ta/b\tlinked"],
            "package linked": [*good, f"stow\t{REL}", "package\tfleetdrop\tyes"],
            "package fields": [*good, f"stow\t{REL}", "package\tfleetdrop"],
            "stow path": [*good, "stow\t../x"],
            "ignore first": [*good, f"stow\t{REL}", "local-ignore\tfleetdrop"],
        }
        verdict = judge.judge(File(PATH, ("good", *bad)), None, None, {"good": good, **bad})
        self.assertEqual(verdict.findings, [])
        self.assertEqual(set(verdict.unknown), {"good", *bad})
        for machine in bad:
            reason = verdict.unknown[machine]
            self.assertTrue(reason.startswith("unreadable facts: "), reason)


class UnreadTest(unittest.TestCase):
    """A machine whose facts do not read, beside machines whose facts do."""

    HAS = ["path\tfile\t/x", f"content\t{'a' * 64}\t3"]
    MISSING = ["path\tmissing\t/x"]
    BAD = ["path\tfifo\t/x"]

    def test_two_that_agree_are_unknown_beside_one_that_does_not_read(self):
        verdict = judge.judge(File(PATH, ("anvil", "bench", "crate")), None, "anvil",
                              {"anvil": self.HAS, "bench": self.HAS, "crate": self.BAD})
        self.assertEqual(verdict.findings, [])
        reason = "cannot compare with crate: its facts do not read"
        self.assertEqual(verdict.unknown["anvil"], reason)
        self.assertEqual(verdict.unknown["bench"], reason)
        self.assertTrue(verdict.unknown["crate"].startswith("unreadable facts: "))

    def test_each_machine_that_does_not_read_is_named(self):
        verdict = judge.judge(File(PATH, ("anvil", "bench", "crate")), None, "anvil",
                              {"anvil": self.HAS, "bench": self.BAD, "crate": self.BAD})
        self.assertEqual(verdict.unknown["anvil"],
                         "cannot compare with bench: its facts do not read; "
                         "cannot compare with crate: its facts do not read")

    def test_missing_beside_one_that_does_not_read_has_no_copy(self):
        verdict = judge.judge(File(PATH, ("anvil", "bench", "crate")), None, "anvil",
                              {"anvil": self.HAS, "bench": self.MISSING, "crate": self.BAD})
        self.assertEqual([(f.id, f.fixes, f.facts) for f in verdict.findings],
                         [(f"file:bench:{PATH}", (), {"state": "missing"})])
        self.assertEqual(verdict.findings[0].summary,
                         f"{PATH} is missing here, and which copy is right is not known "
                         "while the facts of crate do not read")
        self.assertEqual(set(verdict.unknown), {"anvil", "crate"})

    def test_a_dangling_link_still_reports(self):
        dangling = ["path\tlink\t/x", "link\t~/gone\tmissing"]
        verdict = judge.judge(File(PATH, ("anvil", "bench", "crate")), None, "anvil",
                              {"anvil": self.HAS, "bench": dangling, "crate": self.BAD})
        self.assertEqual([f.id for f in verdict.findings], [f"file:bench:{PATH}"])
        self.assertEqual(verdict.findings[0].facts["state"], "dangling")
        self.assertEqual(set(verdict.unknown), {"anvil", "crate"})

    def test_with_same_false_nothing_is_compared(self):
        verdict = judge.judge(File(PATH, ("anvil", "bench", "crate"), False), None, None,
                              {"anvil": self.HAS, "bench": self.MISSING, "crate": self.BAD})
        self.assertEqual(set(verdict.unknown), {"crate"})
        self.assertEqual([f.id for f in verdict.findings], [f"file:bench:{PATH}"])


class TipTest(unittest.TestCase):
    """A file that cannot be read, where its copy could change the outcome."""

    A = ["path\tfile\t/x", f"content\t{'a' * 64}\t3"]
    B = ["path\tfile\t/x", f"content\t{'b' * 64}\t3"]
    LOCKED = ["path\tfile\t/x", "unreadable\tpermission denied"]
    MISSING = ["path\tmissing\t/x"]
    REASON = f"cannot compare with crate: cannot read {PATH} there"

    def judge(self, **facts):
        return judge.judge(File(PATH, tuple(facts)), None, "anvil", facts)

    def test_two_that_agree_beside_one_unreadable_still_compare(self):
        verdict = self.judge(anvil=self.A, bench=self.A, crate=self.LOCKED)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown, {"crate": f"cannot read {PATH}: permission denied"})

    def test_one_beside_one_unreadable_is_unknown(self):
        verdict = self.judge(anvil=self.A, crate=self.LOCKED)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown["anvil"], self.REASON)

    def test_a_two_one_split_beside_one_unreadable_is_unknown(self):
        verdict = self.judge(anvil=self.A, bench=self.A, crate=self.LOCKED, dock=self.B,
                             edge=self.MISSING)
        self.assertEqual(verdict.unknown["anvil"], self.REASON)
        self.assertEqual(verdict.unknown["bench"], self.REASON)
        self.assertEqual(verdict.unknown["dock"], self.REASON)
        self.assertEqual([(f.id, f.fixes, f.facts) for f in verdict.findings],
                         [(f"file:edge:{PATH}", (), {"state": "missing"})])
        self.assertEqual(verdict.findings[0].summary,
                         f"{PATH} is missing here, and which copy is right is not known "
                         "without the content on crate")

    def test_a_three_one_split_beside_one_unreadable_still_compares(self):
        verdict = self.judge(anvil=self.A, bench=self.A, crate=self.LOCKED, dock=self.B,
                             edge=self.A)
        self.assertEqual([f.id for f in verdict.findings], [f"file:dock:{PATH}"])
        self.assertEqual(set(verdict.unknown), {"crate"})

    def test_missing_beside_only_an_unreadable_copy_has_no_copy(self):
        verdict = self.judge(anvil=self.MISSING, crate=self.LOCKED)
        self.assertEqual(verdict.findings[0].summary,
                         f"{PATH} is missing here, and which copy is right is not known "
                         "without the content on crate")
        self.assertEqual(set(verdict.unknown), {"crate"})

    def test_two_that_do_not_agree_beside_one_unreadable_are_unknown(self):
        # Not one finding across the machines: crate's copy could be a majority.
        verdict = self.judge(anvil=self.A, bench=self.B, crate=self.LOCKED)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(set(verdict.unknown), {"anvil", "bench", "crate"})

    LINK = ["path\tlink\t/x", "link\t~/dotfiles/x\tfile", f"content\t{'a' * 64}\t3"]
    REASON_DRUM = f"cannot compare with drum: cannot read {PATH} there"

    def test_an_unreadable_copy_could_tip_links_against_plain_files(self):
        # drum's copy could have anvil's content: two links, two plain files.
        verdict = self.judge(anvil=self.LINK, bench=self.LINK, crate=self.A,
                             drum=self.LOCKED)
        self.assertEqual(verdict.findings, [])
        self.assertEqual(verdict.unknown, {
            "anvil": self.REASON_DRUM, "bench": self.REASON_DRUM,
            "crate": self.REASON_DRUM,
            "drum": f"cannot read {PATH}: permission denied",
        })

    def test_links_against_plain_files_still_compare_when_it_cannot_tip(self):
        verdict = self.judge(anvil=self.LINK, bench=self.LINK, crate=self.A,
                             drum=self.LOCKED, edge=self.LINK)
        self.assertEqual([f.id for f in verdict.findings], [f"file:crate:{PATH}"])
        self.assertEqual(set(verdict.unknown), {"drum"})

    def test_a_directory_cannot_join_links_and_plain_files(self):
        verdict = self.judge(anvil=self.LINK, bench=self.LINK, crate=self.A,
                             drum=self.A, edge=["path\tdir\t/x"])
        self.assertEqual([f.id for f in verdict.findings], [f"file:*:{PATH}"])
        self.assertEqual(set(verdict.unknown), {"edge"})

    def test_a_directory_counts_as_unknown(self):
        verdict = self.judge(anvil=self.A, crate=["path\tdir\t/x"])
        self.assertEqual(verdict.unknown["anvil"],
                         f"cannot compare with crate: {PATH} is a directory there, not a file")

    def test_each_unknown_machine_is_named(self):
        verdict = self.judge(anvil=self.A, bench=self.LOCKED, crate=self.LOCKED)
        self.assertEqual(verdict.unknown["anvil"],
                         f"cannot compare with bench: cannot read {PATH} there; "
                         f"cannot compare with crate: cannot read {PATH} there")

    def test_facts_that_do_not_read_come_first(self):
        verdict = self.judge(anvil=self.A, bench=self.LOCKED, crate=["path\tfifo\t/x"])
        self.assertEqual(verdict.unknown["anvil"],
                         "cannot compare with crate: its facts do not read")


class SameFalseTest(FileTest):
    MONITORS = "~/.config/hypr/monitors.conf"

    def test_a_desktop_only_file(self):
        self.fleet.write("bench", ".config/hypr/monitors.conf", "monitor=DP-1,preferred\n")
        self.fleet.write("crate", ".config/hypr/monitors.conf", "monitor=eDP-1,preferred\n")
        r = self.run_(path=self.MONITORS, machines=("bench",), same=False)
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})
        self.assertNotIn(f"file:{self.MONITORS}", r.machines["crate"].facts)

    def test_missing_where_expected_has_no_copy_to_offer(self):
        self.fleet.write("crate", ".config/hypr/monitors.conf", "monitor=eDP-1\n")
        r = self.run_(path=self.MONITORS, machines=("bench", "crate"), same=False)
        self.assertEqual(self.found(r), {f"file:bench:{self.MONITORS}": []})

    def test_contents_are_not_compared(self):
        for name in self.names:
            self.fleet.write(name, ".config/hypr/monitors.conf", f"{name}\n")
        self.assertEqual(self.found(self.run_(path=self.MONITORS, same=False)), {})


class StowOwnedTest(FileTest):
    def setUp(self):
        super().setUp()
        for name in self.names:
            self.fleet.write(name, f"dotfiles/fleetdrop/{REL}", HOSTS)
            self.fleet.write(name, "dotfiles/fleetdrop/README.md", "about\n")

    def files(self, r):
        """The config files check's findings only."""
        return {k: v for k, v in self.found(r).items() if k.startswith("file:")}

    def stow(self, *machines):
        for machine in machines:
            self.fleet.link(machine, REL, f"../../dotfiles/fleetdrop/{REL}")

    def run_(self, **kw):
        stow = Stow("~/dotfiles", **kw.pop("stow", {}))
        return super().run_(stow_check.check(stow), stow=stow, **kw)

    def test_link_on_one_plain_file_on_another_is_the_stow_finding(self):
        self.stow("anvil", "crate")
        self.write("bench")
        r = self.run_()
        self.assertEqual(self.found(r), {
            f"stow:bench:~/{REL}": [("stow.replace", "destructive"),
                                    ("stow.adopt", "destructive")],
        })

    def test_missing_is_the_stow_finding(self):
        self.stow("anvil", "bench")
        r = self.run_()
        self.assertEqual(self.found(r), {"stow:crate:fleetdrop": [("stow.link", "normal")]})

    def test_folded_and_per_file_links_are_clean(self):
        self.stow("anvil", "bench")
        self.fleet.link("crate", ".config/fleetdrop", "../dotfiles/fleetdrop/.config/fleetdrop")
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertIn(f"stow\t{REL}", r.machines["crate"].facts[ID])
        self.assertIn("package\tfleetdrop\tlinked", r.machines["crate"].facts[ID])

    @unittest.skipIf(os.geteuid() == 0, "root searches every directory")
    def test_a_stow_dir_it_cannot_search_is_unknown(self):
        """Mode 600: its names can be listed, nothing in it looked at. A link
        into it, and a plain file a package of it may hold, are both unknown
        (ticket 059)."""
        self.stow("anvil", "bench")
        self.write("crate")
        for name in ("bench", "crate"):
            d = self.fleet.path(name, "dotfiles")
            self.addCleanup(d.chmod, d.stat().st_mode)
            d.chmod(0o600)
        r = self.run_()
        self.assertEqual(self.found(r), {})
        for name in ("bench", "crate"):
            self.assertEqual(machine_states(r)[name], "unknown")
            self.assertIn("Permission denied", r.machines[name].unknown[ID])

    def test_a_path_stow_ignores_is_not_owned(self):
        for name in ("anvil", "bench"):
            self.fleet.write(name, "README.md", "about\n")
        r = self.run_(path="~/README.md")
        self.assertEqual(self.files(r), {"file:crate:~/README.md": [("file.copy", "normal")]})

    def test_a_package_the_stow_check_skips_is_not_owned(self):
        self.stow("anvil", "bench")
        self.fleet.write("crate", "dotfiles/bash/.bashrc", "")
        r = self.run_(stow={"packages": ("bash",)})
        self.assertEqual(self.files(r), {f"file:crate:{PATH}": [("file.copy", "normal")]})

    def test_where_the_stow_dir_lacks_the_package_it_is_compared(self):
        self.stow("anvil", "bench")
        (self.fleet.path("crate", f"dotfiles/fleetdrop/{REL}")).unlink()
        self.write("crate", text="old\n")
        r = self.run_()
        self.assertEqual(self.files(r), {f"file:crate:{PATH}": [("file.copy", "destructive")]})
        self.assertEqual(self.finding(r, f"file:crate:{PATH}").facts["source"], "anvil")

    def test_plain_copies_in_stows_way_do_not_count(self):
        # bench and crate hold an old plain copy where stow's link should be:
        # the stow check's findings, and no vote against anvil's good file.
        (self.fleet.path("anvil", f"dotfiles/fleetdrop/{REL}")).unlink()
        self.write("anvil")
        self.write("bench", "crate", text="old\n")
        r = self.run_()
        self.assertEqual(self.files(r), {})
        self.assertIn(f"stow:bench:~/{REL}", self.found(r))
        self.assertIn(f"stow:crate:~/{REL}", self.found(r))
        self.assertIn("package\tfleetdrop\tnot-linked", r.machines["bench"].facts[ID])

    def test_a_link_elsewhere_in_stows_way_does_not_count(self):
        (self.fleet.path("anvil", f"dotfiles/fleetdrop/{REL}")).unlink()
        self.write("anvil")
        for name in ("bench", "crate"):
            self.fleet.write(name, "old/hosts", "old\n")
            self.fleet.link(name, REL, "../../old/hosts")
        self.assertEqual(self.files(self.run_()), {})

    def test_an_own_link_to_a_package_links_target_does_not_count(self):
        for name in self.names:
            theme = self.fleet.write(name, "themes/hosts", "old\n" if name == "crate" else HOSTS)
            entry = self.fleet.path(name, f"dotfiles/fleetdrop/{REL}")
            entry.unlink()
            entry.symlink_to(theme)
        self.stow("anvil")
        self.fleet.link("bench", ".config/fleetdrop", "../dotfiles/fleetdrop/.config/fleetdrop")
        self.fleet.link("crate", REL, self.fleet.path("crate", "themes/hosts"))
        r = self.run_()
        self.assertEqual(self.files(r), {})
        self.assertIn(f"stow:crate:~/{REL}", self.found(r))
        for name, state in (("anvil", "linked"), ("bench", "linked"), ("crate", "not-linked")):
            self.assertIn(f"package\tfleetdrop\t{state}", r.machines[name].facts[ID])

    def test_stowed_content_is_the_reference(self):
        self.stow("anvil")
        self.fleet.link("bench", ".config/fleetdrop", "../dotfiles/fleetdrop/.config/fleetdrop")
        (self.fleet.path("crate", f"dotfiles/fleetdrop/{REL}")).unlink()
        self.write("crate", text="old\n")
        r = self.run_()
        self.assertEqual(self.files(r), {f"file:crate:{PATH}": [("file.copy", "destructive")]})
        self.assertIn("package\tfleetdrop\tlinked", r.machines["bench"].facts[ID])

    def test_stow_owned_machines_never_get_a_finding(self):
        self.stow("anvil")
        self.write("bench", text="stray\n")
        self.write("crate")
        self.fleet.path("crate", f"dotfiles/fleetdrop/{REL}").unlink()
        r = self.run_()
        self.assertEqual(self.files(r), {})
        self.assertIn(f"stow:bench:~/{REL}", self.found(r))

    ONLY = {"only": {"fleetdrop": ("anvil", "bench")}}

    def test_other_content_where_only_leaves_the_package_out(self):
        self.stow("anvil", "bench")
        self.write("crate", text="old\n")
        r = self.run_(stow=self.ONLY)
        self.assertEqual(self.found(r), {f"file:crate:{PATH}": [("file.copy", "destructive")]})
        self.assertIn("package\tfleetdrop\tnot-linked", r.machines["crate"].facts[ID])

    def test_an_own_link_to_other_content_where_only_leaves_the_package_out(self):
        self.stow("anvil", "bench")
        self.fleet.write("crate", "old/hosts", "old\n")
        self.fleet.link("crate", REL, "../../old/hosts")
        r = self.run_(stow=self.ONLY)
        self.assertEqual(self.found(r), {f"file:crate:{PATH}": []})

    def test_no_file_where_only_leaves_the_package_out(self):
        self.stow("anvil", "bench")
        r = self.run_(stow=self.ONLY)
        self.assertEqual(self.found(r), {f"file:crate:{PATH}": [("file.copy", "normal")]})

    def test_a_machine_the_rule_leaves_out_too_gets_no_finding(self):
        self.stow("anvil", "bench")
        r = self.run_(stow=self.ONLY, machines=("anvil", "bench"))
        self.assertEqual(self.found(r), {})

    def test_the_same_content_where_only_leaves_the_package_out_is_clean(self):
        self.stow("anvil", "bench")
        self.write("crate")
        self.assertEqual(self.found(self.run_(stow=self.ONLY)), {})

    def test_stowed_where_only_leaves_the_package_out_is_one_stow_finding(self):
        self.stow("anvil", "bench", "crate")
        r = self.run_(stow=self.ONLY)
        self.assertEqual(self.found(r), {"stow:crate:fleetdrop": [("stow.unlink", "normal")]})

    def test_another_package_still_holds_the_path_where_only_leaves_one_out(self):
        self.stow("anvil", "bench")
        self.fleet.write("crate", f"dotfiles/extra/{REL}", HOSTS)
        self.write("crate", text="old\n")
        r = self.run_(stow=self.ONLY)
        self.assertEqual(self.files(r), {})
        self.assertIn(f"stow:crate:~/{REL}", self.found(r))

    def lacks(self, *machines):
        for machine in machines:
            self.fleet.path(machine, f"dotfiles/fleetdrop/{REL}").unlink()

    def assert_stowed_differs(self, r, machine, *others):
        self.assertEqual(self.found(r), {f"file:{machine}:{PATH}": []})
        summary = self.finding(r, f"file:{machine}:{PATH}").summary
        self.assertIn(f"from {', '.join(others)} (", summary)

    def test_plain_copies_that_agree_where_only_leaves_the_package_out(self):
        self.stow("anvil")
        self.write("bench", "crate", text="old\n")
        r = self.run_(stow={"only": {"fleetdrop": ("anvil",)}})
        self.assert_stowed_differs(r, "anvil", "bench", "crate")

    def test_plain_copies_that_agree_where_the_stow_dir_lacks_the_file(self):
        self.stow("anvil")
        self.lacks("bench", "crate")
        self.write("bench", "crate", text="old\n")
        self.assert_stowed_differs(self.run_(), "anvil", "bench", "crate")

    def test_one_stowed_copy_with_other_content(self):
        self.stow("anvil", "bench", "crate")
        self.fleet.write("crate", f"dotfiles/fleetdrop/{REL}", "old\n")
        self.assert_stowed_differs(self.run_(), "crate", "anvil", "bench")

    def test_a_folded_copy_with_other_content_gets_no_fix(self):
        self.stow("anvil", "bench")
        self.fleet.link("crate", ".config/fleetdrop", "../dotfiles/fleetdrop/.config/fleetdrop")
        self.fleet.write("crate", f"dotfiles/fleetdrop/{REL}", "old\n")
        r = self.run_()
        self.assert_stowed_differs(r, "crate", "anvil", "bench")
        self.assertFalse(self.fleet.path("crate", REL).is_symlink())

    def unreadable_stowed(self):
        """anvil stowed with its package file unreadable; bench and crate hold
        agreeing plain copies where their stow dirs lack the file."""
        self.stow("anvil")
        package_file = self.fleet.path("anvil", f"dotfiles/fleetdrop/{REL}")
        package_file.chmod(0)
        self.addCleanup(package_file.chmod, 0o644)
        self.lacks("bench", "crate")
        self.write("bench", "crate")

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_stowed_file_is_unknown_there(self):
        # ticket 037: left out of the comparison, anvil read clean unseen.
        self.unreadable_stowed()
        r = self.run_()
        self.assertEqual(self.found(r), {})
        self.assertEqual(machine_states(r)["anvil"], "unknown")
        self.assertEqual(r.machines["anvil"].unknown,
                         {ID: f"cannot read {PATH}: permission denied"})
        self.assertIn("package\tfleetdrop\tlinked", r.machines["anvil"].facts[ID])
        # Two of three agree whatever anvil holds, so they stay the reference.
        self.assertEqual(machine_states(r)["bench"], "clean")
        self.assertEqual(machine_states(r)["crate"], "clean")

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_an_unreadable_stowed_file_with_same_false_is_not_unknown(self):
        self.unreadable_stowed()
        r = self.run_(same=False)
        self.assertEqual(self.found(r), {})
        self.assertEqual(set(machine_states(r).values()), {"clean"})

    def test_two_stowed_copies_that_differ_are_one_finding(self):
        self.stow("anvil", "bench")
        self.fleet.write("bench", f"dotfiles/fleetdrop/{REL}", "old\n")
        r = self.run_(machines=("anvil", "bench"))
        self.assertEqual(self.files(r), {f"file:*:{PATH}": []})
        self.assertEqual(self.finding(r, f"file:*:{PATH}").machines, ("anvil", "bench"))

    def test_three_stowed_copies_that_all_differ_are_one_finding(self):
        self.stow("anvil", "bench", "crate")
        self.fleet.write("bench", f"dotfiles/fleetdrop/{REL}", "old\n")
        self.fleet.write("crate", f"dotfiles/fleetdrop/{REL}", "older\n")
        r = self.run_()
        self.assertEqual(self.found(r), {f"file:*:{PATH}": []})
        self.assertEqual(len(self.finding(r, f"file:*:{PATH}").facts["groups"]), 3)

    def test_without_a_stow_section_nothing_is_owned(self):
        self.stow("anvil", "crate")
        self.write("bench")
        r = FileTest.run_(self)
        self.assertEqual(self.found(r), {f"file:bench:{PATH}": []})
        self.assertNotIn(f"stow\t{REL}", r.machines["bench"].facts[ID])


class ForConfigTest(unittest.TestCase):
    def test_one_check_per_file_rule(self):
        stow = Stow("~/dots")
        config = Config(
            path=Path("x"), stow=stow,
            machines=(Machine("bench"), Machine("anvil", local=True)),
            files=(File(PATH, ("bench", "anvil")),
                   File("~/.config/hypr/monitors.conf", ("bench",), same=False)),
        )
        checks = [c for c in for_config(config) if c.id.startswith("file:")]
        self.assertEqual([c.id for c in checks],
                         [ID, "file:~/.config/hypr/monitors.conf"])
        self.assertEqual(checks[0].variables, {"FD_PATH": PATH, "FD_STOW": "~/dots"})
        self.assertEqual(checks[1].machines, ("bench",))
        self.assertEqual(checks[0].judge.args[1:], (stow, "anvil"))
        bare = for_config(Config(path=Path("x"), files=(File(PATH, ("bench",)),)))
        self.assertEqual(bare[0].variables["FD_STOW"], "")


class CollectTest(FileTest):
    def test_the_facts(self):
        self.fleet.write("anvil", "dotfiles/fleetdrop/.stow-local-ignore", "README.*\n")
        self.fleet.write("anvil", f"dotfiles/fleetdrop/{REL}", HOSTS)
        self.fleet.write("anvil", ".stow-global-ignore", "\\.git\n")
        self.fleet.link("anvil", REL, f"../../dotfiles/fleetdrop/{REL}")
        check = file_check.check(File(PATH, self.names), Stow("~/dotfiles"))
        facts = collect.collect(self.fleet.machine("anvil"), [check])
        self.assertEqual(facts.unknown, {})
        self.assertEqual(facts.facts[ID], (
            f"path\tlink\t{self.fleet.path('anvil', REL)}",
            f"link\t../../dotfiles/fleetdrop/{REL}\tfile",
            "content\t5467a426a0023cbdd3c9778f81fb14037139a2e887496efde625b61fec966d61\t51",
            f"stow\t{REL}",
            "global-ignore", "global-ignore-line\t\\\\.git",
            "package\tfleetdrop\tlinked", "local-ignore\tfleetdrop",
            "local-ignore-line\tfleetdrop\tREADME.*",
        ))

    def test_odd_names_travel_escaped_and_stay_inert(self):
        name = "a b $(touch pwned) 'c\" \\d"
        self.fleet.write("anvil", name, "x\n")
        check = file_check.check(File(f"~/{name}", self.names))
        facts = collect.collect(self.fleet.machine("anvil"), [check])
        self.assertEqual(facts.unknown, {})
        self.assertFalse(self.fleet.path("anvil", "pwned").exists())
        verdict = judge.judge(File(f"~/{name}", ("anvil",)), None, None,
                              {"anvil": facts.facts[f"file:~/{name}"]})
        self.assertEqual((verdict.findings, verdict.unknown), ([], {}))

    def test_checking_changes_nothing(self):
        self.write(*self.names)
        before = {p: p.stat().st_mtime_ns for p in self.fleet.root.joinpath("homes").rglob("*")}
        self.run_()
        after = {p: p.stat().st_mtime_ns for p in self.fleet.root.joinpath("homes").rglob("*")}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
