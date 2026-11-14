"""Config loading and validation, and the one way it is written.

The only module that reads the config file, and the list of machines. Everything
else gets a Config with every default filled in, so no other code reads TOML or
guesses a default.

The machines are the lines of ~/.config/fleet/hosts, the list every Fleet tool
shares (https://github.com/Frestina/fleet/blob/main/HOSTS.md), each named by
its label and reached with ssh at its target. On the main machine the config's
skip leaves some of them out; on a viewer, main names the main machine's line.
Fleet doctor writes the hosts file only when there is none (ensure_hosts, for
init), and never after.

Fleet doctor writes to the config only by appending a [[leave]] or an
[[approve]] table (add_leave, add_approve), so every byte the user wrote
stays as it was, and by writing a new one where there is none (create, for
init).

Paths stay as written (~/...): they are expanded on the machine they apply to.
"""

import contextlib
import datetime
import fcntl
import os
import re
import shlex
import socket
import stat
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_MAIN_COMMAND = "~/.local/bin/fleetdoctor"

MODES = ("manual", "auto")
NOTIFY = ("auto", "badge", "notification", "both")
FIX_CLASSES = ("normal", "destructive", "needs_key")
LEAVE_SCOPES = ("as-is", "always")
# Bytes of a [[check]]'s run or fix snippet. collect.py refuses a collector
# (or fix) over 100,000 bytes with its helpers and variables, so this leaves
# room for them.
MAX_RUN = 64 * 1024

# Built-in fix kinds from the spec's check table. User checks add user.<name>.
FIX_KINDS = (
    "stow.link",
    "stow.unlink",
    "stow.remove-stale-link",
    "stow.replace",
    "stow.adopt",
    "git.push",
    "git.pull-ff",
    "file.copy",
    "bin.remove-dangling-link",
)

# ssh options that take an argument, and those that do not (OpenSSH getopt).
_SSH_WITH_ARG = set("bceilmopBDEFIJLOPQRSwW")
_SSH_FLAGS = set("1246afgknqstvxACGKMNTVXYy")
# Options that stop the remote command from running or replace it. The call
# would come back with no frames, so every check would read "cut off".
_SSH_NO_COMMAND = set("NnfGVWsOQ")

# An ssh alias. No ":" or "*", which finding ids use.
_ALIAS = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DURATION = re.compile(r"(?:\d+[smhd])+")
_DURATION_PART = re.compile(r"(\d+)([smhd])")
_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}

_MAIN_KEYS = (
    "mode",
    "unattended",
    "notify",
    "stale_after",
    "ssh_options",
    "skip",
    "stow",
    "repo",
    "file",
    "tool",
    "check",
    "approve",
    "leave",
)
_VIEWER_KEYS = ("main", "main_command", "ssh_options")

_REQUIRED = object()


class ConfigError(Exception):
    """The config is missing, unsafe or invalid. str() is the message to show."""


@dataclass(frozen=True)
class Machine:
    """A line of the hosts file: its label, whether it is this machine, and
    what ssh is given to reach it when that is not the label."""

    name: str
    local: bool = False
    target: str = ""

    @property
    def ssh_target(self) -> str:
        return self.target or self.name


@dataclass(frozen=True)
class Stow:
    dir: str
    packages: str | tuple[str, ...] = "all"
    only: dict[str, tuple[str, ...]] = field(default_factory=dict)
    scan_depth: int = 4


@dataclass(frozen=True)
class Repo:
    path: str
    reference: str = "upstream"
    fetch: bool = False
    local_work: bool = True  # False: no uncommitted or unpushed findings


@dataclass(frozen=True)
class File:
    path: str
    machines: tuple[str, ...]
    same: bool = True


@dataclass(frozen=True)
class Tool:
    name: str
    command: str | None = None
    path: str | None = None
    version_file: str | None = None
    process: str | None = None
    machines: tuple[str, ...] | None = None  # where it is expected; None is all


@dataclass(frozen=True)
class Check:
    name: str
    run: str
    machines: tuple[str, ...]
    compare: bool = False
    fix: str | None = None
    fix_class: str | None = None


@dataclass(frozen=True)
class Approve:
    fix: str
    machines: tuple[str, ...]


@dataclass(frozen=True)
class Leave:
    finding: str
    scope: str = "as-is"
    fingerprint: str | None = None
    note: str = ""
    added: datetime.date | None = None


@dataclass(frozen=True)
class Config:
    """One loaded config. A viewer's has `main` set, no machines, and only
    main_command and ssh_options besides.

    hosts is every line of the hosts file. machines is what the main machine
    checks: hosts without skip.
    """

    path: Path
    main: str | None = None
    main_command: str = DEFAULT_MAIN_COMMAND
    # On a viewer: its own label, the hosts file's line for this machine.
    machine: str | None = None
    mode: str = "manual"
    unattended: bool = False
    notify: str = "auto"
    stale_after: datetime.timedelta = datetime.timedelta(hours=2)
    ssh_options: tuple[str, ...] = ()
    hosts: tuple[Machine, ...] = ()
    machines: tuple[Machine, ...] = ()
    stow: Stow | None = None
    repos: tuple[Repo, ...] = ()
    files: tuple[File, ...] = ()
    tools: tuple[Tool, ...] = ()
    checks: tuple[Check, ...] = ()
    approvals: tuple[Approve, ...] = ()
    leaves: tuple[Leave, ...] = ()

    @property
    def is_viewer(self) -> bool:
        return self.main is not None

    @property
    def machine_names(self) -> tuple[str, ...]:
        return tuple(m.name for m in self.machines)

    @property
    def local_machine(self) -> str | None:
        """The name of the checked machine that is this one, the main machine."""
        return next((m.name for m in self.machines if m.local), None)

    def target(self, name: str) -> str | None:
        """What ssh is given for the hosts line labelled name, or None."""
        return next((m.ssh_target for m in self.hosts if m.name == name), None)


def config_home() -> Path:
    """$XDG_CONFIG_HOME, else ~/.config."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(base):  # the XDG spec says to ignore relative paths
        base = os.path.join(Path.home(), ".config")
    return Path(base)


def config_path() -> Path:
    """fleet/doctor/config.toml in config_home()."""
    return config_home() / "fleet" / "doctor" / "config.toml"


def hosts_path() -> Path:
    """The list of machines every Fleet tool shares: fleet/hosts in config_home()."""
    return config_home() / "fleet" / "hosts"


# The header every Fleet tool writes into a new hosts file (HOSTS.md).
HOSTS_TEMPLATE = """\
# Your machines, one per line, read by every Fleet tool:
#
#   <label>  <ssh target>  [<hostname>]
#
# The target is whatever you would type after `ssh`. The line whose hostname
# is the machine a tool runs on is read there without ssh, so the same file
# works when copied to your other machines.
# Format: https://github.com/Frestina/fleet/blob/main/HOSTS.md
#
# For example:
#
#   desktop     desktop.lan      desktop
#   homeserver  me@192.0.2.10    homeserver

{short}  {short}  {name}
"""


def this_machine() -> Machine:
    """This machine as a new hosts file lists it: by its short hostname."""
    short = socket.gethostname().split(".")[0]
    return Machine(short, local=True, target=short)


def ensure_hosts() -> bool:
    """Write the hosts file with this machine in it when there is none, never
    over one, or a link to one. Whether it wrote it."""
    path = hosts_path()
    name = socket.gethostname()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "x") as f:
            f.write(HOSTS_TEMPLATE.format(short=name.split(".")[0], name=name))
    except FileExistsError:
        return False
    except OSError as e:
        raise ConfigError(f"cannot write {path}: {e.strerror}") from None
    return True


def hosts() -> tuple[Machine, ...]:
    """Every line of the hosts file, as HOSTS.md says to read it, or
    ConfigError saying why not."""
    path = hosts_path()
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        raise ConfigError(
            f"no list of machines at {path}; fleetdoctor init writes one"
        ) from None
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e.strerror}") from None
    with f:
        _check_safe(path, os.fstat(f.fileno()), "it says where checks and fixes run")
        raw = f.read()
    try:
        text = raw.decode()
    except UnicodeDecodeError as e:
        raise ConfigError(f"{path}: not UTF-8 ({e.reason} at byte {e.start})") from None
    here = socket.gethostname()
    out: list[Machine] = []
    for n, line in enumerate(text.splitlines(), 1):
        words = line.split("#", 1)[0].split()
        if not words:
            continue
        where = f"{path} line {n}"
        label, target, hostname = (words + [None, None])[:3]
        if target is None:
            raise ConfigError(f"{where}: {label!r} has no ssh target")
        if not is_alias(label):
            raise ConfigError(
                f"{where}: {label!r} cannot be a machine's name in Fleet "
                "doctor (letters, digits, '.', '_' and '-', starting with a letter or digit)"
            )
        if any(m.name == label for m in out):
            raise ConfigError(f"{where}: {label} is listed twice")
        if target.startswith("-") or _CONTROL.search(target):
            raise ConfigError(f"{where}: {target!r} is not an ssh target")
        local = target == "local" or hostname in (here, here.split(".")[0])
        out.append(Machine(label, local, "" if target in ("local", label) else target))
    local = [m.name for m in out if m.local]
    if len(local) > 1:
        raise ConfigError(
            f"{path}: {', '.join(local)} are each this machine (target local, or "
            "this machine's hostname); only one line can be"
        )
    return tuple(out)


def load(path: Path | str | None = None) -> Config:
    """Read and validate the config, or raise ConfigError saying why not."""
    path = config_path() if path is None else Path(path)
    try:
        f = open(path, "rb")
    except FileNotFoundError:
        raise ConfigError(
            f"no config at {path}; run fleetdoctor init to make one"
        ) from None
    except OSError as e:
        raise ConfigError(f"cannot read {path}: {e.strerror}") from None
    with f:
        # Checked on the open file, so it cannot be swapped between check and read.
        _check_safe(path, os.fstat(f.fileno()))
        return _loads(f.read(), path)


def _loads(text: bytes, path: Path, machines: tuple[Machine, ...] | None = None) -> Config:
    try:
        data = tomllib.loads(text.decode())
    except UnicodeDecodeError as e:
        raise ConfigError(f"{path}: not UTF-8 ({e.reason} at byte {e.start})") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from None
    for key, why in (("machines", "the machines are the hosts file, "
                                  f"{hosts_path()}; remove [machines], and list in "
                                  "skip = [...] any there Fleet doctor should not check"),
                     ("machine", "the hosts file says which machine this is, by its "
                                 "hostname; remove machine =")):
        if key in data:
            raise ConfigError(f"{path}: {key}: is gone: {why}")
    if machines is None:
        machines = hosts()  # its messages name the hosts file
    try:
        return _parse(data, path, machines)
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None


def from_text(text: str, path: Path | str | None = None,
              machines: tuple[Machine, ...] | None = None) -> Config:
    """The config text would be at path, or ConfigError; nothing is written.

    The machines are the hosts file's, read now, unless given.
    """
    return _loads(text.encode(), config_path() if path is None else Path(path), machines)


def create(text: str, path: Path | str | None = None) -> Config:
    """Write text as a new config, mode 600; return it as loaded.

    Only a text that loads is written, and never over anything already at
    path, even a link to nothing: then ConfigError, and nothing changed.
    """
    path = config_path() if path is None else Path(path)
    from_text(text, path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        f = open(path, "x", opener=lambda p, flags: os.open(p, flags, 0o600))
    except FileExistsError:
        raise ConfigError(f"{path} is there already; it was not changed") from None
    except OSError as e:
        raise ConfigError(f"cannot write {path}: {e.strerror}") from None
    try:
        with f:
            os.fchmod(f.fileno(), 0o600)  # whatever the umask
            f.write(text)
    except OSError as e:
        path.unlink(missing_ok=True)  # this made it, so nothing else is in it
        raise ConfigError(f"cannot write {path}: {e.strerror}; nothing was written") from None
    return load(path)


def add_leave(rule: Leave, path: Path | str | None = None) -> Config:
    """Append rule to the config as a [[leave]] table; return the config after."""
    return _append(_leave_table(rule), lambda cfg: cfg.leaves[-1:] == (rule,),
                   "leave it rules", path)


def add_approve(rule: Approve, path: Path | str | None = None) -> Config:
    """Append rule to the config as an [[approve]] table; return the config after."""
    return _append(_approve_table(rule), lambda cfg: cfg.approvals[-1:] == (rule,),
                   "approvals", path)


def _append(added: bytes, reads_back, what: str, path: Path | str | None) -> Config:
    """Append a table to the config; return the config after.

    Every byte already in the file stays as it was: the table only goes after
    them. The file is locked (flock on the file itself) while it is read,
    written and loaded again. When the file does not load after the write,
    or reads_back(config) says it does not end with the rule, what was
    appended is cut off again and ConfigError says why.
    """
    path = config_path() if path is None else Path(path)
    with _locked(path) as fd:
        before = _read(fd)
        cfg = _loads(before, path)
        if cfg.is_viewer:
            raise ConfigError(f"{path} is a viewer's config; {what} belong in "
                              "the main machine's")
        sep = b"" if not before or before.endswith(b"\n\n") else (
            b"\n" if before.endswith(b"\n") else b"\n\n")
        text = sep + added
        os.write(fd, text)  # O_APPEND: at the end, whatever the offset
        os.fsync(fd)
        after = _read(fd)
        try:
            cfg = _loads(after, path)
            if not reads_back(cfg):
                raise ConfigError(f"{path}: the rule written does not read back as written")
        except ConfigError as e:
            if after == before + text:  # cut off only what this wrote
                os.ftruncate(fd, len(before))
                os.fsync(fd)
                raise ConfigError(f"{e}; the rule was taken out again") from None
            raise
    return cfg


def _leave_table(rule: Leave) -> bytes:
    lines = ["[[leave]]", f"finding = {quoted(rule.finding, 'finding')}",
             f"scope = {quoted(rule.scope, 'scope')}"]
    if rule.fingerprint is not None:
        lines.append(f"fingerprint = {quoted(rule.fingerprint, 'fingerprint')}")
    if rule.note:
        lines.append(f"note = {quoted(rule.note, 'note')}")
    if rule.added is not None:
        lines.append(f"added = {rule.added.isoformat()}")
    return ("\n".join(lines) + "\n").encode()


def _approve_table(rule: Approve) -> bytes:
    machines = ", ".join(quoted(m, "machine") for m in rule.machines)
    return (f"[[approve]]\nfix = {quoted(rule.fix, 'fix')}\n"
            f"machines = [{machines}]\n").encode()


def quoted(text: str, what: str) -> str:
    """text as a TOML basic string, with every control character escaped."""
    try:
        text.encode()
    except UnicodeEncodeError:
        raise ConfigError(f"the {what} is not valid text: {text!r}") from None
    escaped = "".join(
        "\\" + c if c in '"\\' else
        f"\\u{ord(c):04x}" if ord(c) < 0x20 or ord(c) == 0x7f else c
        for c in text)
    return f'"{escaped}"'


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[int]:
    """The config open for appending, flocked, and safe to read (_check_safe).

    An editor saves by writing a new file and renaming it over the old one,
    so a lock on the old file guards nothing: then it is opened again.
    """
    while True:
        try:
            fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CLOEXEC)
        except FileNotFoundError:
            raise ConfigError(f"no config at {path}; run fleetdoctor init to make one") from None
        except OSError as e:
            raise ConfigError(f"cannot write {path}: {e.strerror}") from None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            st = os.fstat(fd)
            try:
                now = os.stat(path)
            except FileNotFoundError:
                now = None
            if now is not None and (now.st_dev, now.st_ino) == (st.st_dev, st.st_ino):
                _check_safe(path, st)
                yield fd
                return
        finally:
            os.close(fd)  # closing it releases the lock


def _read(fd: int) -> bytes:
    chunks = []
    offset = 0
    while chunk := os.pread(fd, 1 << 16, offset):
        chunks.append(chunk)
        offset += len(chunk)
    return b"".join(chunks)


def _check_safe(path: Path, st: os.stat_result,
                why: str = "it holds code that runs on every machine") -> None:
    if not stat.S_ISREG(st.st_mode):
        raise ConfigError(f"refusing to run: {path} is not a regular file")
    if st.st_uid != os.getuid():
        raise ConfigError(
            f"refusing to run: {path} is owned by uid {st.st_uid}, not by you "
            f"(uid {os.getuid()}); {why}"
        )
    if st.st_mode & 0o022:
        raise ConfigError(
            f"refusing to run: {path} is writable by group or others "
            f"(mode {stat.S_IMODE(st.st_mode):03o}); {why}. "
            f"Fix it with: chmod go-w {shlex.quote(str(path))}"
        )


def _parse(data: dict, path: Path, hosts: tuple[Machine, ...]) -> Config:
    if "main" in data:
        return _viewer(data, path, hosts)
    return _main(data, path, hosts)


def _viewer(data: dict, path: Path, hosts: tuple[Machine, ...]) -> Config:
    for key in data:
        if key in _MAIN_KEYS and key not in _VIEWER_KEYS:
            raise ConfigError(
                f"{_join('', key)}: belongs in the main machine's config, and this "
                "is a viewer's (it has main =)"
            )
    _known_keys(data, "", _VIEWER_KEYS)
    main = _alias(_take(data, "", "main", str), "main")
    if not any(m.name == main for m in hosts):
        raise ConfigError(f"main: {main!r} is not a machine in {hosts_path()}, where the "
                          "main machine is named by its label")
    return Config(
        path=path,
        main=main,
        main_command=_path(
            _take(data, "", "main_command", str, DEFAULT_MAIN_COMMAND), "main_command"
        ),
        # Its own, for its call to the main machine, under the same rules.
        ssh_options=_ssh_options(_take(data, "", "ssh_options", str, ""), "ssh_options"),
        # The list is on the main machine: a name not in it matches no fix.
        machine=next((m.name for m in hosts if m.local), None),
        hosts=hosts,
    )


def _main(data: dict, path: Path, hosts: tuple[Machine, ...]) -> Config:
    if "main_command" in data:
        raise ConfigError("main_command: only goes with main = in a viewer's config")
    _known_keys(data, "", _MAIN_KEYS)

    machines = _machines(hosts, _take(data, "", "skip", list, []))
    names = tuple(m.name for m in machines)
    stow = _stow(data["stow"], names) if "stow" in data else None
    checks = tuple(_check(t, w, names) for t, w in _tables(data, "check"))
    _unique(checks, "check", "name")

    repos = tuple(_repo(t, w, names) for t, w in _tables(data, "repo"))
    _unique(repos, "repo", "path")
    files = tuple(_file(t, w, names) for t, w in _tables(data, "file"))
    _unique(files, "file", "path")
    tools = tuple(_tool(t, w, names) for t, w in _tables(data, "tool"))
    _unique(tools, "tool", "name")

    mode = _choice(_take(data, "", "mode", str, "manual"), "mode", MODES)
    unattended = _take(data, "", "unattended", bool, False)
    if unattended and mode != "auto":
        raise ConfigError(
            'unattended: only goes with mode = "auto"; in manual mode every fix '
            "asks, so the hourly run would still apply nothing"
        )

    return Config(
        path=path,
        mode=mode,
        unattended=unattended,
        notify=_choice(_take(data, "", "notify", str, "auto"), "notify", NOTIFY),
        stale_after=_duration(_take(data, "", "stale_after", str, "2h"), "stale_after"),
        ssh_options=_ssh_options(_take(data, "", "ssh_options", str, ""), "ssh_options"),
        hosts=hosts,
        machines=machines,
        stow=stow,
        repos=repos,
        files=files,
        tools=tools,
        checks=checks,
        approvals=tuple(_approve(t, w, names, checks) for t, w in _tables(data, "approve")),
        leaves=tuple(_leave(t, w) for t, w in _tables(data, "leave")),
    )


def _machines(hosts: tuple[Machine, ...], skip: list) -> tuple[Machine, ...]:
    """The machines checked: the hosts file's, without those in skip."""
    if not hosts:
        raise ConfigError(f"{hosts_path()} lists no machines")
    skipped = _machine_list(skip, "skip", tuple(m.name for m in hosts), empty_ok=True,
                            among=f"a machine in {hosts_path()}")
    machines = tuple(m for m in hosts if m.name not in skipped)
    if not machines:
        raise ConfigError(f"skip: leaves none of the machines in {hosts_path()}")
    return machines


def _stow(value, names: tuple[str, ...]) -> Stow:
    where = "stow"
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: must be a table, written [stow]")
    _known_keys(value, where, ("dir", "packages", "only", "scan_depth"))

    packages = _take(value, where, "packages", (str, list), "all")
    if isinstance(packages, str):
        if packages != "all":
            raise ConfigError(
                f'stow.packages: must be "all" or a list of packages, not {packages!r}'
            )
    else:
        packages = tuple(
            _package(p, f"stow.packages[{i}]") for i, p in enumerate(packages, 1)
        )

    only = {}
    for package, machines in _take(value, where, "only", dict, {}).items():
        here = _join("stow.only", package)
        _package(package, here)
        if packages != "all" and package not in packages:
            raise ConfigError(f"{here}: {package!r} is not in stow.packages")
        only[package] = _machine_list(machines, here, names, empty_ok=True)

    depth = _take(value, where, "scan_depth", int, 4)
    if depth < 1:
        raise ConfigError(f"stow.scan_depth: must be 1 or more, not {depth}")

    return Stow(
        dir=_path(_take(value, where, "dir", str), "stow.dir"),
        packages=packages,
        only=only,
        scan_depth=depth,
    )


def _repo(table: dict, where: str, names: tuple[str, ...]) -> Repo:
    _known_keys(table, where, ("path", "reference", "fetch", "local_work"))
    reference = _take(table, where, "reference", str, "upstream")
    if reference != "upstream" and reference not in names:
        raise ConfigError(
            f'{where}.reference: must be "upstream" or a machine Fleet doctor '
            f"checks, not {reference!r}"
        )
    return Repo(
        path=_path(_take(table, where, "path", str), f"{where}.path"),
        reference=reference,
        fetch=_take(table, where, "fetch", bool, False),
        local_work=_take(table, where, "local_work", bool, True),
    )


def _file(table: dict, where: str, names: tuple[str, ...]) -> File:
    _known_keys(table, where, ("path", "machines", "same"))
    machines = _take(table, where, "machines", list, None)
    return File(
        path=_path(_take(table, where, "path", str), f"{where}.path"),
        machines=names if machines is None
        else _machine_list(machines, f"{where}.machines", names),
        same=_take(table, where, "same", bool, True),
    )


def _tool(table: dict, where: str, names: tuple[str, ...]) -> Tool:
    _known_keys(table, where,
                ("name", "command", "path", "version_file", "process", "machines"))
    command = _take(table, where, "command", str, None)
    path = _take(table, where, "path", str, None)
    version_file = _take(table, where, "version_file", str, None)
    process = _take(table, where, "process", str, None)
    machines = _take(table, where, "machines", list, None)
    if command is None and path is None and process is None:
        raise ConfigError(f"{where}: needs at least one of command, path, process")
    if version_file is not None and path is None:
        raise ConfigError(f"{where}.version_file: needs path, which it is inside")
    for key, value in (("command", command), ("process", process),
                       ("version_file", version_file)):
        if value is not None:
            _text(value, f"{where}.{key}")
    for key, value in (("command", command), ("process", process)):
        if value is not None and ("/" in value or value in (".", "..")):
            raise ConfigError(f"{where}.{key}: must be a file name, not {value!r}")
    if version_file is not None and (
        version_file.startswith(("/", "~")) or ".." in version_file.split("/")
    ):
        raise ConfigError(
            f"{where}.version_file: must be a path inside path, not {version_file!r}"
        )
    return Tool(
        name=_name(_take(table, where, "name", str), f"{where}.name"),
        command=command,
        path=None if path is None else _path(path, f"{where}.path"),
        version_file=version_file,
        process=process,
        machines=names if machines is None
        else _machine_list(machines, f"{where}.machines", names),
    )


def _check(table: dict, where: str, names: tuple[str, ...]) -> Check:
    _known_keys(table, where, ("name", "run", "compare", "machines", "fix", "fix_class"))
    name = _name(_take(table, where, "name", str), f"{where}.name")
    run = _take(table, where, "run", str)
    if not run.strip():
        raise ConfigError(f"{where}.run: is empty")
    _snippet_size(run, f"{where}.run", name)
    fix = _take(table, where, "fix", str, None)
    fix_class = _take(table, where, "fix_class", str, None)
    if fix is not None and not fix.strip():
        raise ConfigError(f"{where}.fix: is empty")
    if fix is not None:
        _snippet_size(fix, f"{where}.fix", name)
    if fix is not None and fix_class is None:
        raise ConfigError(
            f"{where}.fix_class: is required with fix, one of {_or(FIX_CLASSES)}"
        )
    if fix is None and fix_class is not None:
        raise ConfigError(f"{where}.fix_class: there is no fix to class")
    if fix_class is not None:
        _choice(fix_class, f"{where}.fix_class", FIX_CLASSES)
    machines = _take(table, where, "machines", list, None)
    return Check(
        name=name,
        run=run,
        machines=names if machines is None
        else _machine_list(machines, f"{where}.machines", names),
        compare=_take(table, where, "compare", bool, False),
        fix=fix,
        fix_class=fix_class,
    )


def _snippet_size(snippet: str, where: str, name: str) -> None:
    """A run or fix snippet travels in one call as a bash -c argument."""
    size = len(snippet.encode())
    if size > MAX_RUN:
        raise ConfigError(
            f"{where}: check {name!r} is {size} bytes, over the limit of "
            f"{MAX_RUN} bytes (64 KiB); put a longer script in a file on each "
            "machine and run that"
        )


def _approve(
    table: dict, where: str, names: tuple[str, ...], checks: tuple[Check, ...]
) -> Approve:
    _known_keys(table, where, ("fix", "machines"))
    kind = _take(table, where, "fix", str)
    user_kinds = {f"user.{c.name}" for c in checks if c.fix is not None}
    if kind not in FIX_KINDS and kind not in user_kinds:
        raise ConfigError(
            f"{where}.fix: {kind!r} is not a fix kind; built-in kinds are "
            f"{', '.join(FIX_KINDS)}, and user.<name> for a [[check]] with a fix"
        )
    return Approve(
        fix=kind,
        machines=_machine_list(
            _take(table, where, "machines", list), f"{where}.machines", names
        ),
    )


def _leave(table: dict, where: str) -> Leave:
    _known_keys(table, where, ("finding", "scope", "fingerprint", "note", "added"))
    finding = _take(table, where, "finding", str)
    parts = finding.split(":", 2)
    if len(parts) != 3 or not all(parts) or _CONTROL.search(finding):
        raise ConfigError(
            f"{where}.finding: must be <check>:<machine>:<subject>, not {finding!r}"
        )
    scope = _choice(_take(table, where, "scope", str, "as-is"), f"{where}.scope",
                    LEAVE_SCOPES)
    fingerprint = _take(table, where, "fingerprint", str, None)
    if scope == "as-is" and not fingerprint:
        raise ConfigError(
            f'{where}.fingerprint: is required with scope = "as-is", which covers '
            "the difference only as it stands"
        )
    if scope == "always" and fingerprint is not None:
        raise ConfigError(f'{where}.fingerprint: only goes with scope = "as-is"')
    added = _take(table, where, "added", datetime.date, None)
    if isinstance(added, datetime.datetime):
        raise ConfigError(f"{where}.added: must be a date such as 2026-10-15")
    return Leave(
        finding=finding,
        scope=scope,
        fingerprint=fingerprint,
        note=_take(table, where, "note", str, ""),
        added=added,
    )


# Helpers. Each takes `where`, the full key path used in messages.


def _join(where: str, key: str) -> str:
    key = key if _BARE_KEY.fullmatch(key) else '"' + key.replace('"', '\\"') + '"'
    return f"{where}.{key}" if where else key


def _known_keys(table: dict, where: str, allowed) -> None:
    for key in table:
        if key not in allowed:
            raise ConfigError(f"{_join(where, key)}: unknown key")


def _kind(value) -> str:
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, int):
        return "a whole number"
    if isinstance(value, float):
        return "a number"
    if isinstance(value, str):
        return "a string"
    if isinstance(value, list):
        return "a list"
    if isinstance(value, dict):
        return "a table"
    if isinstance(value, datetime.datetime):
        return "a date and time"
    if isinstance(value, datetime.date):
        return "a date"
    return "a time"


_EXAMPLES = {
    str: "a string",
    bool: "true or false",
    int: "a whole number",
    list: "a list",
    dict: "a table",
    datetime.date: "a date",
}


def _take(table: dict, where: str, key: str, types, default=_REQUIRED):
    """table[key] if it has one of `types`, else `default` when it is absent."""
    here = _join(where, key)
    if key not in table:
        if default is _REQUIRED:
            raise ConfigError(f"{here}: is required")
        return default
    value = table[key]
    types = types if isinstance(types, tuple) else (types,)
    if isinstance(value, bool) and bool not in types or not isinstance(value, types):
        wanted = " or ".join(_EXAMPLES[t] for t in types)
        raise ConfigError(f"{here}: must be {wanted}, not {_kind(value)}")
    return value


def _tables(data: dict, key: str) -> list[tuple[dict, str]]:
    """An array of tables ([[key]]), each with its path for messages (1-based)."""
    value = data.get(key, [])
    if not isinstance(value, list) or not all(isinstance(t, dict) for t in value):
        raise ConfigError(f"{key}: must be tables, each written [[{key}]]")
    return [(t, f"{key}[{i}]") for i, t in enumerate(value, 1)]


def _unique(items, kind: str, attr: str) -> None:
    seen = set()
    for i, item in enumerate(items, 1):
        value = getattr(item, attr)
        if value in seen:
            raise ConfigError(f"{kind}[{i}].{attr}: {value!r} is listed twice")
        seen.add(value)


def _choice(value: str, where: str, choices) -> str:
    if value not in choices:
        raise ConfigError(f"{where}: must be {_or(choices)}, not {value!r}")
    return value


def _or(choices) -> str:
    quoted = [f'"{c}"' for c in choices]
    return ", ".join(quoted[:-1]) + " or " + quoted[-1]


def _text(value: str, where: str) -> str:
    if not value or _CONTROL.search(value):
        raise ConfigError(f"{where}: must be non-empty, on one line, not {value!r}")
    return value


def is_alias(value) -> bool:
    """Whether value can be a machine's ssh alias, as the config takes them."""
    return isinstance(value, str) and _ALIAS.fullmatch(value) is not None


def is_package(value) -> bool:
    """Whether value can be a stow package's name, as the config takes them."""
    try:
        _package(value, "")
    except ConfigError:
        return False
    return True


def _alias(value: str, where: str) -> str:
    if not is_alias(value):
        raise ConfigError(
            f"{where}: {value!r} is not an ssh alias (letters, digits, '.', '_' "
            "and '-', starting with a letter or digit)"
        )
    return value


def _name(value: str, where: str) -> str:
    _text(value, where)
    if ":" in value:
        raise ConfigError(f"{where}: may not contain ':', which finding ids use")
    return value


def _package(value, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where}: must be a string, not {_kind(value)}")
    _text(value, where)
    if "/" in value or value in (".", "..") or value.startswith("-"):
        raise ConfigError(f"{where}: {value!r} is not a stow package name")
    return value


def _path(value: str, where: str) -> str:
    _text(value, where)
    if not (value == "~" or value.startswith(("~/", "/"))):
        raise ConfigError(f"{where}: must start with ~/ or /, not {value!r}")
    return value


def _machine_list(value, where: str, names: tuple[str, ...], empty_ok=False,
                  among: str = "a machine Fleet doctor checks"):
    if not isinstance(value, list):
        raise ConfigError(f"{where}: must be a list of machines, not {_kind(value)}")
    if not value and not empty_ok:
        raise ConfigError(f"{where}: is empty")
    for i, name in enumerate(value, 1):
        if not isinstance(name, str):
            raise ConfigError(f"{where}[{i}]: must be a string, not {_kind(name)}")
        if name not in names:
            raise ConfigError(f"{where}[{i}]: {name!r} is not {among}")
    return tuple(value)


def _duration(value: str, where: str) -> datetime.timedelta:
    if not _DURATION.fullmatch(value):
        raise ConfigError(
            f'{where}: must be a duration such as "2h", "90m" or "1h30m", not {value!r}'
        )
    seconds = sum(int(n) * _SECONDS[u] for n, u in _DURATION_PART.findall(value))
    if seconds == 0:
        raise ConfigError(f"{where}: must be longer than zero")
    return datetime.timedelta(seconds=seconds)


def _ssh_options(value: str, where: str) -> tuple[str, ...]:
    """Split ssh_options and refuse anything that is not an ssh option.

    A bare word would become the ssh destination, -A or ForwardAgent would
    undo ForwardAgent=no (rule 3), and options such as -N would keep the
    checks from running.
    """
    try:
        words = tuple(shlex.split(value))
    except ValueError as e:
        raise ConfigError(f"{where}: {e}") from None
    for letter, arg in _ssh_args(words, where):
        if letter != "o":
            continue
        keyword = _keyword(arg)
        if keyword == "forwardagent":
            raise ConfigError(
                f"{where}: ForwardAgent is never allowed: Fleet doctor sets "
                "ForwardAgent=no itself"
            )
        name = _NO_COMMAND_OPTIONS.get(keyword)
        if name and _stops_the_command(keyword, _value(arg)):
            raise ConfigError(
                f"{where}: -o {name}={_value(arg)} is never allowed: with it "
                "ssh does not run the checks"
            )
    return words


# -o options that, set this way, keep ssh from running the checks: the
# spelling of each keyword for messages.
_NO_COMMAND_OPTIONS = {
    "sessiontype": "SessionType",
    "stdinnull": "StdinNull",
    "forkafterauthentication": "ForkAfterAuthentication",
    "remotecommand": "RemoteCommand",
}


def _stops_the_command(keyword: str, value: str) -> bool:
    """Whether an -o option from _NO_COMMAND_OPTIONS, with this value, keeps
    ssh from running the checks. ssh reads SessionType and the yes/no
    options without case, but takes only "none", exactly, as no
    RemoteCommand."""
    if keyword == "sessiontype":
        return value.lower() != "default"
    if keyword == "remotecommand":
        return value != "none"
    return value.lower() in ("yes", "true")


def _ssh_args(words: Sequence[str], where: str) -> Iterator[tuple[str, str | None]]:
    """Each option's letter and its value (None for a flag), refusing what
    is not an ssh option."""
    i = 0
    while i < len(words):
        word = words[i]
        if not word.startswith("-") or word in ("-", "--"):
            raise ConfigError(f"{where}: {word!r} is not an ssh option")
        for j, letter in enumerate(word[1:], 1):
            if letter == "A":
                raise ConfigError(
                    f"{where}: -A is never allowed: Fleet doctor's calls do not "
                    "forward the agent"
                )
            if letter in _SSH_NO_COMMAND:
                raise ConfigError(
                    f"{where}: -{letter} is never allowed: with it ssh does not "
                    "run the checks"
                )
            if letter in _SSH_FLAGS:
                yield letter, None
                continue
            if letter not in _SSH_WITH_ARG:
                raise ConfigError(f"{where}: -{letter} is not an ssh option")
            arg = word[j + 1:]
            if not arg:
                i += 1
                if i == len(words):
                    raise ConfigError(f"{where}: -{letter} needs a value")
                arg = words[i]
            yield letter, arg
            break
        i += 1


def _keyword(arg: str) -> str:
    """The keyword of an -o value, lowercased: ssh takes "Key=value",
    "Key value" and "Key = value", in any case."""
    return re.split(r"[\s=]", arg.strip(), maxsplit=1)[0].lower()


def _value(arg: str) -> str:
    """The value of an -o value, as written: what follows the keyword and
    its "=" or spaces, without the quotes ssh would take off."""
    rest = re.split(r"[\s=]", arg.strip(), maxsplit=1)[1:]
    value = re.sub(r"^\s*=?\s*", "", rest[0]) if rest else ""
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value


def sets_option(options: Sequence[str], keyword: str) -> bool:
    """Whether options that loaded (ssh_options) set keyword with -o."""
    return any(letter == "o" and _keyword(arg) == keyword.lower()
               for letter, arg in _ssh_args(options, "ssh_options"))
