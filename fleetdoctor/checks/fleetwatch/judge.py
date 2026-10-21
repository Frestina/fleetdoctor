"""The Fleetwatch hosts judge: collect.sh's facts and the machine list to
findings.

Each machine with a Fleetwatch hosts file is judged on its own file. Lines
are read the way Fleetwatch reads them: anything after "#" is a comment, and
the rest is `<label> <ssh target> [<hostname>]`, split on whitespace. A line
maps to a machine in Fleet doctor's list:

- the machine the file is on, when its target is "local" or its hostname is
  that machine's, since Fleetwatch checks that line locally
- else the machine its target names, with any user@ dropped
- else the machine its label names

Findings, on the machine the file is on, none with a fix (the user edits the
list):
- hosts: a file Fleetwatch refuses, because a line has no ssh target. It
  then watches nothing, so the file is never clean, and is the one finding:
  comparing it would only add noise
- missing:<machine>: a machine in Fleet doctor's list with no line
- extra:<label>: a line that maps to no machine; lines sharing a label are
  one finding

A machine without the hosts file has no findings: the check does not apply
there, and that is known, not unknown.

Facts come from the checked machine and are not trusted. Facts that do not
read as collect.sh writes them make that machine unknown, never clean.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from fleetdoctor.checks import CONTROL, fields, shown
from fleetdoctor.findings import Finding, Judgement

CHECK = "fleetwatch"
_FILE = "Fleetwatch's hosts file"


@dataclass
class _Facts:
    hostname: str
    hosts: bool = False  # the hosts file is there
    lines: list[str] = field(default_factory=list)


def judge(names: Sequence[str], facts: Mapping[str, Sequence[str]]) -> Judgement:
    """names is Fleet doctor's machine list, in config order."""
    verdict = Judgement()
    for machine, lines in facts.items():
        try:
            f = _parse(lines)
        except ValueError as e:
            verdict.unknown[machine] = f"unreadable facts: {e}"
            continue
        if f.hosts:
            verdict.findings.extend(_judge(machine, f, names))
    return verdict


def _judge(machine: str, f: _Facts, names: Sequence[str]) -> list[Finding]:
    rows = [words for line in f.lines if (words := line.split("#", 1)[0].split())]
    refused = next((words[0] for words in rows if len(words) < 2), None)
    if refused is not None:
        return [_finding(
            machine, "hosts",
            f"{_FILE}: '{refused}' has no ssh target, so Fleetwatch reads none "
            "of this file",
            {"state": "refused", "label": refused},
        )]

    found: set[str] = set()
    extra: dict[str, list[dict]] = {}  # label to its lines, in file order
    for words in rows:
        label, target, hostname = (words + [None])[:3]
        if target == "local" or (hostname is not None and hostname == f.hostname):
            found.add(machine)
        elif target.rpartition("@")[2] in names:
            found.add(target.rpartition("@")[2])
        elif label in names:
            found.add(label)
        else:
            extra.setdefault(label, []).append({"target": target, "hostname": hostname})

    findings = [
        _finding(machine, f"missing:{name}",
                 f"{_FILE} has no line for {name}, which Fleet doctor checks",
                 {"state": "missing", "machine": name})
        for name in names if name not in found
    ]
    for label, lines in extra.items():
        targets = ", ".join(x["target"] for x in lines)
        findings.append(_finding(
            machine, f"extra:{shown(label)}",
            f"{_FILE} has a line for {label} ({targets}), which is not in "
            "Fleet doctor's machine list",
            {"state": "extra", "label": label, "lines": lines},
        ))
    return findings


def _finding(machine: str, subject: str, summary: str, facts) -> Finding:
    """A finding whose summary holds no control characters (checks.shown)."""
    return Finding(CHECK, machine, subject, shown(summary), facts)


def _parse(lines: Sequence[str]) -> _Facts:
    rows = [fields(line) for line in lines]
    if not rows or rows[0][0] != "hostname" or len(rows[0]) != 2:
        raise ValueError("does not start with the hostname")
    hostname = rows[0][1]
    if not hostname or CONTROL.search(hostname):
        raise ValueError(f"hostname {hostname!r}")
    f = _Facts(hostname)
    if len(rows) < 2 or rows[1][0] != "hosts" or len(rows[1]) != 2 \
            or rows[1][1] not in ("missing", "file"):
        raise ValueError("no hosts line after the hostname")
    f.hosts = rows[1][1] == "file"
    for row in rows[2:]:
        if row[0] != "line" or len(row) != 2 or not f.hosts:
            raise ValueError(f"line {shown(row[0])!r} with {len(row) - 1} fields")
        f.lines.append(row[1])
    return f
