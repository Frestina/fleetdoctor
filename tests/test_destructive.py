"""Destructive fixes and diff (ticket 014).

As in test_fix, the command tests run cli.main against fixture homes,
answering the prompts through stdin. A destructive fix asks only on a
terminal, so those answers come through Terminal, a stdin that says it is
one. The stow.replace and stow.adopt tests need the real stow.
"""

import hashlib
import io
import os
import shutil
import stat
import unittest
from unittest import mock

from fleetdoctor import config, diff, fix
from tests.fleet import fix_log
from tests.test_fix import STOW, FixTest
from tests.test_repo import GIT_ENV, git
from tests.test_stow import HOSTS

HERE = "~/.config/fleetdrop/hosts"
REL = ".config/fleetdrop/hosts"
OLD = "192.0.2.10 anvil\n192.0.2.11 bench-old\n192.0.2.12 crate\n"


class Terminal(io.StringIO):
    """Answers typed at a terminal. then runs after the first line is read."""

    def __init__(self, answers, then=None):
        super().__init__(answers)
        self.then = then

    def isatty(self):
        return True

    def readline(self, *args):
        line = super().readline(*args)
        if self.then is not None:
            self.then()
            self.then = None
        return line


class DestructiveTest(FixTest):
    def ask(self, *args, answers, then=None):
        """(exit code, stdout, stderr) of fleetdoctor fix, asked at a terminal."""
        with mock.patch("sys.stdin", Terminal(answers, then)):
            return self.main("fix", *args)

    def outcomes(self, out):
        return out.rpartition("/N] ")[2].splitlines()

    def asides(self, machine, rel="."):
        return [p for p in self.fleet.path(machine, rel).rglob(".fleetdoctor-*")]


@unittest.skipUnless(shutil.which("stow"), "stow is not installed")
class PlainCopyTest(DestructiveTest):
    """Scenario 4, fix: bench has a plain copy of the fleetdrop hosts file."""

    def setUp(self):
        super().setUp()
        self.plain = self.fleet.path("bench", REL)
        self.plain.unlink()
        self.plain.write_text(OLD)
        self.package = self.fleet.path("bench", f"dotfiles/fleetdrop/{REL}")
        self.id = f"stow:bench:{HERE}"
        self.main("check")

    def test_diff_shown_confirmed_replaced_and_rechecked_clean(self):
        calls = len(self.fleet.calls("bench"))
        code, out, err = self.ask(self.id, answers="1\n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("\n".join([
            f"--- {HERE} on bench",
            f"+++ ~/dotfiles/fleetdrop/{REL} on bench",
            "@@ -1,3 +1,3 @@",
            " 192.0.2.10 anvil",
            "-192.0.2.11 bench-old",
            "+192.0.2.11 bench",
            " 192.0.2.12 crate",
            f"stow.replace deletes {HERE}, and links fleetdrop in its place: the lines "
            "marked - go with it",
            f"stow.adopt moves {HERE} over fleetdrop's file in ~/dotfiles, and links "
            "it: the lines marked + go",
            f"  1) delete {HERE} and link fleetdrop in its place (stow.replace, "
            "destructive)",
            f"  2) move {HERE} into fleetdrop in ~/dotfiles, over the copy there, and "
            "link it (stow.adopt, destructive)",
            "fix with which? [1/2/N] ",
        ]), out)
        # The diff came first, before the question.
        self.assertLess(out.index("--- "), out.index("[1/2/N]"))
        self.assertEqual(self.outcomes(out), [f"fixed {self.id}"])

        self.assertTrue(self.plain.is_symlink())
        self.assertEqual(self.plain.resolve(), self.package.resolve())
        self.assertEqual(self.package.read_text(), HOSTS)
        self.assertEqual(self.asides("bench", ".config"), [])
        # The read for the diff, then the fix and its re-check.
        self.assertEqual(len(self.fleet.calls("bench")), calls + 2)
        found, machines = self.states()
        self.assertEqual(found, {self.id: "fixed"})
        self.assertEqual(machines["bench"], "clean")
        self.assertEqual(fix_log(self.state)[0][1:], ["bench", "stow.replace", HERE, "anvil",
                                             "fixed"])
        self.assertEqual(self.main("check")[0], 0)

    def test_a_fix_makes_a_missing_directory_real(self):
        for kind in ("stow.replace", "stow.adopt"):
            with self.subTest(kind=kind):
                self.fleet.write("bench", "dotfiles/fleetdrop/.local/share/fleetdrop/queue",
                                 "x\n")
                self.main("check")
                code, out, err = self.ask(self.id, "--use", kind, answers="y\n")
                self.assertEqual(self.outcomes(out)[0], f"fixed {self.id}", out + err)
                self.assertEqual(code, 0)
                for rel in (".local", ".local/share", ".local/share/fleetdrop"):
                    self.assertFalse(self.fleet.path("bench", rel).is_symlink(), rel)
                self.assertTrue(self.fleet.path("bench", ".local/share/fleetdrop/queue")
                                .is_symlink())
                self.assertTrue(self.plain.is_symlink())
                # Back to a plain copy and nothing under ~/.local for the next kind.
                self.plain.unlink()
                self.plain.write_text(OLD)
                self.package.write_text(HOSTS)
                shutil.rmtree(self.fleet.path("bench", ".local"))

    def test_an_empty_answer_leaves_it(self):
        calls = len(self.fleet.calls("bench"))
        for answers in ("\n", "", "y\n", "yes\n", "3\n", "n\n"):
            with self.subTest(answers=answers):
                code, out, _ = self.ask(self.id, answers=answers)
                self.assertEqual(code, 0)
                self.assertIn("[1/2/N] ", out)
                self.assertTrue(out.endswith("nothing fixed\n"))
        # Only the reads for the diffs.
        self.assertEqual(len(self.fleet.calls("bench")), calls + 6)
        self.assertFalse(self.plain.is_symlink())
        self.assertEqual(self.plain.read_text(), OLD)
        self.assertEqual(self.package.read_text(), HOSTS)
        self.assertEqual(fix_log(self.state), [])

    def test_no_terminal_leaves_it(self):
        calls = len(self.fleet.calls())
        for args in ([self.id], [self.id, "--use", "stow.adopt"]):
            with self.subTest(args=args):
                with mock.patch("sys.stdin", io.StringIO("1\ny\n")):
                    code, out, err = self.main("fix", *args)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(f"{self.id}: its fix is destructive, and there is no "
                              "terminal to ask on; nothing was run", err)
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertEqual(self.plain.read_text(), OLD)
        self.assertEqual(fix_log(self.state), [])

    def test_adopt_reports_the_dotfiles_change(self):
        code, out, err = self.ask(self.id, "--use", "stow.adopt", answers="y\n")
        self.assertEqual(code, 0, out + err)
        # Without the choice: only adopt is offered.
        self.assertIn(f"fix: move {HERE} into fleetdrop in ~/dotfiles, over the copy "
                      "there, and link it (stow.adopt, destructive)? [y/N] ", out)
        self.assertNotIn("1)", out)
        self.assertEqual(self.outcomes(out), [
            f"fixed {self.id}",
            f"  changed ~/dotfiles/fleetdrop/{REL} on bench, in the dotfiles:",
            f"  --- ~/dotfiles/fleetdrop/{REL} on bench, before",
            f"  +++ ~/dotfiles/fleetdrop/{REL} on bench, now",
            "  @@ -1,3 +1,3 @@",
            "   192.0.2.10 anvil",
            "  -192.0.2.11 bench",
            "  +192.0.2.11 bench-old",
            "   192.0.2.12 crate",
        ])
        self.assertTrue(self.plain.is_symlink())
        self.assertEqual(self.package.read_text(), OLD)
        self.assertEqual(self.asides("bench"), [])
        self.assertEqual(self.states()[0], {self.id: "fixed"})
        self.assertEqual(fix_log(self.state)[0][2], "stow.adopt")

    def test_adopt_takes_only_that_file(self):
        # stow --adopt would take the plain .bashrc into bash too.
        self.fleet.path("bench", ".bashrc").unlink()
        self.fleet.write("bench", ".bashrc", "mine\n")
        self.fleet.write("bench", "dotfiles/fleetdrop/.config/fleetdrop/peers", "p\n")
        self.main("check")
        code, out, err = self.ask(self.id, "--use", "stow.adopt", answers="y\n")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.fleet.path("bench", ".bashrc").read_text(), "mine\n")
        self.assertEqual(self.fleet.path("bench", "dotfiles/bash/.bashrc").read_text(),
                         "alias ll='ls -l'\n")
        self.assertTrue(self.fleet.path("bench", ".config/fleetdrop/peers").is_symlink())

    def test_use_with_a_kind_not_offered_changes_nothing(self):
        self.fleet.link("bench", ".config/old", "../dotfiles/gone/old")
        self.main("check")
        stale = "stow:bench:~/.config/old"
        calls = len(self.fleet.calls())
        for args, why in (
            ([self.id, "--use", "stow.link"],
             f"{self.id} offers no stow.link fix (it offers stow.replace, stow.adopt)"),
            ([self.id, stale, "--use", "stow.replace"],
             f"{stale} offers no stow.replace fix (it offers stow.remove-stale-link)"),
        ):
            with self.subTest(args=args):
                code, out, err = self.ask(*args, answers="y\ny\n")
                self.assertEqual((code, out), (2, ""))
                self.assertIn(why, err)
                self.assertIn("nothing was run", err)
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertEqual(self.plain.read_text(), OLD)
        self.assertTrue(self.fleet.path("bench", ".config/old").is_symlink())
        self.assertEqual(fix_log(self.state), [])

    def test_a_file_changed_since_it_was_shown_is_put_back(self):
        def edit():
            self.plain.write_text(OLD + "192.0.2.13 dock\n")
        code, out, _ = self.ask(self.id, answers="1\n", then=edit)
        self.assertEqual(code, 1)
        self.assertIn(f"failed {self.id}: exit 1: {HERE} has changed since it was "
                      f"shown; {HERE} was put back", out)
        self.assertEqual(self.plain.read_text(), OLD + "192.0.2.13 dock\n")
        self.assertEqual(self.asides("bench", ".config"), [])
        self.assertEqual(self.states()[0], {self.id: "failed"})

    def test_a_package_file_changed_since_it_was_shown_is_not_adopted_over(self):
        def edit():
            self.package.write_text(HOSTS + "192.0.2.13 dock\n")
        code, out, _ = self.ask(self.id, answers="2\n", then=edit)
        self.assertEqual(code, 1)
        self.assertIn("fleetdrop's own file has changed since it was shown", out)
        self.assertEqual(self.plain.read_text(), OLD)
        self.assertEqual(self.package.read_text(), HOSTS + "192.0.2.13 dock\n")

    def test_when_stow_fails_it_is_put_back(self):
        # Another file of the package in the way: stow links nothing.
        self.fleet.write("bench", "dotfiles/fleetdrop/.config/fleetdrop/peers", "p\n")
        self.fleet.write("bench", ".config/fleetdrop/peers", "mine\n")
        self.main("check")
        code, out, _ = self.ask(self.id, answers="1\n")
        self.assertEqual(code, 1)
        self.assertIn(f"failed {self.id}: exit 1: stow failed: ", out)
        self.assertIn(f"; {HERE} was put back", out)
        self.assertEqual(self.plain.read_text(), OLD)
        self.assertEqual(self.fleet.path("bench", ".config/fleetdrop/peers").read_text(),
                         "mine\n")
        self.assertEqual(self.asides("bench", ".config"), [])

    def test_a_stowrc_stops_it(self):
        self.fleet.write("bench", ".stowrc", "--adopt\n")
        code, out, _ = self.ask(self.id, answers="1\n")
        self.assertEqual(code, 1)
        self.assertIn("~/.stowrc may change what stow does", out)
        self.assertEqual(self.plain.read_text(), OLD)

    def test_the_diff_command(self):
        calls = len(self.fleet.calls("bench"))
        before = self.stored()
        code, out, err = self.main("diff", self.id)
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith(
            f"{self.id}\n  {HERE} is a plain file where fleetdrop's stow link should "
            f"be\n--- {HERE} on bench\n"))
        self.assertIn("-192.0.2.11 bench-old\n+192.0.2.11 bench\n", out)
        self.assertNotIn("[y/N]", out)
        self.assertEqual(len(self.fleet.calls("bench")), calls + 1)
        self.assertEqual(self.plain.read_text(), OLD)
        self.assertEqual(self.stored(), before)

        for fid, why in (("stow:bench:nothing", "is not a current finding"),):
            code, out, err = self.main("diff", fid)
            self.assertEqual((code, out), (2, ""))
            self.assertIn(why, err)

    def test_the_diff_of_a_file_that_changed_since_the_check(self):
        self.plain.write_text("edited\n")
        code, out, err = self.main("diff", self.id)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(f"cannot show what {self.id} would change: {HERE} on bench is no "
                      "longer what the check found; check again first", err)
        code, out, err = self.ask(self.id, answers="1\n")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("check again first; nothing was run", err)
        self.assertEqual(self.plain.read_text(), "edited\n")

    def test_a_directory_in_the_way(self):
        self.fleet.path("bench", ".config/starship.toml").unlink()
        self.fleet.write("bench", ".config/starship.toml/old", "x\n")
        self.main("check")
        fid = "stow:bench:~/.config/starship.toml"
        code, out, err = self.ask(fid, answers="y\n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("\n".join([
            "--- ~/.config/starship.toml on bench: a directory holding 1 thing",
            "    old (file, 2 bytes)",
            "+++ ~/dotfiles/starship/.config/starship.toml on bench: a file of 20 "
            "bytes, sha256 0fbf196b3612",
            "stow.replace deletes ~/.config/starship.toml, and links starship in its "
            "place: all it holds goes with it",
        ]), out)
        self.assertNotIn("stow.adopt", out)
        self.assertTrue(self.fleet.path("bench", ".config/starship.toml").is_symlink())

    def test_the_engine_never_runs_it_unshown(self):
        cfg = config.load(self.config)
        [finding] = [f for f in self.stored().findings if f.id == self.id]
        for diffs in (None, {self.id: {"FD_LOST": ""}}):
            with self.subTest(diffs=diffs):
                [o] = fix.apply(cfg, self.checks, [(finding, finding.fix)], diffs=diffs)
                self.assertFalse(o.fixed)
                self.assertIn("what it would change was not shown first", o.reason)
        self.assertEqual(self.plain.read_text(), OLD)


class FileCopyOverTest(DestructiveTest):
    PATH = ".config/app/hosts"

    def setUp(self):
        super().setUp()
        self.use(STOW + f'\n[[file]]\npath = "~/{self.PATH}"\n')
        for name in ("anvil", "crate"):
            self.fleet.write(name, self.PATH, HOSTS)
        self.mine = self.fleet.write("bench", self.PATH, OLD)
        self.id = f"file:bench:~/{self.PATH}"

    def test_a_copy_over_a_file_shows_the_diff_and_replaces_it(self):
        self.mine.chmod(0o640)
        self.fleet.path("anvil", self.PATH).chmod(0o600)
        self.main("check")
        calls = len(self.fleet.calls("bench"))
        code, out, err = self.ask(self.id, answers="y\n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("\n".join([
            f"--- ~/{self.PATH} on bench",
            f"+++ ~/{self.PATH} on anvil",
            "@@ -1,3 +1,3 @@",
            " 192.0.2.10 anvil",
            "-192.0.2.11 bench-old",
            "+192.0.2.11 bench",
            " 192.0.2.12 crate",
            "file.copy writes anvil's copy over it: the lines marked - go",
            f"fix: copy ~/{self.PATH} from anvil over the one here (file.copy, "
            "destructive)? [y/N] ",
        ]), out)
        self.assertEqual(self.mine.read_text(), HOSTS)
        self.assertFalse(self.mine.is_symlink())
        # Its own bits, less what the source lacks.
        self.assertEqual(stat.S_IMODE(self.mine.stat().st_mode), 0o600)
        self.assertEqual(os.listdir(self.mine.parent), ["hosts"])
        # Read for the diff, then the copy; anvil is read without ssh.
        self.assertEqual(len(self.fleet.calls("bench")), calls + 2)
        self.assertEqual(self.states()[0], {self.id: "fixed"})

    def test_it_keeps_its_own_bits(self):
        self.mine.chmod(0o750)
        self.main("check")
        self.assertEqual(self.ask(self.id, answers="y\n")[0], 0)
        self.assertEqual(stat.S_IMODE(self.mine.stat().st_mode), 0o750)

    def test_a_file_changed_since_it_was_shown_is_not_overwritten(self):
        self.main("check")

        def edit():
            self.mine.write_text("edited\n")
        code, out, _ = self.ask(self.id, answers="y\n", then=edit)
        self.assertEqual(code, 1)
        self.assertIn(f"~/{self.PATH} has changed since it was shown; not overwritten",
                      out)
        self.assertEqual(self.mine.read_text(), "edited\n")

    def test_an_empty_answer_leaves_it(self):
        self.main("check")
        code, out, _ = self.ask(self.id, answers="\n")
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("nothing fixed\n"))
        self.assertEqual(self.mine.read_text(), OLD)

    def test_a_link_with_other_content_has_no_fix(self):
        self.mine.unlink()
        self.fleet.write("bench", "elsewhere", OLD)
        self.fleet.link("bench", self.PATH, "../../elsewhere")
        self.main("check")
        code, _, err = self.ask(self.id, answers="y\n")
        self.assertEqual(code, 2)
        self.assertIn("has no fix", err)
        self.assertEqual(self.fleet.path("bench", "elsewhere").read_text(), OLD)

    def test_far_side_text_in_its_errors_is_escaped(self):
        # A clipboard write (OSC 52), a screen clear and a bidi override.
        hostile = "\x1b]52;c;cm0gLXJmIH4K\x07\x1b[2J\u202eevil"
        escaped = "\\x1b]52;c;cm0gLXJmIH4K\\x07\\x1b[2J\\u{202e}evil"
        self.main("check")
        # bench's base64 prints it on stderr, once the check is done.
        tools = self.fleet.root / "hostile"
        tools.mkdir()
        (tools / "base64").write_text(
            "#!/usr/bin/env bash\n"
            '[[ -e $HOME/.hostile ]] && { cat "$HOME/.hostile" >&2; exit 1; }\n'
            f'exec {shutil.which("base64")} "$@"\n')
        (tools / "base64").chmod(0o755)
        self.fleet.write("bench", ".hostile", hostile)
        with mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}):
            code, out, err = self.main("diff", self.id)
            self.assertEqual((code, out), (2, ""))
            self.assertEqual(err, f"fleetdoctor: cannot show what {self.id} would change: "
                             f"the read on bench is unknown: exit 1: {escaped}\n")
            code, out, err = self.ask(self.id, answers="y\n")
            self.assertEqual((code, out), (2, ""))
            self.assertIn(f"exit 1: {escaped}; nothing was run\n", err)
        self.assertEqual(self.mine.read_text(), OLD)

        # The ssh error line, when the machine cannot be reached.
        self.fleet.offline(hostile)
        code, out, err = self.main("diff", self.id)
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(err, f"fleetdoctor: cannot show what {self.id} would change: "
                         f"bench is unreachable: {escaped}\n")

    def test_the_diff_of_a_missing_file(self):
        self.mine.unlink()
        self.main("check")
        code, out, err = self.main("diff", self.id)
        self.assertEqual(code, 0, err)
        self.assertIn("\n".join([
            f"--- ~/{self.PATH} on bench, missing",
            f"+++ ~/{self.PATH} on anvil",
            "@@ -0,0 +1,3 @@",
            "+192.0.2.10 anvil",
        ]), out)
        self.assertTrue(out.endswith("file.copy creates it with anvil's copy\n"))
        self.assertFalse(self.mine.exists())


class UserFixTest(DestructiveTest):
    def setUp(self):
        super().setUp()
        self.use(STOW + """
[[check]]
name = "junk"
machines = ["bench"]
run = '[ -e ~/junk ] && printf "finding\\tjunk\\tleftover\\n" || echo ok'
fix = 'rm -f ~/junk'
fix_class = "destructive"
""")
        self.fleet.write("bench", "junk", "x\n")
        self.main("check")

    def test_the_snippet_is_shown_and_asked_about(self):
        code, out, err = self.ask("user.junk:bench:junk", answers="y\n")
        self.assertEqual(code, 0, out + err)
        self.assertIn("\n".join([
            "user.junk runs this on bench, with FD_SUBJECT set to junk:",
            "    rm -f ~/junk",
            "Fleet doctor cannot tell what it changes.",
            "fix: run the fix of check junk (user.junk, destructive)? [y/N] ",
        ]), out)
        self.assertFalse(self.fleet.path("bench", "junk").exists())

    def test_no_terminal_refuses(self):
        with mock.patch("sys.stdin", io.StringIO("y\n")):
            code, _, err = self.main("fix", "user.junk:bench:junk")
        self.assertEqual(code, 2)
        self.assertIn("no terminal to ask on", err)
        self.assertTrue(self.fleet.path("bench", "junk").exists())


class CommitsTest(DestructiveTest):
    """The diff of git fixes: the commits they would move."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, GIT_ENV))
        remote = self.fleet.root / "remote.git"
        git(self.fleet.root, "init", "-q", "--bare", "-b", "main", remote)
        repo = self.fleet.path("bench", "notes")
        git(self.fleet.root, "clone", "-q", remote, repo)
        for n in range(4):
            (repo / "a").write_text(f"{n}\n")
            git(repo, "add", "a")
            git(repo, "commit", "-q", "-m", f"note {n}")
            git(repo, "push", "-q", "origin", "main")
            if n == 0:
                git(self.fleet.root, "clone", "-q", remote, self.fleet.path("anvil", "notes"))
        (repo / "a").write_text("unpushed\n")
        git(repo, "commit", "-q", "-am", "not yet pushed")
        git(self.fleet.path("anvil", "notes"), "fetch", "-q")
        self.use(STOW + '\n[[repo]]\npath = "~/notes"\n')
        self.main("check")

    def test_push_and_pull(self):
        code, out, err = self.main("diff", "repo:bench:~/notes")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"git.push pushes 1 commit to origin/main:\n"
                              r"    [0-9a-f]{7} not yet pushed\n$")
        code, out, err = self.main("diff", "repo:anvil:~/notes")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"git.pull-ff brings 3 commits from origin/main, as anvil "
                              r"last fetched it:\n    [0-9a-f]{7} note 3\n    [0-9a-f]{7} note 2\n"
                              r"    [0-9a-f]{7} note 1\n$")


class CompareTest(unittest.TestCase):
    """diff.compare and diff.sides on their own."""

    def side(self, data):
        return diff.Side("file", "file:" + hashlib.sha256(data).hexdigest(),
                         data=data, size=len(data))

    def test_a_last_line_without_a_newline(self):
        self.assertEqual(diff.compare(self.side(b"a\nb"), self.side(b"a\nb\n"), "x", "y"),
                         ["--- x", "+++ y", "@@ -1,2 +1,2 @@", " a", "-b",
                          "\\ No newline at end of file", "+b"])

    def test_control_characters_are_written_out(self):
        got = diff.compare(self.side(b"\x1b[31mred\tx\r\n"), diff.NOTHING, "x", "y")
        self.assertEqual(got[-1], "-\\x1b[31mred\tx\\x0d")

    def test_binary_and_the_same_bytes(self):
        binary = self.side(b"\0\1\2")
        self.assertEqual(diff.compare(binary, self.side(b"t\n"), "x", "y")[0],
                         f"--- x: a binary file of 3 bytes, sha256 {binary.lost[5:17]}")
        self.assertEqual(diff.compare(binary, binary, "x", "y"),
                         ["x and y hold the same bytes"])

    def test_a_read_that_does_not_read_right(self):
        for lines in (["home\tis\tfile\tfile:" + "0" * 64, "home\tcontent\tAAAA"],
                      ["home\tis\tdir\tfile:" + "0" * 64],
                      ["home\tcontent\tAAAA"],
                      ["home\tis\tfile\tfile:" + "0" * 64]):
            with self.subTest(lines=lines), self.assertRaises(diff.Unavailable):
                diff.sides(lines)
