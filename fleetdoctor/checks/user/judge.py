"""The user check judge: what a [[check]]'s run snippet printed, to findings.

The check and its fix kind are both "user.<name>". The framework has already
made empty output, a non-zero exit and a timeout unknown, so the judge sees
only output that came back complete.

- Compare form (compare = true): the whole output is one value, compared
  across the machines the check runs on, with the check's name as the
  subject. With no largest group, one finding across machines lists them.
- Report form: the output is exactly one line `ok` (clean), or one or more
  lines `finding<TAB><subject><TAB><message>`. Anything else, a blank line
  included, makes that machine unknown with none of its findings: output that
  does not read right says nothing for sure (rule 1). Lines sharing a subject
  are one finding.

A rule with a fix offers it on each finding on one machine. Subjects reach
the fix as $FD_SUBJECT, so they are kept as printed: one with a control
character is refused, never escaped.

Output comes from the checked machine and is not trusted. Summaries show it
with control characters escaped (checks.shown).
"""

from collections.abc import Mapping, Sequence

from fleetdoctor.checks import CONTROL, shown
from fleetdoctor.config import Check as Rule
from fleetdoctor.findings import Finding, Fix, Judgement, compare

PREFIX = "user."
_FORM = "'ok' or 'finding<TAB><subject><TAB><message>'"
_SHOWN_MAX = 80  # characters of a bad line quoted in the reason


def check_id(rule: Rule) -> str:
    """The check id, finding check and fix kind: "user.<name>"."""
    return PREFIX + rule.name


def judge(rule: Rule, facts: Mapping[str, Sequence[str]]) -> Judgement:
    if rule.compare:
        return compare(
            check_id(rule), rule.name,
            {machine: "\n".join(lines) for machine, lines in facts.items()},
            show=shown,
            fix=lambda machine, value, ref: _fix(rule),
        )
    verdict = Judgement()
    for machine, lines in facts.items():
        try:
            verdict.findings.extend(_report(rule, machine, lines))
        except ValueError as e:
            verdict.unknown[machine] = str(e)
    return verdict


def _report(rule: Rule, machine: str, lines: Sequence[str]) -> list[Finding]:
    if list(lines) == ["ok"]:
        return []
    messages: dict[str, list[str]] = {}  # subject to its messages, in order
    for n, line in enumerate(lines, 1):
        parts = line.split("\t", 2)
        if len(parts) != 3 or parts[0] != "finding" or not parts[1] or not parts[2]:
            raise ValueError(f"line {n} is {_quote(line)}, not {_FORM}")
        subject, message = parts[1:]
        if CONTROL.search(subject):
            raise ValueError(f"line {n}: subject {_quote(subject)} has a control character")
        messages.setdefault(subject, []).append(message)
    return [
        Finding(
            check_id(rule), machine, subject, shown("; ".join(said)),
            {"messages": said}, fix=_fix(rule),
        )
        for subject, said in messages.items()
    ]


def _fix(rule: Rule) -> Fix | None:
    if rule.fix is None:
        return None
    return Fix(check_id(rule), rule.fix_class, f"run the fix of check {rule.name}")


def _quote(text: str) -> str:
    text = shown(text)
    if len(text) > _SHOWN_MAX:
        text = text[:_SHOWN_MAX] + "..."
    return f"'{text}'"
