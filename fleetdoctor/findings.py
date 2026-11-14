"""Findings, what a judge returns, and the shared way of comparing machines.

A judge turns facts from every machine into a Judgement: findings, and the
machines it could not judge (unknown, with a reason). compare() is how judges
compare one subject across machines, with a named reference machine or with
each other, so every check compares the same way.
"""

import datetime
import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from fleetdoctor.config import FIX_CLASSES, FIX_KINDS, Leave

ACROSS = "*"  # the machine of a finding across machines
# Finding states. A fix (fix.py) makes a finding fixed or failed until the
# next run judges its machine again.
STATES = ("open", "left", "fixed", "failed")
# States that are drift: a failed fix leaves the drift there.
DRIFT = ("open", "failed")

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def canonical(value) -> str:
    """Canonical JSON: sorted keys, no spaces, tuples as lists."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def fingerprint(facts) -> str:
    return "sha256:" + hashlib.sha256(canonical(facts).encode()).hexdigest()


@dataclass(frozen=True)
class Fix:
    """What a finding's fix would do. fix.py carries it out."""

    kind: str
    fix_class: str
    description: str

    def __post_init__(self):
        if self.kind not in FIX_KINDS and not self.kind.startswith("user."):
            raise ValueError(f"not a fix kind: {self.kind!r}")
        if self.fix_class not in FIX_CLASSES:
            raise ValueError(f"not a fix class: {self.fix_class!r}")


@dataclass(frozen=True)
class Finding:
    """One piece of drift on one subject, on one machine or across machines.

    check: the kind of check, such as "stow" or "file". It comes first in the
        id, so it holds no ":".
    machine: a machine name, or "*" across machines.
    machines: the machines it concerns: only `machine`, or for "*" those in
        the groups it lists.
    facts: what makes up the finding (link states, hashes, commit counts),
        JSON-able. The fingerprint is their hash.
    fix: the fix proposed first, if any.
    alternatives: other fixes for the same finding, such as stow.adopt beside
        stow.replace. Only with a fix, and each of another kind.
    first_seen: set by the results store, when the id was first reported in
        an unbroken line of runs.
    """

    check: str
    machine: str
    subject: str
    summary: str
    facts: object
    fix: Fix | None = None
    machines: tuple[str, ...] = ()
    state: str = "open"
    first_seen: datetime.datetime | None = None
    alternatives: tuple[Fix, ...] = ()

    def __post_init__(self):
        if not self.check or ":" in self.check or _CONTROL.search(self.check):
            raise ValueError(f"finding check must be one line without ':': {self.check!r}")
        if not self.machine or ":" in self.machine or _CONTROL.search(self.machine):
            raise ValueError(f"finding machine must be a name or '*': {self.machine!r}")
        if not self.subject or _CONTROL.search(self.subject):
            raise ValueError(f"finding subject must be one non-empty line: {self.subject!r}")
        if self.state not in STATES:
            raise ValueError(f"not a finding state: {self.state!r}")
        if self.machine == ACROSS:
            if not self.machines:
                raise ValueError(f"{self.id}: a finding across machines names them")
        elif self.machines not in ((), (self.machine,)):
            raise ValueError(f"{self.id}: concerns only {self.machine}")
        else:
            object.__setattr__(self, "machines", (self.machine,))
        if self.alternatives and self.fix is None:
            raise ValueError(f"{self.id}: alternatives to no fix")
        kinds = [f.kind for f in self.fixes]
        if len(set(kinds)) != len(kinds):
            raise ValueError(f"{self.id}: a fix kind is offered twice: {kinds}")
        canonical(self.facts)  # fails now, not when stored, if not JSON-able

    @property
    def id(self) -> str:
        return f"{self.check}:{self.machine}:{self.subject}"

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.facts)

    @property
    def fixes(self) -> tuple[Fix, ...]:
        """Every fix offered: the first, then the alternatives."""
        return () if self.fix is None else (self.fix, *self.alternatives)


def covering(finding: Finding, rules: Iterable[Leave]) -> Leave | None:
    """The broadest "leave it" rule that covers the finding as it is now, if any.

    An "always" rule covers its finding whatever it becomes, so it comes
    before an "as-is" one, which covers it only while the finding's
    fingerprint is the one it recorded.
    """
    found = [r for r in rules if r.finding == finding.id and (
        r.scope == "always" or r.fingerprint == finding.fingerprint)]
    return min(found, key=lambda r: r.scope != "always", default=None)


def leave(findings: Iterable[Finding], rules: Sequence[Leave]) -> list[Finding]:
    """The findings, each open or left as the rules say now.

    A rule removed from the config, or an as-is rule whose finding has
    changed, makes the finding open again. Fixed and failed findings keep
    their state: they say what the last fix did.
    """
    out = []
    for f in findings:
        if f.state in ("open", "left"):
            state = "left" if covering(f, rules) else "open"
            if state != f.state:
                f = replace(f, state=state)
        out.append(f)
    return out


@dataclass
class Judgement:
    """What a judge found: findings, and machine to the reason it could not say."""

    findings: list[Finding] = field(default_factory=list)
    unknown: dict[str, str] = field(default_factory=dict)

    def add(self, other: "Judgement") -> "Judgement":
        self.findings.extend(other.findings)
        for machine, reason in other.unknown.items():
            self.unknown[machine] = (
                f"{self.unknown[machine]}; {reason}" if machine in self.unknown else reason
            )
        return self


@dataclass(frozen=True)
class Group:
    """Machines whose values are identical, in the order given."""

    value: object
    machines: tuple[str, ...]


@dataclass(frozen=True)
class Comparison:
    """Machines grouped by value, and the group the others are compared with.

    groups: largest first; equal sizes keep the order of their first machine.
    reference: the group holding the named reference machine, or the largest
        group when it is the only largest. None when the named machine has no
        value, or when no group is the largest.
    named: the reference machine, when one was named.
    """

    groups: tuple[Group, ...]
    reference: Group | None
    named: str | None = None

    @property
    def outside(self) -> tuple[tuple[str, object], ...]:
        """(machine, value) for each machine outside the reference group."""
        if self.reference is None:
            return ()
        return tuple((m, g.value) for g in self.groups if g is not self.reference
                     for m in g.machines)

    @property
    def split(self) -> bool:
        """No named reference and no largest group: one finding lists the groups.

        False with no groups at all: there is nothing to list.
        """
        return self.named is None and self.reference is None and bool(self.groups)


def group(values: Mapping[str, object], reference: str | None = None) -> Comparison:
    """Group machines by value, and pick the reference group.

    values maps machine name to a JSON-able value, for each machine with
    facts. Values are equal when their canonical JSON is.
    """
    by_key: dict[str, list] = {}
    for machine, value in values.items():
        by_key.setdefault(canonical(value), [value, []])[1].append(machine)
    groups = tuple(sorted((Group(v, tuple(ms)) for v, ms in by_key.values()),
                          key=lambda g: -len(g.machines)))
    if reference is not None:
        ref = next((g for g in groups if reference in g.machines), None)
    elif len(groups) == 1 or (groups and len(groups[0].machines) > len(groups[1].machines)):
        ref = groups[0]
    else:
        ref = None
    return Comparison(groups, ref, reference)


def could_change(c: Comparison, unknown: int) -> bool:
    """Whether `unknown` more machines, whose values are not known, could change
    what a comparison with no named reference says.

    It stands whatever they hold only when the largest group has more machines
    than the next group and the unknown ones together, a missing group counting
    0. With no known values at all, any unknown one could be the reference.
    """
    if not unknown:
        return False
    a, b = (*(len(g.machines) for g in c.groups[:2]), 0, 0)[:2]
    return a <= b + unknown


def compare(
    check: str,
    subject: str,
    values: Mapping[str, object],
    reference: str | None = None,
    *,
    show: Callable[[object], str] = str,
    fix: Callable[[str, object, Group], Fix | None] | None = None,
) -> Judgement:
    """Compare one subject across machines, as the spec's comparison note says.

    With a named reference machine, each other machine whose value differs
    gets a finding; when the reference has no value, the others are unknown.
    Otherwise the largest group of identical machines is the reference, and
    each machine outside it gets a finding. With no largest group (three
    machines, three values) one finding across machines lists the groups.

    show turns a value into a few words for the summary. fix, given the
    machine, its value and the reference group, returns that finding's fix.
    """
    c = group(values, reference)
    if reference is not None and c.reference is None:
        why = f"reference machine {reference} has no result"
        return Judgement(unknown={m: why for m in values})

    if c.split:
        listed = "; ".join(f"{', '.join(g.machines)}: {show(g.value)}" for g in c.groups)
        return Judgement(findings=[Finding(
            check, ACROSS, subject,
            f"{subject} differs with no majority ({listed})",
            {"groups": [{"machines": list(g.machines), "value": g.value}
                        for g in c.groups]},
            machines=tuple(m for g in c.groups for m in g.machines),
        )])

    ref = c.reference
    if ref is None:
        return Judgement()
    where = f"{reference} (the reference)" if reference else ", ".join(ref.machines)
    findings = [
        Finding(
            check, machine, subject,
            f"{subject} is {show(value)} here and {show(ref.value)} on {where}",
            {"value": value, "reference": ref.value},
            fix=fix(machine, value, ref) if fix else None,
        )
        for machine, value in c.outside
    ]
    return Judgement(findings=findings)
