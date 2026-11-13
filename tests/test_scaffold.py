"""The command entry point, install.sh and tests/run (ticket 001)."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from fleetdoctor import __version__

ROOT = Path(__file__).resolve().parent.parent
COMMAND = ROOT / "bin" / "fleetdoctor"
INSTALL = ROOT / "install.sh"


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, **kwargs)


class TempHome(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.env = dict(os.environ, HOME=str(self.home))
        self.link = self.home / ".local" / "bin" / "fleetdoctor"


class CommandTest(TempHome):
    def test_version(self):
        result = run([COMMAND, "--version"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"fleetdoctor {__version__}\n")

    def test_help(self):
        result = run([COMMAND, "--help"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("usage: fleetdoctor", result.stdout)

    def test_found_through_a_symlink(self):
        link = self.home / "fleetdoctor"
        link.symlink_to(COMMAND)
        result = run([link, "--version"], cwd=self.home)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"fleetdoctor {__version__}\n")

    def test_old_python_gets_one_line(self):
        pretend = (
            "import runpy, sys\n"
            "sys.version_info = (3, 10, 12, 'final', 0)\n"
            f"runpy.run_path({str(COMMAND)!r}, run_name='__main__')\n"
        )
        result = run([sys.executable, "-c", pretend])
        # An error, never 1, which reads as drift.
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(
            result.stderr, "fleetdoctor: needs Python 3.11 or newer, this is 3.10\n"
        )


class InstallTest(TempHome):
    def install(self):
        return run([INSTALL], env=self.env)

    def test_links_and_runs_from_another_directory(self):
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.link.is_symlink())
        self.assertEqual(self.link.resolve(), COMMAND)

        result = run([self.link, "--version"], cwd=self.home, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f"fleetdoctor {__version__}\n")

    def test_running_again_is_harmless(self):
        self.assertEqual(self.install().returncode, 0)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already links", result.stdout)
        self.assertEqual(self.link.resolve(), COMMAND)

    def test_replaces_an_old_link(self):
        self.link.parent.mkdir(parents=True)
        elsewhere = self.home / "old-checkout" / "bin" / "fleetdoctor"
        self.link.symlink_to(elsewhere)
        result = self.install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"replaced link to {elsewhere}\n", result.stdout)
        self.assertEqual(self.link.resolve(), COMMAND)

    def test_refuses_to_replace_a_regular_file(self):
        self.link.parent.mkdir(parents=True)
        self.link.write_text("mine\n")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a link", result.stderr)
        self.assertFalse(self.link.is_symlink())
        self.assertEqual(self.link.read_text(), "mine\n")


class TestRunnerTest(unittest.TestCase):
    """tests/run on a throwaway tree, so it does not run this suite again."""

    def setUp(self):
        self.tree = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tree)
        (self.tree / "tests").mkdir()
        shutil.copy2(ROOT / "tests" / "run", self.tree / "tests" / "run")
        (self.tree / "tests" / "__init__.py").touch()
        (self.tree / "tests" / "test_ok.py").write_text(
            "import unittest\n\n"
            "class Ok(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        pass\n"
        )

    def run_tests(self):
        return run([self.tree / "tests" / "run"])

    def test_passes_on_good_scripts(self):
        (self.tree / "good.sh").write_text('#!/usr/bin/env bash\necho "hi"\n')
        result = self.run_tests()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fails_on_a_syntax_error(self):
        (self.tree / "deep").mkdir()
        (self.tree / "deep" / "bad.sh").write_text("#!/usr/bin/env bash\nif then\n")
        result = self.run_tests()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bad.sh", result.stderr)

    def test_fails_on_a_failing_test(self):
        (self.tree / "tests" / "test_fail.py").write_text(
            "import unittest\n\n"
            "class Fail(unittest.TestCase):\n"
            "    def test_fail(self):\n"
            "        self.fail('on purpose')\n"
        )
        result = self.run_tests()
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
