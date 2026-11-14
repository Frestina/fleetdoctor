"""Each judge in a child process, with a time limit (ticket 048).

A checked machine's stow ignore lines are regular expressions the stow and
file judges run, and one built to backtrack takes hours. Python cannot stop
a thread, so each judge runs in a forked child that is killed at LIMIT
seconds. Every machine it would have judged is then unknown for that check,
"judging took over 30s", and the other checks still report (rule 1).

The child is forked, so the judge and the facts it is given are already
there: nothing is sent to it. It writes its Judgement back as JSON, the
findings as results.json holds them, and nothing from it is unpickled. A
child that raises, exits without a whole answer or is killed by a signal
makes its machines unknown too.

Judges run once the calls are done and their threads joined, so the
process forks with no other thread running: nothing a thread held can
leave a child stuck. A child that got stuck anyway is killed at the limit,
unknown, never clean.

Children inherit the run's nice value (rule 3), and no more of them run at
once than this process may use CPUs. So judging takes at most LIMIT seconds
for each such batch of checks, and the results lock, held while a run
judges, is held no longer than that.

A child keeps none of the run's open files but its pipe (ticket 053), so
the run's locks go with the run, and an alarm ends it MARGIN seconds after
its limit. A run killed while a child matches a slow ignore list (kill -9,
or SIGTERM, which skips the run's cleanup) then leaves no lock held and
nothing working on for long. The alarm's default action is the kernel's,
so it ends a child whose regex holds the interpreter.
"""

import fcntl
import json
import math
import os
import selectors
import signal
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from fleetdoctor import results
from fleetdoctor.findings import Judgement

LIMIT = 30  # seconds, for one judge
MARGIN = 5  # seconds past its limit that a child ends itself
_READ = 1 << 16


def over(limit: float) -> str:
    """Why a judge stopped at its limit made its machines unknown."""
    return f"judging took over {limit:g}s"


def at_once() -> int:
    """How many judges may run at once: the CPUs this process may use."""
    try:
        return max(len(os.sched_getaffinity(0)), 1)
    except (AttributeError, OSError):
        return os.cpu_count() or 1


Job = tuple[Callable, Mapping[str, tuple[str, ...]]]


@dataclass
class _Child:
    index: int
    pid: int
    fd: int
    ends: float
    out: list[bytes] = field(default_factory=list)


def judge_all(jobs: Sequence[Job], limit: float | None = None) -> list[Judgement]:
    """Each judge called with its facts, in a child of its own, in order.

    A judge that fails, returns something else than a Judgement, or takes
    over `limit` seconds (LIMIT when None) makes every machine in its facts
    unknown, saying why. KeyboardInterrupt meanwhile kills every child
    still running, then goes on up.
    """
    limit = LIMIT if limit is None else limit
    verdicts: list[Judgement | None] = [None] * len(jobs)
    waiting = deque(enumerate(jobs))
    running: dict[int, _Child] = {}
    most = at_once()
    with selectors.DefaultSelector() as sel:
        try:
            while waiting or running:
                while waiting and len(running) < most:
                    i, (judge, given) = waiting.popleft()
                    child = _start(i, judge, given, limit)
                    running[child.fd] = child
                    sel.register(child.fd, selectors.EVENT_READ)
                wait = min(c.ends for c in running.values()) - time.monotonic()
                for key, _ in sel.select(max(wait, 0)):
                    child = running[key.fd]
                    chunk = os.read(key.fd, _READ)
                    if chunk:
                        child.out.append(chunk)
                        continue
                    sel.unregister(key.fd)
                    del running[key.fd]
                    verdicts[child.index] = _finish(child, jobs[child.index][1])
                now = time.monotonic()
                for fd, child in list(running.items()):
                    if child.ends <= now:
                        sel.unregister(fd)
                        del running[fd]
                        _kill(child)
                        verdicts[child.index] = _unknown(jobs[child.index][1], over(limit))
        finally:
            for child in running.values():
                _kill(child)
    return verdicts  # type: ignore[return-value]: every one is set by now


def judge_one(judge: Callable, given: Mapping[str, tuple[str, ...]],
              limit: float | None = None) -> Judgement:
    """One judge, as judge_all calls it."""
    return judge_all([(judge, given)], limit)[0]


def _start(index: int, judge: Callable, given: Mapping[str, tuple[str, ...]],
           limit: float) -> _Child:
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:  # the child: answer on w, then exit without cleaning up
        status = 1
        try:
            w = _alone(w, limit)
            # Ctrl-C and SIGHUP reach the child with the run; it just ends,
            # and the run, which got them too, kills what is left.
            for s in (signal.SIGINT, signal.SIGHUP):
                signal.signal(s, signal.SIG_DFL)
            data = json.dumps(_answer(judge, given), ensure_ascii=False,
                              allow_nan=False).encode()
            with open(w, "wb") as out:
                out.write(data)
            status = 0
        finally:
            os._exit(status)
    os.close(w)
    return _Child(index, pid, r, time.monotonic() + limit)


def _alone(w: int, limit: float) -> int:
    """In the child: let go of everything the run holds, and end after the limit.

    Every descriptor but w, the answer's pipe, is closed, and stdin, stdout
    and stderr point at /dev/null, so no lock and no pipe a caller reads is
    kept. Returns w, moved above them if it was one of them.
    """
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
    signal.alarm(math.ceil(limit) + MARGIN)
    if w <= 2:
        w = fcntl.fcntl(w, fcntl.F_DUPFD, 3)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    os.closerange(3, w)
    os.closerange(w + 1, _most_fds())
    return w


def _most_fds() -> int:
    """One past the highest descriptor this process may have open."""
    try:
        most = os.sysconf("SC_OPEN_MAX")
    except (ValueError, OSError):
        most = -1
    return most if most > 0 else 1 << 20


def _answer(judge: Callable, given: Mapping[str, tuple[str, ...]]) -> dict:
    """In the child: the judge's verdict as JSON-able data."""
    try:
        verdict = judge(given)
        if not isinstance(verdict, Judgement):
            raise TypeError(f"returned {type(verdict).__name__}, not a Judgement")
        return {
            "findings": [results.dump_finding(f) for f in verdict.findings],
            "unknown": {str(m): str(why) for m, why in verdict.unknown.items()},
        }
    except Exception as e:  # noqa: BLE001 - any failure is "unknown"
        return {"failed": f"{type(e).__name__}: {e}"}


def _finish(child: _Child, given: Mapping[str, tuple[str, ...]]) -> Judgement:
    """The verdict of a child that closed its end."""
    os.close(child.fd)
    _, status = os.waitpid(child.pid, 0)
    if os.WIFSIGNALED(status):
        return _unknown(given, f"judge failed: killed by signal {os.WTERMSIG(status)}")
    if os.waitstatus_to_exitcode(status) != 0:
        return _unknown(given, "judge failed: it ended without an answer")
    try:
        answer = json.loads(b"".join(child.out))
        if "failed" in answer:
            return _unknown(given, f"judge failed: {_text(answer['failed'])}")
        return Judgement(
            findings=[results.load_finding(f) for f in answer["findings"]],
            unknown={_text(m): _text(why) for m, why in answer["unknown"].items()},
        )
    except (ValueError, TypeError, KeyError, AttributeError) as e:
        return _unknown(given, f"judge failed: its answer did not read: "
                               f"{type(e).__name__}: {e}")


def _kill(child: _Child) -> None:
    try:
        os.kill(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    os.waitpid(child.pid, 0)
    os.close(child.fd)


def _text(value) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected a string, not {type(value).__name__}")
    return value


def _unknown(given: Mapping[str, tuple[str, ...]], why: str) -> Judgement:
    return Judgement(unknown=dict.fromkeys(given, why))
