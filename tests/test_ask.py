"""One way of asking (ticket 041): ask.yes and ask.answer, and the four
commands that ask through them.

For each of fix, init, uninstall and timers install, Ctrl-C at a question
and the end of input are No: the command says nothing was changed and
exits as it does for No, with no traceback, and nothing is changed.
"""

import contextlib
import io
import os
import unittest
from unittest import mock

from fleetdoctor import ask, cli
from tests.fleet import fix_log, snapshot
from tests.test_fix import GONE, FixTest
from tests.test_init import InitTest
from tests.test_timers import TimersTest
from tests.test_uninstall import UninstallTest


class Typed(io.StringIO):
    """A terminal the user types these lines at, then presses Ctrl-C, or with
    ctrl_c=False, closes."""

    def __init__(self, text="", ctrl_c=True):
        super().__init__(text)
        self.ctrl_c = ctrl_c

    def isatty(self):
        return True

    def readline(self, *args):
        line = super().readline(*args)
        if not line and self.ctrl_c:
            raise KeyboardInterrupt
        return line


def stopped_and_closed(text=""):
    """Both ways of not answering, after the lines given."""
    return {"Ctrl-C": Typed(text), "closed": Typed(text, ctrl_c=False)}


def asked(stdin, question, *args):
    """What question(*args) returns, reading stdin, and what it printed."""
    out = io.StringIO()
    with mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out):
        return question(*args), out.getvalue()


class AskTest(unittest.TestCase):
    def test_only_y_or_yes_is_yes_and_enter_takes_the_default(self):
        for typed, default, said in [("y\n", False, True), (" YES \n", False, True),
                                     ("\n", False, False), ("\n", True, True),
                                     ("n\n", True, False), ("yes please\n", True, False),
                                     ("ja\n", False, False)]:
            with self.subTest(typed=typed, default=default):
                got, out = asked(Typed(typed), ask.yes, "Go?", default)
                self.assertEqual(got, said)
                self.assertEqual(out, "Go? [Y/n] " if default else "Go? [y/N] ")

    def test_the_end_of_input_is_no_even_where_enter_is_yes(self):
        for stdin in (Typed(ctrl_c=False), None, io.StringIO("y\n")):
            if stdin is not None and not isinstance(stdin, Typed):
                stdin.close()
            with self.subTest(stdin=stdin):
                got, out = asked(stdin, ask.yes, "Go?", True)
                self.assertFalse(got)
                self.assertEqual(out, "Go? [Y/n] \n")
                with mock.patch("sys.stdin", stdin), \
                        contextlib.redirect_stdout(io.StringIO()):
                    self.assertIsNone(ask.answer("Which? "))

    def test_ctrl_c_is_stopped_on_a_line_of_its_own(self):
        for prompt in (ask.yes, ask.answer):
            with self.subTest(prompt=prompt.__name__):
                out = io.StringIO()
                with mock.patch("sys.stdin", Typed()), contextlib.redirect_stdout(out), \
                        self.assertRaises(ask.Stopped):
                    prompt("Go?")
                self.assertTrue(out.getvalue().endswith("\n"))


class FixPromptTest(FixTest):
    """fleetdoctor fix, with bench's stale links of scenario 2."""

    def setUp(self):
        super().setUp()
        self.remove_packages("bench", "bash", "starship")
        self.ids = [f"stow:bench:~/{rel}" for rel in GONE]
        self.main("check")

    def test_ctrl_c_or_the_end_of_input_runs_nothing(self):
        before = self.stored()
        calls = len(self.fleet.calls())
        # Ctrl-C after a yes to the first: No to all, the first too.
        ways = {**stopped_and_closed(), "Ctrl-C after a yes": Typed("y\n")}
        for how, stdin in ways.items():
            with self.subTest(how), mock.patch("sys.stdin", stdin):
                code, out, err = self.main("fix", *self.ids)
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(out.endswith("? [y/N] \nnothing fixed\n"), out)
        self.assertEqual(len(self.fleet.calls()), calls)
        for rel in GONE:
            self.assertTrue(self.fleet.path("bench", rel).is_symlink())
        self.assertEqual(fix_log(self.state), [])
        self.assertEqual(self.stored(), before)

    def test_ctrl_c_where_it_asks_which_fix_runs_nothing(self):
        # A plain file in the way: stow.replace or stow.adopt, by number.
        rel = ".config/fleetdrop/hosts"
        self.fleet.path("bench", rel).unlink()
        self.fleet.write("bench", rel, "mine\n")
        self.main("check")
        before = snapshot(self.fleet.root / "homes")
        with mock.patch("sys.stdin", Typed()):
            code, out, err = self.main("fix", f"stow:bench:~/{rel}")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.endswith("/N] \nnothing fixed\n"), out)
        self.assertEqual(snapshot(self.fleet.root / "homes"), before)


class InitPromptTest(InitTest):
    """fleetdoctor init on the main machine: the main machine, skip, the
    dotfiles, ssh options, the check, the two questions, keeping
    IdentityAgent=none, writing, then the timers."""

    ANSWERS = ("m", "", "", "", "y", "o", "", "")

    def init_with(self, stdin):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdin", stdin), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["init"])
        return code, out.getvalue(), err.getvalue()

    def test_ctrl_c_or_the_end_of_input_before_writing_writes_nothing(self):
        before = snapshot(self.fleet.root / "homes")
        for n in range(len(self.ANSWERS) + 1):  # the last at "Write it to"
            typed = "".join(f"{a}\n" for a in self.ANSWERS[:n])
            for how, stdin in stopped_and_closed(typed).items():
                with self.subTest(how, after=n):
                    code, out, err = self.init_with(stdin)
                    self.assertEqual((code, err), (0, ""))
                    self.assertTrue(out.endswith("Nothing written.\n"), out)
                    self.assertEqual(snapshot(self.fleet.root / "homes"), before)

    def test_skip_ssh_options_and_keeping_take_the_default_or_stop(self):
        # A closed stdin at skip or ssh options takes none, and the check,
        # also asked then, is No; at keeping IdentityAgent=none it is No.
        # Either way the config shown says so and, writing being No too,
        # nothing is written. Ctrl-C at any of them ends init before it
        # shows one.
        for question, n in (("skip", 1), ("ssh options", 3), ("keep", 7)):
            typed = "".join(f"{a}\n" for a in self.ANSWERS[:n])
            for how, stdin in stopped_and_closed(typed).items():
                with self.subTest(question, how=how):
                    calls = len(self.fleet.calls())
                    code, out, err = self.init_with(stdin)
                    self.assertEqual((code, err), (0, ""))
                    self.assertTrue(out.endswith("Nothing written.\n"), out)
                    self.assertFalse(self.config.exists())
                    if question != "keep":
                        self.assertEqual(len(self.fleet.calls()), calls)
                    if how == "Ctrl-C":
                        self.assertNotIn("The proposed config", out)
                        continue
                    shown = out[out.index("The proposed config"):]
                    self.assertNotIn("\nskip = ", shown)
                    self.assertNotIn("ssh_options", shown)
                    if question == "keep":
                        self.assertIn("Keep -o IdentityAgent=none in the config? [Y/n] \n"
                                      "Not kept.", out)

    def test_ctrl_c_at_the_timers_is_no_and_keeps_the_config(self):
        typed = "".join(f"{a}\n" for a in (*self.ANSWERS, "y"))
        self.enterContext(mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.fleet.path("anvil", ".config"))}))
        for how, stdin in stopped_and_closed(typed).items():
            with self.subTest(how):
                if self.config.exists():
                    self.config.unlink()
                code, out, err = self.init_with(stdin)
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(out.endswith(
                    "Not installed; fleetdoctor timers install installs them later.\n"), out)
                self.assertTrue(self.config.exists())
                self.assertFalse(self.fleet.path("anvil", ".config/systemd").exists())


class UninstallPromptTest(UninstallTest):
    def setUp(self):
        super().setUp()
        self.fleet.write("bench", "value", "other\n")
        self.set_up_main()

    def test_ctrl_c_or_the_end_of_input_removes_nothing(self):
        before = self.left()
        calls = self.systemd.calls("systemctl")
        for how, stdin in stopped_and_closed().items():
            with self.subTest(how), mock.patch("sys.stdin", stdin):
                code, out, err = self.main("uninstall")
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(out.endswith("? [y/N] \nnothing removed\n"), out)
                self.assertEqual(self.left(), before)
                self.assertEqual(self.systemd.calls("systemctl"), calls)


class LingerPromptTest(TimersTest):
    linger = "no"

    def test_ctrl_c_or_the_end_of_input_leaves_lingering_off(self):
        for how, stdin in stopped_and_closed().items():
            with self.subTest(how), mock.patch("sys.stdin", stdin):
                code, out, err = self.main("timers", "install")
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(out.endswith(
                    "[y/N] \nlingering not changed; loginctl enable-linger turns it on "
                    "later\n"), out)
                self.assertNotIn("enable-linger", self.systemd.calls("loginctl"))
                self.assertEqual(self.systemd.linger(), "no")
