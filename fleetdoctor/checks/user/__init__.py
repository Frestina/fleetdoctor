"""User-written checks (ticket 011): the [[check]]'s run snippet on each
machine, judge.py here."""

import functools

from fleetdoctor.checks import Check
from fleetdoctor.checks.user import judge
from fleetdoctor.config import Check as Rule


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
