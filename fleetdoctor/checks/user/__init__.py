"""User-written checks (ticket 011): the [[check]]'s run snippet on each
machine, judge.py here. Its fix snippet (ticket 013) runs as the template of
its fix kind, user.<name>."""

import functools

from fleetdoctor import diff as diffs
from fleetdoctor.checks import Check
from fleetdoctor.checks.user import judge
from fleetdoctor.config import Check as Rule
from fleetdoctor.config import Config
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import Refused, Step


def check(rule: Rule) -> Check:
    """The check for one [[check]] rule, with its id "user.<name>".

    Its collector is the rule's run snippet as written. It runs only on the
    rule's machines.
    """
    return Check(
        judge.check_id(rule),
        rule.run,
        machines=rule.machines,
        judge=functools.partial(judge.judge, rule),
    )


def fix(finding: Finding, fix: Fix, config: Config) -> Step:
    """The step for a [[check]]'s fix, as the config has it now, or Refused.

    The subject goes to the snippet as $FD_SUBJECT, exported, exactly as the
    check printed it: shell-quoted, never pasted into the snippet.
    """
    rule = next((c for c in config.checks if judge.check_id(c) == fix.kind), None)
    if rule is None or rule.fix is None:
        raise Refused(f"the config has no fix for {fix.kind} now")
    if rule.fix_class != fix.fix_class:
        raise Refused(f"the fix of {fix.kind} is {rule.fix_class} in the config now")
    if finding.check != fix.kind or finding.machine not in rule.machines:
        raise Refused(f"{fix.kind} does not run on {finding.machine} in the config now")
    return Step("export FD_SUBJECT\n" + rule.fix, {"FD_SUBJECT": finding.subject},
                recheck=judge.check_id(rule))


def diff(finding: Finding, config: Config) -> diffs.Plan:
    """A [[check]]'s fix is the user's own snippet: what it changes is not known.

    The diff shows the snippet as the config has it now, and the subject it
    would get. Nothing is read.
    """
    fix(finding, finding.fix, config)
    rule = next(c for c in config.checks if judge.check_id(c) == finding.fix.kind)
    text = (f"{finding.fix.kind} runs this on {finding.machine}, with FD_SUBJECT "
            f"set to {diffs.safe(finding.subject)}:",
            *(f"    {diffs.safe(line)}" for line in rule.fix.splitlines()),
            "Fleet doctor cannot tell what it changes.")
    return diffs.Plan({}, lambda _: diffs.Diff(text))
