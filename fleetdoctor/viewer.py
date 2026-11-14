"""Viewer mode (ticket 018): on a viewer, every command runs on the main machine.

A viewer's config names the main machine (main), where fleetdoctor is there
(main_command) and its own ssh_options. Each command goes to the main machine
in one ssh call, with the check call's fixed options (collect.SSH) and the
viewer's ssh_options, and runs there under nice. Its output and exit code
come back unchanged. The command line travels base64 to a fixed bash -c, as
a needs-key fix's does (key.py), so no login shell on the main machine reads
its quotes. Commands that ask use ssh -t when there is a terminal here, so
the question appears in front of the user.

ssh exits 255 when it cannot reach the main machine, or loses it: that is an
error, exit 2, with ssh's error, and nothing here stands in for the results.
Any other exit code but 0, 1 and 2 means fleetdoctor did not run there.

A needs-key fix needs the user's key, which is on the machine they are at.
So the main machine hands such a fix back instead of running it: after the
other fixes, fix prints one hand-back line, marked with a nonce made here for
this call, holding each fix's script. The viewer runs each script in front
of the user with their own ssh (key.in_front), then asks the main machine to
re-check (the handed command), which records and logs the outcomes. A fix
for the viewer's own machine, the one its config names as machine, runs here
without ssh, as one for the main machine does there.
"""

import base64
import json
import os
import re
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Sequence

from fleetdoctor import collect, key
from fleetdoctor.config import Config, is_alias
from fleetdoctor.show import EXIT_ERROR, plain

MARK = "@@fleetdoctor-hand-back"
TOKEN = re.compile(r"[0-9a-f]{32}")
# Bytes of a hand-back kept: several scripts, each under key's limit.
_HAND_BACK_LIMIT = 16 * 1024 * 1024
# Bytes of the call's own stderr kept, from its end, for ssh's error.
_STDERR_KEEP = 64 * 1024
# Seconds a call that nobody watches (ask) may take.
_ASK_TIMEOUT = 120


class ViewerError(Exception):
    """The command did not run on the main machine. str() is the message."""


class NoAnswer(ViewerError):
    """The call reached the main machine, or ran out of time, without an
    answer that can be used (ask)."""


def command(cfg: Config, argv: Sequence[str], tty: bool = False) -> list[str]:
    """The ssh call that runs fleetdoctor on the main machine with argv."""
    where = cfg.main_command
    if where.startswith("~/"):
        where = "~/" + shlex.quote(where[2:])  # ~ expands there, the rest is as written
    elif where != "~":
        where = shlex.quote(where)
    ssh = list(collect.SSH)
    if tty:
        # Without LogLevel=ERROR, ssh -t ends each answer with "Connection to
        # <main> closed."; its errors still show.
        i = ssh.index("-T")
        ssh[i:i + 1] = ["-t", "-o", "LogLevel=ERROR"]
    script = f"exec nice -n 10 {where} {shlex.join(argv)}"
    return [*ssh, *cfg.ssh_options, "--", cfg.target(cfg.main), key.packed(script)]


def pass_through(cfg: Config, argv: Sequence[str], *, asks: bool = False,
                 hand_back: bool = False) -> int:
    """Run the command on the main machine; its exit code, or ViewerError.

    asks: it may ask the user, so it gets a terminal there when there is one
    here. hand_back: the main machine may hand needs-key fixes back, to run
    here.
    """
    viewer = ["--from-viewer", socket.gethostname()]
    nonce = secrets.token_hex(16) if hand_back else None
    if nonce is not None:
        viewer += ["--hand-back", nonce]
    tty = asks and sys.stdin.isatty()
    rc, err, handed = _call(command(cfg, [*viewer, *argv], tty), nonce)
    rc = _exit(cfg, rc, err)
    if handed is None or rc == EXIT_ERROR:
        return rc
    token, ran = _run(cfg, handed)
    again, err, _ = _call(command(cfg, [*viewer[:2], "handed", token, json.dumps(ran)]))
    again = _exit(cfg, again, err, " to re-check; fleetdoctor check looks again")
    return again if again == EXIT_ERROR else max(rc, again)


def ask(cfg: Config, argv: Sequence[str]) -> tuple[int, bytes, str | None]:
    """Run the command on the main machine for this machine to read, as the
    notification timer does: its exit code, its output, and the last line
    of its stderr.

    Exit 255 is ssh's: the main machine was not reached. No answer in time,
    or any other code but 0, 1 and 2, is NoAnswer. ViewerError is a call
    that could not be made from here.
    """
    try:
        cmd = command(cfg, ["--from-viewer", socket.gethostname(), *argv])
    except ValueError as e:
        raise ViewerError(f"the command does not fit in one call: {e}") from None
    try:
        done = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=_ASK_TIMEOUT)
    except OSError as e:
        raise ViewerError(f"cannot run {cmd[0]}: {e.strerror}") from None
    except subprocess.TimeoutExpired:
        raise NoAnswer(f"the main machine, {cfg.main}, gave no answer in "
                       f"{_ASK_TIMEOUT}s") from None
    lines = [x.strip() for x in done.stderr.decode(errors="replace").split("\n") if x.strip()]
    err = plain(lines[-1]) if lines else None
    if done.returncode != collect.SSH_ERROR_RC:
        try:
            _exit(cfg, done.returncode, err)
        except ViewerError as e:
            raise NoAnswer(str(e)) from None
    return done.returncode, done.stdout, err


def hand_back(nonce: str, token: str, fixes: list[dict]) -> str:
    """The line the main machine prints to hand fixes back, for _run to read.

    Each fix: finding and kind; machine, and main when that is the main
    machine; script, which runs there; then and then_what, a script for the
    main machine after it exited 0, or None.
    """
    data = json.dumps({"token": token, "fixes": fixes}).encode()
    return f"{MARK} {nonce} {base64.b64encode(data).decode()}\n"


def _exit(cfg: Config, rc: int, err: str | None, doing: str = "") -> int:
    if rc == collect.SSH_ERROR_RC:
        raise ViewerError(f"cannot reach the main machine, {cfg.main}{doing}: "
                          f"{err or 'ssh exited 255'}")
    if rc < 0:
        raise ViewerError(f"the call to the main machine, {cfg.main}, was stopped "
                          f"({signal.Signals(-rc).name})")
    if rc not in (0, 1, 2):
        said = f": {err}" if err else ""
        raise ViewerError(f"fleetdoctor did not run on {cfg.main}{said} "
                          f"({cfg.main_command} exited {rc}); main_command in "
                          f"{cfg.path} says where it is there")
    return rc


def _call(cmd: list[str], nonce: str | None = None) -> tuple[int, str | None, bytes | None]:
    """Run the ssh call, passing its output on as it comes.

    Returns its exit code, the last line of its stderr, and what followed
    the hand-back mark when nonce is given and the mark came, else None.
    Ctrl-C meanwhile goes to ssh, which passes it on, not to this process.
    """
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        raise ViewerError(f"cannot run {cmd[0]}: {e.strerror}") from None
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        tail = bytearray()
        errs = threading.Thread(target=_relay, args=(proc.stderr, sys.stderr, None, tail))
        errs.start()
        mark = None if nonce is None else f"{MARK} {nonce} ".encode()
        handed = _relay(proc.stdout, sys.stdout, mark)
        errs.join()
        rc = proc.wait()
    finally:
        signal.signal(signal.SIGINT, before)
        proc.stdout.close()
        proc.stderr.close()
    lines = [x.strip() for x in tail.decode(errors="replace").split("\n") if x.strip()]
    return rc, plain(lines[-1]) if lines else None, handed


def _relay(stream, out, mark: bytes | None = None,
           tail: bytearray | None = None) -> bytes | None:
    """Copy stream to out as it comes, until mark; what follows mark, or None.

    tail, when given, keeps the end of what was copied.
    """
    fd = stream.fileno()
    held = b""  # the end of what came, while it could be the start of mark
    while chunk := os.read(fd, 65536):
        if tail is not None:
            tail += chunk
            del tail[:-_STDERR_KEEP]
        data = held + chunk
        if mark is not None:
            at = data.find(mark)
            if at >= 0:
                _write(out, data[:at])
                rest = bytearray(data[at + len(mark):])
                while chunk := os.read(fd, 65536):
                    if len(rest) <= _HAND_BACK_LIMIT:
                        rest += chunk
                return bytes(rest)
            keep = next((n for n in range(min(len(mark) - 1, len(data)), 0, -1)
                         if data.endswith(mark[:n])), 0)
            data, held = data[:len(data) - keep], data[len(data) - keep:]
        _write(out, data)
    _write(out, held)
    return None


def _write(out, data: bytes) -> None:
    if not data:
        return
    buffer = getattr(out, "buffer", None)
    if buffer is None:  # a stream without bytes, as in the tests
        out.write(data.decode(errors="replace"))
        out.flush()
        return
    out.flush()
    buffer.write(data)
    buffer.flush()


def _run(cfg: Config, handed: bytes) -> tuple[str, list[list[int | str] | str]]:
    """Run each fix handed back in front of the user, through their own ssh,
    or here when it is for this machine.

    Returns the hand-back's token and, for each fix, what key.in_front
    returned: the exit codes, or why it did not run.
    """
    try:
        line = handed.split(b"\n", 1)[0].strip()
        if len(line) > _HAND_BACK_LIMIT:
            raise ValueError("too long")
        data = json.loads(base64.b64decode(line, validate=True))
        token, fixes = data["token"], data["fixes"]
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            raise ValueError("no token")
        for x in fixes:
            if not (is_alias(x["machine"]) and isinstance(x["main"], bool)
                    and all(isinstance(x[k], str) for k in ("finding", "kind", "script"))
                    and (x["then"] is None or isinstance(x["then"], str)
                         and isinstance(x["then_what"], str))):
                raise ValueError("a fix that does not read")
    except (ValueError, KeyError, TypeError) as e:
        raise ViewerError(f"the needs-key fixes {cfg.main} handed back do not read "
                          f"({e}); nothing ran here") from None

    ran: list[list[int | str] | str] = []
    with key.scratch() as tmp:
        for i, x in enumerate(fixes):
            name = cfg.main if x["main"] else x["machine"]
            # Never the main machine's fixes, whatever machine says.
            here = not x["main"] and name == cfg.machine
            target = cfg.target(name)
            if not here and target is None:
                ran.append(f"{name} is not in this machine's hosts file, so it has no "
                           "ssh target here")
                continue
            where = "here" if here else f"on {name} through your own ssh"
            print(f"{plain(x['finding'])}: {plain(x['kind'])} runs {where}, so your key "
                  "can be asked for", flush=True)
            if x["then"] is not None:
                print(f"then {plain(x['then_what'])} runs on {cfg.main} through your "
                      "own ssh, which can ask for it too", flush=True)
            try:
                argv = (["bash", "-c", x["script"]] if here
                        else key.over_ssh(target, x["script"]))
                then = (None if x["then"] is None
                        else key.over_ssh(cfg.target(cfg.main), x["then"]))
            except ValueError as e:
                ran.append(f"it does not fit in one command: {e}")
                continue
            codes = tmp / str(i)
            codes.mkdir()
            ran.append(key.in_front(argv, then, codes))
    return token, ran
