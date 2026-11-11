"""fleetdoctor uninstall (ticket 034).

Each test has a throwaway $HOME, with the config and state folders in their
default places under it, set up as a main machine or a viewer by the
commands that set one up, systemd faked as in test_timers.
"""

import contextlib
import io
import os
import shutil
import threading
import time
from unittest import mock

from fleetdoctor import cli, locks, timers, uninstall
from tests.fleet import BIN
from tests.test_show import CommandTest
from tests.test_timers import FakeSystemd


class Terminal(io.StringIO):
    """stdin as a terminal that answers with its text."""

    def isatty(self):
        if self.closed:
            raise ValueError("I/O operation on closed file")
        return True


class UninstallTest(CommandTest):
    linger = "yes"

    def setUp(self):
        super().setUp()
        # The default places, under $HOME. The fake systemctl reads
        # XDG_CONFIG_HOME, so it is set to where it would be by default.
        self.home = self.fleet.home("anvil")
        self.config_dir = self.home / ".config"
        self.state = self.home / ".local" / "state" / "fleet" / "doctor"
        self.enterContext(mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.config_dir),
            "XDG_STATE_HOME": str(self.state.parent.parent),
        }))
        self.write_config()
        self.systemd = FakeSystemd(self.fleet, self.linger)
        self.enterContext(self.systemd.patch)
        self.units = self.config_dir / "systemd" / "user"
        self.link = self.home / ".local" / "bin" / "fleetdoctor"
        self.enterContext(mock.patch.object(uninstall, "POLL", 0.02))

    def set_up_main(self):
        self.assertIn(self.main("check")[0], (0, 1))
        with mock.patch("sys.stdin", io.StringIO("")):
            self.assertEqual(self.main("timers", "install")[0], 0)
        self.link.parent.mkdir(parents=True, exist_ok=True)
        self.link.symlink_to(timers.COMMAND)

    def uninstall(self, answer="yes\n", stdin=None):
        with mock.patch("sys.stdin", Terminal(answer) if stdin is None else stdin):
            return self.main("uninstall")

    def left(self):
        """Everything under $HOME but the fixture's own ~/value."""
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*")
                      if p.name != "value")


class MainMachineTest(UninstallTest):
    def setUp(self):
        super().setUp()
        self.fleet.write("bench", "value", "other\n")
        self.set_up_main()

    def test_it_lists_everything_and_after_a_yes_none_of_it_is_left(self):
        self.assertTrue((self.state / "results.json").exists())
        self.assertTrue((self.state / "locks" / "bench.lock").exists())
        calls = len(self.systemd.calls("systemctl"))
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        listed = out.split("\n\n")[0]
        for item in (
            "  - the timers in ~/.config/systemd/user that timers install wrote: "
            "fleetdoctor-check (the hourly run), fleetdoctor-retry (the retry of "
            "unreachable machines)\n",
            "  - ~/.config/fleet/doctor/, the config\n",
            "  - ~/.local/state/fleet/doctor/, the results, the fix log and other state\n",
            "  - ~/.config/fleet/hosts, your list of machines (no other Fleet tool uses it)\n",
            "  - ~/.local/bin/fleetdoctor, the link to this checkout's command",
        ):
            self.assertIn(item, listed)
        self.assertNotIn("It leaves", out)
        self.assertEqual(self.systemd.calls("systemctl")[calls:], [
            "--user disable --now fleetdoctor-check.timer fleetdoctor-retry.timer",
            "--user daemon-reload",
        ])
        # Only the folders that held them stay, and none of Fleet doctor's.
        self.assertEqual(self.left(), [".config", ".config/systemd", ".config/systemd/user",
                                       ".local", ".local/bin", ".local/state"])
        self.assertIn("removed ~/.local/bin/fleetdoctor, the link", out)
        self.assertIn("lingering is on, and stays as it is; loginctl disable-linger", out)
        self.assertNotIn("enable-linger", "".join(self.systemd.calls("loginctl")))
        self.assertIn(f"the checkout stays: delete {timers.COMMAND.parent.parent} ", out)
        self.assertIn("viewers still name this machine as their main machine", out)

    def test_the_order(self):
        # The timers, then the locks, held while the folders go, then the link.
        order = []
        drop, wait, rmtree = timers.drop, uninstall._wait, shutil.rmtree

        def folder(path):
            with locks.held(self.state / "locks" / "bench.lock", wait=0) as free:
                order.append((path, self.link.is_symlink(), free))
            rmtree(path)
        with mock.patch.object(timers, "drop", lambda u: (order.append("timers"), drop(u))), \
             mock.patch.object(uninstall, "_wait",
                               lambda s: (order.append("locks"), wait(s))[1]), \
             mock.patch("shutil.rmtree", folder):
            self.assertEqual(self.uninstall()[0], 0)
        self.assertEqual(order, [
            "timers", "locks",
            (self.config_dir / "fleet" / "doctor", True, False),
            (self.state, True, False),
        ])
        self.assertFalse(self.link.is_symlink())

    def test_no_yes_removes_nothing(self):
        before = self.left()
        calls = self.systemd.calls("systemctl")
        for answer in ("n\n", "no\n", "\n", "", "yess\n", "remove\n"):
            with self.subTest(answer=answer):
                code, out, err = self.uninstall(answer)
                self.assertEqual(code, 0, err)
                self.assertIn("Remove all of what it added? [y/N] ", out)
                self.assertIn("nothing removed", out)
                self.assertEqual(self.left(), before)
                self.assertEqual(self.systemd.calls("systemctl"), calls)

    def test_y_and_yes_in_any_case_are_yes(self):
        self.assertEqual(self.uninstall(" Y \n")[0], 0)
        self.assertFalse(self.state.exists())

    def test_no_terminal_refuses_and_removes_nothing(self):
        before = self.left()
        for stdin in (io.StringIO("yes\n"), None):
            with self.subTest(stdin=stdin), mock.patch("sys.stdin", stdin):
                code, out, err = self.main("uninstall")
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("no terminal to ask on; nothing was removed", err)
                self.assertEqual(self.left(), before)

    def test_a_closed_stdin_is_no_terminal(self):
        stdin = Terminal("yes\n")
        stdin.close()
        code, out, _ = self.uninstall(stdin=stdin)
        self.assertEqual((code, out), (2, ""))
        self.assertTrue(self.state.exists())

    def test_no_json_and_not_from_a_viewer(self):
        before = self.left()
        with mock.patch("sys.stdin", Terminal("yes\n")):
            self.assertEqual(self.main("--json", "uninstall")[0], 2)
            code, _, err = self.main("--from-viewer", "bench", "uninstall")
        self.assertEqual(code, 2)
        self.assertIn("not from a viewer", err)
        self.assertEqual(self.left(), before)

    def test_a_broken_config_does_not_stop_it(self):
        self.write_config(text="not toml [")
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("~/.config/fleet/doctor/, the config", out)
        self.assertFalse((self.config_dir / "fleet").exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(os.listdir(self.units), [])
        # The results and the timers still tell the main machine.
        self.assertIn("viewers still name this machine", out)

    def test_a_unit_it_did_not_write_and_a_link_elsewhere_stay(self):
        theirs = self.units / "fleetdoctor-retry.timer"
        theirs.write_text("[Timer]\nOnCalendar=daily\n")
        self.link.unlink()
        self.link.symlink_to("/opt/fleetdoctor/bin/fleetdoctor")
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("\nIt leaves:\n"
                      "  - ~/.config/systemd/user/fleetdoctor-retry.timer: fleetdoctor "
                      "timers install did not write it\n"
                      "  - ~/.local/bin/fleetdoctor: it links to "
                      "/opt/fleetdoctor/bin/fleetdoctor, not to this checkout\n", out)
        self.assertEqual(os.listdir(self.units), ["fleetdoctor-retry.timer"])
        self.assertEqual(theirs.read_text(), "[Timer]\nOnCalendar=daily\n")
        self.assertEqual(os.readlink(self.link), "/opt/fleetdoctor/bin/fleetdoctor")
        self.assertIn("--user disable --now fleetdoctor-check.timer",
                      self.systemd.calls("systemctl"))

    def test_a_command_that_is_not_a_link_stays(self):
        self.link.unlink()
        self.link.write_text("#!/bin/sh\n")
        code, out, _ = self.uninstall()
        self.assertEqual(code, 0)
        self.assertIn("~/.local/bin/fleetdoctor: not a link, so install.sh did not make it",
                      out)
        self.assertTrue(self.link.exists())

    def test_the_timers_not_stopped_leave_everything_else(self):
        # The stand-in systemctl first, which fails.
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": f"{BIN}{os.pathsep}{os.environ['PATH']}"}))
        code, out, err = self.uninstall()
        self.assertEqual(code, 1)
        self.assertIn("could not remove the timers: systemctl --user disable", err)
        self.assertIn("nothing else was removed", err)
        self.assertTrue(self.state.exists())
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(len(os.listdir(self.units)), 4)

    def test_what_could_not_be_removed_is_named_and_exits_1(self):
        locks_dir = self.state / "locks"
        locks_dir.chmod(0o500)
        self.addCleanup(locks_dir.chmod, 0o700)
        code, out, err = self.uninstall()
        self.assertEqual(code, 1)
        self.assertIn("could not remove ~/.local/state/fleet/doctor/, the results", err)
        self.assertIn("Permission denied", err)
        # The rest still went.
        self.assertFalse((self.config_dir / "fleet").exists())
        self.assertFalse(self.link.is_symlink())

    def test_nothing_left_to_remove(self):
        self.assertEqual(self.uninstall()[0], 0)
        code, out, _ = self.uninstall()
        self.assertEqual(code, 0)
        self.assertIn("Fleet doctor has nothing left to remove on this machine.", out)
        self.assertNotIn("[y/N]", out)


class HostsTest(UninstallTest):
    def test_the_hosts_file_stays_while_another_fleet_tool_is_there(self):
        watch = self.config_dir / "fleet" / "watch"
        watch.mkdir()
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("  - ~/.config/fleet/hosts, for the other Fleet tools here "
                      "(~/.config/fleet/watch)", out)
        self.assertNotIn("removed ~/.config/fleet/hosts", out)
        self.assertEqual(sorted(os.listdir(self.config_dir / "fleet")), ["hosts", "watch"])

    def test_a_hosts_file_that_is_a_link_loses_only_the_link(self):
        hosts = self.config_dir / "fleet" / "hosts"
        stowed = self.home / "dotfiles" / "fleet" / "hosts"
        stowed.parent.mkdir(parents=True)
        hosts.rename(stowed)
        hosts.symlink_to(stowed)
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("~/.config/fleet/hosts, only the link to ~/dotfiles/fleet/hosts", out)
        self.assertFalse(hosts.is_symlink())
        self.assertTrue(stowed.is_file())


class LinkedFoldersTest(UninstallTest):
    def dotfiles(self, rel):
        """Move rel under ~ into ~/dotfiles, linked back from where it was."""
        path = self.home / rel
        moved = self.home / "dotfiles" / "fleet" / rel
        moved.parent.mkdir(parents=True)
        path.rename(moved)
        path.symlink_to(moved)
        return moved

    def tree(self, root):
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*")
                if p.is_file()}

    def test_a_config_folder_that_is_a_link_loses_only_the_link(self):
        moved = self.dotfiles(".config/fleet/doctor")
        before = self.tree(self.home / "dotfiles")
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("  - ~/.config/fleet/doctor, only the link to "
                      "~/dotfiles/fleet/.config/fleet/doctor\n", out)
        self.assertFalse((self.config_dir / "fleet" / "doctor").is_symlink())
        self.assertEqual(self.tree(self.home / "dotfiles"), before)
        self.assertTrue((moved / "config.toml").is_file())

    def test_a_folder_reached_through_a_link_stays(self):
        # A fleet folder stowed whole: what is in it lives in the dotfiles.
        moved = self.dotfiles(".config/fleet")
        before = self.tree(self.home / "dotfiles")
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("  - ~/.config/fleet/doctor: it is in "
                      "~/dotfiles/fleet/.config/fleet/doctor, through the link "
                      "~/.config/fleet; remove it there if you want it gone\n", out)
        self.assertIn("  - ~/.config/fleet/hosts: it is in", out)
        self.assertEqual(self.tree(self.home / "dotfiles"), before)
        self.assertTrue((self.config_dir / "fleet").is_symlink())
        self.assertTrue((moved / "doctor" / "config.toml").is_file())


class ViewerTest(UninstallTest):
    linger = "no"

    def setUp(self):
        super().setUp()
        self.write_config(text='main = "bench"\n')
        self.assertEqual(self.main("timers", "install", "--notify")[0], 0)
        self.state.mkdir(parents=True)
        (self.state / "no-news-said").write_text("cannot reach\n")

    def test_it_removes_the_viewer_and_makes_no_ssh_call(self):
        calls = len(self.systemd.calls("systemctl"))
        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertIn("  - the timers in ~/.config/systemd/user that timers install wrote: "
                      "fleetdoctor-notify (the notification timer)\n", out)
        self.assertIn("  - ~/.local/state/fleet/doctor/, its state\n", out)
        self.assertEqual(self.systemd.calls("systemctl")[calls:], [
            "--user disable --now fleetdoctor-notify.timer", "--user daemon-reload"])
        self.assertEqual(self.left(), [".config", ".config/systemd", ".config/systemd/user",
                                       ".local", ".local/state"])
        self.assertEqual(self.fleet.calls(), [])
        self.assertNotIn("viewers still name", out)
        self.assertNotIn("lingering", out)


class WaitTest(UninstallTest):
    def setUp(self):
        super().setUp()
        self.set_up_main()

    def held_while_uninstalling(self, lock, waiting):
        """Uninstall while something else holds lock: it waits, saying so, and
        removes the state folder only after the lock is let go."""
        out, done = io.StringIO(), []

        def run():
            with mock.patch("sys.stdin", Terminal("yes\n")), \
                 contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                done.append(cli.main(["uninstall"]))

        with locks.held(lock):
            thread = threading.Thread(target=run)
            thread.start()
            end = time.monotonic() + 10
            while "waiting for" not in out.getvalue() and time.monotonic() < end:
                time.sleep(0.01)
            time.sleep(0.1)
            self.assertIn(f"waiting for {waiting} to finish...\n", out.getvalue())
            self.assertTrue((self.state / "results.json").exists())
            self.assertTrue((self.config_dir / "fleet" / "doctor").exists())
            self.assertEqual(os.listdir(self.units), [])  # the timers went first
        thread.join(10)
        self.assertEqual(done, [0])
        self.assertFalse(self.state.exists())
        self.assertFalse(self.link.is_symlink())

    def test_it_waits_for_a_fix_holding_a_machine_lock(self):
        self.held_while_uninstalling(self.state / "locks" / "bench.lock",
                                     "a run, retry or fix on bench")

    def test_it_waits_for_a_write_of_the_results(self):
        self.held_while_uninstalling(self.state / "results.lock",
                                     "a run or fix writing the results")
