"""A guard that keeps tests from starting a real terminal, ssh, systemd or
notification.

The fakes in tests/bin stand in for xdg-terminal-exec, ssh, systemctl,
loginctl and notify-send only while tests/bin is first on the PATH. A test
that drops it, in its own process or for a bin/fleetdoctor it starts, would
reach the real ones: a real window, an ssh call with the user's own config,
the user's timers, a notification on their desktop. So every subprocess.Popen (subprocess.run too) refuses to start one
of those, or the command $TERMINAL names, from anywhere but tests/bin and
the temp dir the fixtures live in. A refused start says so on stderr and
raises, so the test fails loudly.

tests/__init__.py installs it in the test process. FakeFleet puts this
directory on PYTHONPATH, so Python loads it as sitecustomize in every
bin/fleetdoctor started inside the fake fleet, and installs it there when
FD_FAKE_FLEET is set.
"""

import os
import shlex
import shutil
import subprocess
import sys
import tempfile

GUARDED = ("xdg-terminal-exec", "ssh", "systemctl", "loginctl", "notify-send")
BIN = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    os.pardir, "bin"))


class Refused(RuntimeError):
    """A test tried to start a real terminal, ssh, systemd or notify-send."""


def check(args, env=None) -> None:
    """Raise Refused when args would start a guarded program from outside
    tests/bin and the temp dir. env is the child's, else this process's."""
    env = os.environ if env is None else env
    if isinstance(args, (str, bytes, os.PathLike)):
        args = [args]
    args = list(args)
    if not args:
        return
    program = os.fsdecode(args[0])
    try:
        terminal = shlex.split(env.get("TERMINAL", ""))[:1]
    except ValueError:
        terminal = []
    names = {*GUARDED, *(os.path.basename(t) for t in terminal)}
    if os.path.basename(program) not in names:
        return
    found = program if "/" in program else shutil.which(
        program, path=env.get("PATH", os.defpath))
    if found is None:
        return  # starting it fails anyway
    real = os.path.realpath(found)
    for allowed in (BIN, os.path.realpath(tempfile.gettempdir())):
        if real.startswith(allowed + os.sep):
            return
    message = (f"test guard: refusing to start {real}, outside tests/bin and the "
               "fixtures; keep tests/bin first on the PATH")
    sys.stderr.write(message + "\n")
    sys.stderr.flush()
    raise Refused(message)


def install() -> None:
    """Make every subprocess.Popen check what it starts first."""
    if getattr(subprocess.Popen, "_fd_guarded", False):
        return
    start = subprocess.Popen.__init__

    def __init__(self, args, *rest, **kwargs):
        check(args, kwargs.get("env"))
        start(self, args, *rest, **kwargs)

    subprocess.Popen.__init__ = __init__
    subprocess.Popen._fd_guarded = True


if os.environ.get("FD_FAKE_FLEET"):
    install()


# Every viewer in the fake fleet runs on this one host, so a test names each
# in the environment.
if os.environ.get("FD_FAKE_HOSTNAME"):
    import socket

    socket.gethostname = lambda: os.environ["FD_FAKE_HOSTNAME"]
