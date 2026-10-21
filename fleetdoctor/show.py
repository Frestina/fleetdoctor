"""What `fleetdoctor` shows: the latest results, as text and as --json.

Both come from one Report, so the text and the JSON never disagree. Every
machine in the config is in it, in the config's order. One the results store
has nothing for yet is unknown, "not checked yet", never left out (rule 1).

Findings are open or left as the config's "leave it" rules say now, not as
they said at the last run, so a rule takes effect as soon as it is written.
The text hides left findings and counts them, unless asked for all; the JSON
always has them, with their state. A finding whose fix failed is still drift
and always shown; one a fix fixed is shown only with all, until the next run
drops it.

Text that came from a checked machine (summaries, subjects, reasons, errors)
is printed only through plain(), so it cannot send escape sequences to the
terminal.
"""

import datetime
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from fleetdoctor import results
from fleetdoctor.checks import Check
from fleetdoctor.config import Config
from fleetdoctor.findings import ACROSS, DRIFT, Finding, Fix, leave
from fleetdoctor.results import Results

SCHEMA = 1
NOT_CHECKED = "not checked yet"

EXIT_CLEAN = 0
EXIT_ATTENTION = 1  # drift, unknown, unreachable or stale
EXIT_ERROR = 2

# C0, DEL and C1 (\x9b is a one-byte CSI on some terminals).
_SPACE = re.compile(r"[\t\n\r\v\f]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def plain(text: str) -> str:
    """text with control characters stripped, and line breaks as spaces."""
    return _CONTROL.sub("", _SPACE.sub(" ", text))


@dataclass
class MachineRow:
    name: str
    state: str
    last_checked: datetime.datetime | None = None
    error: str | None = None
    unknown: dict[str, str] = field(default_factory=dict)


@dataclass
class Report:
    generated_at: datetime.datetime
    stale: bool
    last_full_run: datetime.datetime | None
    machines: list[MachineRow]
    findings: list[Finding]
    approved: set[tuple[str, str]]  # (finding id, fix kind) an approval covers

    @property
    def exit_code(self) -> int:
        if self.stale or any(m.state != "clean" for m in self.machines):
            return EXIT_ATTENTION
        if any(f.state in DRIFT for f in self.findings):
            return EXIT_ATTENTION
        return EXIT_CLEAN


def report(
    config: Config,
    stored: Results,
    checks: Sequence[Check],
    now: datetime.datetime,
) -> Report:
    names = set(config.machine_names)
    # Findings about machines gone from the config go, as the next run drops them.
    findings = leave([f for f in stored.findings if set(f.machines) <= names],
                     config.leaves)
    rows = []
    for machine in config.machines:
        r = stored.machines.get(machine.name)
        if r is None:
            rows.append(MachineRow(machine.name, "unknown", error=NOT_CHECKED))
            continue
        unknown = dict(r.unknown)
        # A check added to the config since this machine's last call has not
        # run there, so the stored "clean" does not cover it.
        for check in checks:
            if (check.applies_to(machine) and check.id not in r.facts
                    and check.id not in unknown):
                unknown[check.id] = NOT_CHECKED
        state = r.state
        if r.state != "unreachable" and r.error is None:
            # Judged again: a rule written since the run may leave its findings.
            state = results.machine_state(
                machine.name, [c.id for c in checks if c.applies_to(machine)],
                r.facts, unknown, findings)
        rows.append(MachineRow(machine.name, state, r.last_checked, r.error, unknown))

    approved = {(f.id, fix.kind) for f in findings for fix in f.fixes
                if _approved(config, f, fix)}
    return Report(
        generated_at=now,
        stale=stored.stale(config.stale_after, now),
        last_full_run=stored.last_full_run,
        machines=rows,
        findings=findings,
        approved=approved,
    )


def _approved(config: Config, finding: Finding, fix: Fix) -> bool:
    """An approval covers the fix's kind on the finding's machine.

    Only normal fixes can be approved: destructive ones always ask, and
    needs-key ones always wait for the user.
    """
    if fix.fix_class != "normal":
        return False
    return any(a.fix == fix.kind and finding.machine in a.machines
               for a in config.approvals)


def to_json(rep: Report) -> str:
    """The --json contract, schema 1: exactly the fields in the spec."""
    def time(t):
        return None if t is None else results.stamp(t)

    def fix(f: Finding, fix: Fix) -> dict:
        return {
            "kind": fix.kind,
            "class": fix.fix_class,
            "approved": (f.id, fix.kind) in rep.approved,
            "description": fix.description,
        }

    data = {
        "schema": SCHEMA,
        "generated_at": time(rep.generated_at),
        "stale": rep.stale,
        "last_full_run": time(rep.last_full_run),
        "machines": [
            {"name": m.name, "state": m.state, "last_checked": time(m.last_checked),
             "error": m.error}
            for m in rep.machines
        ],
        "findings": [
            {
                "id": f.id,
                "check": f.check,
                "machine": f.machine,
                "subject": f.subject,
                "summary": f.summary,
                "state": f.state,
                "first_seen": time(f.first_seen),
                "fingerprint": f.fingerprint,
                "fix": None if f.fix is None else fix(f, f.fix),
                "alternatives": [fix(f, a) for a in f.alternatives],
            }
            for f in rep.findings
        ],
        "unknowns": [
            {"check": check, "machine": m.name, "reason": reason}
            for m in rep.machines
            for check, reason in m.unknown.items()
        ],
    }
    # ASCII only: every control character is escaped, so the output is safe
    # to print as well as to parse.
    return json.dumps(data, indent=2) + "\n"


def to_text(rep: Report, all_: bool = False) -> str:
    """The report for people. all_ shows left and fixed findings too, marked."""
    lines = []
    if rep.stale:
        if rep.last_full_run is None:
            lines.append("Fleet doctor hasn't made a full run yet.")
        else:
            lines.append(f"Fleet doctor hasn't run since {_local(rep.last_full_run)}.")
        lines.append("")

    open_ = [f for f in rep.findings if f.state in DRIFT or all_]
    width = max((len(m.name) for m in rep.machines), default=0)
    for m in rep.machines:
        lines.append(f"{m.name:<{width}}  {_state(m)}")
        if m.error is not None and m.error != NOT_CHECKED:
            lines.append(f"  {plain(m.error)}")
        for f in open_:
            if f.machine == m.name:
                lines.extend(_finding(f, rep))
        for check, reason in m.unknown.items():
            if reason != m.error:  # a busy machine gives every check its error
                lines.append(f"  unknown {plain(check)}: {plain(reason)}")

    for f in open_:
        if f.machine == ACROSS:
            lines.append(f"across {', '.join(f.machines)}")
            lines.extend(_finding(f, rep))

    hidden = sum(f.state == "left" for f in rep.findings) if not all_ else 0
    if hidden == 1:
        lines.append("1 finding left on purpose is hidden; fleetdoctor --all shows it.")
    elif hidden:
        lines.append(f"{hidden} findings left on purpose are hidden; "
                     "fleetdoctor --all shows them.")
    return "\n".join(lines) + "\n"


def _state(m: MachineRow) -> str:
    if m.state == "unreachable":
        when = "never" if m.last_checked is None else _local(m.last_checked)
        return f"unreachable, last checked {when}"
    if m.error == NOT_CHECKED:
        return f"{m.state}, {NOT_CHECKED}"
    return m.state


_MARKS = {"left": " (left)", "fixed": " (fixed)", "failed": " (fix failed)"}


def _finding(f: Finding, rep: Report) -> list[str]:
    lines = [f"  {plain(f.id)}{_MARKS.get(f.state, '')}", f"    {plain(f.summary)}"]
    for i, fix in enumerate(f.fixes):
        tags = [fix.kind, fix.fix_class.replace("_", " ")]
        if (f.id, fix.kind) in rep.approved:
            tags.append("approved")
        if fix.fix_class == "needs_key" and f.state in DRIFT:
            # Never applied without the user: it runs only when they start it.
            tags.append("waiting for you")
        lines.append(f"    {'or' if i else 'fix'}: {plain(fix.description)} "
                     f"({', '.join(tags)})")
    return lines


def _local(t: datetime.datetime) -> str:
    return t.astimezone().strftime("%Y-%m-%d %H:%M")
