"""The checks a fix makes right before it changes anything (ticket 039).

Each fix template looks again at what it is about to change, and refuses
when the home is no longer what the check found or the diff showed. These
tests run the check, change the home in the way one refusal guards against,
then run the fix, and assert that it failed with its reason and that nothing
in the fixture moved: every path's kind, target, content and mode is as the
change left it. As in test_fix, they run cli.main against fixture homes.
"""

import base64
import io
import os
import shutil
import stat
import unittest
from unittest import mock

from fleetdoctor import config, fix
from tests.fleet import fix_log, snapshot
from tests.test_destructive import HERE, OLD, REL, DestructiveTest
from tests.test_fix import STOW, FixTest, _umask
from tests.test_key import KeyTest
from tests.test_stow import HOSTS

# What the fix calls leave behind on their own, outside the machines: the
# fake ssh's records, and the results and log.
_BOOKKEEPING = ("calls", "state")

# For CopyTest.racing: the user's file appears at $APPEAR_AT.
_APPEAR = '[[ -e $APPEAR_AT || -L $APPEAR_AT ]] || printf "mine\\n" >"$APPEAR_AT"'
# For sha256sum, on the copy as written beside the path: the copy does not
# hash to the source's, as if the write were cut short, after $PUT_AT, if
# set, is put there.
_CUT_SHORT = """if [[ $(readlink -f /dev/stdin) == */.fleetdoctor-copy.* ]]; then
  [[ -z ${PUT_AT:-} ]] || printf "mine\\n" >"$PUT_AT"
  printf '%064d  -\\n' 0
  exit 0
fi"""


class GuardTest(FixTest):
    def everything(self):
        """Every path in the fake fleet, the homes and what lies outside
        them, but the fixes' own bookkeeping."""
        return {path: what for path, what in snapshot(self.fleet.root).items()
                if path.split(os.sep)[0] not in _BOOKKEEPING}

    def assert_refused(self, fid, out, why):
        self.assertIn(f"failed {fid}: exit 1: {why}\n", out)
        self.assertEqual(self.states()[0][fid], "failed")


class StaleLinkTest(GuardTest):
    """stow.remove-stale-link, which can run unattended."""

    ID = "stow:bench:~/.bashrc"

    def setUp(self):
        super().setUp()
        self.remove_packages("bench", "bash")
        self.link = self.fleet.path("bench", ".bashrc")
        self.main("check")
        self.assertEqual(self.states()[0][self.ID], "open")

    def refused(self, why):
        before = self.everything()
        code, out, err = self.fix(self.ID)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, why)
        self.assertEqual(self.everything(), before)

    def test_a_link_whose_target_exists_again_stays(self):
        self.fleet.write("bench", "dotfiles/bash/.bashrc", "alias ll='ls -l'\n")
        self.refused("~/.bashrc points at something that exists again; left alone")
        self.assertTrue(self.link.is_symlink())

    def test_a_link_that_no_longer_points_into_the_stow_dir_stays(self):
        self.link.unlink()
        self.fleet.link("bench", ".bashrc", "old-dotfiles/bash/.bashrc")
        self.refused("~/.bashrc no longer points into ~/dotfiles; left alone")

    def test_a_link_that_is_a_file_now_stays(self):
        self.link.unlink()
        self.fleet.write("bench", ".bashrc", "mine\n")
        self.refused("~/.bashrc is no longer a link; left alone")

    @unittest.skipIf(os.geteuid() == 0, "root searches every directory")
    def test_a_working_link_into_a_stow_dir_it_cannot_search_stays(self):
        """Before 059, every test the fix made read "not there", and it
        removed the link."""
        self.fleet.write("bench", "dotfiles/bash/.bashrc", "alias ll='ls -l'\n")
        dotfiles = self.fleet.path("bench", "dotfiles")
        mode = dotfiles.stat().st_mode
        dotfiles.chmod(0o600)
        try:
            code, out, err = self.fix(self.ID)
        finally:
            dotfiles.chmod(mode)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, "cannot look at where ~/.bashrc leads: "
                            "Permission denied; left alone")
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(self.link.read_text(), "alias ll='ls -l'\n")


@unittest.skipUnless(shutil.which("stow"), "stow is not installed")
class ReplaceTest(GuardTest, DestructiveTest):
    """stow.replace and stow.adopt, for bench's plain copy of the fleetdrop
    hosts file. The home changes after the diff was shown and the user
    answered, right before the fix runs."""

    REPLACE, ADOPT = "1\n", "2\n"
    ID = f"stow:bench:{HERE}"

    def setUp(self):
        super().setUp()
        self.plain = self.fleet.path("bench", REL)
        self.plain.unlink()
        self.plain.write_text(OLD)
        self.package = self.fleet.path("bench", f"dotfiles/fleetdrop/{REL}")
        self.main("check")

    def refused(self, answer, change, why):
        """Answer, then change the home, then let the fix run."""
        seen = {}

        def then():
            change()
            seen["before"] = self.everything()
        code, out, err = self.ask(self.ID, answers=answer, then=then)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, why)
        self.assertEqual(self.everything(), seen["before"])
        self.assertEqual(self.asides("bench"), [])

    # Before it moves anything aside.

    def test_a_parent_linked_outside_home_since(self):
        outside = self.fleet.root / "outside"
        outside.mkdir()
        parent = self.plain.parent

        def change():
            shutil.move(parent, outside / "fleetdrop")
            self.fleet.link("bench", ".config/fleetdrop", outside / "fleetdrop")
        for answer in (self.REPLACE, self.ADOPT):
            with self.subTest(answer=answer):
                self.refused(answer, change, f"{HERE} is outside $HOME once links are "
                             f"followed, in {outside.resolve()}/fleetdrop; left alone")
                self.assertEqual((outside / "fleetdrop" / "hosts").read_text(), OLD)
                parent.unlink()
                shutil.move(outside / "fleetdrop", parent)

    def test_a_parent_linked_into_the_stow_dir_since(self):
        # The package's own file, with what was shown: moved aside and
        # replaced, it would be gone.
        def change():
            shutil.rmtree(self.plain.parent)
            self.package.write_text(OLD)
            self.fleet.link("bench", ".config/fleetdrop", "../dotfiles/fleetdrop/.config/fleetdrop")
        self.refused(self.REPLACE, change, f"{HERE} is inside ~/dotfiles; left alone")
        self.assertEqual(self.package.read_text(), OLD)

    def test_gone_since(self):
        self.refused(self.REPLACE, self.plain.unlink,
                     f"{HERE} is gone since it was shown; nothing was changed")

    def test_a_link_now_is_not_adopted(self):
        def change():
            self.plain.unlink()
            self.fleet.write("bench", "old-hosts", OLD)
            self.fleet.link("bench", REL, "../../old-hosts")
        self.refused(self.ADOPT, change,
                     f"{HERE} is no longer a plain file; nothing was changed")

    def test_a_package_gone_since(self):
        self.refused(self.REPLACE,
                     lambda: shutil.rmtree(self.fleet.path("bench", "dotfiles/fleetdrop")),
                     "fleetdrop is not in ~/dotfiles here")

    def test_a_stowrc_since(self):
        self.refused(self.REPLACE, lambda: self.fleet.write("bench", ".stowrc", "--adopt\n"),
                     "~/.stowrc may change what stow does, and Fleet doctor does not "
                     "read it; stow was not run")

    # Once it is aside, before it deletes or adopts it.

    def test_changed_since(self):
        for answer in (self.REPLACE, self.ADOPT):
            with self.subTest(answer=answer):
                self.refused(answer,
                             lambda: self.plain.write_text(OLD + "192.0.2.13 dock\n"),
                             f"{HERE} has changed since it was shown; {HERE} was put back")
                self.plain.write_text(OLD)
                self.main("check")

    def test_the_package_file_a_link_now(self):
        def change():
            self.package.unlink()
            self.fleet.write("bench", "dotfiles/hosts", HOSTS)
            self.package.symlink_to("../../../hosts")
        self.refused(self.ADOPT, change, "fleetdrop's own file is not a plain file; "
                     f"{HERE} was put back")

    def test_the_package_file_changed_since(self):
        self.refused(self.ADOPT, lambda: self.package.write_text(HOSTS + "192.0.2.13 dock\n"),
                     f"fleetdrop's own file has changed since it was shown; {HERE} was put back")

    def test_stow_fails(self):
        # Another file of the package in the way: stow links nothing.
        def change():
            self.fleet.write("bench", "dotfiles/fleetdrop/.config/fleetdrop/peers", "p\n")
            self.fleet.write("bench", ".config/fleetdrop/peers", "mine\n")
        seen = {}

        def then():
            change()
            seen["before"] = self.everything()
        code, out, _ = self.ask(self.ID, answers=self.REPLACE, then=then)
        self.assertEqual(code, 1)
        self.assertRegex(out, rf"failed {self.ID}: exit 1: stow failed: .*; {HERE} was "
                              "put back\n")
        self.assertEqual(self.everything(), seen["before"])


class CopyTest(GuardTest, DestructiveTest):
    """file.copy of PATH from anvil, the main machine, to bench."""

    PATH = ".config/app/hosts"

    def setUp(self):
        super().setUp()
        self.ID = f"file:bench:~/{self.PATH}"
        self.use(STOW + f'\n[[file]]\npath = "~/{self.PATH}"\n')
        for name in ("anvil", "crate"):
            self.fleet.write(name, self.PATH, HOSTS)
        self.target = self.fleet.path("bench", self.PATH)

    def racing(self, command, script):
        """Puts a command in front of the real one for the fix: script runs
        first, then the real command, unless script exits. Returns the PATH
        to run the fix with."""
        bin_ = self.fleet.root / "racing-bin"
        bin_.mkdir(exist_ok=True)
        (bin_ / command).write_text(
            f"#!/usr/bin/env bash\n{script}\nexec {shutil.which(command)} \"$@\"\n")
        (bin_ / command).chmod(0o755)
        return f"{bin_}{os.pathsep}{os.environ['PATH']}"


class FileCopyTest(CopyTest):

    # Where the file is missing: it is still missing.

    def missing(self, change, why):
        self.main("check")
        change()
        before = self.everything()
        code, out, err = self.fix(self.ID)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, why)
        self.assertEqual(self.everything(), before)

    def test_a_file_there_since(self):
        self.missing(lambda: self.fleet.write("bench", self.PATH, "mine\n"),
                     f"~/{self.PATH} is there now; not overwritten")

    def test_a_dangling_link_there_since(self):
        self.missing(lambda: self.fleet.link("bench", self.PATH, self.fleet.root / "elsewhere"),
                     f"~/{self.PATH} is there now; not overwritten")

    def test_a_file_there_right_before_it_is_put_in_place(self):
        # chmod runs on the copy right before the link that puts it at the
        # path; this one writes the user's file there first.
        path = self.racing("chmod", _APPEAR)
        self.main("check")
        self.target.parent.mkdir(parents=True)
        before = self.everything()
        with mock.patch.dict(os.environ, {"PATH": path, "APPEAR_AT": str(self.target)}):
            code, out, err = self.fix(self.ID)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, f"~/{self.PATH} appeared meanwhile; not overwritten")
        self.assertEqual(self.target.read_text(), "mine\n")
        after = self.everything()
        self.assertEqual(after.pop(os.path.join("homes", "bench", self.PATH))[:2],
                         ("file", b"mine\n"))
        self.assertEqual(after, before)

    # The copy is what the check found on the source.

    def test_a_copy_that_does_not_hash_to_the_source_is_not_written(self):
        # As if the bytes changed on their way: fix.py checks them as read,
        # and the template checks them again as written.
        read = fix._content

        def changed(*args):
            return {**read(*args), "FD_CONTENT": base64.b64encode(b"other\n").decode()}
        self.main("check")
        self.assertFalse(self.target.parent.exists())
        for there in (None, OLD):
            with self.subTest(there=there):
                if there is not None:
                    self.fleet.write("bench", self.PATH, there)
                    self.main("check")
                before = self.everything()
                with mock.patch.object(fix, "_content", changed):
                    if there is None:
                        code, out, err = self.fix(self.ID)
                    else:
                        code, out, err = self.ask(self.ID, answers="y\n")
                self.assertEqual(code, 1, out + err)
                self.assert_refused(self.ID, out,
                                    "the copy written here does not match the source's")
                self.assertEqual(self.everything(), before)

    # Over a file: it is still the plain file the diff showed.

    def over(self, change, why):
        self.fleet.write("bench", self.PATH, OLD)
        self.main("check")
        seen = {}

        def then():
            change()
            seen["before"] = self.everything()
        code, out, err = self.ask(self.ID, answers="y\n", then=then)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, why)
        self.assertEqual(self.everything(), seen["before"])

    def test_a_link_now_is_not_overwritten(self):
        def change():
            self.target.unlink()
            self.fleet.write("bench", "old-hosts", OLD)
            self.fleet.link("bench", self.PATH, "../../old-hosts")
        self.over(change, f"~/{self.PATH} is no longer a plain file; not overwritten")

    def test_changed_since_it_was_shown(self):
        self.over(lambda: self.target.write_text("edited\n"),
                  f"~/{self.PATH} has changed since it was shown; not overwritten")


class MadeDirsTest(CopyTest):
    """file.copy where ~/.config/app/conf.d is missing (ticket 042): the fix
    makes ~/.config/app and conf.d in it, and a copy that does not go ahead
    removes again those of them still empty."""

    PATH = ".config/app/conf.d/hosts"
    APP = os.path.join("homes", "bench", ".config", "app")

    def setUp(self):
        super().setUp()
        self.assertTrue(self.fleet.path("bench", ".config").is_dir())
        self.assertFalse(self.fleet.path("bench", ".config/app").exists())
        self.main("check")

    def refused(self, command, script, env, why):
        """Runs the fix with command in front of the real one, and returns
        what the fleet held before it and after it."""
        path = self.racing(command, script)
        before = self.everything()
        with mock.patch.dict(os.environ, {"PATH": path, **env}):
            code, out, err = self.fix(self.ID)
        self.assertEqual(code, 1, out + err)
        self.assert_refused(self.ID, out, why)
        return before, self.everything()

    def test_a_copy_cut_short_leaves_no_directories(self):
        before, after = self.refused("sha256sum", _CUT_SHORT, {},
                                     "the copy written here does not match the source's")
        self.assertEqual(after, before)

    def test_a_file_there_right_before_it_is_put_in_place(self):
        before, after = self.refused("chmod", _APPEAR, {"APPEAR_AT": str(self.target)},
                                     f"~/{self.PATH} appeared meanwhile; not overwritten")
        # The user's file stays, and so do the directories that hold it; the
        # temp file is gone.
        self.assertEqual(after.pop(os.path.join("homes", "bench", self.PATH))[:2],
                         ("file", b"mine\n"))
        self.assertEqual(after.pop(os.path.join(self.APP, "conf.d"))[0], "dir")
        self.assertEqual(after.pop(self.APP)[0], "dir")
        self.assertEqual(after, before)

    def test_what_is_put_in_a_made_directory_stays(self):
        notes = self.fleet.path("bench", ".config/app/notes")
        before, after = self.refused("sha256sum", _CUT_SHORT, {"PUT_AT": str(notes)},
                                     "the copy written here does not match the source's")
        # conf.d, still empty, is gone; app, which holds notes now, stays.
        self.assertEqual(after.pop(os.path.join(self.APP, "notes"))[:2], ("file", b"mine\n"))
        self.assertEqual(after.pop(self.APP)[0], "dir")
        self.assertEqual(after, before)

    def test_a_copy_that_goes_ahead_makes_the_missing_parents(self):
        code, out, err = self.fix(self.ID)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.target.read_text(), HOSTS)
        for rel in (".config/app", ".config/app/conf.d"):
            d = self.fleet.path("bench", rel)
            self.assertTrue(d.is_dir() and not d.is_symlink(), rel)
            self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o777 & ~_umask(), rel)
        self.assertEqual(os.listdir(self.target.parent), ["hosts"])
        self.assertEqual(self.states()[0][self.ID], "fixed")


class GitTest(KeyTest):
    """git.pull-ff that needs no key, so it runs in Fleet doctor's own call
    and can run unattended: crate is two commits behind bench."""

    PULL = "repo:crate:~/dotfiles"

    def setUp(self):
        super().setUp()
        self.commit("bench", 2, push=True)
        self.git("anvil", "pull", "-q")
        self.main("check")
        _, data = self.json()
        [f] = data["findings"]
        self.assertEqual((f["id"], f["fix"]["class"]), (self.PULL, "normal"))
        self.before = self.head("crate")

    def refused(self, why):
        before = snapshot(self.fleet.root / "homes")
        code, out, err, screen = self.fix(self.PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 1, out + err + screen)
        self.assertIn(f"failed {self.PULL}: exit 1: {why}\n", out)
        self.assertEqual(self.states()[self.PULL], "failed")
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)

    def test_no_upstream_now(self):
        self.git("crate", "branch", "--unset-upstream")
        self.refused("main has no upstream now")

    def test_another_branch_now(self):
        # The branch the user switched to is behind its upstream too: a pull
        # would move it.
        self.git("crate", "switch", "-q", "-c", "mine")
        self.git("crate", "branch", "-q", "--set-upstream-to=origin/main")
        self.refused(f"~/dotfiles is no longer on main at {self.before[:7]}; "
                     "check again first")
        self.assertEqual(self.head("crate"), self.before)


class DeadlineTest(GuardTest):
    """A fix call cut off at its deadline: failed, never fixed."""

    ID = "user.marker:bench:marker"
    RUN = '[ -e ~/marker ] && echo ok || printf "finding\\tmarker\\tno marker\\n"'

    def rule(self, fix_snippet, run=RUN):
        self.use(STOW + f"""
[[check]]
name = "marker"
machines = ["bench"]
run = '{run}'
fix = '{fix_snippet}'
fix_class = "normal"
""")
        self.main("check")
        [finding] = [f for f in self.stored().findings if f.id == self.ID]
        [o] = fix.apply(config.load(self.config), self.checks, [(finding, finding.fix)],
                        deadline=2)
        return o

    def assert_failed(self, o, why):
        self.assertFalse(o.fixed)
        self.assertEqual(o.reason, why)
        found, machines = self.states()
        self.assertEqual(found[self.ID], "failed")
        # A failed fix reads drift, ahead of unknown: never clean.
        self.assertEqual(machines["bench"], "drift")
        self.assertEqual(self.stored().machines["bench"].unknown,
                         {"user.marker": "cut off at the 2s deadline"})
        self.assertEqual(fix_log(self.state)[-1][-1], f"failed: {why}")

    def test_a_fix_cut_off_after_it_did_its_work(self):
        o = self.rule("touch ~/marker; sleep 30")
        self.assert_failed(o, "cut off at the 2s deadline")
        self.assertTrue(self.fleet.path("bench", "marker").exists())

    def test_a_re_check_cut_off_after_the_fix_exited_0(self):
        o = self.rule("touch ~/marker ~/slow", run="[ -e ~/slow ] && sleep 30; " + self.RUN)
        self.assert_failed(o, "the re-check is unknown: cut off at the 2s deadline")
