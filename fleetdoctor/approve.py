"""Approvals (ticket 016): which fixes run without asking.

An [[approve]] table names a fix kind and the machines it covers. A fix
applied without asking (auto mode after a run the user started,
`fleetdoctor fix --approved`, the unattended hourly run) is the finding's
first offered fix (its fix, then its alternatives) that an approval covers
and that is normal: a destructive fix always asks, and a needs-key fix
always waits for the user, so an approval that covers one of those is
ignored, with a warning, as if it were not there. So is one that covers a
file.copy from a machine other than the main one: that machine's file would
reach another with nobody looking, so such a copy always asks, showing the
content first (see the spec's Permission modes). Only open findings are
fixed without asking: a left one is on purpose, and a failed one waits for
the next run to judge it again.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass

from fleetdoctor.config import Config
from fleetdoctor.findings import Finding, Fix

# Why an approval does not count for a fix of each class but normal.
IGNORED = {
    "destructive": "it is destructive, so it always asks",
    "needs_key": "it needs your key, so it waits for you",
}


def covers(config: Config, finding: Finding, fix: Fix) -> bool:
    """An approval names the fix's kind and the finding's machine, whatever its class."""
    return any(a.fix == fix.kind and finding.machine in a.machines
               for a in config.approvals)


def ignored(config: Config, finding: Finding, fix: Fix) -> str | None:
    """Why no approval counts for the fix, or None when one may."""
    if fix.fix_class != "normal":
        return IGNORED[fix.fix_class]
    if fix.kind == "file.copy":
        source = copied_from(finding)
        main = next((m.name for m in config.machines if m.local), None)
        if source is None or source != main:
            return (f"it copies from {source or 'a machine it does not name'}, "
                    "not the main machine, so it asks")
    return None


def copied_from(finding: Finding) -> str | None:
    """The machine a file.copy for the finding copies from, if it says."""
    facts = finding.facts
    source = facts.get("source") if isinstance(facts, dict) else None
    return source if isinstance(source, str) else None


def chosen(config: Config, finding: Finding) -> Fix | None:
    """The fix that runs without asking, or None: the first offered that an
    approval counts for, which is one that covers it and is not ignored."""
    return next((x for x in finding.fixes
                 if covers(config, finding, x) and ignored(config, finding, x) is None),
                None)


@dataclass(frozen=True)
class Pending:
    """What applying approved fixes would do: the fixes to run, each with its
    finding, and a warning for each approval that is ignored."""

    fixes: list[tuple[Finding, Fix]]
    warnings: list[str]


def pending(config: Config, findings: Iterable[Finding],
            machines: Collection[str] | None = None) -> Pending:
    """The approved fixes of the open findings, on those machines or all,
    and a warning for each approval of one of their fixes that is ignored."""
    fixes, warnings = [], []
    for f in findings:
        if f.state != "open" or (machines is not None and f.machine not in machines):
            continue
        for x in f.fixes:
            why = ignored(config, f, x) if covers(config, f, x) else None
            if why is not None:
                warnings.append(f"the approval of {x.kind} on {f.machine} is ignored "
                                f"for {f.id}: {why}")
        fix = chosen(config, f)
        if fix is not None:
            fixes.append((f, fix))
    return Pending(fixes, warnings)
