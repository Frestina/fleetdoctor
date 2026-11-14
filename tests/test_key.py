"""Needs-key fixes (ticket 015).

As in test_fix, the command tests run cli.main against fixture homes. A
needs-key fix runs in front of the user: inline when stdin is a terminal
(Terminal, from test_destructive), else in a new window, here a fake
terminal on the PATH that runs what it is given. What runs inline writes to
the real stdout and stderr, so the tests catch those (Screen).

The remote is a bare repo in the fleet's root. A machine whose clone fetches
it as forge.example:<path> reaches it through ssh, so pulling there needs the
key; git's ssh is a shim (GIT_SSH_COMMAND) that runs git's command here.
"""

import base64
import contextlib
import io
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import config, fix, key, locks
from fleetdoctor.checks import for_config
from fleetdoctor.config import Machine
from fleetdoctor.fix import Step
from tests.fleet import BIN, fix_log
from tests.test_destructive import Terminal
from tests.test_repo import GIT_ENV, git
from tests.test_show import CommandTest

CONFIG = """\
[[repo]]
path = "~/dotfiles"
"""
PULL = "repo:crate:~/dotfiles"


@contextlib.contextmanager
def screen():
    """What commands run inline write to the terminal, fds 1 and 2: a list
    holding that text once the block ends."""
    got = []
    with tempfile.TemporaryFile() as f:
        saved = os.dup(1), os.dup(2)
        os.dup2(f.fileno(), 1)
        os.dup2(f.fileno(), 2)
        try:
            yield got
        finally:
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            for fd in saved:
                os.close(fd)
            f.seek(0)
            got.append(f.read().decode())


class KeyTest(CommandTest):
    names = ("anvil", "bench", "crate")
    config_text = CONFIG

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.dict(os.environ, GIT_ENV))
        root = self.fleet.root
        self.remote = root / "remote.git"
        git(root, "init", "-q", "--bare", "-b", "main", self.remote)
        seed = root / "seed"
        git(root, "clone", "-q", self.remote, seed)
        (seed / ".bashrc").write_text("alias ll='ls -l'\n")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "first")
        git(seed, "push", "-q", "origin", "main")
        for name in self.names:
            git(root, "clone", "-q", self.remote, self.repo(name))
        shim = root / "git-ssh"
        shim.write_text('#!/usr/bin/env bash\n# git\'s ssh: runs its command here.\n'
                        'exec bash -c "${*: -1}"\n')
        shim.chmod(0o755)
        self.enterContext(mock.patch.dict(os.environ, {
            "GIT_SSH_COMMAND": str(shim), "GIT_SSH_VARIANT": "simple"}))
        self.use(self.config_text)

    def use(self, text):
        self.config = self.write_config(text=text)
        self.checks[:] = for_config(config.load(self.config))

    def repo(self, machine):
        return self.fleet.path(machine, "dotfiles")

    def git(self, machine, *args):
        return git(self.repo(machine), *args)

    def over_ssh(self, machine):
        """Make machine's clone reach the remote through ssh."""
        self.git(machine, "remote", "set-url", "origin", f"forge.example:{self.remote}")

    def commit(self, machine, n=1, push=False):
        for _ in range(n):
            with (self.repo(machine) / "log").open("a") as out:
                out.write(f"{machine}\n")
            self.git(machine, "add", "log")
            self.git(machine, "commit", "-q", "-m", f"on {machine}")
        if push:
            self.git(machine, "push", "-q")

    def calls(self, machine):
        """machine's calls: those in front of the user (ssh -t), and Fleet
        doctor's own. The fake ssh's records are not in the order made."""
        calls = self.fleet.calls(machine)
        return [c for c in calls if c[0] == "-t"], [c for c in calls if c[0] != "-t"]

    def head(self, machine):
        return self.git(machine, "rev-parse", "HEAD")

    def fix(self, *ids, stdin):
        """(exit code, stdout, stderr, what ran inline wrote) of fleetdoctor fix."""
        with mock.patch("sys.stdin", stdin), screen() as shown:
            code, out, err = self.main("fix", *ids)
        return code, out, err, shown[0]

    def states(self):
        _, data = self.json()
        return {f["id"]: f["state"] for f in data["findings"]}


class BehindTest(KeyTest):
    """Scenario 1, with bench as xps and crate as desktop: crate is two commits
    behind bench, and pulling needs the key."""

    def setUp(self):
        super().setUp()
        self.commit("bench", 2, push=True)
        self.git("anvil", "pull", "-q")
        self.over_ssh("crate")
        self.before = self.head("crate")

    def test_the_pull_waits_and_runs_only_when_started(self):
        code, out, _ = self.main("check")
        self.assertEqual(code, 1)
        self.assertIn(f"  {PULL}\n    ~/dotfiles is 2 commits behind anvil, bench here\n"
                      "    fix: pull origin/main into main, fast-forward only "
                      "(git.pull-ff, needs key, waiting for you)\n", out)
        _, data = self.json()
        [f] = data["findings"]
        self.assertEqual(f["fix"]["class"], "needs_key")
        self.assertFalse(f["fix"]["approved"])
        # Checking again pulls nothing: it waits for the user.
        self.main("check")
        self.assertEqual(self.head("crate"), self.before)

        _, own = self.calls("crate")
        code, out, err, screen = self.fix(PULL, stdin=Terminal("y\n"))
        self.assertEqual(code, 0, out + err + screen)
        self.assertIn(f"{PULL}: git.pull-ff runs on crate through your own ssh, "
                      "so your key can be asked for\n", out)
        self.assertIn("Fast-forward", screen)
        self.assertTrue(out.endswith(f"fixed {PULL}\n"), out)
        self.assertEqual(self.head("crate"), self.head("bench"))

        # The pull in front of the user, and Fleet doctor's own re-check.
        [pull], after = self.calls("crate")
        self.assertEqual(pull[:3], ["-t", "--", "crate"])
        self.assertEqual(len(pull), 4)
        self.assertEqual(len(after), len(own) + 1)
        self.assertTrue(all("BatchMode=yes" in c for c in after))
        self.assertEqual(self.states(), {PULL: "fixed"})
        self.assertNotIn("waiting for you", self.main("--all")[1])
        [line] = fix_log(self.state)
        self.assertEqual(line[1:4] + line[5:], ["crate", "git.pull-ff", "~/dotfiles",
                                                 "fixed"])

    def test_it_adds_no_ssh_options_of_its_own(self):
        self.use('ssh_options = "-o IdentityAgent=none"\n\n' + CONFIG)
        self.main("check")
        self.fix(PULL, stdin=Terminal("y\n"))
        [pull], own = self.calls("crate")
        self.assertEqual(pull[:3], ["-t", "--", "crate"])
        self.assertNotIn("IdentityAgent=none", pull)
        self.assertTrue(own and all("IdentityAgent=none" in c for c in own))

    def test_an_empty_answer_runs_nothing(self):
        self.main("check")
        calls = len(self.fleet.calls("crate"))
        code, out, _, _ = self.fix(PULL, stdin=Terminal("\n"))
        self.assertEqual(code, 0)
        self.assertTrue(out.endswith("[y/N] nothing fixed\n"), out)
        self.assertEqual(len(self.fleet.calls("crate")), calls)
        self.assertEqual(self.head("crate"), self.before)

    def test_a_repo_moved_since_the_check_is_not_pulled(self):
        self.main("check")
        self.commit("crate")
        moved = self.head("crate")
        code, out, _, screen = self.fix(PULL, stdin=Terminal("y\n"))
        self.assertEqual(code, 1)
        self.assertIn("no longer on main at", screen)
        self.assertIn(f"failed {PULL}: it exited 1", out)
        self.assertEqual(self.head("crate"), moved)
        self.assertEqual(self.states()[PULL], "failed")

    def test_through_fleet_doctors_own_calls_it_fails(self):
        self.main("check")
        calls = len(self.fleet.calls())
        [finding] = self.stored().findings
        cfg = config.load(self.config)
        [o] = fix.apply(cfg, self.checks, [(finding, finding.fix)])
        self.assertFalse(o.fixed)
        self.assertIn("needs your key, which Fleet doctor's own calls never carry",
                      o.reason)
        self.assertEqual(len(self.fleet.calls()), calls)
        self.assertEqual(self.head("crate"), self.before)
        self.assertEqual(self.states(), {PULL: "failed"})
        self.assertEqual(fix_log(self.state)[0][-1], f"failed: {o.reason}")


class WindowTest(KeyTest):
    """Without a terminal, it runs in a new window."""

    def setUp(self):
        super().setUp()
        self.commit("bench", 2, push=True)
        self.git("anvil", "pull", "-q")
        self.over_ssh("crate")
        self.main("check")
        self.bin = self.fleet.root / "bin"
        self.bin.mkdir()
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}))
        self.opened = self.fleet.root / "opened"

    def terminal(self, name, body='exec "$@"'):
        """A fake terminal: records its arguments, then runs body."""
        path = self.bin / name
        path.write_text(f'#!/usr/bin/env bash\nprintf "%s\\0" "$@" >{shlex.quote(str(self.opened))}\n'
                        f"{body}\n")
        path.chmod(0o755)
        return path

    def args(self):
        return self.opened.read_bytes().decode().split("\0")[:-1]

    def no_xdg(self):
        which = shutil.which
        return mock.patch("fleetdoctor.key.shutil.which", lambda name, *a, **k: (
            None if name == "xdg-terminal-exec" else which(name, *a, **k)))

    def test_xdg_terminal_exec(self):
        self.terminal("xdg-terminal-exec")
        code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("opened a terminal window for it (xdg-terminal-exec)", out)
        args = self.args()
        self.assertEqual(args[:2], ["bash", "-c"])
        # No then after a pull: the window runs only the command.
        self.assertEqual(args[5:10], ["", "ssh", "-t", "--", "crate"])
        self.assertEqual(self.head("crate"), self.head("bench"))
        self.assertEqual(self.states(), {PULL: "fixed"})

    def test_terminal_when_there_is_no_xdg_terminal_exec(self):
        term = self.terminal("my-term", body='[[ $1 == -e ]] && shift && exec "$@"')
        with self.no_xdg(), mock.patch.dict(os.environ, {"TERMINAL": str(term)}):
            code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.args()[:3], ["-e", "bash", "-c"])

    def test_a_window_closed_before_it_finished(self):
        self.terminal("xdg-terminal-exec", body="exit 0")
        code, out, _, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 1)
        self.assertIn(f"failed {PULL}: the terminal window closed before it finished "
                      "(xdg-terminal-exec exited 0)", out)
        self.assertEqual(self.states(), {PULL: "failed"})

    def test_no_terminal_at_all_runs_nothing(self):
        calls = len(self.fleet.calls())
        with self.no_xdg(), mock.patch.dict(os.environ, {"TERMINAL": ""}):
            code, _, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 2)
        self.assertIn("no terminal to run it in", err)
        self.assertEqual(len(self.fleet.calls()), calls)

    # A launcher that hands the window on and returns at once (ticket 043).

    EARLY = '"$@" >/dev/null 2>&1 &\nexit 0'

    def slow_ssh(self, exit_with=None):
        """An ssh in front of the fake one. The command in the window (ssh -t)
        notes start, starts a second taker of crate's lock, which notes took
        once it has it, waits a little, runs (or exits exit_with) and notes
        end. Fleet doctor's own calls note call. Returns the notes' path."""
        q = shlex.quote
        notes = self.fleet.root / "notes"
        lock = self.state / "locks" / "crate.lock"
        real = q(str(BIN / "ssh"))
        taker = ("import fcntl, sys; f = open(sys.argv[1], 'a'); "
                 "fcntl.flock(f, fcntl.LOCK_EX); open(sys.argv[2], 'a').write('took\\n')")
        run = f'{real} "$@"; rc=$?' if exit_with is None else f"rc={exit_with}"
        (self.bin / "ssh").write_text(
            "#!/usr/bin/env bash\n"
            f"notes={q(str(notes))}\n"
            "if [[ $1 == -t ]]; then\n"
            '  echo start >>"$notes"\n'
            f'  {q(sys.executable)} -c {q(taker)} {q(str(lock))} "$notes" &\n'
            "  sleep 2\n"
            f"  {run}\n"
            '  echo end >>"$notes"\n'
            '  exit "$rc"\n'
            "fi\n"
            'echo call >>"$notes"\n'
            f'exec {real} "$@"\n')
        (self.bin / "ssh").chmod(0o755)
        return notes

    def took(self, notes):
        """The notes, once the second taker got the lock."""
        deadline = time.monotonic() + 10
        while "took" not in notes.read_text().split() and time.monotonic() < deadline:
            time.sleep(0.05)
        return notes.read_text().split()

    def test_a_launcher_that_returns_at_once_is_waited_for(self):
        self.terminal("xdg-terminal-exec", body=self.EARLY)
        notes = self.slow_ssh(exit_with=3)
        code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 1, out + err)
        self.assertEqual(out.count("waiting for the window to finish\n"), 1, out)
        # The window's exit code, not the launcher's.
        self.assertIn(f"failed {PULL}: it exited 3", out)
        # The re-check ran once the command had ended, and the lock was
        # held all along: the second taker got it only after the re-check.
        self.assertEqual(self.took(notes), ["start", "end", "call", "took"])
        self.assertEqual(self.states(), {PULL: "failed"})

    def test_a_launcher_that_returns_at_once_and_a_command_that_works(self):
        self.terminal("xdg-terminal-exec", body=self.EARLY)
        notes = self.slow_ssh()
        code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertIn(f"fixed {PULL}", out)
        self.assertEqual(self.head("crate"), self.head("bench"))
        self.assertEqual(self.took(notes), ["start", "end", "call", "took"])
        self.assertEqual(self.states(), {PULL: "fixed"})

    def scratch_here(self):
        """Puts key's scratch directories in the fleet's root, and returns
        where."""
        tmp = self.fleet.root / "tmp"
        tmp.mkdir()
        self.enterContext(mock.patch.object(key, "_scratch_parent", lambda: tmp))
        return tmp

    def test_a_window_that_never_writes_is_failed_at_the_limit(self):
        tmp = self.scratch_here()
        # Its script started ($5 is the status file) and never got further.
        self.terminal("xdg-terminal-exec", body=': >"$5.started"\nexit 0')
        lock = self.state / "locks" / "crate.lock"
        free = []

        def looking(seconds):
            # Each look at the status file while it waits: is the lock held?
            with locks.held(lock, wait=0) as got:
                free.append(got)
            time.sleep(seconds)
        clock = types.SimpleNamespace(monotonic=time.monotonic, time=time.time, sleep=looking)
        start = time.monotonic()
        with mock.patch.object(key, "_WINDOW_LIMIT", 1.5), mock.patch.object(key, "_POLL", 0.2), \
                mock.patch.object(key, "time", clock):
            code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertGreaterEqual(time.monotonic() - start, 1.5)
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"failed {PULL}: no exit code from the window", out)
        self.assertEqual(self.states(), {PULL: "failed"})
        # Held while it waited, released after.
        self.assertTrue(free)
        self.assertNotIn(True, free)
        with locks.held(lock, wait=0) as got:
            self.assertTrue(got)
        # What the window writes into stays for it.
        [left] = tmp.iterdir()
        self.assertTrue((left / "status.started").exists())
        self.assertTrue((left / key._OPEN).exists())

    def test_a_status_file_written_half_way_is_never_read(self):
        # The codes as far as written, beside the status file, never renamed in.
        self.scratch_here()
        self.terminal("xdg-terminal-exec",
                      body=': >"$5.started"\nprintf "0 " >"$5.part"\nexit 0')
        with mock.patch.object(key, "_WINDOW_LIMIT", 1), mock.patch.object(key, "_POLL", 0.1):
            code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"failed {PULL}: no exit code from the window", out)

    def ran_marker(self):
        """An ssh in front of the fake one whose command in the window (ssh
        -t) only leaves a marker, a second on. Returns the marker's path."""
        ran = self.fleet.root / "ran"
        (self.bin / "ssh").write_text(
            '#!/usr/bin/env bash\n[[ $1 == -t ]] || exec '
            f'{shlex.quote(str(BIN / "ssh"))} "$@"\nsleep 1\n: >{shlex.quote(str(ran))}\n')
        (self.bin / "ssh").chmod(0o755)
        return ran

    def test_a_window_that_starts_after_the_grace_runs_nothing(self):
        said = self.fleet.root / "window-said"
        self.terminal("xdg-terminal-exec",
                      body=f'(sleep 1; "$@") >{shlex.quote(str(said))} 2>&1 &\nexit 0')
        ran = self.ran_marker()
        lock = self.state / "locks" / "crate.lock"
        with mock.patch.object(key, "_WINDOW_START", 0.2), mock.patch.object(key, "_POLL", 0.05):
            code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"failed {PULL}: the terminal window closed before it finished "
                      "(xdg-terminal-exec exited 0)", out)
        self.assertEqual(self.states(), {PULL: "failed"})
        with locks.held(lock, wait=0) as got:
            self.assertTrue(got)
        # The window starts now, with Fleet doctor gone.
        deadline = time.monotonic() + 10
        while "nothing was run" not in (said.read_text() if said.exists() else ""):
            self.assertLess(time.monotonic(), deadline, "the window said nothing")
            time.sleep(0.05)
        self.assertIn("Fleet doctor stopped waiting for this window; nothing was run.",
                      said.read_text())
        self.assertFalse(ran.exists())

    def test_a_window_that_starts_as_the_grace_ends_is_waited_for(self):
        # The window claims its start just before Fleet doctor would: the
        # grace ends with the window started, though not seen to.
        self.terminal("xdg-terminal-exec", body=self.EARLY)
        ran = self.ran_marker()
        until = key._until
        calls = []

        def grace_lost(done, deadline):
            calls.append(deadline)
            if len(calls) == 1:
                self.assertTrue(until(done, time.monotonic() + 10))
                return False
            return until(done, deadline)
        with mock.patch.object(key, "_until", grace_lost):
            code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 1, out + err)  # the marker pulls nothing
        self.assertIn("waiting for the window to finish\n", out)
        # Its exit code was read: 0, and the re-check decided.
        self.assertIn(f"failed {PULL}: the re-check still finds it", out)
        self.assertTrue(ran.exists())
        self.assertEqual(len(calls), 2)

    def test_a_window_closed_while_the_command_runs_is_failed_at_once(self):
        # The command in the window hangs up its window's shell, as closing
        # the window would, and ends as ssh would on the hangup.
        self.terminal("xdg-terminal-exec", body=self.EARLY)
        (self.bin / "ssh").write_text(
            '#!/usr/bin/env bash\n[[ $1 == -t ]] || exec '
            f'{shlex.quote(str(BIN / "ssh"))} "$@"\nkill -HUP "$PPID"\nexit 129\n')
        (self.bin / "ssh").chmod(0o755)
        start = time.monotonic()
        code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertLess(time.monotonic() - start, 30)
        self.assertEqual(code, 1, out + err)
        self.assertIn(f"failed {PULL}: the terminal window closed before it finished "
                      "(xdg-terminal-exec exited 0)", out)


class WindowScriptTest(unittest.TestCase):
    """key._WINDOW, run here as a terminal would run it."""

    def run_window(self, tmp, *argv):
        status = Path(tmp) / "status"
        done = subprocess.run(["bash", "-c", key._WINDOW, "fleetdoctor", str(status), "",
                               *argv], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=10)
        return status, done

    def test_its_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            status, done = self.run_window(tmp, "bash", "-c", "exit 3")
            self.assertEqual(status.read_text().split(), ["3"])
            self.assertIn("exited 3", done.stdout)
            self.assertEqual(sorted(os.listdir(tmp)), ["status", "status.started"])

    def test_a_start_claimed_already_runs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "status.started").touch()
            ran = Path(tmp) / "ran"
            status, done = self.run_window(tmp, "touch", str(ran))
            self.assertEqual(done.returncode, 1)
            self.assertIn("Fleet doctor stopped waiting for this window; nothing was run.",
                          done.stdout)
            self.assertFalse(ran.exists())
            self.assertFalse(status.exists())

    def test_a_late_window_whose_directory_is_gone_says_only_its_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            gone = Path(tmp) / "gone"  # Fleet doctor gave up and removed it
            ran = Path(tmp) / "ran"
            status, done = self.run_window(gone, "touch", str(ran))
            self.assertEqual(done.returncode, 1)
            self.assertEqual(done.stdout, "Fleet doctor stopped waiting for this window; "
                             "nothing was run.\npress Enter to close ")
            self.assertEqual(done.stderr, "")
            self.assertFalse(ran.exists())
            self.assertFalse(gone.exists())


class ScratchTest(unittest.TestCase):
    """key.scratch: where a window writes its exit codes."""

    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.tmp = Path(tmp)
        self.enterContext(mock.patch.object(key, "_scratch_parent", lambda: self.tmp))

    def test_removed_after(self):
        with key.scratch() as path:
            (path / "status").write_text("0 ")
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_one_left_for_its_window_goes_a_day_on(self):
        with key.scratch() as old:
            (old / key._OPEN).touch()
        with key.scratch() as recent:
            (recent / key._OPEN).touch()
        day_ago = time.time() - key._SCRATCH_KEEP - 60
        os.utime(old, (day_ago, day_ago))
        other = self.tmp / "something-else"
        other.mkdir()
        os.utime(other, (day_ago, day_ago))
        with key.scratch():
            pass
        self.assertEqual(sorted(self.tmp.iterdir()), sorted([recent, other]))


class PushTest(KeyTest):
    def test_unpushed_commits_are_pushed_in_front_of_the_user(self):
        # On anvil, whose clone places the commit once it is pushed: on another
        # machine the re-check is unknown until anvil's clone has it.
        self.over_ssh("anvil")
        self.commit("anvil")
        self.main("check")
        push = "repo:anvil:~/dotfiles"
        self.assertEqual(self.states(), {push: "open"})
        code, out, err, _ = self.fix(push, stdin=Terminal("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("anvil"))
        self.assertEqual(self.states()[push], "fixed")


class MainCloneTest(KeyTest):
    """Ticket 024: after a push from bench, anvil's clone fetches it, so the
    re-check can place bench's new HEAD. Both clones reach the remote
    through ssh, and the remote has a branch and a tag anvil has not fetched,
    so any fetch there shows."""

    PUSH = "repo:bench:~/dotfiles"
    FETCH = "then the fetch of origin into anvil's ~/dotfiles runs here"

    def setUp(self):
        super().setUp()
        seed = self.fleet.root / "seed"
        git(seed, "checkout", "-q", "-b", "other")
        (seed / "other").write_text("other\n")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "other")
        git(seed, "tag", "v1")
        git(seed, "push", "-q", "origin", "other", "v1")
        self.over_ssh("anvil")
        self.over_ssh("bench")
        self.commit("bench")
        # anvil has work of its own, which the fetch must leave as it is.
        self.git("anvil", "branch", "topic")
        (self.repo("anvil") / ".bashrc").write_text("changed\n")
        (self.repo("anvil") / "new").write_text("untracked\n")
        self.git("anvil", "add", "new")
        (self.repo("anvil") / "new").write_text("changed after add\n")
        self.main("check")

    def fetched(self, machine="anvil"):
        """Whether machine's clone fetched since setUp: it has origin/other."""
        return "refs/remotes/origin/other" in self.git(
            machine, "for-each-ref", "--format=%(refname)")

    def untouched(self):
        """Everything of anvil's clone a fetch may not change."""
        repo = self.repo("anvil")
        index = (repo / ".git" / "index").read_bytes()
        refs = [r for r in self.git("anvil", "for-each-ref",
                                    "--format=%(refname) %(objectname)").splitlines()
                if not r.startswith("refs/remotes/")]
        return {
            "index": index,
            "refs": refs,
            "HEAD": (repo / ".git" / "HEAD").read_text(),
            "status": self.git("anvil", "--no-optional-locks", "status", "--porcelain"),
            "files": {f.name: f.read_bytes() for f in repo.iterdir() if f.is_file()},
            "FETCH_HEAD": (repo / ".git" / "FETCH_HEAD").exists(),
        }

    def test_a_push_from_another_machine_reads_fixed(self):
        self.assertEqual(self.states()[self.PUSH], "open")
        before = self.untouched()
        code, out, err, screen = self.fix(self.PUSH, stdin=Terminal("y\n"))
        self.assertEqual(code, 0, out + err + screen)
        self.assertIn(f"{self.PUSH}: git.push runs on bench through your own ssh, so "
                      f"your key can be asked for\n{self.FETCH}, which can ask for it "
                      "too\n", out)
        self.assertTrue(out.endswith(f"fixed {self.PUSH}\n"), out)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("bench"))
        self.assertEqual(self.git("anvil", "rev-parse", "origin/main"), self.head("bench"))
        # Only its remote-tracking refs changed.
        self.assertTrue(self.fetched())
        self.assertEqual(self.untouched(), before)
        self.assertFalse(self.fetched("crate"))
        self.assertEqual(self.states()[self.PUSH], "fixed")
        # anvil's fetch ran here, not over ssh, and anvil was not checked again.
        self.assertEqual(self.fleet.calls("anvil"), [])
        [line] = fix_log(self.state)
        self.assertEqual(line[1:4] + line[5:], ["bench", "git.push", "~/dotfiles", "fixed"])

    def test_without_the_fetch_the_recent_commits_place_it(self):
        # anvil's clone cannot place bench's new HEAD (024); the lists can (030).
        self.git("anvil", "branch", "--unset-upstream")
        code, out, _, _ = self.fix(self.PUSH, stdin=Terminal("y\n"))
        self.assertEqual(code, 0, out)
        self.assertNotIn("then the fetch", out)
        self.assertTrue(out.endswith(f"fixed {self.PUSH}\n"), out)
        self.assertFalse(self.fetched())
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("bench"))

    def test_no_clone_on_the_main_machine_means_no_fetch(self):
        shutil.rmtree(self.repo("anvil"))
        _, out, _, _ = self.fix(self.PUSH, stdin=Terminal("y\n"))
        self.assertNotIn("then the fetch", out)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("bench"))

    def test_a_push_that_fails_fetches_nothing(self):
        self.commit("bench")  # moved since the check, so the push refuses
        code, out, _, _ = self.fix(self.PUSH, stdin=Terminal("y\n"))
        self.assertEqual(code, 1)
        self.assertIn(f"failed {self.PUSH}: it exited 1", out)
        self.assertFalse(self.fetched())

    def test_a_fetch_that_fails_leaves_the_push_failed(self):
        missing = self.fleet.root / "missing.git"
        self.git("anvil", "remote", "set-url", "origin", f"forge.example:{missing}")
        code, out, _, screen = self.fix(self.PUSH, stdin=Terminal("y\n"))
        self.assertEqual(code, 1)
        why = ("git.push exited 0, but then the fetch of origin into anvil's ~/dotfiles "
               "failed: fatal: ")
        self.assertIn(f"failed {self.PUSH}: {why}", out)
        self.assertIn("does not appear to be a git repository", out)
        # git's error was in front of the user too.
        self.assertIn("does not appear to be a git repository", screen)
        # The push itself worked.
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("bench"))
        self.assertEqual(self.states()[self.PUSH], "failed")
        [line] = fix_log(self.state)
        self.assertTrue(line[-1].startswith(f"failed: {why}"), line)

    def test_a_push_from_the_main_machine_fetches_nothing_more(self):
        self.commit("anvil")
        self.main("check")
        push = "repo:anvil:~/dotfiles"
        code, out, err, _ = self.fix(push, stdin=Terminal("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("then the fetch", out)
        self.assertFalse(self.fetched())
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.head("anvil"))

    def test_in_the_same_window_as_the_push(self):
        bin_ = self.fleet.root / "bin"
        bin_.mkdir()
        opened = self.fleet.root / "opened"
        term = bin_ / "xdg-terminal-exec"
        term.write_text(f'#!/usr/bin/env bash\necho >>{shlex.quote(str(opened))}\n'
                        'exec "$@"\n')
        term.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_}{os.pathsep}{os.environ['PATH']}"}):
            code, out, err, _ = self.fix(self.PUSH, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertEqual(opened.read_text(), "\n")  # one window
        self.assertTrue(self.fetched())
        self.assertEqual(self.states()[self.PUSH], "fixed")

    def test_the_main_machines_lock_is_held_while_it_fetches(self):
        [finding] = [f for f in self.stored().findings if f.id == self.PUSH]
        lock = self.state / "locks" / "anvil.lock"
        free = []

        def in_front(machine, finding, fix_, step):
            with locks.held(lock, wait=0) as got:
                free.append(got)
            return key.run(machine, finding, fix_, step)

        with mock.patch("sys.stdin", Terminal("")), screen():
            [o] = fix.apply(config.load(self.config), self.checks,
                            [(finding, finding.fix)], in_front=in_front,
                            state_dir=self.state)
        self.assertEqual(free, [False])
        self.assertTrue(o.fixed, o.reason)

    def test_a_busy_main_machine_runs_nothing(self):
        [finding] = [f for f in self.stored().findings if f.id == self.PUSH]
        ran = []
        with locks.held(self.state / "locks" / "anvil.lock"):
            [o] = fix.apply(config.load(self.config), self.checks,
                            [(finding, finding.fix)], in_front=lambda *a: ran.append(a),
                            state_dir=self.state, deadline=0.5)
        self.assertEqual(ran, [])
        self.assertFalse(o.fixed)
        self.assertEqual(o.reason, "busy: another run or fix held anvil past the 0.5s "
                         "deadline; nothing was run")


class NormalPullTest(KeyTest):
    def test_a_pull_that_needs_no_key_runs_in_fleet_doctors_call(self):
        self.commit("bench", 2, push=True)
        self.git("anvil", "pull", "-q")
        self.main("check")
        _, data = self.json()
        [f] = data["findings"]
        self.assertEqual((f["id"], f["fix"]["class"]), (PULL, "normal"))
        calls = len(self.fleet.calls("crate"))
        code, out, err, _ = self.fix(PULL, stdin=io.StringIO("y\n"))
        self.assertEqual(code, 0, out + err)
        front, own = self.calls("crate")
        self.assertEqual((front, len(own)), ([], calls + 1))
        self.assertEqual(self.head("crate"), self.head("bench"))


class UserKeyTest(KeyTest):
    """A [[check]] fix with fix_class = "needs_key"."""

    def rule(self, fix_snippet, machines='["anvil", "bench"]'):
        self.use(CONFIG + f"""
[[check]]
name = "token"
machines = {machines}
run = '[ -e ~/token ] && echo ok || printf "finding\\ttoken\\tno token\\n"'
fix = '{fix_snippet}'
fix_class = "needs_key"
""")
        self.main("check")

    def test_on_the_main_machine_it_runs_here_without_ssh(self):
        self.rule('touch ~/"$FD_SUBJECT"')
        code, out, err, _ = self.fix("user.token:anvil:token", stdin=Terminal("y\n"))
        self.assertEqual(code, 0, out + err)
        self.assertIn("user.token:anvil:token: user.token runs here", out)
        self.assertTrue(self.fleet.path("anvil", "token").exists())
        self.assertFalse(self.fleet.path("bench", "token").exists())
        self.assertEqual(self.fleet.calls("anvil"), [])

    def test_the_re_check_decides(self):
        self.rule("true")
        code, out, _, _ = self.fix("user.token:bench:token", stdin=Terminal("y\n"))
        self.assertEqual(code, 1)
        self.assertIn("failed user.token:bench:token: the re-check still finds it", out)

    def test_a_command_that_fails_is_failed_even_when_the_re_check_is_clean(self):
        self.rule("touch ~/token; exit 3")
        code, out, _, _ = self.fix("user.token:bench:token", stdin=Terminal("y\n"))
        self.assertEqual(code, 1)
        self.assertIn("failed user.token:bench:token: it exited 3", out)
        self.assertTrue(self.fleet.path("bench", "token").exists())


class NoRealWindowTest(KeyTest):
    """Inside the fake fleet, a new window is the stand-in, which runs nothing."""

    def test_the_terminal_is_the_stand_in(self):
        stand_in = str(BIN / "xdg-terminal-exec")
        self.assertEqual(key.terminal(), [stand_in])
        self.assertEqual(os.environ["TERMINAL"], stand_in)

    def test_a_fix_that_reaches_a_window_runs_nothing(self):
        self.over_ssh("bench")
        self.commit("bench")
        self.main("check")
        [finding] = [f for f in self.stored().findings
                     if f.id == "repo:bench:~/dotfiles"]
        before = git(self.remote, "rev-parse", "main")
        with mock.patch("sys.stdin", io.StringIO("")), screen() as shown:
            [o] = fix.apply(config.load(self.config), self.checks,
                            [(finding, finding.fix)], in_front=key.run,
                            state_dir=self.state)
        self.assertIn("a test reached a real terminal window", shown[0])
        self.assertFalse(o.fixed)
        self.assertEqual(o.reason, "the terminal window closed before it finished "
                         "(xdg-terminal-exec exited 1)")
        self.assertEqual(git(self.remote, "rev-parse", "main"), before)


class CommandLineTest(unittest.TestCase):
    """The command line: quoting, and nothing of Fleet doctor's own for ssh."""

    SUBJECT = "it's \"$(touch pwned)\" `touch pwned` \\ $HOME; touch pwned"

    def step(self):
        return Step('printf "%s\\n" "$FD_SUBJECT"; printf "%s\\n" "$FD_LIST"',
                    {"FD_SUBJECT": self.SUBJECT, "FD_LIST": "a b"}, recheck="x")

    def test_over_ssh(self):
        argv = key.command(Machine("crate"), self.step())
        self.assertEqual(argv[:4], ["ssh", "-t", "--", "crate"])
        self.assertEqual(len(argv), 5)
        bash, c, unpack, packed = shlex.split(argv[4])
        self.assertEqual((bash, c, unpack), ("bash", "-c", key.UNPACK))
        self.assertIn("FD_SUBJECT=" + shlex.quote(self.SUBJECT),
                      base64.b64decode(packed).decode())

    def test_every_login_shell_reads_it_alike(self):
        remote = key.command(Machine("crate"), self.step())[4]
        for shell in ("sh", "bash", "dash", "zsh", "fish"):
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as tmp:
                if shutil.which(shell) is None:
                    self.skipTest(f"{shell} is not installed")
                # As sshd runs the command: through the login shell, with -c.
                done = subprocess.run([shell, "-c", remote], cwd=tmp, capture_output=True,
                                      text=True)
                self.assertEqual(done.stdout, f"{self.SUBJECT}\na b\n", done.stderr)
                self.assertEqual(os.listdir(tmp), [])

    def test_here(self):
        argv = key.command(Machine("anvil", local=True), self.step())
        self.assertEqual(argv[:2], ["bash", "-c"])
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run(argv, cwd=tmp, capture_output=True, text=True)
            self.assertEqual(done.stdout, f"{self.SUBJECT}\na b\n")
            self.assertEqual(os.listdir(tmp), [])

    def test_the_error_skips_gits_from_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            err = Path(tmp) / "error"
            err.write_text("From forge.example:dotfiles\n"
                           " ! [rejected]        main -> origin/main  (would clobber)\n")
            self.assertEqual(key._error(err, 1),
                             "! [rejected]        main -> origin/main  (would clobber)")
            self.assertEqual(key._error(Path(tmp) / "none", 128), "it exited 128")

    def test_too_large(self):
        step = Step("true", {"FD_SUBJECT": "x" * 95_000}, recheck="x")
        with self.assertRaises(ValueError):
            key.command(Machine("crate"), step)
