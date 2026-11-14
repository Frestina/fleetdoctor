"""The guard (tests/guard/sitecustomize.py): no test starts a real terminal,
ssh, systemd or notify-send, even one that takes tests/bin off the PATH.

The "real" programs here are stand-ins that only touch a file when run,
kept outside tests/bin and outside the temp dir a child is given, which is
where a real one would be. So nothing real can start even if the guard did
not work: the file would show it.
"""

import contextlib
import io
import os
import subprocess
import tempfile
from unittest import mock

from tests import guard
from tests.fleet import BIN, FakeFleet, FleetTest
from tests.test_show import COMMAND
from tests.test_viewer import ID, MAIN

NAMES = ("xdg-terminal-exec", "ssh", "systemctl", "loginctl", "notify-send", "my-term")


class GuardTest(FleetTest):
    def setUp(self):
        super().setUp()
        path = self.fleet.write("anvil", ".config/fleet/doctor/config.toml",
                                MAIN.format(fix="touch ~/marker", fix_class="needs_key",
                                            summary="no marker here"))
        path.chmod(0o600)
        self.elsewhere = self.fleet.root / "elsewhere"
        self.elsewhere.mkdir()
        self.ran = self.fleet.root / "ran"
        for name in NAMES:
            fake = self.elsewhere / name
            fake.write_text(f'#!/usr/bin/env bash\necho {name} >>"{self.ran}"\n')
            fake.chmod(0o755)
        self.tmp = self.fleet.root / "tmp"
        self.tmp.mkdir()

    def without_bin(self, **extra):
        """An env with tests/bin off the PATH and the stand-ins first, and a
        temp dir of its own, so the stand-ins are outside it."""
        path = [p for p in os.environ["PATH"].split(os.pathsep) if p != str(BIN)]
        return {**os.environ, "HOME": str(self.fleet.home("anvil")), "TMPDIR": str(self.tmp),
                "PATH": os.pathsep.join([str(self.elsewhere), *path]), **extra}

    def fleetdoctor(self, *argv, env, input=""):
        done = subprocess.run([str(COMMAND), *argv], input=input, capture_output=True,
                              text=True, env=env, timeout=60)
        return done.returncode, done.stdout, done.stderr

    def assertRefused(self, code, err, *names):
        self.assertEqual(code, 2, err)
        self.assertTrue(any(f"test guard: refusing to start {self.elsewhere / n}," in err
                            for n in names), err)
        self.assertFalse(self.ran.exists(), self.ran.read_text() if self.ran.exists() else "")

    def test_a_child_without_tests_bin_gets_no_window(self):
        normal = {**os.environ, "HOME": str(self.fleet.home("anvil"))}
        self.assertEqual(self.fleetdoctor("check", env=normal)[0], 1)
        code, out, err = self.fleetdoctor("fix", ID, env=self.without_bin(), input="y\n")
        self.assertRefused(code, err, "xdg-terminal-exec")
        self.assertFalse(self.fleet.path("crate", "marker").exists())

    def test_nor_ssh(self):
        code, _, err = self.fleetdoctor("check", env=self.without_bin())
        self.assertRefused(code, err, "ssh")

    def test_nor_systemd(self):
        code, _, err = self.fleetdoctor("timers", "status", env=self.without_bin())
        self.assertRefused(code, err, "loginctl", "systemctl")

    def test_nor_a_notification(self):
        normal = {**os.environ, "HOME": str(self.fleet.home("anvil"))}
        self.assertEqual(self.fleetdoctor("check", env=normal)[0], 1)
        self.fleet.write("bench", ".config/fleet/doctor/config.toml", 'main = "anvil"\n',
                         mode=0o600)
        self.fleet.copy_hosts("bench")
        self.fleet.link("anvil", ".local/bin/fleetdoctor", COMMAND)
        # The fake ssh only, so the viewer gets its news and comes to notify-send.
        ssh = self.tmp / "ssh-only"
        ssh.mkdir()
        (ssh / "ssh").symlink_to(BIN / "ssh")
        env = self.without_bin(HOME=str(self.fleet.home("bench")))
        env["PATH"] = f"{ssh}{os.pathsep}{env['PATH']}"
        code, _, err = self.fleetdoctor("news", "--notify", env=env)
        self.assertRefused(code, err, "notify-send")

    def test_in_this_process(self):
        # This process's temp dir holds the stand-ins, so it is moved for the test.
        env = self.without_bin(TERMINAL="my-term --hold")
        with mock.patch.object(tempfile, "tempdir", str(self.tmp)), \
                contextlib.redirect_stderr(io.StringIO()):
            for name in ("ssh", "systemctl", "loginctl", "notify-send", "xdg-terminal-exec",
                         "my-term"):
                with self.subTest(name=name):
                    with self.assertRaises(guard.Refused):
                        subprocess.run([name], env=env)
                    with self.assertRaises(guard.Refused):
                        subprocess.run([str(self.elsewhere / name), "-e", "true"], env=env)
        self.assertFalse(self.ran.exists())

    def test_the_fakes_still_start(self):
        # tests/bin's own, and fixtures in the temp dir, such as a test's
        # fake terminal.
        self.assertIsNone(guard.check([str(BIN / "ssh")]))
        self.assertIsNone(guard.check(["ssh"]))
        fake = self.fleet.write("anvil", "bin/xdg-terminal-exec", "", mode=0o755)
        self.assertIsNone(guard.check([str(fake)]))
        self.assertIsNone(guard.check(["git", "status"]))


class FakeFleetTest(FleetTest):
    """What the fake fleet keeps from the person running the tests, and what
    the fake ssh refuses that the real one would make dangerous."""

    def ssh(self, *args):
        return subprocess.run(["ssh", *args, "--", "bench", "echo", "reached"],
                              capture_output=True, text=True)

    def test_no_caller_git_or_ssh_variables(self):
        caller = {"GIT_SSH_COMMAND": "ssh -A", "GIT_DIR": "/elsewhere/.git",
                  "SSH_AUTH_SOCK": "/run/agent.sock", "SSH_ASKPASS": "/usr/bin/askpass",
                  "VISUAL": "/usr/bin/nvim"}
        with mock.patch.dict(os.environ, caller):
            with FakeFleet() as fleet:
                # Here, and on the far side of the fake ssh.
                far = subprocess.run(
                    ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ForwardAgent=no",
                     "--", "bench", "env"], capture_output=True, text=True, check=True)
                for env in (dict(os.environ),
                            dict(line.split("=", 1)
                                 for line in far.stdout.splitlines() if "=" in line)):
                    self.assertEqual([k for k in env if k.startswith(("GIT_", "SSH_"))],
                                     [])
                    self.assertEqual(env["EDITOR"], str(BIN / "editor"))
                    self.assertNotIn("VISUAL", env)
                self.assertEqual(fleet.calls("bench")[0][-1], "env")
            # Back as they were once the fleet is gone.
            self.assertEqual(os.environ["GIT_SSH_COMMAND"], "ssh -A")

    def test_the_editor_opens_nothing(self):
        done = subprocess.run([os.environ["EDITOR"], "x"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1)
        self.assertIn("a test reached a real editor", done.stderr)

    def test_its_own_calls_never_forward_the_agent_or_ask(self):
        for args in ((), ("-o", "BatchMode=yes"), ("-o", "ForwardAgent=no"),
                     ("-o", "ForwardAgent=yes", "-o", "BatchMode=yes")):
            with self.subTest(args=args):
                done = self.ssh("-T", *args)
                self.assertEqual(done.returncode, 255)
                self.assertIn("a -T call without -o ForwardAgent=no and -o BatchMode=yes",
                              done.stderr)
        self.assertEqual(self.ssh("-T", "-o", "ForwardAgent=no", "-o", "BatchMode=yes",
                                  "-o", "IdentityAgent=none").stdout, "reached\n")

    def test_the_users_own_calls_are_theirs(self):
        self.assertEqual(self.ssh("-t").stdout, "reached\n")
