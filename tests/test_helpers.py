"""One copy of the far side's shared logic (ticket 041): sh/helpers.sh.

Every far-side script (checks/*/*.sh: collectors, fixes and the reads behind
diffs) gets helpers.sh once, from collect.prepared, and takes $HOME, the ~
expansion and what is in the stow dir from it, so a fix acts on the stow
dir its check saw.

The five copies of the stow roots differed in one way: the two collectors
left out a package directory that resolves inside a root already listed,
and the three fixes did not. That changes no answer of owned(), since such
a root adds no path the other does not hold; RootsTest and NestedPackageTest
show it.

Ticket 046 added two more: fd_found, how a collector reads find's paths and
exit code, and fd_follow, what counts as "leads to nothing", which the bin
check and its fix must read alike. The copies of fd_follow agreed. Those of
fd_found differed only in that the bin collector added "cannot list
~/.local/bin" after find's own error; find's error, which says why, is now
the reason, as in the stow check.
"""

import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from fleetdoctor import collect, config
from fleetdoctor.checks import Check
from fleetdoctor.checks import bin as bin_check
from fleetdoctor.checks import stow as stow_check
from fleetdoctor.findings import Finding, Fix
from tests.test_fix import FixTest

ROOT = Path(collect.__file__).resolve().parent
HELPERS = ROOT / "sh" / "helpers.sh"
FAR_SIDE = sorted((ROOT / "checks").glob("*/*.sh"))
# What a script would hold were it keeping its own copy.
COPIES = {
    "the HOME check": re.compile(r"HOME is not an absolute path"),
    "the ~ expansion": re.compile(r'#"~/"'),
    "the stow roots": re.compile(r"\broots\+?=\("),
    "owned()": re.compile(r'(?<!fd_)\b(owned|stow_hop)(\(\)| "?\$)'),
    "seen, lines or expand": re.compile(r"^(seen|lines|expand)\(\)", re.M),
    "found(): find's exit code after its paths": re.compile(r"printf '!%d"),
    "follow(): what leads to nothing": re.compile(r"Too many levels of symbolic links"),
}


class NoCopiesTest(unittest.TestCase):
    def test_every_far_side_script_takes_home_from_helpers(self):
        self.assertEqual(len(FAR_SIDE), 16)
        for path in FAR_SIDE:
            with self.subTest(path.relative_to(ROOT)):
                self.assertRegex(path.read_text(), r"(?m)^fd_home$")

    def test_no_far_side_script_holds_a_copy_of_its_own(self):
        for path in FAR_SIDE:
            text = path.read_text()
            for what, pattern in COPIES.items():
                with self.subTest(path.relative_to(ROOT), copy=what):
                    self.assertIsNone(pattern.search(text))

    def test_helpers_holds_each_once(self):
        text = HELPERS.read_text()
        for name in ("fd_home", "fd_expand", "fd_seen", "fd_lines", "fd_stow_roots",
                     "fd_owned", "fd_stow_hop", "fd_found", "fd_follow"):
            with self.subTest(name):
                self.assertEqual(text.count(f"\n{name}() {{\n"), 1)

    def test_no_readlink_ends_a_collector_without_a_word(self):
        """GNU readlink says nothing when it fails (ticket 056)."""
        silent = re.compile(r"readlink[^\n]*\|\|\s*exit\b")
        for path in [HELPERS, *(p for p in FAR_SIDE if p.name == "collect.sh")]:
            with self.subTest(path.relative_to(ROOT)):
                self.assertIsNone(silent.search(path.read_text()))


class FailTest(unittest.TestCase):
    """fd_fail, run in bash: one line, the path quoted, $HOME written ~."""

    def fail(self, path, home="/home/x"):
        done = helpers('home=$2; fd_fail "cannot resolve" "$1"; echo "went on"', path, home)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        return done.stderr

    def test_paths_in_home_and_elsewhere(self):
        self.assertEqual(self.fail("/home/x"), "cannot resolve ~\n")
        self.assertEqual(self.fail("/home/x/dotfiles/my vim"),
                         "cannot resolve ~/dotfiles/my\\ vim\n")
        self.assertEqual(self.fail("/home/xy/a"), "cannot resolve /home/xy/a\n")
        self.assertEqual(self.fail("/srv/a'b", home=""), "cannot resolve /srv/a\\'b\n")

    def test_a_newline_stays_on_the_one_line(self):
        self.assertEqual(self.fail("/home/x/a\nb"), "cannot resolve ~/$'a\\nb'\n")


class OnceTest(FixTest):
    """A stow and a bin fix script carry helpers.sh once."""

    def test_helpers_once_in_each_fix_script(self):
        cfg = config.load(self.config)
        stale = Finding("stow", "bench", "~/.bashrc", "s", {},
                        fix=Fix("stow.remove-stale-link", "normal", "remove it"))
        dangling = Finding("bin", "bench", "~/.local/bin/gone", "s", {"target": "/x"},
                           fix=Fix("bin.remove-dangling-link", "normal", "remove it"))
        for module, finding in ((stow_check, stale), (bin_check, dangling)):
            with self.subTest(finding.fix.kind):
                step = module.fix(finding, finding.fix, cfg)
                code = collect.prepared(Check("fix", step.code, step.variables))
                self.assertEqual(code.count("\nfd_need() {\n"), 1)
                self.assertEqual(code.count("\nfd_home() {\n"), 1)


class RootsTest(unittest.TestCase):
    """fd_stow_roots and fd_owned, run in bash on a throwaway stow dir."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.top / "dotfiles/a/sub").mkdir(parents=True)
        (self.top / "elsewhere/sub").mkdir(parents=True)
        (self.top / "outside").mkdir()
        links = {"b": "a/sub", "c": "../elsewhere", "d": "../elsewhere/sub"}
        for name, target in links.items():
            os.symlink(target, self.top / "dotfiles" / name)

    def owned(self, *paths):
        script = (f"{HELPERS.read_text()}\nset -u\nhome={self.top}/home\n"
                  'fd_stow_roots "$1"; shift\n'
                  'printf "root %s\\n" "${fd_roots[@]}"\n'
                  'for p; do fd_owned "$p" && echo "yes $p" || echo "no $p"; done\n')
        done = subprocess.run(["bash", "-c", script, "bash", str(self.top / "dotfiles"),
                               *map(str, paths)], capture_output=True, text=True, check=True)
        return done.stdout.splitlines()

    def test_a_package_inside_a_root_adds_none_and_owns_the_same(self):
        t = self.top
        self.assertEqual(self.owned(
            t / "dotfiles", t / "dotfiles/a/sub/x", t / "elsewhere/sub/x", t / "elsewhere",
            t / "outside/x", t / "dotfilesx", t / "elsewhere-not"), [
            f"root {t}/dotfiles",
            f"root {t}/elsewhere",  # c; not b (in dotfiles) nor d (in elsewhere)
            f"yes {t}/dotfiles",
            f"yes {t}/dotfiles/a/sub/x",
            f"yes {t}/elsewhere/sub/x",
            f"yes {t}/elsewhere",
            f"no {t}/outside/x",
            f"no {t}/dotfilesx",
            f"no {t}/elsewhere-not",
        ])

    def test_owned_is_false_before_any_roots(self):
        script = f'{HELPERS.read_text()}\nset -u\nfd_owned / && echo yes || echo no\n'
        done = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              check=True)
        self.assertEqual(done.stdout, "no\n")


class NestedPackageTest(FixTest):
    """A package directory that links into another package: the stale link
    through it that the check reports is the one its fix removes."""

    def setUp(self):
        super().setUp()
        os.symlink("bash", self.fleet.path("bench", "dotfiles/extra"))
        self.fleet.link("bench", ".extrarc", "dotfiles/extra/.extrarc")

    def test_its_fix_removes_the_stale_link_its_check_reported(self):
        self.main("check")
        found = {f.id: f for f in self.stored().findings}
        stale = found.get("stow:bench:~/.extrarc")
        self.assertIsNotNone(stale, sorted(found))
        self.assertEqual(stale.fix.kind, "stow.remove-stale-link")
        code, out, err = self.fix(stale.id)
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"fixed {stale.id}", out)
        self.assertFalse(os.path.lexists(self.fleet.path("bench", ".extrarc")))


def helpers(body, *args):
    """Runs the body in bash after helpers.sh, with the args as $1 and on."""
    return subprocess.run(["bash", "-c", f"{HELPERS.read_text()}\nset -u\n{body}", "bash",
                           *map(str, args)], capture_output=True, text=True)


class FollowTest(unittest.TestCase):
    """fd_follow, run in bash: the answers the bin check's tests expect."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.top / "plain").write_text("x")
        (self.top / "dir").mkdir()
        (self.top / "locked/inner").mkdir(parents=True)
        links = {"gone": "nowhere", "self": "self", "ping": "pong", "pong": "ping",
                 "under": "plain/under", "hidden": "locked/inner/tool",
                 "file": "plain", "todir": "dir"}
        for name, target in links.items():
            os.symlink(target, self.top / name)

    def follow(self, name):
        done = helpers('fd_follow "$1"; printf "%s|%s" "$fd_state" "$fd_why"',
                       self.top / name)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def test_a_dangling_link_a_loop_and_a_target_behind_a_file_lead_to_nothing(self):
        for name in ("gone", "self", "ping", "under"):
            with self.subTest(name):
                self.assertEqual(self.follow(name), "nothing|")

    def test_a_link_to_a_file_or_a_directory_resolves(self):
        for name in ("file", "todir", "plain", "dir"):
            with self.subTest(name):
                self.assertEqual(self.follow(name), "resolves|")

    @unittest.skipIf(os.geteuid() == 0, "root enters every directory")
    def test_a_directory_that_cannot_be_searched_is_unseen(self):
        locked = self.top / "locked"
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        self.assertEqual(self.follow("hidden"), "unseen|Permission denied")


class FoundTest(unittest.TestCase):
    """fd_found, run in bash."""

    def setUp(self):
        self.top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_every_path_whatever_its_name(self):
        odd = "a\tb\nc\\d"
        for name in (odd, "!0", "plain"):
            (self.top / name).write_text("x")
        done = helpers('fd_found got "$1" -mindepth 1; printf "%s\\0" "${got[@]}"',
                       self.top)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(done.stdout.split("\0")[:-1]),
                         sorted(str(self.top / n) for n in (odd, "!0", "plain")))

    def test_nothing_found_is_an_empty_array(self):
        done = helpers('fd_found got "$1" -mindepth 1; echo "${#got[@]}"', self.top)
        self.assertEqual((done.returncode, done.stdout), (0, "0\n"))

    @unittest.skipIf(os.geteuid() == 0, "root reads every directory")
    def test_a_find_that_fails_ends_the_script_with_its_code_and_error(self):
        locked = self.top / "locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)
        done = helpers('fd_found got "$1"; echo "went on"', self.top)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout, "")
        self.assertRegex(done.stderr.splitlines()[-1], r"^find: .*locked.*Permission denied$")


class SentWithoutCommentsTest(unittest.TestCase):
    """What is sent is helpers.sh without its whole-line comments, which
    leaves room for a file.copy of 64 KiB; bash reads the same functions."""

    def defined(self, text):
        done = subprocess.run(["bash", "-c", f"{text}\ndeclare -f"], capture_output=True,
                              text=True, check=True)
        return done.stdout

    def test_bash_reads_the_same_functions(self):
        sent = collect._helpers()
        self.assertNotRegex(sent, r"(?m)^\s*#")
        self.assertLess(len(sent), len(HELPERS.read_text()))
        self.assertEqual(self.defined(sent), self.defined(HELPERS.read_text()))
