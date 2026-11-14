"""Permission modes and approvals (ticket 016).

As in test_fix, the command tests run cli.main against fixture homes with
the real checks from each test's config. anvil is the main machine. A fix
applied without asking must never read stdin, so those tests give it a
terminal that fails the test when read (NoOneThere): a destructive fix
would otherwise have one to ask on.
"""

import datetime
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import approve, config, results, show
from fleetdoctor.checks import for_config
from fleetdoctor.config import Approve, Config, Machine
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.results import Results
from tests.test_destructive import Terminal
from tests.test_fix import GONE, STOW, FixTest
from tests.fleet import fix_log, snapshot
from tests.test_key import CONFIG as REPO, KeyTest, screen
from tests.test_repo import GIT_ENV, git
from tests.test_show import CommandTest

KIND = "stow.remove-stale-link"


def approval(*machines, kind=KIND):
    listed = ", ".join(f'"{m}"' for m in machines)
    return f'\n[[approve]]\nfix = "{kind}"\nmachines = [{listed}]\n'


class NoOneThere(io.StringIO):
    """A terminal nobody answers at: reading it fails the test."""

    def isatty(self):
        return True

    def readline(self, *args):
        raise AssertionError("asked, with nobody there to answer")


def tree(home: Path) -> dict[str, tuple[str, str]]:
    """Every path under home: what it is, and its target or content."""
    out = {}
    for path in sorted(home.rglob("*")):
        rel = str(path.relative_to(home))
        if path.is_symlink():
            out[rel] = ("link", os.readlink(path))
        elif path.is_dir():
            out[rel] = ("dir", "")
        else:
            out[rel] = ("file", path.read_bytes().hex())
    return out


class StaleLinksTest(FixTest):
    """Stale links on bench and crate, whose fix, stow.remove-stale-link, is
    normal."""

    def setUp(self):
        super().setUp()
        for machine in ("bench", "crate"):
            self.remove_packages(machine, "bash", "starship")
        self.ids = {m: [f"stow:{m}:~/{rel}" for rel in GONE] for m in ("bench", "crate")}
        # The order findings are reported and fixed in.
        self.sorted = {m: sorted(ids) for m, ids in self.ids.items()}

    def homes(self):
        return {name: tree(self.fleet.home(name)) for name in self.names}

    def linked(self, machine):
        return [self.fleet.path(machine, rel).is_symlink() for rel in GONE]

    def scheduled(self):
        with mock.patch("sys.stdin", NoOneThere()):
            return self.main("check", "--scheduled")

    def approved(self):
        """Finding id to whether its fix shows approved in --json."""
        _, data = self.json()
        return {f["id"]: f["fix"]["approved"] for f in data["findings"]}


class DefaultsTest(StaleLinksTest):
    """Scenario 9: with default settings, the hourly run changes nothing."""

    config_text = STOW + approval("bench", "crate")

    def test_a_scheduled_run_changes_nothing_on_any_machine(self):
        before = self.homes()
        code, out, err = self.scheduled()
        self.assertEqual(code, 1, err)
        self.assertEqual(self.homes(), before)
        self.assertEqual(fix_log(self.state), [])
        # The check's call and no other.
        self.assertEqual([len(self.fleet.calls(m)) for m in ("bench", "crate")], [1, 1])
        self.assertEqual(self.states()[0],
                         dict.fromkeys(self.ids["bench"] + self.ids["crate"], "open"))
        # Approved, and still only reported.
        self.assertIn(f"fix: remove the link ({KIND}, normal, approved)", out)
        self.assertNotIn("fixed", out)

    def test_auto_mode_alone_leaves_the_hourly_run_to_report(self):
        self.use('mode = "auto"\n' + self.config_text)
        before = self.homes()
        self.assertEqual(self.scheduled()[0], 1)
        self.assertEqual(self.homes(), before)
        self.assertEqual(fix_log(self.state), [])

    def test_a_run_the_user_started_applies_nothing_in_manual_mode(self):
        before = self.homes()
        self.assertEqual(self.main("check")[0], 1)
        self.assertEqual(self.homes(), before)


class EveryRuleDefaultsTest(StaleLinksTest):
    """Scenario 9 with every built-in rule and a [[check]], each with a
    finding whose normal fix is approved on every machine: the hourly run
    changes nothing, down to modes and modification times, .git included."""

    KINDS = {"stow.remove-stale-link", "stow.link", "git.pull-ff", "file.copy",
             "bin.remove-dangling-link", "user.marker"}
    config_text = STOW + """
[[repo]]
path = "~/notes"

[[file]]
path = "~/.config/app/hosts"

[[tool]]
name = "fleetwidget"
command = "fleetwidget"

[[check]]
name = "marker"
run = '[ -e ~/marker ] && echo ok || printf "finding\\tmarker\\tno marker\\n"'
fix = 'touch ~/marker'
fix_class = "normal"
""" + "".join(approval("anvil", "bench", "crate", kind=k) for k in sorted(KINDS))

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, GIT_ENV))
        # crate: a stow link missing, a dangling command, and two commits
        # behind bench in ~/notes. bench: no ~/.config/app/hosts.
        self.fleet.path("crate", ".config/fleetdrop/hosts").unlink()
        self.fleet.link("crate", ".local/bin/python3.12", self.fleet.root / "gone" / "python3.12")
        root = self.fleet.root
        remote = root / "notes.git"
        git(root, "init", "-q", "--bare", "-b", "main", remote)
        for name in self.names:
            git(root, "clone", "-q", remote, self.fleet.path(name, "notes"))
        bench = self.fleet.path("bench", "notes")
        for n in range(3):
            (bench / "a").write_text(f"{n}\n")
            git(bench, "add", "a")
            git(bench, "commit", "-q", "-m", f"note {n}")
            git(bench, "push", "-q", "origin", "main")
            if n == 0:
                git(self.fleet.path("crate", "notes"), "pull", "-q")
        git(self.fleet.path("anvil", "notes"), "pull", "-q")
        for name in ("anvil", "crate"):
            self.fleet.write(name, ".config/app/hosts", "192.0.2.10 anvil\n")

    def everything(self):
        return {path: what for path, what in snapshot(self.fleet.root, times=True).items()
                if path.split(os.sep)[0] not in ("calls", "state")}

    def test_a_scheduled_run_changes_nothing(self):
        for mode in ("", 'mode = "auto"\n'):
            with self.subTest(mode=mode):
                self.use(mode + self.config_text)
                before = self.everything()
                code, out, err = self.scheduled()
                self.assertEqual(code, 1, out + err)
                self.assertEqual(self.everything(), before)
                self.assertEqual(fix_log(self.state), [])
                _, data = self.json()
                kinds = {f["fix"]["kind"] for f in data["findings"] if f["fix"]}
                self.assertEqual(kinds & self.KINDS, self.KINDS)
                for f in data["findings"]:
                    if f["fix"] and f["fix"]["kind"] in self.KINDS:
                        self.assertEqual((f["id"], f["state"], f["fix"]["approved"]),
                                         (f["id"], "open", True))
                self.assertNotIn("fixed", out)


class AutoTest(StaleLinksTest):
    """Auto mode, with stow.remove-stale-link approved on bench only."""

    config_text = 'mode = "auto"\n' + STOW + approval("bench")

    def test_after_a_run_the_user_started_approved_fixes_apply(self):
        with mock.patch("sys.stdin", NoOneThere()):
            code, out, err = self.main("check")
        self.assertEqual(code, 1, err)  # crate is still drift
        fixed = "".join(f"fixed {i}\n" for i in self.sorted["bench"])
        self.assertTrue(out.startswith(fixed + "\n"), out)
        self.assertEqual(self.linked("bench"), [False] * 3)
        # Approved kinds on unapproved machines still ask.
        self.assertEqual(self.linked("crate"), [True] * 3)
        found, machines = self.states()
        self.assertEqual(found, {**dict.fromkeys(self.ids["bench"], "fixed"),
                                 **dict.fromkeys(self.ids["crate"], "open")})
        self.assertEqual(machines, {"anvil": "clean", "bench": "clean", "crate": "drift"})
        self.assertEqual([line[1:] for line in fix_log(self.state)],
                         [["bench", KIND, i.split(":", 2)[2], "anvil", "fixed"]
                          for i in self.sorted["bench"]])
        # The check's call, then the fixes' with their re-check.
        self.assertEqual([len(self.fleet.calls(m)) for m in ("bench", "crate")], [2, 1])

    def test_only_on_the_machines_the_run_checked(self):
        self.main("check", "crate")
        self.assertEqual(self.linked("bench"), [True] * 3)
        self.main("check", "bench")
        self.assertEqual(self.linked("bench"), [False] * 3)

    def test_not_on_a_machine_the_run_did_not_reach(self):
        text = self.config.read_text()
        self.use(STOW + approval("bench"))  # manual, to find them first
        self.main("check")
        self.use(text)
        self.fleet.unreachable("bench")
        calls = len(self.fleet.calls("bench"))
        code, out, _ = self.main("check", "bench")
        self.assertEqual(code, 1)
        self.assertNotIn("fixed", out)
        self.assertEqual(len(self.fleet.calls("bench")), calls + 1)
        self.assertEqual(fix_log(self.state), [])
        self.assertEqual(self.states()[0][self.ids["bench"][0]], "open")

    def test_with_json_the_outcomes_go_to_stderr(self):
        code, out, err = self.main("check", "--json")
        self.assertEqual(code, 1)
        self.assertIn(f"fixed {self.ids['bench'][0]}\n", err)
        self.assertTrue(out.startswith("{"))

    def test_the_hourly_run_applies_them_with_unattended_on(self):
        self.use('unattended = true\n' + self.config_text)
        code, out, err = self.scheduled()
        self.assertEqual(code, 1, err)
        self.assertEqual(self.linked("bench"), [False] * 3)
        self.assertEqual(self.linked("crate"), [True] * 3)

    def test_a_left_finding_is_not_fixed(self):
        self.use(STOW + approval("bench"))  # manual, to check first
        self.main("check")
        self.assertEqual(self.main("leave", self.ids["bench"][0])[0], 0)
        self.assertEqual(self.main("leave", self.ids["bench"][1], "--always")[0], 0)
        self.use('mode = "auto"\n' + self.config.read_text())
        self.main("check")
        self.assertEqual(self.linked("bench"), [True, True, False])
        self.assertEqual(self.states()[0][self.ids["bench"][0]], "left")
        self.assertEqual(self.main("fix", "--approved")[1],
                         "nothing fixed: no open finding has an approved fix\n")

    def test_a_failed_finding_is_not_tried_again_until_the_next_run(self):
        self.use(STOW + approval("bench"))
        self.main("check")
        self.fleet.path("bench", GONE[0]).unlink()
        self.fleet.write("bench", GONE[0], "mine now\n")
        code, out, _ = self.main("fix", "--approved")
        self.assertEqual(code, 1)
        self.assertIn(f"failed {self.ids['bench'][0]}: exit 1: ", out)
        self.assertEqual(self.states()[0][self.ids["bench"][0]], "failed")
        self.assertEqual(self.main("fix", "--approved")[1],
                         "nothing fixed: no open finding has an approved fix\n")
        self.assertEqual(len(fix_log(self.state)), 3)


class RetryTest(CommandTest):
    """A fix that keeps failing is tried, and logged, once per run."""

    names = ("anvil", "bench")
    TEXT = """\
mode = "auto"
unattended = true

[[check]]
name = "x"
run = "printf 'finding\\\\ts\\\\tbad\\\\n'"
machines = ["bench"]
fix = "exit 1"
fix_class = "normal"
""" + approval("bench", kind="user.x")

    def setUp(self):
        super().setUp()
        self.config = self.write_config(text=self.TEXT)
        self.checks[:] = for_config(config.load(self.config))

    def test_each_scheduled_run_tries_it_once(self):
        log = self.state / "log"
        for n in (1, 2, 3):
            with self.subTest(run=n), mock.patch("sys.stdin", NoOneThere()):
                code, out, _ = self.main("check", "--scheduled")
                self.assertEqual(code, 1)
                self.assertIn("failed user.x:bench:s: exit 1\n", out)
                _, data = self.json()
                self.assertEqual([f["state"] for f in data["findings"]], ["failed"])
                # The check's call and the fix's, each run.
                self.assertEqual(len(self.fleet.calls("bench")), 2 * n)
                lines = [line.split("\t") for line in log.read_text().splitlines()]
                self.assertEqual([line[1:] for line in lines],
                                 [["bench", "user.x", "s", "anvil", "failed: exit 1"]] * n)


class FixApprovedTest(StaleLinksTest):
    config_text = STOW + approval("bench")

    def test_it_applies_every_open_approved_finding_without_asking(self):
        self.main("check")
        with mock.patch("sys.stdin", NoOneThere()):
            code, out, err = self.main("fix", "--approved")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "".join(f"fixed {i}\n" for i in self.sorted["bench"]))
        self.assertEqual(self.linked("bench"), [False] * 3)
        self.assertEqual(self.linked("crate"), [True] * 3)
        self.assertEqual(self.main("fix", "--approved"),
                         (0, "nothing fixed: no open finding has an approved fix\n", ""))

    def test_it_takes_nothing_else(self):
        self.main("check")
        before = self.homes()
        for argv, why in (
            (["fix", "--approved", self.ids["bench"][0]], "takes no finding ids"),
            (["fix", "--approved", "--use", KIND], "takes no finding ids, --use"),
            (["fix", "--approved", "--approve"], "or --approve"),
            (["fix"], "fix needs finding ids, or --approved"),
            (["check", "--scheduled", "bench"], "takes no machine names"),
        ):
            with self.subTest(argv=argv):
                code, out, err = self.main(*argv)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(why, err)
        self.assertEqual(self.homes(), before)
        self.assertEqual(fix_log(self.state), [])


class ApproveTest(StaleLinksTest):
    """fix --approve: the kind used, on that finding's machine only."""

    def test_it_records_the_kind_on_that_machine_only(self):
        self.main("check")
        before = self.config.read_bytes()
        code, out, err = self.fix(self.ids["bench"][0], "--approve")
        self.assertEqual(code, 0, err)
        self.assertIn(f"approved {KIND} on bench; the rule is at the end of "
                      f"{self.config}\n", out)
        self.assertEqual(self.config.read_bytes(), before + approval("bench").encode())
        self.assertEqual(config.load(self.config).approvals, (Approve(KIND, ("bench",)),))

        # The rest of bench's are approved now, and crate's are not.
        approved = self.approved()
        self.assertEqual([approved[i] for i in self.ids["bench"][1:]], [True, True])
        self.assertEqual([approved[i] for i in self.ids["crate"]], [False] * 3)
        self.main("fix", "--approved")
        self.assertEqual(self.linked("bench"), [False] * 3)
        self.assertEqual(self.linked("crate"), [True] * 3)

    def test_once_for_several_findings_and_not_again(self):
        self.main("check")
        before = self.config.read_bytes()
        code, out, _ = self.fix(*self.ids["bench"][:2], self.ids["crate"][0], "--approve")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("approved "), 2)
        self.assertEqual(self.config.read_bytes(),
                         before + (approval("bench") + approval("crate")).encode())
        after = self.config.read_bytes()
        code, out, _ = self.fix(self.ids["bench"][2], "--approve")
        self.assertEqual(code, 0)
        self.assertIn(f"{KIND} is approved on bench already; nothing written\n", out)
        self.assertEqual(self.config.read_bytes(), after)

    def test_a_no_writes_nothing(self):
        self.main("check")
        before = self.config.read_bytes()
        for answers in ("\n", "n\n", ""):
            with self.subTest(answers=answers):
                code, out, _ = self.fix(self.ids["bench"][0], "--approve", answers=answers)
                self.assertEqual((code, out.endswith("nothing fixed\n")), (0, True))
        self.assertEqual(self.config.read_bytes(), before)

    def test_a_config_that_cannot_take_it_runs_nothing(self):
        self.main("check")
        self.config.chmod(0o400)
        code, _, err = self.fix(self.ids["bench"][0], "--approve")
        self.assertEqual(code, 2)
        self.assertIn("cannot write", err)
        self.assertEqual(self.linked("bench"), [True] * 3)
        self.assertEqual(fix_log(self.state), [])


class UserKindsTest(CommandTest):
    """A finding with two normal fixes, from two [[check]]s."""

    names = ("anvil", "bench")
    TEXT = """\
[[check]]
name = "a"
run = "echo ok"
fix = "true"
fix_class = "normal"

[[check]]
name = "b"
run = "echo ok"
fix = "true"
fix_class = "normal"
"""

    def setUp(self):
        super().setUp()
        self.config = self.write_config(text=self.TEXT)
        self.checks[:] = for_config(config.load(self.config))
        self.main("check")
        stored = self.stored()
        stored.findings.append(Finding(
            "user.a", "bench", "s", "two ways", {}, fix=Fix("user.a", "normal", "one"),
            alternatives=(Fix("user.b", "normal", "the other"),)))
        results.save(stored, self.state / results.FILE)

    def test_use_and_approve_record_the_kind_used(self):
        before = self.config.read_bytes()
        for argv, answers in ((["--use", "user.b"], "y\n"), ([], "2\n")):
            with self.subTest(argv=argv):
                self.config.write_bytes(before)
                with mock.patch("sys.stdin", io.StringIO(answers)):
                    self.main("fix", "user.a:bench:s", "--approve", *argv)
                self.assertEqual(self.config.read_bytes(),
                                 before + approval("bench", kind="user.b").encode())


class Chosen(unittest.TestCase):
    """What runs without asking, from the approvals."""

    def config(self, *kinds, machines=("bench",)):
        return Config(path=Path("x"), machines=(Machine("anvil", True), Machine("bench")),
                      approvals=tuple(Approve(k, machines) for k in kinds))

    def finding(self, *fixes, state="open", machine="bench"):
        return Finding("user.a", machine, "s", "x", {}, fix=fixes[0],
                       alternatives=fixes[1:], state=state)

    A, B = Fix("user.a", "normal", "a"), Fix("user.b", "normal", "b")
    REPLACE = Fix("stow.replace", "destructive", "replace")
    PUSH = Fix("git.push", "needs_key", "push")

    def test_the_first_offered_that_an_approval_covers(self):
        f = self.finding(self.A, self.B)
        self.assertIsNone(approve.chosen(self.config(), f))
        self.assertEqual(approve.chosen(self.config("user.b"), f), self.B)
        self.assertEqual(approve.chosen(self.config("user.b", "user.a"), f), self.A)
        self.assertIsNone(approve.chosen(self.config("user.a", machines=("anvil",)), f))

    def test_json_shows_only_that_one_approved(self):
        f = self.finding(self.A, self.B)
        rep = show.report(self.config("user.a", "user.b"), Results(findings=[f]), [],
                          datetime.datetime.now(datetime.timezone.utc))
        self.assertEqual(rep.approved, {(f.id, "user.a")})

    def test_an_approval_of_a_fix_that_is_not_normal_is_ignored_with_a_warning(self):
        cfg = self.config("stow.replace", "git.push", "user.b")
        f = self.finding(self.REPLACE, self.B)
        g = self.finding(self.PUSH, machine="bench")
        got = approve.pending(cfg, [f, g])
        self.assertEqual(got.fixes, [(f, self.B)])
        self.assertEqual(got.warnings, [
            f"the approval of stow.replace on bench is ignored for {f.id}: it is "
            "destructive, so it always asks",
            f"the approval of git.push on bench is ignored for {g.id}: it needs your "
            "key, so it waits for you",
        ])

    def test_a_copy_only_from_the_main_machine(self):
        cfg = self.config("file.copy")
        copy = Fix("file.copy", "normal", "copy")
        for facts, chosen in (({"source": "anvil"}, copy), ({"source": "dock"}, None),
                              ({}, None), ([], None)):
            with self.subTest(facts=facts):
                f = Finding("file", "bench", "~/f", "x", facts, fix=copy)
                self.assertEqual(approve.chosen(cfg, f), chosen)
        f = Finding("file", "bench", "~/f", "x", {"source": "dock"}, fix=copy)
        self.assertEqual(approve.pending(cfg, [f]).warnings, [
            f"the approval of file.copy on bench is ignored for {f.id}: it copies from "
            "dock, not the main machine, so it asks"])

    def test_only_open_findings_on_the_machines_given(self):
        cfg = self.config("user.a", machines=("anvil", "bench"))
        found = [self.finding(self.A, state=s) for s in ("left", "fixed", "failed")]
        self.assertEqual(approve.pending(cfg, found), approve.Pending([], []))
        f, g = self.finding(self.A), self.finding(self.A, machine="anvil")
        self.assertEqual(approve.pending(cfg, [f, g], ["anvil"]).fixes, [(g, self.A)])


class CopySourceTest(CommandTest):
    """A file.copy runs without asking only from the main machine, anvil.
    ~/.config/example/hosts is missing on crate, and file.copy is approved
    there."""

    TEXT = """\
mode = "auto"

[[file]]
path = "~/.config/example/hosts"
""" + approval("crate", kind="file.copy")
    REL = ".config/example/hosts"
    CRATE = "file:crate:~/.config/example/hosts"
    WHAT = "192.0.2.11 bench\n"

    def setUp(self):
        super().setUp()
        self.config = self.write_config(text=self.TEXT)
        self.checks[:] = for_config(config.load(self.config))

    def check(self):
        with mock.patch("sys.stdin", NoOneThere()):
            return self.main("check")

    def test_from_another_checked_machine_nothing_is_copied(self):
        # Only bench and dock have it, so bench is the source.
        for name in ("bench", "dock"):
            self.fleet.write(name, self.REL, self.WHAT)
        code, out, err = self.check()
        self.assertEqual(code, 1, err)
        self.assertFalse(self.fleet.path("crate", self.REL).exists())
        self.assertIn(f"fleetdoctor: warning: the approval of file.copy on crate is "
                      f"ignored for {self.CRATE}: it copies from bench, not the main "
                      "machine, so it asks\n", err)
        self.assertNotIn("fixed", out)
        _, out, _ = self.main("--json")
        found = {f["id"]: f for f in json.loads(out)["findings"]}
        f = found[self.CRATE]
        self.assertEqual((f["state"], f["fix"]["kind"], f["fix"]["class"],
                          f["fix"]["approved"]), ("open", "file.copy", "normal", False))
        # fix --approved neither.
        with mock.patch("sys.stdin", NoOneThere()):
            code, out, err = self.main("fix", "--approved")
        self.assertEqual(out, "nothing fixed: no open finding has an approved fix\n")
        self.assertIn("it copies from bench, not the main machine", err)
        self.assertFalse(self.fleet.path("crate", self.REL).exists())

    def test_from_the_main_machine_it_is_copied_as_before(self):
        for name in ("anvil", "bench", "dock"):
            self.fleet.write(name, self.REL, self.WHAT)
        code, out, err = self.check()
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"fixed {self.CRATE}\n", out)
        self.assertNotIn("warning", err)
        self.assertEqual(self.fleet.path("crate", self.REL).read_text(), self.WHAT)


class ApproveCopyTest(CommandTest):
    """fix --approve on a file.copy: the approval is written either way, and
    the line says when it does not cover the copy said yes to. anvil is the
    main machine; ~/.config/example/hosts is missing on crate."""

    REL = CopySourceTest.REL
    CRATE = CopySourceTest.CRATE
    WHAT = CopySourceTest.WHAT

    def setUp(self):
        super().setUp()
        self.config = self.write_config(text='[[file]]\npath = "~/.config/example/hosts"\n')
        self.checks[:] = for_config(config.load(self.config))

    def approve(self, *having):
        for name in having:
            self.fleet.write(name, self.REL, self.WHAT)
        self.assertEqual(self.main("check")[0], 1)
        before = self.config.read_bytes()
        with mock.patch("sys.stdin", io.StringIO("y\n")):
            code, out, err = self.main("fix", self.CRATE, "--approve")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.config.read_bytes(),
                         before + approval("crate", kind="file.copy").encode())
        self.assertEqual(self.fleet.path("crate", self.REL).read_text(), self.WHAT)
        return out

    def test_from_another_machine_the_line_names_the_source(self):
        # Only bench and dock have it, so bench is the source.
        out = self.approve("bench", "dock")
        self.assertIn("approved file.copy on crate; it covers only copies from the "
                      "main machine, so not this one from bench\n", out)
        self.assertNotIn("the rule is at the end", out)

    def test_from_the_main_machine_the_line_is_as_before(self):
        out = self.approve("anvil", "bench", "dock")
        self.assertIn(f"approved file.copy on crate; the rule is at the end of "
                      f"{self.config}\n", out)
        self.assertNotIn("covers only", out)

    def test_an_approval_there_already_says_it_does_not_cover_this_copy(self):
        self.config.write_text(self.config.read_text() + approval("crate", kind="file.copy"))
        for name in ("bench", "dock"):
            self.fleet.write(name, self.REL, self.WHAT)
        self.assertEqual(self.main("check")[0], 1)
        before = self.config.read_bytes()
        with mock.patch("sys.stdin", io.StringIO("y\n")):
            code, out, err = self.main("fix", self.CRATE, "--approve")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertIn("file.copy is approved on crate already; nothing written; it covers "
                      "only copies from the main machine, so not this one from bench\n", out)
        self.assertEqual(self.fleet.path("crate", self.REL).read_text(), self.WHAT)

    def test_an_approval_there_already_from_the_main_machine_is_as_before(self):
        self.config.write_text(self.config.read_text() + approval("crate", kind="file.copy"))
        for name in ("anvil", "bench", "dock"):
            self.fleet.write(name, self.REL, self.WHAT)
        self.assertEqual(self.main("check")[0], 1)
        with mock.patch("sys.stdin", io.StringIO("y\n")):
            code, out, err = self.main("fix", self.CRATE, "--approve")
        self.assertEqual(code, 0, err)
        self.assertIn("file.copy is approved on crate already; nothing written\n", out)
        self.assertNotIn("covers only", out)


class DestructiveStillAsksTest(CommandTest):
    """Scenario 10, first half: in auto mode with unattended fixes on, a
    destructive fix still asks. ~/.config/example/hosts differs on bench
    (file.copy over it, destructive) and is missing on crate (file.copy,
    normal); file.copy is approved on both."""

    TEXT = """\
mode = "auto"
unattended = true

[[file]]
path = "~/.config/example/hosts"
""" + approval("bench", "crate", kind="file.copy")
    REL = ".config/example/hosts"
    BENCH = "file:bench:~/.config/example/hosts"
    CRATE = "file:crate:~/.config/example/hosts"

    def setUp(self):
        super().setUp()
        self.config = self.write_config(text=self.TEXT)
        self.checks[:] = for_config(config.load(self.config))
        for name in ("anvil", "dock"):
            self.fleet.write(name, self.REL, "192.0.2.10 anvil\n")
        self.fleet.write("bench", self.REL, "192.0.2.99 mine\n")

    def test_the_hourly_run_copies_the_missing_file_and_leaves_the_other(self):
        with mock.patch("sys.stdin", NoOneThere()):
            code, out, err = self.main("check", "--scheduled")
        self.assertEqual(code, 1, err)
        self.assertEqual(self.fleet.path("crate", self.REL).read_text(), "192.0.2.10 anvil\n")
        self.assertEqual(self.fleet.path("bench", self.REL).read_text(), "192.0.2.99 mine\n")
        self.assertIn(f"fleetdoctor: warning: the approval of file.copy on bench is "
                      f"ignored for {self.BENCH}: it is destructive, so it always asks\n",
                      err)
        _, data = self.json()
        found = {f["id"]: f for f in data["findings"]}
        self.assertEqual(found[self.CRATE]["state"], "fixed")
        f = found[self.BENCH]
        self.assertEqual((f["state"], f["fix"]["class"], f["fix"]["approved"]),
                         ("open", "destructive", False))
        self.assertEqual(len(self.fleet.calls("bench")), 1)

        # It still asks: with no terminal, nothing runs.
        with mock.patch("sys.stdin", io.StringIO("y\n")):
            code, _, err = self.main("fix", self.BENCH)
        self.assertEqual(code, 2)
        self.assertIn("its fix is destructive, and there is no terminal to ask on", err)
        with mock.patch("sys.stdin", NoOneThere()):
            self.assertEqual(self.main("fix", "--approved")[1],
                             "nothing fixed: no open finding has an approved fix\n")
        self.assertEqual(self.fleet.path("bench", self.REL).read_text(), "192.0.2.99 mine\n")

    def test_approve_on_a_destructive_fix_writes_nothing(self):
        self.use_manual()
        self.main("check")
        before = self.config.read_bytes()
        with mock.patch("sys.stdin", Terminal("n\n")):
            self.main("fix", self.BENCH, "--approve")
        self.assertEqual(self.config.read_bytes(), before)  # said no
        with mock.patch("sys.stdin", Terminal("y\n")):
            code, out, err = self.main("fix", self.BENCH, "--approve")
        self.assertEqual(code, 0, err)
        self.assertIn("not approved: file.copy on bench: it is destructive, so it always "
                      "asks; an approval would be ignored, so none was written\n", out)
        self.assertIn(f"fixed {self.BENCH}\n", out)
        self.assertEqual(self.config.read_bytes(), before)

    def use_manual(self):
        text = self.TEXT.replace('mode = "auto"\nunattended = true\n', "")
        text = text.replace(approval("bench", "crate", kind="file.copy"), "")
        self.config = self.write_config(text=text)


class NeedsKeyTest(KeyTest):
    """Scenario 10, second half: in auto mode with unattended fixes on, a
    needs-key fix still waits. crate is two commits behind bench, as in
    test_key's BehindTest, and pulling needs the key; git.pull-ff is approved
    there."""

    config_text = ('mode = "auto"\nunattended = true\n' + REPO
                   + approval("crate", kind="git.pull-ff"))

    def setUp(self):
        super().setUp()
        self.commit("bench", 2, push=True)
        self.git("anvil", "pull", "-q")
        self.over_ssh("crate")
        self.before = self.head("crate")

    def test_the_hourly_run_does_not_pull(self):
        with mock.patch("sys.stdin", NoOneThere()), screen() as shown:
            code, out, err = self.main("check", "--scheduled")
        self.assertEqual(code, 1, err)
        self.assertEqual(shown, [""])
        self.assertEqual(self.head("crate"), self.before)
        front, own = self.calls("crate")
        self.assertEqual((front, len(own)), ([], 1))
        self.assertIn("(git.pull-ff, needs key, waiting for you)", out)
        self.assertIn("ignored for repo:crate:~/dotfiles: it needs your key, so it waits "
                      "for you\n", err)
        self.assertEqual(self.states(), {"repo:crate:~/dotfiles": "open"})
        self.assertEqual(fix_log(self.state), [])

    def test_a_pull_that_needs_no_key_is_applied(self):
        self.git("crate", "remote", "set-url", "origin", str(self.remote))
        code, out, err = self.main("check", "--scheduled")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.head("crate"), self.head("bench"))
        self.assertIn("fixed repo:crate:~/dotfiles\n", out)


if __name__ == "__main__":
    unittest.main()
