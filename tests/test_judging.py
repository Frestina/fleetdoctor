"""Each judge in a child process with a time limit (ticket 048)."""

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import first_run, judging, locks, run
from fleetdoctor.checks import file, repo, stow, tool
from fleetdoctor.config import Config, File, Repo, Stow, Tool
from fleetdoctor.findings import Finding, Fix, Judgement
from tests.fleet import FleetTest

# Built to backtrack: against 40 "a"s, Python's re takes hours.
SLOW_IGNORE = "(a+)+b\n"
SLOW_NAME = "a" * 40


class SlowIgnoreTest(FleetTest):
    """One machine's .stow-local-ignore holds a pattern that never ends."""

    def setUp(self):
        super().setUp()
        self.state = self.fleet.root / "state"
        for n in self.names:
            self.fleet.write(n, "dotfiles/bash/.bashrc", "alias ll='ls -l'\n")
            self.fleet.write(n, "dotfiles/starship/.config/starship.toml", "x = 1\n")
            subprocess.run(["git", "init", "-q", str(self.fleet.path(n, "dotfiles"))],
                           check=True)
        self.stow = Stow("~/dotfiles")
        self.checks = [
            stow.check(self.stow),
            repo.check(Repo("~/dotfiles"), "anvil"),
            file.check(File("~/dotfiles/starship/.config/starship.toml", self.names),
                       self.stow, "anvil"),
            tool.check(Tool("git")),
        ]

    def run_(self):
        return run.run(self.fleet.machines, self.checks, state_dir=self.state)

    def others(self, r):
        """What the checks but stow said: unknowns and findings."""
        return (
            {n: {c: why for c, why in m.unknown.items() if c != "stow"}
             for n, m in r.machines.items()},
            sorted(f.id for f in r.findings if f.check != "stow"),
        )

    def test_the_slow_judge_is_unknown_and_the_others_report(self):
        with mock.patch.object(judging, "LIMIT", 1):
            before = self.others(self.run_())
            self.fleet.write("bench", "dotfiles/bash/.stow-local-ignore", SLOW_IGNORE)
            self.fleet.write("bench", f"dotfiles/bash/{SLOW_NAME}", "\n")
            started = time.monotonic()
            r = self.run_()
            took = time.monotonic() - started
        self.assertLess(took, 10)
        # The stow judge judges every machine at once, so it says nothing
        # about any of them.
        for m in r.machines.values():
            self.assertEqual(m.unknown["stow"], "judging took over 1s")
            self.assertNotEqual(m.state, "clean")
        self.assertEqual([f for f in r.findings if f.check == "stow"], [])
        self.assertEqual(self.others(r), before)
        self.assertTrue(r.machines["anvil"].facts["file:~/dotfiles/starship/.config/"
                                                  "starship.toml"])

    def test_init_asks_nothing_it_could_not_judge(self):
        # Starship is stowed on two machines and not in crate's stow dir, so
        # init asks about it.
        for n in ("anvil", "bench"):
            self.fleet.link(n, ".config/starship.toml",
                            "../dotfiles/starship/.config/starship.toml")
        shutil.rmtree(self.fleet.path("crate", "dotfiles/starship"))
        cfg = Config(self.fleet.root / "config.toml", machines=self.fleet.machines,
                     stow=self.stow)

        def asked():
            p = first_run.Proposal(self.fleet.machines)
            return [q.what for q in first_run.questions(p, cfg, first_run.look(cfg))[0]]

        with mock.patch.object(judging, "LIMIT", 1):
            self.assertEqual(asked(), ["starship is stowed"])
            self.fleet.write("bench", "dotfiles/bash/.stow-local-ignore", SLOW_IGNORE)
            self.fleet.write("bench", f"dotfiles/bash/{SLOW_NAME}", "\n")
            started = time.monotonic()
            self.assertEqual(asked(), [])
        self.assertLess(time.monotonic() - started, 10)


def finding(machine, n=1):
    return Finding("value", machine, f"~/v{n}", "differs", {"n": [n, "x"]},
                   fix=Fix("file.copy", "normal", "copy it"))


class JudgeAllTest(unittest.TestCase):
    given = {"anvil": ("a",), "bench": ("b",)}

    def test_findings_and_unknowns_come_back(self):
        def judge(facts):
            return Judgement(findings=[finding(m) for m in sorted(facts)],
                             unknown={"bench": "could not say"})
        [v] = judging.judge_all([(judge, self.given)])
        self.assertEqual(v.findings, [finding("anvil"), finding("bench")])
        self.assertEqual(v.unknown, {"bench": "could not say"})

    def test_in_a_child_with_the_same_nice(self):
        def judge(facts):
            return Judgement(unknown={"anvil": f"{os.getpid()} {os.nice(0)}"})
        [v] = judging.judge_all([(judge, self.given)])
        pid, nice = v.unknown["anvil"].split()
        self.assertNotEqual(int(pid), os.getpid())
        self.assertEqual(int(nice), os.nice(0))

    def test_a_judge_that_raises(self):
        def judge(facts):
            raise KeyError("x")
        self.assertEqual(judging.judge_one(judge, self.given).unknown,
                         dict.fromkeys(self.given, "judge failed: KeyError: 'x'"))

    def test_a_judge_that_returns_something_else(self):
        self.assertEqual(
            judging.judge_one(lambda facts: [], self.given).unknown,
            dict.fromkeys(self.given, "judge failed: TypeError: returned list, "
                                      "not a Judgement"))

    def test_a_judge_that_dies(self):
        def killed(facts):
            os.kill(os.getpid(), signal.SIGKILL)
        def exits(facts):
            os._exit(0)
        killed_v, exits_v = judging.judge_all([(killed, self.given), (exits, self.given)])
        self.assertEqual(killed_v.unknown,
                         dict.fromkeys(self.given, "judge failed: killed by signal 9"))
        self.assertTrue(all(why.startswith("judge failed: its answer did not read")
                            for why in exits_v.unknown.values()), exits_v.unknown)

    def test_a_slow_judge_is_stopped_and_the_others_answer(self):
        def slow(facts):
            time.sleep(60)
        def quick(facts):
            return Judgement(findings=[finding("anvil")])
        started = time.monotonic()
        slow_v, quick_v = judging.judge_all([(slow, self.given), (quick, self.given)],
                                            limit=0.5)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(slow_v, Judgement(
            unknown=dict.fromkeys(self.given, "judging took over 0.5s")))
        self.assertEqual(quick_v.findings, [finding("anvil")])

    def test_no_more_at_once_than_cpus(self):
        times = Path(self.enterContext(_tempdir()))
        def judge(n):
            def one(facts):
                start = time.monotonic()
                time.sleep(0.3)
                (times / str(n)).write_text(f"{start} {time.monotonic()}")
                return Judgement()
            return one
        with mock.patch.object(judging, "at_once", return_value=2):
            judging.judge_all([(judge(n), self.given) for n in range(5)])
        spans = [tuple(map(float, p.read_text().split())) for p in times.iterdir()]
        self.assertEqual(len(spans), 5)
        most = max(sum(1 for s, e in spans if s <= t < e) for t, _ in spans)
        self.assertEqual(most, 2)

    def test_ctrl_c_kills_the_children(self):
        pids = Path(self.enterContext(_tempdir()))
        def slow(facts):
            (pids / str(os.getpid())).touch()
            time.sleep(60)
        def ctrl_c(signum, frame):
            raise KeyboardInterrupt
        # An alarm, not a thread: forking with threads running is what the
        # judges never do. Children do not inherit it.
        before = signal.signal(signal.SIGALRM, ctrl_c)
        self.addCleanup(signal.signal, signal.SIGALRM, before)
        signal.setitimer(signal.ITIMER_REAL, 0.5)
        with self.assertRaises(KeyboardInterrupt):
            judging.judge_all([(slow, self.given)] * 2)
        children = [int(p.name) for p in pids.iterdir()]
        self.assertEqual(len(children), 2)
        for pid in children:
            with self.assertRaises(ChildProcessError):
                os.waitpid(pid, os.WNOHANG)  # reaped already


# Started by the test below as a run of its own: it holds a lock and has a
# judge match a slow ignore line, which holds the interpreter all along.
_RUN = """
import os, re, sys
from pathlib import Path
from fleetdoctor import judging, locks
from fleetdoctor.findings import Judgement
lock, pid = map(Path, sys.argv[1:3])
judging.LIMIT = 1
judging.MARGIN = 1
def slow(facts):
    pid.write_text(str(os.getpid()))
    re.match(sys.argv[3], sys.argv[4])
    return Judgement()
with locks.held(lock):
    print(judging.judge_one(slow, {"anvil": ("a",)}), flush=True)
"""


class ChildAloneTest(unittest.TestCase):
    """A judge's child holds nothing of the run's and ends on its own (053)."""

    given = {"anvil": ("a",)}

    def test_a_killed_run_leaves_no_lock_and_no_child(self):
        tmp = Path(self.enterContext(_tempdir()))
        lock, pid_file = tmp / "results.lock", tmp / "pid"
        root = Path(__file__).resolve().parent.parent
        proc = subprocess.Popen(
            [sys.executable, "-c", _RUN, str(lock), str(pid_file),
             SLOW_IGNORE.strip(), SLOW_NAME],
            cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(proc.kill)
        deadline = time.monotonic() + 10
        while not pid_file.exists() or not pid_file.read_text():
            if proc.poll() is not None:
                self.fail(f"the run ended: {proc.stderr.read().decode()}")
            self.assertLess(time.monotonic(), deadline, "the judge never started")
            time.sleep(0.02)
        started = time.monotonic()
        child = int(pid_file.read_text())
        self.addCleanup(_kill_quietly, child)
        proc.kill()
        # Nothing of the run is left open: its pipes close and its lock is free.
        out, err = proc.communicate(timeout=2)
        self.assertEqual((out, err), (b"", b""))
        with open(lock, "rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if held
        self.assertTrue(_running(child), "the child was gone before its limit")
        # 1s limit, 1s margin: gone after 2s, give it one more.
        while _running(child):
            self.assertLess(time.monotonic() - started, 3, "the child is still there")
            time.sleep(0.05)

    def test_the_child_has_only_its_pipe_open(self):
        def fds(facts):
            seen = {}
            # Listing opens a descriptor or two of its own, closed by now.
            for fd in os.listdir("/proc/self/fd"):
                try:
                    seen[fd] = os.readlink(f"/proc/self/fd/{fd}")
                except FileNotFoundError:
                    pass
            return Judgement(unknown={"anvil": json.dumps(seen)})
        tmp = Path(self.enterContext(_tempdir()))
        # The run's own: a lock held, another file, a pipe.
        held = self.enterContext(locks.held(tmp / "results.lock"))
        self.assertTrue(held)
        self.enterContext(open(tmp / "other", "w"))
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        v, _ = judging.judge_all([(fds, self.given)] * 2)  # a sibling's pipe too
        seen = {int(k): t for k, t in json.loads(v.unknown["anvil"]).items()}
        self.assertEqual({fd: seen.pop(fd, None) for fd in (0, 1, 2)},
                         dict.fromkeys((0, 1, 2), "/dev/null"))
        [target] = seen.values()
        self.assertRegex(target, r"^pipe:\[\d+\]$")

    def test_the_child_ends_itself_after_its_limit(self):
        def slow(facts):
            time.sleep(60)
        alarm = mock.patch.object(judging, "_kill", side_effect=_away)
        with alarm, mock.patch.object(judging, "MARGIN", 1):
            started = time.monotonic()
            v = judging.judge_one(slow, self.given, limit=0.5)
        # The run left it alone at the limit, so the kernel ended it: 1s
        # (0.5 rounded up) and 1s of margin.
        self.assertEqual(v.unknown, dict.fromkeys(self.given, "judging took over 0.5s"))
        self.assertLess(time.monotonic() - started, 4)
        self.assertEqual(_away.status, signal.SIGALRM)


def _away(child):
    """In place of judging._kill: wait for the child to end on its own."""
    _, status = os.waitpid(child.pid, 0)
    os.close(child.fd)
    _away.status = os.WTERMSIG(status) if os.WIFSIGNALED(status) else None


def _running(pid: int) -> bool:
    """Whether pid is a process that has not ended (a zombie has)."""
    try:
        stat_ = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat_.rsplit(")", 1)[1].split()[0] != "Z"


def _kill_quietly(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _tempdir():
    return tempfile.TemporaryDirectory(prefix="fleetdoctor-test-")


if __name__ == "__main__":
    unittest.main()
