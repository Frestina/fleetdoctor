"""Needs-key fixes (ticket 015): run in front of the user, with their own ssh.

A needs-key fix, such as git.push to an ssh remote, needs the user's key.
Fleet doctor's own calls never carry it: they never forward the agent and
never prompt (collect.SSH). So the fix runs as `ssh -t <alias> <command>`,
with no ssh options of Fleet doctor's own, and the user's ssh config decides
how the key is reached; its prompt appears in front of them. On the machine
they are on, the main machine, it runs there without ssh.

From a terminal it runs in that terminal. Otherwise it opens a new terminal
window (xdg-terminal-exec, else $TERMINAL -e), which waits for Enter before
it closes so the user can read what happened, and passes back the exit code
through a file. Some launchers return while their window is still open
(gnome-terminal, kitty --single-instance), so Fleet doctor waits for that
file, not for the launcher, up to _WINDOW_LIMIT from when the window opened.
fix.apply holds the machine's lock while it runs, then
re-checks the machine in its own call: the fix is fixed only when the command
exited 0 and the re-check no longer finds it.

A step's then (ticket 024: git.push's fetch into the main machine's clone)
runs here, on the main machine, once the command exited 0: in the same
terminal, or in the same window, so its key prompt appears there too. When
it fails, so does the fix, with its error.

The far side's login shell reads the command before bash does, and it may
not read quotes as bash does (fish takes backslashes inside single quotes as
escapes). So the script, with its variables shell-quoted as a collector's
are, travels base64, and the command holds only that and a fixed bash -c,
which every shell reads alike.
"""

import base64
import contextlib
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from fleetdoctor import collect
from fleetdoctor.checks import Check, shown
from fleetdoctor.config import Machine
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import Step, Then

# Decodes the script, $0, and runs it. Nothing runs when it does not decode.
UNPACK = 's=$(printf %s "$0" | base64 -d) && eval "$s"'
# In a new window: claim $1.started, made only if it is not there, and run
# nothing when that fails: Fleet doctor stopped waiting and claimed it first,
# or removed the directory; 2>/dev/null comes first, so bash's own error
# for that does not show. Else run the command, and when it exited 0 the
# command line $2, if any. Then put their exit codes, spaced, at $1, whole:
# written beside it and renamed in, so a reader never sees half of it. A
# window closed meanwhile (SIGHUP) puts the codes it has so far, none while
# the command still ran. Then wait for Enter, so the window stays open until
# the user has read it.
_WINDOW = ('status=$1 then=$2; shift 2; codes=; '
           'set -C; if ! : 2>/dev/null >"$status.started"; then '
           'printf "Fleet doctor stopped waiting for this window; nothing was run.\\n'
           'press Enter to close "; read -r _; exit 1; fi; set +C; '
           'put() { printf %s "$codes" >"$status.part" && mv -f -- "$status.part" "$status"; }; '
           "trap 'put; exit 129' HUP; "
           '"$@"; rc=$?; codes="$rc "; '
           'if ((rc == 0)) && [[ -n $then ]]; then '
           'bash -c "$then"; rc=$?; codes+="$rc "; fi; '
           'trap - HUP; put; '
           'printf "\\nexited %s; press Enter to close " "$rc"; read -r _')
# Seconds from when the window opened that its exit codes are waited for.
_WINDOW_LIMIT = 600
# Seconds after a launcher exited 0 that its window's script may take to start.
_WINDOW_START = 5
# Seconds between looks at the status file.
_POLL = 1
# What a scratch directory is named, in the temp dir.
_SCRATCH = "fleetdoctor-key-"
# In a scratch directory: a window still writing into it, so it stays.
_OPEN = "window-open"
# A scratch directory left for its window is removed after this many seconds.
_SCRATCH_KEEP = 24 * 3600
# Characters of the then's error kept for the reason.
_ERROR_KEEP = 300
# Bytes of the command ssh sends: the far side gets it as one argument, which
# Linux holds to 128 KiB.
_MAX_COMMAND = 120_000


def command(machine: Machine, step: Step) -> list[str]:
    """The command line that runs a step in front of the user.

    Raises ValueError when the script is too large for one command.
    """
    prepared = script(step)
    if machine.local:
        return ["bash", "-c", prepared]
    return over_ssh(machine.ssh_target, prepared)


def script(s: Step | Then, err: Path | None = None) -> str:
    """The bash that runs a step, or its then, its variables shell-quoted as
    a collector's are. A then's error goes to the file err, for reason()."""
    variables = s.variables if err is None else {**s.variables, "FD_ERR": str(err)}
    return collect.prepared(Check("key", s.code, variables))


def over_ssh(alias: str, script: str) -> list[str]:
    """ssh -t to alias, running script there with bash, whatever its login shell.

    Raises ValueError when the script is too large for one command.
    """
    return ["ssh", "-t", "--", alias, packed(script)]


def packed(script: str) -> str:
    """The remote command that runs script with bash, whatever shell reads it.

    Raises ValueError when it is too large for one command.
    """
    remote = f"bash -c {shlex.quote(UNPACK)} {base64.b64encode(script.encode()).decode()}"
    if len(remote) > _MAX_COMMAND:
        raise ValueError(f"{len(remote)} bytes, over {_MAX_COMMAND}")
    return remote


def terminal() -> list[str] | None:
    """The command that opens a new terminal window running what follows it."""
    found = shutil.which("xdg-terminal-exec")
    if found:
        return [found]
    try:
        term = shlex.split(os.environ.get("TERMINAL", ""))
    except ValueError:
        return None
    return [*term, "-e"] if term else None


def can_run() -> bool:
    """Whether there is a terminal to run a needs-key fix in."""
    return sys.stdin.isatty() or terminal() is not None


def run(machine: Machine, finding: Finding, fix: Fix, step: Step) -> str | None:
    """Run one fix in front of the user. None when it exited 0, else why not.

    With a step.then, that runs here after it, and both must exit 0. Call
    it from the main thread: Ctrl-C while they run stops the command, not
    Fleet doctor, which still re-checks and logs the attempt.
    """
    try:
        argv = command(machine, step)
    except ValueError as e:
        return f"it does not fit in one command: {e}"
    where = "here" if machine.local else f"on {machine.name} through your own ssh"
    print(f"{finding.id}: {fix.kind} runs {where}, so your key can be asked for",
          flush=True)
    if step.then is not None:
        print(f"then {step.then.what} runs here, which can ask for it too", flush=True)
    with scratch() as tmp:
        err = tmp / "error"
        then = None if step.then is None else ["bash", "-c", script(step.then, err)]
        return reason(fix, step.then, in_front(argv, then, tmp), err)


@contextlib.contextmanager
def scratch() -> Iterator[Path]:
    """A new directory for in_front's exit codes, removed after, unless a
    window that gave none in time may still write into it. Those are removed
    by a later call, a day on."""
    _sweep()
    path = Path(tempfile.mkdtemp(prefix=_SCRATCH, dir=_scratch_parent()))
    try:
        yield path
    finally:
        if not any(path.rglob(_OPEN)):
            shutil.rmtree(path, ignore_errors=True)


def _scratch_parent() -> Path:
    return Path(tempfile.gettempdir())


def _sweep() -> None:
    """Remove this user's scratch directories left for a window a day ago."""
    try:
        old = list(_scratch_parent().glob(f"{_SCRATCH}*"))
    except OSError:
        return
    for path in old:
        try:
            st = path.lstat()
        except OSError:
            continue
        if (path.is_dir() and not path.is_symlink() and st.st_uid == os.getuid()
                and st.st_mtime < time.time() - _SCRATCH_KEEP):
            shutil.rmtree(path, ignore_errors=True)


def in_front(argv: list[str], then: list[str] | None, tmp: Path) -> list[int | str] | str:
    """Run argv in front of the user, then `then` when it exited 0.

    Inline from a terminal, else in a new window, using tmp for the exit
    codes. The exit codes (then's, when it ran, may instead be why it could
    not), or why argv did not run.
    """
    if sys.stdin.isatty():
        return _inline(argv, then)
    return _in_window(argv, then, tmp / "status")


def reason(fix: Fix, then: Then | None, rcs: list[int | str] | str, err: Path) -> str | None:
    """None when the command, and its then if any, exited 0; else why not.

    rcs is what in_front returned. err is the file the then wrote its error to.
    """
    if isinstance(rcs, str):
        return rcs
    if rcs[0] != 0:
        return f"it exited {rcs[0]}"
    if then is None:
        return None
    if len(rcs) < 2:
        return (f"{fix.kind} exited 0, but the terminal window closed before "
                f"{then.what} finished")
    if rcs[1] == 0:
        return None
    why = rcs[1] if isinstance(rcs[1], str) else _error(err, rcs[1])
    return f"{fix.kind} exited 0, but then {then.what} failed: {why}"


def _inline(argv: list[str], then: list[str] | None) -> list[int | str] | str:
    """argv's exit code and, when it exited 0, then's (or why it did not run),
    each run in this terminal."""
    rc = _wait(argv, {})
    if isinstance(rc, str):
        return rc
    if rc != 0 or then is None:
        return [rc]
    return [rc, _wait(then, {})]


def _in_window(argv: list[str], then: list[str] | None, status: Path) -> list[int | str] | str:
    """The exit codes the window passed back: argv's, then then's when it ran."""
    term = terminal()
    if term is None:
        return "there is no terminal to run it in: no xdg-terminal-exec, no $TERMINAL"
    print(f"opened a terminal window for it ({Path(term[0]).name}); "
          "waiting for it to close", flush=True)
    opened = time.monotonic()
    rc = _wait([*term, "bash", "-c", _WINDOW, "fleetdoctor", str(status),
                shlex.join(then) if then else "", *argv],
               {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL})
    if isinstance(rc, str):
        return rc
    started = status.with_name(status.name + ".started")
    closed = (f"the terminal window closed before it finished "
              f"({Path(term[0]).name} exited {rc})")
    if rc == 0:
        # The launcher may have handed the window on before its script started.
        _until(started.exists, time.monotonic() + _WINDOW_START)
    if _claim(started):
        # Not started, and now it never will: a window that starts later
        # finds the start claimed and runs nothing.
        return closed
    if not status.exists():
        print("waiting for the window to finish", flush=True)
        if not _until(status.exists, opened + _WINDOW_LIMIT):
            (status.parent / _OPEN).touch()
            return "no exit code from the window"
    try:
        rcs = [int(x) for x in status.read_text().split()]
    except (OSError, ValueError):
        rcs = []
    return rcs or closed


def _claim(started: Path) -> bool:
    """Claim a window's start before it does: whether that worked. When it
    did not, the window claimed it first, and runs."""
    try:
        os.close(os.open(started, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        return False
    return True


def _until(done, deadline: float) -> bool:
    """Look at done() every _POLL seconds until it is true or the deadline
    (time.monotonic) passes. Whether it came true.

    The window runs the command meanwhile, so Ctrl-C here is ignored, as
    in _wait: closing the window ends the wait.
    """
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        while not done():
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(_POLL, left))
        return True
    finally:
        signal.signal(signal.SIGINT, before)


def _error(path: Path, rc: int) -> str:
    """The first line of the error written to path, or the exit code.

    git's "From <url>" line, before a ref it could not update, says nothing.
    """
    try:
        text = path.read_text(errors="replace")
    except OSError:
        text = ""
    line = next((x.strip() for x in text.splitlines()
                 if x.strip() and not x.startswith("From ")), "")
    return shown(line[:_ERROR_KEEP]) if line else f"it exited {rc}"


def _wait(argv: list[str], streams: dict) -> int | str:
    """Run argv to its end, ignoring Ctrl-C here meanwhile. Its exit code, or why not."""
    try:
        proc = subprocess.Popen(argv, cwd=Path.home(), **streams)
    except OSError as e:
        return f"cannot run {argv[0]}: {e.strerror}"
    # Set after it started, so the command itself still stops on Ctrl-C.
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        return proc.wait()
    finally:
        signal.signal(signal.SIGINT, before)
