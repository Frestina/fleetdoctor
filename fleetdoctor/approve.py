"""Approvals (ticket 016): which fixes run without asking.

An [[approve]] table names a fix kind and the machines it covers. A fix
applied without asking (auto mode after a run the user started,
`fleetdoctor fix --approved`, the unattended hourly run) is the finding's
first offered fix (its fix, then its alternatives) that an approval covers
and that is normal: a destructive fix always asks, and a needs-key fix
always waits for the user, so an approval that covers one of those is
ignored, with a warning, as if it were not there. Only open findings are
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


def chosen(config: Config, finding: Finding) -> Fix | None:
    """The fix that runs without asking, or None: the first offered that an
    approval counts for, which is one that covers it and is normal."""
    return next((x for x in finding.fixes
                 if x.fix_class == "normal" and covers(config, finding, x)), None)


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
            if x.fix_class != "normal" and covers(config, f, x):
                warnings.append(f"the approval of {x.kind} on {f.machine} is ignored "
                                f"for {f.id}: {IGNORED[x.fix_class]}")
        fix = chosen(config, f)
        if fix is not None:
            fixes.append((f, fix))
    return Pending(fixes, warnings)
