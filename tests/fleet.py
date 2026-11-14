"""A fake fleet for tests: no ssh, no second machine (ticket 003).

FakeFleet gives every machine a throwaway fixture home and puts tests/bin/ssh
first on the PATH. That fake ssh records each call and runs the remote command
here, with HOME set to the machine's fixture home. tests/bin/xdg-terminal-exec,
also $TERMINAL, stands in for a terminal window: it runs nothing and fails,
so no test opens a real window unless it puts a fake terminal first.
tests/bin/systemctl and tests/bin/loginctl stand in for systemd in the same
way, so no test changes the real timers or lingering, and tests/bin/notify-send
for notifications, so none appears on the desktop. The local machine runs
with HOME set to its own fixture home in the same way, and no machine sees
the XDG_*_HOME variables of the person running the tests, which point into
their real home. A machine whose home is moved aside with unreachable()
answers like a machine that is off, until back() puts it back. The local
machine's ~/.config/fleet/hosts lists every machine, itself with target
local and the others by name; hosts() replaces it, or writes one for
another machine that runs Fleet doctor, such as a viewer.

A test that needs a fake of its own puts its directory in front of the
PATH, and never drops tests/bin from it. Should one do so anyway, the guard
(guard/sitecustomize.py) refuses to start a real terminal, ssh, systemctl,
loginctl or notify-send, in the test process and, through PYTHONPATH, in every
bin/fleetdoctor started inside the fake fleet.

No test sees the caller's GIT_* or SSH_* variables either: GIT_SSH_COMMAND
or GIT_DIR would send a git inside a fixture to a real ssh or another repo,
and SSH_AUTH_SOCK would hand it the caller's agent. $EDITOR is
tests/bin/editor, which opens nothing and fails, for the same reason as the
terminal, and the caller's $VISUAL, which would win over it, is gone. A test that needs any of these sets its own after the fleet's.

    class MyTest(FleetTest):
        def test_something(self):
            self.fleet.write("bench", ".config/x/hosts", "a\\n")
            facts = collect.collect_all(self.fleet.machines, checks)
            self.assertEqual(len(self.fleet.calls("bench")), 1)
"""

import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fleetdoctor import fix
from fleetdoctor.config import Machine

BIN = Path(__file__).resolve().parent / "bin"
GUARD = Path(__file__).resolve().parent / "guard"


class FakeFleet:
    def __init__(self, names=("anvil", "bench", "crate"), local="anvil"):
        self.root = Path(tempfile.mkdtemp(prefix="fleetdoctor-test-"))
        self.local = local
        (self.root / "calls").mkdir()
        self.machines = tuple(Machine(n, local=n == local) for n in names)
        for name in names:
            self.home(name).mkdir(parents=True)
        if local is not None:
            self.hosts("".join(f"{n} {'local' if n == local else n}\n" for n in names))
        env = {
            "PATH": f"{BIN}{os.pathsep}{os.environ.get('PATH', '')}",
            "FD_FAKE_FLEET": str(self.root),
            "TERMINAL": str(BIN / "xdg-terminal-exec"),
            "EDITOR": str(BIN / "editor"),
            "PYTHONPATH": os.pathsep.join(
                p for p in (str(GUARD), os.environ.get("PYTHONPATH", "")) if p),
        }
        if local is not None:
            env["HOME"] = str(self.home(local))
        self._env = mock.patch.dict(os.environ, env)

    def __enter__(self):
        self._env.start()
        for key in [k for k in os.environ if k.startswith(("GIT_", "SSH_"))
                    or k.startswith("XDG_") and k.endswith("_HOME") or k == "VISUAL"]:
            del os.environ[key]  # the patch puts them back when it stops
        return self

    def __exit__(self, *exc):
        self._env.stop()
        shutil.rmtree(self.root)

    def hosts(self, text: str, name: str | None = None) -> Path:
        """Replace a machine's hosts file, the local machine's by default."""
        return self.write(name or self.local, ".config/fleet/hosts", text)

    def copy_hosts(self, name: str) -> Path:
        """A hosts file on another machine that runs Fleet doctor, such as a
        viewer, listing every machine and none of them as that one."""
        return self.hosts("".join(f"{m.name} {m.name}\n" for m in self.machines), name)

    def machine(self, name: str) -> Machine:
        return next(m for m in self.machines if m.name == name)

    def home(self, name: str) -> Path:
        return self.root / "homes" / name

    def unreachable(self, name: str) -> None:
        off = self.root / "off" / name
        off.parent.mkdir(exist_ok=True)
        self.home(name).rename(off)

    def back(self, name: str) -> None:
        """The machine answers again, its home as unreachable() left it."""
        (self.root / "off" / name).rename(self.home(name))

    def offline(self, error: str) -> None:
        """Every ssh call from here fails with this error, until online()."""
        (self.root / "offline").write_text(error + "\n")

    def online(self) -> None:
        (self.root / "offline").unlink()

    def path(self, name: str, rel: str) -> Path:
        """A path in a machine's home. rel is relative, as "~/" would be."""
        if os.path.isabs(rel) or ".." in Path(rel).parts:
            raise ValueError(f"fixture paths stay inside the home: {rel!r}")
        return self.home(name) / rel

    def write(self, name: str, rel: str, text: str = "", mode: int | None = None) -> Path:
        path = self.path(name, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if mode is not None:
            path.chmod(mode)
        return path

    def mkdir(self, name: str, rel: str) -> Path:
        path = self.path(name, rel)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def link(self, name: str, rel: str, target: str | os.PathLike) -> Path:
        """A symlink at rel pointing at target, written exactly as given."""
        path = self.path(name, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(target)
        return path

    def calls(self, alias: str | None = None) -> list[list[str]]:
        """The arguments of each fake ssh call, for one alias or all."""
        calls = []
        for f in sorted((self.root / "calls").iterdir()):
            args = f.read_bytes().decode().split("\0")[:-1]
            if alias is None or ("--" in args and args[args.index("--") + 1] == alias):
                calls.append(args)
        return calls


def snapshot(root: Path, times: bool = False) -> dict[str, tuple]:
    """Every path under root, .git included: its kind, its target or content,
    and its permission bits, without following links. With times, each
    path's modification time too, in nanoseconds."""
    seen = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(dirpath, name)
            st = path.lstat()
            if stat.S_ISLNK(st.st_mode):
                what = ("link", os.readlink(path))
            elif stat.S_ISDIR(st.st_mode):
                what = ("dir",)
            elif stat.S_ISREG(st.st_mode):
                what = ("file", path.read_bytes())
            else:
                what = ("other", stat.S_IFMT(st.st_mode))
            what += (stat.S_IMODE(st.st_mode),)
            if times:
                what += (st.st_mtime_ns,)
            seen[str(path.relative_to(root))] = what
    return seen


def machine_states(stored) -> dict[str, str]:
    """Machine name to its state, in results a run wrote."""
    return {n: m.state for n, m in stored.machines.items()}


def fix_log(state: Path) -> list[list[str]]:
    """The fix log in the state dir, each line split into its fields; none
    when there is no log."""
    path = state / fix.LOG
    if not path.exists():
        return []
    return [line.split("\t") for line in path.read_text().splitlines()]


class FleetTest(unittest.TestCase):
    """A TestCase with a FakeFleet, self.fleet, set up for each test."""

    names = ("anvil", "bench", "crate")
    local = "anvil"

    def setUp(self):
        self.fleet = FakeFleet(self.names, self.local)
        self.enterContext(self.fleet)
