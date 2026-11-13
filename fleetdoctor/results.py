"""The results store: the last result per machine, kept between runs.

results.json lives in $XDG_STATE_HOME/fleet/doctor/ (by default
~/.local/state/fleet/doctor/). It is replaced whole, by writing a temp file
and renaming it over the old one, so a run that dies mid-write leaves the
previous results readable. Writers hold the results lock (locks.py) around
their read-change-write, through writing(), which waits for it only up to a
limit; readers need no lock.

Times in it are to the microsecond, so runs can tell which result is newer
even within one second. People and the --json output see them to the second,
through stamp().

Each machine keeps the facts of its last call that reached it, so a run for
some machines still compares them with the others.
"""

import datetime
import json
import os
import tempfile
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import locks
from fleetdoctor.findings import DRIFT, Finding, Fix

VERSION = 1
FILE = "results.json"
LOCK = "results.lock"
MACHINE_STATES = ("clean", "drift", "unknown", "unreachable")

_TMP_PREFIX = ".results-"
_TMP_SUFFIX = ".tmp"


class ResultsError(Exception):
    """results.json cannot be read, or written now. str() is the message to show."""


@contextmanager
def writing(state_dir: Path, wait: float,
            nothing: str = "nothing was written") -> Iterator[None]:
    """The results lock held for the with block, for a read-change-write.

    Waits at most `wait` seconds, so a run that hangs while writing (a judge
    that never ends) does not stop every later one with it. Raises
    ResultsError, saying `nothing`, when it was held all that time.
    """
    with locks.held(state_dir / LOCK, wait=wait) as got:
        if not got:
            raise ResultsError(f"another run is still writing the results, after "
                               f"{wait:g}s of waiting; {nothing}")
        yield


def state_home() -> Path:
    """$XDG_STATE_HOME, else ~/.local/state."""
    base = os.environ.get("XDG_STATE_HOME", "")
    if not os.path.isabs(base):  # the XDG spec says to ignore relative paths
        base = os.path.join(Path.home(), ".local", "state")
    return Path(base)


def state_dir() -> Path:
    """fleet/doctor in state_home()."""
    return state_home() / "fleet" / "doctor"


@dataclass
class MachineResult:
    """The last result for one machine.

    last_checked: the last call that reached it. An unreachable or busy
        machine keeps the time of its last success.
    error: why the last run could not check it: the ssh error when
        unreachable, or the lock when another run held it.
    facts: check id to facts, from the last call that reached it.
    unknown: check id to the reason that check could not say.
    """

    state: str
    last_checked: datetime.datetime | None = None
    error: str | None = None
    facts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    unknown: dict[str, str] = field(default_factory=dict)


@dataclass
class Results:
    last_full_run: datetime.datetime | None = None
    machines: dict[str, MachineResult] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    def stale(self, stale_after: datetime.timedelta, now: datetime.datetime) -> bool:
        """The last full run is older than stale_after, or there was none."""
        return self.last_full_run is None or now - self.last_full_run > stale_after


def machine_state(
    name: str,
    applicable: Iterable[str],
    facts: Mapping[str, object],
    unknown: Mapping[str, str],
    findings: Iterable[Finding],
) -> str:
    """drift, unknown or clean, for a machine whose call reached it.

    Clean only when every applicable check has facts, none is unknown, and no
    open finding, or finding whose fix failed, concerns the machine.
    """
    if any(f.state in DRIFT and name in f.machines for f in findings):
        return "drift"
    if unknown or any(check not in facts for check in applicable):
        return "unknown"
    return "clean"


def load(path: Path) -> Results:
    """Read results.json. A missing file is no results yet."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return Results()
    except OSError as e:
        raise ResultsError(f"cannot read {path}: {e.strerror}") from None
    try:
        data = json.loads(text)
        if data.get("version") != VERSION:
            raise ResultsError(
                f"{path}: version {data.get('version')!r}, this fleetdoctor reads "
                f"{VERSION}; run fleetdoctor check to write it again"
            )
        return Results(
            last_full_run=_time(data["last_full_run"]),
            machines={name: _machine(m) for name, m in data["machines"].items()},
            findings=[load_finding(f) for f in data["findings"]],
        )
    except ResultsError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise ResultsError(
            f"{path}: cannot read it ({type(e).__name__}: {e}); run fleetdoctor "
            "check to write it again"
        ) from None


def save(results: Results, path: Path) -> None:
    """Replace results.json in one step. Call with the results lock held."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Under the lock no other write is under way, so a temp file left here
    # is from a writer that died.
    for old in path.parent.glob(f"{_TMP_PREFIX}*{_TMP_SUFFIX}"):
        old.unlink(missing_ok=True)
    data = json.dumps(_dump(results), indent=1, ensure_ascii=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=_TMP_PREFIX, suffix=_TMP_SUFFIX, dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)  # the rename itself survives a power cut
    finally:
        os.close(dir_fd)


def _dump(results: Results) -> dict:
    return {
        "version": VERSION,
        "last_full_run": _stamp(results.last_full_run),
        "machines": {
            name: {
                "state": m.state,
                "last_checked": _stamp(m.last_checked),
                "error": m.error,
                "unknown": m.unknown,
                "facts": m.facts,
            }
            for name, m in results.machines.items()
        },
        "findings": [dump_finding(f) for f in results.findings],
    }


def dump_finding(f: Finding) -> dict:
    """One finding as results.json holds it; load_finding reads it back."""
    return {
        "id": f.id,
        "check": f.check,
        "machine": f.machine,
        "machines": f.machines,
        "subject": f.subject,
        "summary": f.summary,
        "state": f.state,
        "first_seen": _stamp(f.first_seen),
        "fingerprint": f.fingerprint,
        "fix": None if f.fix is None else _dump_fix(f.fix),
        "alternatives": [_dump_fix(a) for a in f.alternatives],
        "facts": f.facts,
    }


def _dump_fix(fix: Fix) -> dict:
    return {"kind": fix.kind, "class": fix.fix_class, "description": fix.description}


def _machine(m: dict) -> MachineResult:
    if m["state"] not in MACHINE_STATES:
        raise ValueError(f"not a machine state: {m['state']!r}")
    return MachineResult(
        state=m["state"],
        last_checked=_time(m["last_checked"]),
        error=_optional_str(m["error"]),
        facts={str(c): tuple(_str(line) for line in lines)
               for c, lines in m["facts"].items()},
        unknown={str(c): _str(r) for c, r in m["unknown"].items()},
    )


def load_finding(f: dict) -> Finding:
    fix = f["fix"]
    return Finding(
        check=_str(f["check"]),
        machine=_str(f["machine"]),
        subject=_str(f["subject"]),
        summary=_str(f["summary"]),
        facts=f["facts"],
        fix=None if fix is None else _fix(fix),
        machines=tuple(_str(m) for m in f["machines"]),
        state=_str(f["state"]),
        first_seen=_time(f["first_seen"]),
        # Not in results written before alternatives existed.
        alternatives=tuple(_fix(a) for a in f.get("alternatives", [])),
    )


def _fix(fix: dict) -> Fix:
    return Fix(_str(fix["kind"]), _str(fix["class"]), _str(fix["description"]))


def _str(value) -> str:
    if not isinstance(value, str):
        raise TypeError(f"expected a string, not {value!r}")
    return value


def _optional_str(value) -> str | None:
    return None if value is None else _str(value)


def stamp(t: datetime.datetime) -> str:
    """UTC to the second, as the JSON contract writes times: 2026-10-15T13:00:04Z."""
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _stamp(t: datetime.datetime | None) -> str | None:
    """UTC to the microsecond, as results.json keeps times.

    Runs compare these times to tell which result is newer (run.py), and two
    calls to one machine can start within the same second.
    """
    if t is None:
        return None
    return t.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _time(value) -> datetime.datetime | None:
    if value is None:
        return None
    t = datetime.datetime.fromisoformat(_str(value))
    if t.tzinfo is None:
        raise ValueError(f"time without a zone: {value!r}")
    return t
