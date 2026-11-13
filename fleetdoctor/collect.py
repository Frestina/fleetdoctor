"""Running every check for a machine in one call, and reading its facts back.

Each machine gets one script holding all of its checks. The main machine runs
its own with `nice -n 10 bash -s`; every other machine gets it over one ssh
call. The script frames each collector's output (sh/frame.sh), and parse()
turns the frames into facts per check, or "unknown" with a reason. This is
where rule 1 is kept for every check at once: a check has facts only when its
frame came back complete, with exit 0, and not empty.

Far-side output is untrusted. Which machine it came from is decided here, from
the config, and frame lines only count when they carry the nonce made for this
one call, which nothing on the far side can see.

Ctrl-C while calls are out (stop.calls) ends each as at its deadline, with
"stopped" as the reason, and collect_all then raises KeyboardInterrupt.
"""

import datetime
import os
import secrets
import select
import selectors
import shlex
import signal
import subprocess
import time
from collections.abc import Collection, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import stop
from fleetdoctor.checks import Check, shown
from fleetdoctor.config import Machine

DEADLINE = 60  # seconds, for one machine's whole call
# Bytes of stdout read from one call. More would let a runaway collector fill
# the main machine's memory, and the kernel then kills something the user runs
# (rule 3).
OUTPUT_LIMIT = 16 * 1024 * 1024
# Bytes of the call's own stderr kept, from its end, for the ssh error.
_STDERR_KEEP = 64 * 1024

SSH = ("ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
       "-o", "ForwardAgent=no")
RUN = ("nice", "-n", "10", "bash", "-s")

NEED_RC = 69  # fd_need's exit code, in sh/helpers.sh
TIMEOUT_RCS = (124, 137)  # timeout(1): timed out, and killed after -k
SSH_ERROR_RC = 255

# bash -c takes the collector as one argument, and Linux caps one argument at
# 128 KiB.
_MAX_CODE = 100_000
# Seconds between looks at whether the calls are asked to stop.
_STOP_POLL = 0.1
_SH = Path(__file__).resolve().parent / "sh"


def _helpers() -> str:
    """sh/helpers.sh without its whole-line comments. Every far-side script
    carries it, and a file.copy fix with 64 KiB to copy has little room to
    spare under _MAX_CODE; bash never reads the comments anyway."""
    lines = (_SH / "helpers.sh").read_text().splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


@dataclass(frozen=True)
class MachineFacts:
    """What one call found on one machine.

    facts: check id to the lines it printed, for each check that came back
        complete. A check that applies to the machine and is not here is in
        unknown, with the reason.
    unreachable: the ssh error when the call never reached the machine. Then
        facts and unknown are both empty.
    """

    machine: Machine
    checked_at: datetime.datetime
    facts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    unknown: dict[str, str] = field(default_factory=dict)
    unreachable: str | None = None


def command(machine: Machine, ssh_options: Sequence[str] = ()) -> list[str]:
    """The command line for one machine's call."""
    if machine.local:
        return list(RUN)
    return [*SSH, *ssh_options, "--", machine.ssh_target, *RUN]


def build_script(checks: Sequence[Check], nonce: str) -> str:
    """One machine's script: the frame, then one framed run per check."""
    lines = [
        "# Fleet doctor's checks, made by collect.py. Runs with bash -s.",
        f"fd_nonce={shlex.quote(nonce)}",
        (_SH / "frame.sh").read_text(),
    ]
    seen = set()
    for check in checks:
        if check.id in seen:
            raise ValueError(f"check {check.id!r} is listed twice")
        seen.add(check.id)
        code = prepared(check)
        lines.append(
            f"fd_run {shlex.quote(check.id)} {check.timeout} {shlex.quote(code)}"
        )
    return "\n".join(lines) + "\n"


def prepared(check: Check) -> str:
    """What one collector's bash runs: helpers, its variables, then itself."""
    variables = []
    for name, value in check.variables.items():
        if isinstance(value, tuple):
            variables.append(f"{name}=({' '.join(shlex.quote(v) for v in value)})")
        else:
            variables.append(f"{name}={shlex.quote(value)}")
    code = "\n".join([_helpers(), *variables, check.collector])
    if len(code.encode()) > _MAX_CODE:
        raise ValueError(f"{check.id}: collector and variables exceed {_MAX_CODE} bytes")
    return code


def collect_all(
    machines: Iterable[Machine],
    checks: Sequence[Check],
    ssh_options: Sequence[str] = (),
    deadline: float = DEADLINE,
    limit: int = OUTPUT_LIMIT,
) -> list[MachineFacts]:
    """Collect from every machine in parallel, in the order given.

    Ctrl-C meanwhile stops every call, then raises KeyboardInterrupt.
    """
    machines = list(machines)
    if not machines:
        return []
    with stop.calls() as stopped, ThreadPoolExecutor(len(machines)) as pool:
        got = list(pool.map(
            lambda m: collect(m, checks, ssh_options, deadline, limit), machines
        ))
    if stopped.came:
        raise KeyboardInterrupt
    return got


def collect(
    machine: Machine,
    checks: Sequence[Check],
    ssh_options: Sequence[str] = (),
    deadline: float = DEADLINE,
    limit: int = OUTPUT_LIMIT,
    may_be_empty: Collection[str] = (),
) -> MachineFacts:
    """Run the checks that apply to one machine, in one call.

    may_be_empty names checks for which exit 0 with no output is a result,
    not unknown: the fixes a fix call runs before its re-checks (fix.py).
    """
    checks = [c for c in checks if c.applies_to(machine)]
    nonce = secrets.token_hex(16)
    script = build_script(checks, nonce).encode()
    checked_at = datetime.datetime.now(datetime.timezone.utc)
    cmd = command(machine, ssh_options)
    try:
        # Its own session, so a stopped call can be ended with all it started here.
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=Path.home(), start_new_session=True,
        )
    except OSError as e:
        return parse(machine, checks, nonce, "", f"cannot run {cmd[0]}: {e.strerror}",
                     None, None, checked_at, may_be_empty)

    try:
        out, err, stopped = _talk(proc, script, deadline, limit)
    except BaseException:
        # Ctrl-C outside stop.calls, in this thread: the call ends with it.
        _end(proc)
        proc.wait()
        raise
    return parse(
        machine, checks, nonce,
        out.decode("utf-8", "replace"), err.decode("utf-8", "replace"),
        proc.returncode, stopped, checked_at, may_be_empty,
    )


def _talk(proc: subprocess.Popen, script: bytes, deadline: float, limit: int):
    """Send the script and read the call's output, within the deadline and limit.

    Returns (stdout, the end of stderr, why the call was stopped or None). A
    stopped call is killed with everything it started here. Its pipes are
    closed, so a collector still running under its own timeout gets SIGPIPE on
    its next write rather than being waited for. Ctrl-C (stop.requested)
    stops it as the deadline does.
    """
    end = time.monotonic() + deadline
    out, err = bytearray(), bytearray()
    sent = 0
    stopped = None
    with selectors.DefaultSelector() as sel:
        sel.register(proc.stdin, selectors.EVENT_WRITE)
        sel.register(proc.stdout, selectors.EVENT_READ)
        sel.register(proc.stderr, selectors.EVENT_READ)
        while stopped is None and sel.get_map():
            left = end - time.monotonic()
            if stop.requested():
                stopped = stop.REASON
                break
            if left <= 0:
                stopped = f"cut off at the {deadline:g}s deadline"
                break
            for key, _ in sel.select(min(left, _STOP_POLL)):
                f = key.fileobj
                if f is proc.stdin:
                    try:
                        # Up to PIPE_BUF bytes never blocks once the pipe is writable.
                        sent += os.write(f.fileno(), script[sent:sent + select.PIPE_BUF])
                    except BrokenPipeError:
                        sent = len(script)
                    if sent >= len(script):
                        sel.unregister(f)
                        f.close()
                    continue
                chunk = os.read(f.fileno(), 65536)
                if not chunk:
                    sel.unregister(f)
                    continue
                if f is proc.stderr:
                    err += chunk
                    del err[:-_STDERR_KEEP]
                    continue
                if len(out) + len(chunk) > limit:
                    out += chunk[:limit - len(out)]
                    stopped = f"output over {_size(limit)}"
                    break
                out += chunk
    last = max(end, time.monotonic() + 0.1)
    while stopped is None:
        try:
            proc.wait(timeout=min(max(last - time.monotonic(), 0), _STOP_POLL))
            break
        except subprocess.TimeoutExpired:
            if stop.requested():
                stopped = stop.REASON
            elif time.monotonic() >= last:
                stopped = f"cut off at the {deadline:g}s deadline"
    if stopped is not None:
        _end(proc)
    for f in (proc.stdin, proc.stdout, proc.stderr):
        f.close()
    proc.wait()
    return bytes(out), bytes(err), stopped


def _end(proc: subprocess.Popen) -> None:
    """Kill the call with everything it started here."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _size(n: int) -> str:
    for unit, size in (("MiB", 1024 * 1024), ("KiB", 1024)):
        if n % size == 0:
            return f"{n // size} {unit}"
    return f"{n} bytes"


def parse(
    machine: Machine,
    checks: Sequence[Check],
    nonce: str,
    stdout: str,
    stderr: str,
    returncode: int | None,
    stopped: str | None,
    checked_at: datetime.datetime,
    may_be_empty: Collection[str] = (),
) -> MachineFacts:
    """Turn one call's output into facts per check, or unknown with a reason.

    returncode is None when the call could not be started. stopped says why
    the call was stopped (the deadline, the output limit), and is the reason
    for every check without a complete frame.
    """
    if stopped is not None:
        # The last line may have been cut short mid-way, "rc=137" to "rc=1".
        stdout = stdout[:stdout.rfind("\n") + 1]
    frames = _frames(stdout, nonce, {c.id for c in checks})
    # Far-side text that becomes a reason, escaped once here: it reaches
    # error messages as well as the results.
    call_error = _last_line(stderr)
    if call_error is not None:
        call_error = shown(call_error)
    for frame in frames.values():
        if frame.stderr is not None:
            frame.stderr = shown(frame.stderr)

    if not frames and not machine.local and returncode in (SSH_ERROR_RC, None):
        return MachineFacts(
            machine, checked_at,
            unreachable=call_error or f"ssh exited {returncode}",
        )

    if stopped is not None:
        cut_off = stopped
    elif call_error:
        cut_off = f"cut off: {call_error}"
    else:
        cut_off = "cut off"

    facts, unknown = {}, {}
    for check in checks:
        frame = frames.get(check.id)
        if frame is None or frame.rc is None:
            unknown[check.id] = cut_off
        elif frame.rc == 0:
            if check.id in may_be_empty or any(line.strip() for line in frame.lines):
                facts[check.id] = tuple(frame.lines)
            else:
                unknown[check.id] = "printed nothing"
        elif frame.rc == NEED_RC and frame.stderr:
            unknown[check.id] = frame.stderr
        elif frame.rc in TIMEOUT_RCS:
            unknown[check.id] = _with(f"timed out after {check.timeout}s", frame.stderr)
        else:
            unknown[check.id] = _with(f"exit {frame.rc}", frame.stderr)
    return MachineFacts(machine, checked_at, facts=facts, unknown=unknown)


@dataclass
class _Frame:
    lines: list[str] = field(default_factory=list)
    stderr: str | None = None
    rc: int | None = None  # None until its @@end line


def _frames(stdout: str, nonce: str, ids: set[str]) -> dict[str, _Frame]:
    """The frames in one call's stdout, by check id.

    Lines outside a frame are ignored. Only lines carrying the nonce are frame
    lines, so no fact can end a frame early or open one for another check.
    """
    begin = f"@@begin {nonce} "
    frames: dict[str, _Frame] = {}
    current = None
    # Split on newlines only: str.splitlines() would also split on \r and
    # other characters a fact may hold.
    for line in stdout.split("\n"):
        if line.startswith(begin) and line[len(begin):] in ids:
            current = line[len(begin):]
            frames[current] = _Frame()
            continue
        if current is None:
            continue
        frame = frames[current]
        if frame.stderr is None and line.startswith(f"@@stderr {nonce} {current} "):
            frame.stderr = line[len(f"@@stderr {nonce} {current} "):]
            continue
        end = f"@@end {nonce} {current} rc="
        if line.startswith(end) and line[len(end):].isdigit():
            frame.rc = int(line[len(end):])
            # The empty line frame.sh adds after output that ended in a newline.
            if frame.lines and frame.lines[-1] == "":
                frame.lines.pop()
            current = None
            continue
        frame.lines.append(line)
    return frames


def _last_line(text: str) -> str | None:
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    return lines[-1] if lines else None


def _with(reason: str, stderr: str | None) -> str:
    return f"{reason}: {stderr}" if stderr else reason
