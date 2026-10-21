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
through a file. fix.apply holds the machine's lock while it runs, then
re-checks the machine in its own call: the fix is fixed only when the command
exited 0 and the re-check no longer finds it.

The far side's login shell reads the command before bash does, and it may
not read quotes as bash does (fish takes backslashes inside single quotes as
escapes). So the script, with its variables shell-quoted as a collector's
are, travels base64, and the command holds only that and a fixed bash -c,
which every shell reads alike.
"""

import base64
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from fleetdoctor import collect
from fleetdoctor.checks import Check
from fleetdoctor.config import Machine
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import Step

# Decodes the script, $0, and runs it. Nothing runs when it does not decode.
UNPACK = 's=$(printf %s "$0" | base64 -d) && eval "$s"'
# In a new window: run the command, write its exit code to $1, and wait for
# Enter so the window stays open until the user has read it.
_WINDOW = ('status=$1; shift; "$@"; rc=$?; printf "%s\\n" "$rc" >"$status"; '
           'printf "\\nexited %s; press Enter to close " "$rc"; read -r _')
# Bytes of the command ssh sends: the far side gets it as one argument, which
# Linux holds to 128 KiB.
_MAX_COMMAND = 120_000


def command(machine: Machine, step: Step) -> list[str]:
    """The command line that runs a step in front of the user.

    Raises ValueError when the script is too large for one command.
    """
    script = collect.prepared(Check("key", step.code, step.variables))
    if machine.local:
        return ["bash", "-c", script]
    packed = base64.b64encode(script.encode()).decode()
    remote = f"bash -c {shlex.quote(UNPACK)} {packed}"
    if len(remote) > _MAX_COMMAND:
        raise ValueError(f"{len(remote)} bytes, over {_MAX_COMMAND}")
    return ["ssh", "-t", "--", machine.name, remote]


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

    Call it from the main thread: Ctrl-C while it runs stops the command,
    not Fleet doctor, which still re-checks and logs the attempt.
    """
    try:
        argv = command(machine, step)
    except ValueError as e:
        return f"it does not fit in one command: {e}"
    where = "here" if machine.local else f"on {machine.name} through your own ssh"
    print(f"{finding.id}: {fix.kind} runs {where}, so your key can be asked for",
          flush=True)
    if not sys.stdin.isatty():
        return _in_window(argv)
    rc = _wait(argv, {})
    if isinstance(rc, str):
        return rc
    return None if rc == 0 else f"it exited {rc}"


def _in_window(argv: list[str]) -> str | None:
    term = terminal()
    if term is None:
        return "there is no terminal to run it in: no xdg-terminal-exec, no $TERMINAL"
    with tempfile.TemporaryDirectory(prefix="fleetdoctor-") as tmp:
        status = Path(tmp) / "status"
        print(f"opened a terminal window for it ({Path(term[0]).name}); "
              "waiting for it to close", flush=True)
        rc = _wait([*term, "bash", "-c", _WINDOW, "fleetdoctor", str(status), *argv],
                   {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL})
        if isinstance(rc, str):
            return rc
        try:
            ran = int(status.read_text().strip())
        except (OSError, ValueError):
            return (f"the terminal window closed before it finished "
                    f"({Path(term[0]).name} exited {rc})")
    return None if ran == 0 else f"it exited {ran}"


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
