"""What a fix would change, fetched when asked for (ticket 014).

The hourly call collects hashes, not contents, so a diff is fetched when the
user asks for one: by `fleetdoctor diff`, and by `fleetdoctor fix` before it
asks about a destructive fix. Each check says what its findings' diffs read
and how they are shown (its diff(), which returns a Plan). The reads for
every finding asked about travel in one call per machine, which changes
nothing and holds the machine's lock (fix.reads).

A read reports what a destructive fix would lose as fd_lost (sh/shown.sh)
prints it, and the Diff carries those words as its guard. The fix gets them
and runs fd_lost again right before it destroys anything, so it destroys
what was shown or changes nothing.

Contents come from checked machines and are not trusted: they are shown
with control characters other than tab written \\xNN and format characters
\\u{NNNN}, and never run. Errors from the reads were escaped where they came
in (collect.parse).
"""

import base64
import difflib
import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import collect, fix, results, stop
from fleetdoctor.checks import Check, fields, formats
from fleetdoctor.config import Config
from fleetdoctor.findings import Finding

# Bytes of one file a diff shows. A larger file is described, not shown.
READ_MAX = 1024 * 1024
_KINDS = ("missing", "link", "file", "dir", "other")
_LOST = re.compile(r"missing|(link|file|dir):[0-9a-f]{64}|other:[^\t\n]*")
_SIZE = re.compile(r"0|[1-9][0-9]{0,18}")
# Control characters but tab: C0, DEL and C1.
_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f]")


class Unavailable(Exception):
    """The diff cannot be shown. str() is why."""


@dataclass(frozen=True)
class Diff:
    """What a finding's fixes would change.

    text: the lines to show, safe to print.
    guard: what a destructive fix checks is still there (fix.Step.guarded),
        as fd_lost words by FD_ variable.
    after: fix kind to a function that turns the lines that fix printed
        into a report of what it changed, for a change the user should hear
        about, or None.
    """

    text: tuple[str, ...]
    guard: Mapping[str, str] = field(default_factory=dict)
    after: Mapping[str, Callable[[Sequence[str]], str | None]] = field(default_factory=dict)


@dataclass(frozen=True)
class Plan:
    """What one finding's diff reads, and how it is shown.

    reads: machine name to read-only code and its variables; sh/shown.sh
        runs before the code. show: the lines each machine's read printed,
        to the Diff. It raises Unavailable when they no longer show what
        the check found.
    """

    reads: Mapping[str, tuple[str, Mapping[str, str | tuple[str, ...]]]]
    show: Callable[[Mapping[str, Sequence[str]]], Diff]


@dataclass(frozen=True)
class Side:
    """What fd_show found at one path.

    data: a file's bytes, unless it was over READ_MAX; size: its size.
    entries: a directory's first entries, (kind, size, path); more: how many
    more it holds.
    """

    kind: str
    lost: str
    target: str | None = None
    data: bytes | None = None
    size: int | None = None
    entries: tuple[tuple[str, str, str], ...] = ()
    more: int = 0


NOTHING = Side("missing", "missing")


def plan(finding: Finding, config: Config) -> Plan:
    """The plan for one finding's diff, or Unavailable."""
    # Imported here: each check's module imports from this one.
    from fleetdoctor.checks import bin as bin_check
    from fleetdoctor.checks import file, repo, stow, user

    if not finding.fixes:
        raise Unavailable("it has no fix")
    try:
        if finding.check == stow.judge.CHECK:
            return stow.diff(finding, config)
        if finding.check == file.judge.CHECK:
            return file.diff(finding, config)
        if finding.check == repo.judge.CHECK:
            return repo.diff(finding, config)
        if finding.check == bin_check.judge.CHECK:
            return bin_check.diff(finding, config)
        if finding.check.startswith(user.judge.PREFIX):
            return user.diff(finding, config)
    except fix.Refused as e:
        raise Unavailable(str(e)) from None
    raise Unavailable(f"there is no diff for {finding.check} findings")


def fetch(
    config: Config,
    findings: Sequence[Finding],
    *,
    deadline: float = collect.DEADLINE,
    limit: int = collect.OUTPUT_LIMIT,
    state_dir: Path | None = None,
) -> list[Diff]:
    """The diff of each finding, in order, with one call per machine.

    Raises Unavailable, naming the finding, when one cannot be shown, and
    KeyboardInterrupt on Ctrl-C while the reads are out, which stops them.
    """
    state_dir = results.state_dir() if state_dir is None else state_dir
    machines = {m.name: m for m in config.machines}
    plans = []
    for f in findings:
        try:
            p = plan(f, config)
            for name in p.reads:
                if name not in machines:
                    raise Unavailable(f"{name} is not a machine in the config")
            plans.append(p)
        except Unavailable as e:
            raise Unavailable(f"cannot show what {f.id} would change: {e}") from None
    calls: dict = {}
    shown = fix.SHOWN.read_text()
    for i, p in enumerate(plans):
        for name, (code, variables) in p.reads.items():
            calls.setdefault(machines[name], []).append(
                Check(f"diff:{i}", shown + code, variables, machines=(name,)))
    with stop.calls() as stopped:
        got = fix.reads(config, calls, deadline, limit, state_dir)
    if stopped.came:
        raise KeyboardInterrupt

    diffs = []
    for i, (f, p) in enumerate(zip(findings, plans)):
        try:
            diffs.append(p.show({name: _lines(got[name], i, deadline)
                                 for name in p.reads}))
        except Unavailable as e:
            raise Unavailable(f"cannot show what {f.id} would change: {e}") from None
    return diffs


def _lines(facts: collect.MachineFacts | None, i: int, deadline: float) -> tuple[str, ...]:
    if facts is None:
        raise Unavailable(f"busy: another run or fix held it past the {deadline:g}s "
                          "deadline")
    name = facts.machine.name
    if facts.unreachable is not None:
        raise Unavailable(f"{name} is unreachable: {facts.unreachable}")
    if f"diff:{i}" in facts.unknown:
        raise Unavailable(f"the read on {name} is unknown: {facts.unknown[f'diff:{i}']}")
    return facts.facts[f"diff:{i}"]


def sides(lines: Sequence[str]) -> dict[str, Side]:
    """fd_show's lines, by tag. Raises Unavailable when they do not read right."""
    found: dict[str, dict] = {}
    try:
        for line in lines:
            tag, what, *values = fields(line)
            if what == "is":
                kind, lost = values
                if tag in found or kind not in _KINDS or not _LOST.fullmatch(lost) \
                        or lost.partition(":")[0] != kind:
                    raise ValueError(line)
                found[tag] = {"kind": kind, "lost": lost}
                continue
            side = found[tag]
            if what == "target" and side["kind"] == "link":
                [side["target"]] = values
            elif what == "content" and side["kind"] == "file" and "data" not in side:
                [data] = values
                side["data"] = base64.b64decode(data, validate=True)
                side["size"] = len(side["data"])
                if "file:" + hashlib.sha256(side["data"]).hexdigest() != side["lost"]:
                    raise Unavailable("a file changed while it was read; try again")
            elif what == "big" and side["kind"] == "file" and "size" not in side:
                [size] = values
                if not _SIZE.fullmatch(size):
                    raise ValueError(line)
                side["size"] = int(size)
            elif what == "entry" and side["kind"] == "dir" and len(values) == 3:
                side.setdefault("entries", []).append(tuple(values))
            elif what == "more" and side["kind"] == "dir" and _SIZE.fullmatch(values[0]):
                side["more"] = int(values[0])
            else:
                raise ValueError(line)
    except (ValueError, KeyError):
        raise Unavailable("the read did not read right") from None
    for side in found.values():
        if side["kind"] == "file" and "size" not in side:
            raise Unavailable("the read did not read right")
        side["entries"] = tuple(side.get("entries", ()))
    return {tag: Side(**side) for tag, side in found.items()}


def compare(a: Side, b: Side, a_name: str, b_name: str) -> list[str]:
    """A unified diff from a to b, or each side described when there can be none.

    A side is text when it is nothing there or a file shown in full that
    reads as UTF-8 without NUL bytes.
    """
    if a.lost == b.lost and a.kind == "file":
        return [f"{a_name} and {b_name} hold the same bytes"]
    ta, tb = _text(a), _text(b)
    if ta is None or tb is None:
        return [f"--- {a_name}: {describe(a)[0]}", *describe(a)[1:],
                f"+++ {b_name}: {describe(b)[0]}", *describe(b)[1:]]
    out = []
    for n, line in enumerate(difflib.unified_diff(ta, tb, a_name, b_name, lineterm="")):
        if n < 2 or line.startswith("@@"):
            out.append(safe(line))
        elif line.endswith("\n"):
            out.append(safe(line[:-1]))
        else:
            out.extend([safe(line), "\\ No newline at end of file"])
    return out


def describe(side: Side) -> list[str]:
    """What is at a path, in words: one line, then a directory's entries."""
    if side.kind == "missing":
        return ["nothing there"]
    if side.kind == "link":
        return [f"a link to {safe(side.target or '')}"]
    if side.kind == "file":
        what = "a file" if side.data is None or _text(side) is not None else "a binary file"
        return [f"{what} of {side.size} bytes, sha256 {side.lost[5:17]}"]
    if side.kind == "dir":
        n = len(side.entries) + side.more
        lines = [f"a directory holding {n} {'thing' if n == 1 else 'things'}"
                 if n else "an empty directory"]
        lines += [f"    {safe(p)} ({_ENTRY.get(k, 'other')}, {s} bytes)"
                  for k, s, p in side.entries]
        if side.more:
            lines.append(f"    and {side.more} more")
        return lines
    return [f"a {safe(side.lost.partition(':')[2])}"]


_ENTRY = {"f": "file", "d": "directory", "l": "link"}


def safe(text: str) -> str:
    """Text from a machine, safe to print: control characters but tab as \\xNN,
    format characters as \\u{NNNN}."""
    return formats(_CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}", text))


def is_text(side: Side) -> bool:
    """Whether compare() shows the side as lines: nothing, or a text file in full."""
    return _text(side) is not None


def _text(side: Side) -> list[str] | None:
    """A side's lines, each with its newline but perhaps the last, or None."""
    if side.kind == "missing":
        return []
    if side.kind != "file" or side.data is None or b"\0" in side.data:
        return None
    try:
        text = side.data.decode()
    except UnicodeDecodeError:
        return None
    # Split on newlines only: str.splitlines() also splits on \r and others.
    return re.findall(r"[^\n]*\n|[^\n]+$", text)
