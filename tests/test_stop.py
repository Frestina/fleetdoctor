"""Ctrl-C while a command works (ticket 044).

Ctrl-C at a question is No (test_ask). Anywhere else it ends the command
with one line saying it was stopped and what it had done, exit 2, never a
traceback. Here it comes as a real SIGINT to the process while a call is
out, or as KeyboardInterrupt raised from a step patched to raise it, as
Ctrl-C there would. One test runs bin/fleetdoctor itself, so a traceback
or exit 130 would show.
"""

import os
import shutil
import signal
import subprocess
import threading
import time
from unittest import mock

from fleetdoctor import collect, first_run, locks, results, stop, timers
from tests import test_fix, test_init, test_show, test_uninstall
from tests.fleet import fix_log, snapshot
from tests.test_show import COMMAND
from tests.test_stow import HOSTS
from tests.test_timers import FakeSystemd

# The test classes are reached through their modules, so that their own
# tests do not run again here.
STOW = test_fix.STOW

A, B = "user.a:bench:a", "user.b:bench:b"
# b's fix says it started, then takes long enough to be stopped in.
TWO = STOW + """
[[check]]
name = "a"
machines = ["bench"]
run = '[ -e ~/a ] && echo ok || printf "finding\\ta\\tno a\\n"'
fix = 'touch ~/a'
fix_class = "normal"

[[check]]
name = "b"
machines = ["bench"]
run = '[ -e ~/b ] && echo ok || printf "finding\\tb\\tno b\\n"'
fix = 'touch ~/started; sleep 10; touch ~/b'
fix_class = "normal"
"""


def when(path, pid=None, sig=signal.SIGINT):
    """A thread that sends sig to pid (this process by default) once path is
    there. Never when it does not come: the test then fails on its own."""
    def wait():
        end = time.monotonic() + 20
        while not path.exists() and time.monotonic() < end:
            time.sleep(0.02)
        if path.exists():
            os.kill(os.getpid() if pid is None else pid, sig)
    t = threading.Thread(target=wait, daemon=True)
    t.start()
    return t


def ctrl_c_in(module, name):
    """Patch module.name so Ctrl-C comes as it is called: a SIGINT to this
    process, which it waits to see taken, then the call itself."""
    real = getattr(module, name)

    def patched(*args, **kwargs):
        os.kill(os.getpid(), signal.SIGINT)
        end = time.monotonic() + 5
        while not stop.requested() and time.monotonic() < end:
            time.sleep(0.01)
        return real(*args, **kwargs)
    return mock.patch.object(module, name, patched)


class Assertions:
    def assertStopped(self, code, err, line):
        """Exit 2 and one line on stderr, this one, and no traceback."""
        self.assertNotIn("Traceback", err)
        self.assertEqual(code, 2, err)
        self.assertEqual(err, f"fleetdoctor: {line}\n")


class FixStopTest(Assertions, test_fix.FixTest):
    config_text = TWO

    def setUp(self):
        super().setUp()
        self.started = self.fleet.path("bench", "started")
        self.assertEqual(self.main("check")[0], 1)
        self.assertEqual(self.states()[0], {A: "open", B: "open"})

    def test_ctrl_c_while_the_fixes_run(self):
        when(self.started)
        began = time.monotonic()
        code, out, err = self.fix(A, B)
        # The call was ended, not waited for.
        self.assertLess(time.monotonic() - began, 8)
        self.assertStopped(code, err, "stopped while the fixes ran: 0 fixed, 2 not, each "
                           "as it says above and in the fix log; fleetdoctor check looks "
                           "again")
        # a ran and exited 0, but its re-check never came; b was running.
        self.assertEqual(self.outcomes(out), [
            f"failed {A}: the re-check is unknown: stopped",
            f"failed {B}: stopped",
        ])
        self.assertTrue(self.fleet.path("bench", "a").exists())
        self.assertEqual([line[-1] for line in fix_log(self.state)],
                         ["failed: the re-check is unknown: stopped", "failed: stopped"])
        # No finding reads fixed that was not re-checked.
        found, _ = self.states()
        self.assertEqual(found, {A: "failed", B: "failed"})
        stored = self.stored()
        self.assertEqual(stored.machines["bench"].unknown.get("user.b"), "stopped")

        # The next run looks again.
        self.assertEqual(self.main("check")[0], 1)
        self.assertEqual(self.states()[0], {B: "open"})

    def test_ctrl_c_during_the_re_check_keeps_what_it_found(self):
        # b's fix is quick here, and the re-check of b is the slow part.
        self.use(TWO.replace("'touch ~/started; sleep 10; touch ~/b'", "'touch ~/b'")
                 .replace("run = '[ -e ~/b ]", "run = '[ -e ~/b ] && touch ~/started "
                          "&& sleep 10; [ -e ~/b ]"))
        when(self.started)
        code, out, err = self.fix(A, B)
        self.assertEqual(code, 2, err)
        # user.a was re-checked before user.b's re-check was stopped.
        self.assertEqual(self.outcomes(out), [
            f"fixed {A}",
            f"failed {B}: the re-check is unknown: stopped",
        ])
        self.assertIn("1 fixed, 1 not", err)
        self.assertEqual(self.states()[0], {A: "fixed", B: "failed"})

    def test_a_fix_not_yet_started_does_not_start(self):
        # crate's call waits for its lock, held here, and Ctrl-C ends the wait.
        self.use(TWO.replace('machines = ["bench"]\nrun = \'[ -e ~/b ]',
                             'machines = ["crate"]\nrun = \'[ -e ~/b ]'))
        self.assertEqual(self.main("check")[0], 1)
        b = "user.b:crate:b"
        with self.holding("crate"):
            threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGINT)).start()
            began = time.monotonic()
            code, out, err = self.fix(A, b)
        self.assertLess(time.monotonic() - began, 10)
        self.assertEqual(code, 2, err)
        self.assertIn(f"failed {b}: stopped before it ran", out)
        self.assertFalse(self.fleet.path("crate", "started").exists())
        self.assertEqual(fix_log(self.state)[-1][-1], "failed: stopped before it ran")

    def holding(self, machine):
        return locks.held(self.state / "locks" / f"{machine}.lock")

    def test_from_bin_fleetdoctor_itself(self):
        # SIGINT is Ctrl-C; SIGHUP is the terminal, or a viewer's ssh call, closing.
        for sig in (signal.SIGINT, signal.SIGHUP):
            with self.subTest(sig.name):
                self.started.unlink(missing_ok=True)
                self.assertEqual(self.main("check")[0], 1)
                log = len(fix_log(self.state))
                proc = subprocess.Popen(
                    [str(COMMAND), "fix", B], stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    env={**os.environ, "HOME": str(self.fleet.home("anvil"))})
                with proc:
                    proc.stdin.write("y\n")
                    proc.stdin.close()
                    when(self.started, proc.pid, sig).join()
                    out, err = proc.stdout.read(), proc.stderr.read()
                    code = proc.wait(timeout=20)
                self.assertStopped(code, err, "stopped while the fixes ran: 0 fixed, "
                                   "1 not, each as it says above and in the fix log; "
                                   "fleetdoctor check looks again")
                self.assertIn(f"failed {B}: stopped\n", out)
                self.assertEqual(fix_log(self.state)[log:][0][-1], "failed: stopped")
                self.assertEqual(self.states()[0][B], "failed")


class DiffStopTest(Assertions, test_fix.FixTest):
    PATH = ".config/app/hosts"

    def setUp(self):
        super().setUp()
        self.use(STOW + f'\n[[file]]\npath = "~/{self.PATH}"\n')
        self.fleet.write("anvil", self.PATH, HOSTS)
        self.id = f"file:bench:~/{self.PATH}"

    def test_ctrl_c_while_the_diff_is_fetched_runs_nothing(self):
        self.main("check")
        calls = len(self.fleet.calls("bench"))
        before = self.stored()
        with ctrl_c_in(collect, "collect"):
            code, out, err = self.fix(self.id)
        self.assertStopped(code, err, "stopped while fetching what the fixes would "
                           "change; nothing was run")
        self.assertNotIn("[y/N]", out)
        self.assertEqual(len(self.fleet.calls("bench")), calls)
        self.assertFalse(self.fleet.path("bench", self.PATH).exists())
        self.assertEqual(fix_log(self.state), [])
        self.assertEqual(self.stored(), before)


class CheckStopTest(Assertions, test_show.CommandTest):
    def test_ctrl_c_while_checking_writes_nothing(self):
        self.assertEqual(self.main("check")[0], 0)
        before = (self.state / results.FILE).read_bytes()
        with ctrl_c_in(collect, "collect"):
            code, out, err = self.main("check")
        self.assertStopped(code, err, "stopped while checking; no results were written, "
                           "so they are as before")
        self.assertEqual(out, "")
        self.assertEqual((self.state / results.FILE).read_bytes(), before)


class InitStopTest(Assertions, test_init.InitTest):
    def test_ctrl_c_during_its_check_writes_nothing(self):
        before = snapshot(self.fleet.root / "homes")
        with ctrl_c_in(collect, "collect"):
            code, out, err = self.init(*self.answers())
        self.assertStopped(code, err, "stopped; nothing written")
        self.assertIn("checking...", out)
        self.assertFalse(os.path.lexists(self.config))
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)

    def test_ctrl_c_during_the_call_without_the_agent_writes_nothing(self):
        before = snapshot(self.fleet.root / "homes")
        with mock.patch.object(first_run, "_bare_call", side_effect=KeyboardInterrupt):
            code, out, err = self.init(*self.answers())
        self.assertStopped(code, err, "stopped; nothing written")
        self.assertIn("again, without your ssh agent", out)
        self.assertFalse(os.path.lexists(self.config))
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)

    def test_ctrl_c_after_the_config_is_written_says_it_is_there(self):
        self.enterContext(mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.fleet.path("anvil", ".config"))}))
        self.enterContext(FakeSystemd(self.fleet, linger="no").patch)
        with mock.patch.object(timers, "install", side_effect=KeyboardInterrupt):
            code, out, err = self.init(*self.answers(timers="y"))
        self.assertStopped(code, err, f"stopped; the config is written to {self.config}, "
                           "and the timers were not installed: fleetdoctor timers "
                           "install installs them")
        self.assertTrue(self.config.exists())


class UninstallStopTest(Assertions, test_uninstall.UninstallTest):
    def setUp(self):
        super().setUp()
        self.fleet.write("bench", "value", "other\n")
        self.set_up_main()

    def test_ctrl_c_while_removing_says_what_is_left_and_again_removes_it(self):
        real, seen = shutil.rmtree, []

        def rmtree(path, *args, **kwargs):
            seen.append(path)
            if len(seen) == 2:  # the state folder, after the config folder
                raise KeyboardInterrupt
            return real(path, *args, **kwargs)

        with mock.patch.object(shutil, "rmtree", rmtree):
            code, out, err = self.uninstall()
        self.assertStopped(code, err, "stopped part way; removed: the timers, "
                           "~/.config/fleet/doctor/; still there: "
                           "~/.local/state/fleet/doctor/, ~/.config/fleet/hosts, "
                           "~/.local/bin/fleetdoctor; fleetdoctor uninstall again "
                           "removes the rest")
        self.assertIn("removed ~/.config/fleet/doctor/, the config\n", out)
        self.assertTrue(self.state.exists())
        self.assertTrue(self.link.is_symlink())

        code, out, err = self.uninstall()
        self.assertEqual(code, 0, err)
        self.assertNotIn("the timers in", out)
        self.assertEqual(self.left(), [".config", ".config/systemd", ".config/systemd/user",
                                       ".local", ".local/bin", ".local/state"])

    def test_ctrl_c_while_it_waits_for_the_locks(self):
        with mock.patch("fleetdoctor.uninstall._wait", side_effect=KeyboardInterrupt):
            code, out, err = self.uninstall()
        self.assertStopped(code, err, "stopped part way; removed: the timers; still "
                           "there: ~/.config/fleet/doctor/, ~/.local/state/fleet/doctor/, "
                           "~/.config/fleet/hosts, ~/.local/bin/fleetdoctor; fleetdoctor "
                           "uninstall again removes the rest")
        self.assertEqual(self.uninstall()[0], 0)


class StopBlockTest(test_show.CommandTest):
    def test_outside_a_block_nothing_is_asked_to_stop(self):
        with stop.calls() as block:
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.05)
            self.assertTrue(stop.requested())
        self.assertTrue(block.came)
        # A stop asked in one block is not seen outside it, nor in the next.
        self.assertFalse(stop.requested())
        with stop.calls() as block:
            self.assertFalse(stop.requested())
        self.assertFalse(block.came)
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

