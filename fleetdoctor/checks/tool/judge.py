"""The tool and plugin locations judge: collect.sh's facts and one [[tool]] rule
to findings.

A tool can come from the wrong place three ways, and each has its own
finding, with no fix: updating is installing, and restarting disturbs what is
running (rule 3). Subjects are the rule's name after what was looked at:

- command:<name>: where the command resolves. With `path`, it must resolve
  inside the directory `path` resolves to on that machine; without, it is
  compared across machines. Not found, or a link to nothing, is a finding.
- path:<name>: the plugin directory must be there itself: a link to
  somewhere else, such as an old dev path, is a finding even on the only
  machine with the tool. Where it resolves is also compared across
  machines. Missing, or a link to nothing, is a finding; something other
  than a directory is unknown.
- version:<name>: the version file's first line, compared across the
  machines that have the directory. A missing version file is a finding.
- process:<name>: the processes running it, started as it or as a script
  an interpreter runs. With `path`, each must run from inside the directory;
  without, where they run from is compared across the machines running it.
  A process whose file has since been removed or replaced is a finding
  either way. A process running nowhere is not.

The check runs only on the rule's machines, where the tool is expected.

Paths arrive written ~/... when inside $HOME, so machines with different
homes compare equal. With no largest group (three machines, three places),
one finding across machines lists the groups.

Facts come from the checked machine and are not trusted. Facts that do not
read as collect.sh writes them make that machine unknown, never clean, and
each comparison across machines it would be in is unknown on the others, as
in the repo check. What a machine shows of its own, with no comparison, still
reports. A version file that cannot be read, or a directory that is not one,
is unknown on that machine, and the others are compared as for config files:
only when the unknown machines could not change the outcome.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from fleetdoctor.checks import fields, finding, shown
from fleetdoctor.config import Tool
from fleetdoctor.findings import ACROSS, Judgement, could_change, group

CHECK = "tool"
_PID = re.compile(r"[1-9][0-9]{0,9}")


@dataclass
class _Facts:
    command: tuple[str, ...] | None = None  # ("missing",) or (state, at, resolves)
    path: tuple[str, ...] | None = None     # ("missing", path), ("dir", path,
    #                                         resolves, own) or (kind, path, resolves)
    version: tuple[str, ...] | None = None  # ("ok", line), ("missing",) or ("unreadable", why)
    processes: list[tuple[str, str, str]] = field(default_factory=list)  # pid, state, where


def judge(rule: Tool, facts: Mapping[str, Sequence[str]]) -> Judgement:
    verdict = Judgement()
    parsed: dict[str, _Facts] = {}
    for machine, lines in facts.items():
        try:
            parsed[machine] = _parse(rule, lines)
        except ValueError as e:
            verdict.unknown[machine] = f"unreadable facts: {e}"
    unread = [m for m in facts if m not in parsed]

    roots: dict[str, str] = {}  # where the directory resolves, where it is one
    if rule.path is not None:
        roots = _path(rule, parsed, unread, verdict)
    if rule.command is not None:
        _command(rule, parsed, roots, unread, verdict)
    if rule.version_file is not None:
        _version(rule, parsed, unread, verdict)
    if rule.process is not None:
        _process(rule, parsed, roots, unread, verdict)
    return verdict


def _path(rule: Tool, parsed: Mapping[str, _Facts], unread: Sequence[str],
          verdict: Judgement) -> dict[str, str]:
    subject = f"path:{rule.name}"
    roots = {}
    linked: dict[str, tuple[str, dict]] = {}  # a link, not a directory of its own
    unsure: dict[str, str] = {}  # not a directory, so where it resolves is not known
    for machine, f in parsed.items():
        kind = f.path[0]
        if kind == "dir":
            roots[machine] = f.path[2]
            if f.path[2] != f.path[3]:
                linked[machine] = (
                    f"{rule.path} is a link to {f.path[2]}, not a directory of its own",
                    {"resolves": f.path[2], "own": f.path[3]},
                )
        elif kind == "missing":
            verdict.findings.append(finding(
                CHECK, machine, subject, f"{rule.path} is not here", {"state": "missing"},
            ))
        elif kind == "dangling":
            verdict.findings.append(finding(
                CHECK, machine, subject,
                f"{rule.path} leads to {f.path[2]}, which is not there",
                {"state": "dangling", "resolves": f.path[2]},
            ))
        else:
            _unknown(verdict, machine, f"{rule.path} is not a directory")
            unsure[machine] = f"{rule.path} is not a directory there"
    differs = _compare(
        subject, roots, unread, unsure, verdict,
        lambda here, ref, on: f"{rule.path} resolves to {here} here and to {ref} on {on}",
        f"where {rule.path} resolves",
    )
    for machine in roots:
        parts = [p for p in (linked.get(machine), differs.get(machine)) if p]
        if parts:
            verdict.findings.append(finding(
                CHECK, machine, subject, "; ".join(summary for summary, _ in parts),
                {k: v for _, facts in parts for k, v in facts.items()},
            ))
    return roots


def _command(rule: Tool, parsed: Mapping[str, _Facts], roots: Mapping[str, str],
             unread: Sequence[str], verdict: Judgement) -> None:
    subject = f"command:{rule.name}"
    found: dict[str, str] = {}
    for machine, f in parsed.items():
        state = f.command[0]
        if state == "missing":
            verdict.findings.append(finding(
                CHECK, machine, subject,
                f"{rule.command} is not in ~/.local/bin or on the PATH here",
                {"state": "missing"},
            ))
            continue
        at, resolves = f.command[1:]
        if state == "dangling":
            verdict.findings.append(finding(
                CHECK, machine, subject, f"{at} leads to {resolves}, which is not there",
                {"state": "dangling", "at": at, "resolves": resolves},
            ))
        elif rule.path is None:
            found[machine] = resolves
        elif not _inside(resolves, roots.get(machine)):
            verdict.findings.append(finding(
                CHECK, machine, subject,
                f"{at} resolves to {resolves}, outside {_root(rule, roots.get(machine))}",
                {"at": at, "resolves": resolves, "path": roots.get(machine)},
            ))
    _report(subject, _compare(
        subject, found, unread, {}, verdict,
        lambda here, ref, on: f"{rule.command} resolves to {here} here and to {ref} on {on}",
        f"where {rule.command} resolves",
    ), verdict)


def _version(rule: Tool, parsed: Mapping[str, _Facts], unread: Sequence[str],
             verdict: Judgement) -> None:
    subject = f"version:{rule.name}"
    versions: dict[str, str] = {}
    unsure: dict[str, str] = {}  # version files that cannot be read
    for machine, f in parsed.items():
        if f.version is None:  # no directory to read it from
            continue
        state = f.version[0]
        if state == "ok":
            versions[machine] = f.version[1]
        elif state == "missing":
            verdict.findings.append(finding(
                CHECK, machine, subject, f"{rule.path}/{rule.version_file} is not here",
                {"state": "missing"},
            ))
        else:
            _unknown(verdict, machine,
                     f"cannot read {rule.path}/{rule.version_file}: {f.version[1]}")
            unsure[machine] = f"cannot read {rule.path}/{rule.version_file} there"
    _report(subject, _compare(
        subject, versions, unread, unsure, verdict,
        lambda here, ref, on: f"{rule.name} is version {here} here and {ref} on {on}",
        f"{rule.name}'s version", show=_version_shown,
    ), verdict)


def _process(rule: Tool, parsed: Mapping[str, _Facts], roots: Mapping[str, str],
             unread: Sequence[str], verdict: Judgement) -> None:
    subject = f"process:{rule.name}"
    running: dict[str, list[str]] = {}
    wrong: dict[str, list[dict]] = {}  # machine to the processes at fault
    for machine, f in parsed.items():
        if not f.processes:
            continue
        for pid, state, where in f.processes:
            if state == "unplaced":
                _unknown(verdict, machine,
                         f"cannot tell where process {pid} ({where}) runs from")
        located = [(pid, state, where) for pid, state, where in f.processes
                   if state != "unplaced"]
        if rule.path is None:
            if located:
                running[machine] = sorted({where for _, _, where in located})
            bad = [p for p in located if p[1] == "deleted"]
        else:
            bad = [p for p in located
                   if p[1] == "deleted" or not _inside(p[2], roots.get(machine))]
        if bad:
            wrong[machine] = [{"pid": pid, "state": state, "path": where}
                              for pid, state, where in bad]

    outside: dict[str, tuple[list[str], tuple[str, ...], list[str]]] = {}
    c = group({} if _unread(running, unread, verdict) else running)
    if c.split:
        listed = "; ".join(f"{', '.join(g.machines)}: {', '.join(g.value)}"
                           for g in c.groups)
        verdict.findings.append(finding(
            CHECK, ACROSS, subject,
            f"where {rule.process} runs from differs with no majority ({listed})",
            {"groups": [{"machines": list(g.machines), "paths": g.value}
                        for g in c.groups]},
            machines=tuple(m for g in c.groups for m in g.machines),
        ))
    elif c.reference is not None:
        for machine, paths in c.outside:
            outside[machine] = (paths, c.reference.machines, c.reference.value)

    for machine in parsed:
        if machine not in wrong and machine not in outside:
            continue
        parts, facts = [], {}
        if machine in wrong:
            root = _root(rule, roots.get(machine)) if rule.path is not None else None
            listed = ", ".join(
                f"{p['path']} (pid {p['pid']}"
                + (", since removed or replaced" if p["state"] == "deleted"
                   else f", outside {root}")
                + ")"
                for p in wrong[machine]
            )
            parts.append(f"{rule.process} is running from {listed}")
            facts["processes"] = sorted(
                ({"path": p["path"], "state": p["state"]} for p in wrong[machine]),
                key=lambda p: (p["path"], p["state"]),
            )
            if rule.path is not None:
                facts["path"] = roots.get(machine)
        if machine in outside:
            paths, on, ref = outside[machine]
            parts.append(f"{rule.process} runs from {', '.join(paths)} here and "
                         f"from {', '.join(ref)} on {', '.join(on)}")
            facts.update(value=paths, reference=ref)
        verdict.findings.append(finding(CHECK, machine, subject, "; ".join(parts), facts))


def _compare(subject: str, values: Mapping[str, str], unread: Sequence[str],
             unsure: Mapping[str, str], verdict: Judgement,
             say: Callable[[str, str, str], str], what: str,
             show: Callable[[str], str] = str) -> dict[str, tuple[str, dict]]:
    """Compare machines; with no largest group, one finding lists the groups.

    Returns machine to (summary, facts), saying `say`, for each machine
    outside the largest group, for the caller to report. With a machine
    whose facts do not read, nothing is compared. unsure maps each machine
    unknown in this comparison to why; when they could change it
    (findings.could_change), every machine in it is unknown, never clean.
    """
    if _unread(values, unread, verdict):
        return {}
    c = group(values)
    if could_change(c, len(unsure)):
        for machine in values:
            for other, why in unsure.items():
                _unknown(verdict, machine, f"cannot compare with {other}: {why}")
        return {}
    if c.split:
        listed = "; ".join(f"{', '.join(g.machines)}: {show(g.value)}" for g in c.groups)
        verdict.findings.append(finding(
            CHECK, ACROSS, subject, f"{what} differs with no majority ({listed})",
            {"groups": [{"machines": list(g.machines), "value": g.value}
                        for g in c.groups]},
            machines=tuple(m for g in c.groups for m in g.machines),
        ))
        return {}
    if c.reference is None:
        return {}
    return {
        machine: (
            say(show(value), show(c.reference.value), ", ".join(c.reference.machines)),
            {"value": value, "reference": c.reference.value},
        )
        for machine, value in c.outside
    }


def _unread(values: Mapping[str, object], unread: Sequence[str],
            verdict: Judgement) -> bool:
    """Whether a comparison has a machine whose facts do not read; if so,
    every machine in it is unknown, never clean (rule 1)."""
    if not unread or not values:
        return False
    for machine in values:
        for other in unread:
            _unknown(verdict, machine, f"cannot compare with {other}: its facts do not read")
    return True


def _report(subject: str, differs: Mapping[str, tuple[str, dict]],
            verdict: Judgement) -> None:
    for machine, (summary, facts) in differs.items():
        verdict.findings.append(finding(CHECK, machine, subject, summary, facts))


def _inside(path: str, root: str | None) -> bool:
    if root is None:
        return False
    return path == root or path.startswith(root.rstrip("/") + "/")


def _root(rule: Tool, root: str | None) -> str:
    """The configured path, and where it resolves when that differs."""
    if root is None:
        return f"{rule.path}, which is not a directory here"
    if root == rule.path:
        return rule.path
    return f"{rule.path} ({root})"


def _version_shown(version: str) -> str:
    return version if version.strip() else "(empty)"


def _unknown(verdict: Judgement, machine: str, reason: str) -> None:
    reason = shown(reason)
    old = verdict.unknown.get(machine)
    if old is None:
        verdict.unknown[machine] = reason
    elif reason not in old.split("; "):  # one comparison after another
        verdict.unknown[machine] = f"{old}; {reason}"


def _parse(rule: Tool, lines: Sequence[str]) -> _Facts:
    rows = [fields(line) for line in lines]
    if not rows or rows[0] != ["tool", rule.name]:
        raise ValueError("does not start with the tool")
    f = _Facts()
    for row in rows[1:]:
        kind, values = row[0], row[1:]
        if kind == "command" and rule.command is not None and f.command is None:
            if values == ["missing"]:
                f.command = ("missing",)
            elif len(values) == 3 and values[0] in ("found", "dangling"):
                f.command = (values[0], _path_field(values[1]), _path_field(values[2]))
            else:
                raise ValueError(f"command line with {values!r}")
        elif kind == "path" and rule.path is not None and f.path is None:
            if len(values) == 2 and values[0] == "missing":
                f.path = ("missing", _path_field(values[1]))
            elif len(values) == 4 and values[0] == "dir":
                f.path = ("dir", *map(_path_field, values[1:]))
            elif len(values) == 3 and values[0] in ("dangling", "other"):
                f.path = (values[0], _path_field(values[1]), _path_field(values[2]))
            else:
                raise ValueError(f"path line with {values!r}")
        elif (kind in ("version", "version-missing", "version-unreadable")
              and rule.version_file is not None and f.version is None):
            if f.path is None or f.path[0] != "dir":
                raise ValueError("a version without the directory")
            if kind == "version" and len(values) == 1:
                f.version = ("ok", values[0])
            elif kind == "version-missing" and not values:
                f.version = ("missing",)
            elif kind == "version-unreadable" and len(values) == 1:
                f.version = ("unreadable", values[0] or "could not read it")
            else:
                raise ValueError(f"{kind} line with {len(values)} fields")
        elif kind == "process" and rule.process is not None and len(values) == 3:
            pid, state, where = values
            if not _PID.fullmatch(pid):
                raise ValueError(f"process id {pid!r}")
            if state in ("running", "deleted"):
                where = _path_field(where)
            elif state != "unplaced":
                raise ValueError(f"process state {state!r}")
            f.processes.append((pid, state, where))
        else:
            raise ValueError(f"line {shown(kind)!r} with {len(values)} fields")

    if rule.command is not None and f.command is None:
        raise ValueError("no command line")
    if rule.path is not None and f.path is None:
        raise ValueError("no path line")
    if (rule.version_file is not None and f.path is not None and f.path[0] == "dir"
            and f.version is None):
        raise ValueError("no version line")
    return f


def _path_field(path: str) -> str:
    """An absolute path, or one written ~/... ."""
    if not (path == "~" or path.startswith(("/", "~/"))):
        raise ValueError(f"path {shown(path)!r}")
    return path
