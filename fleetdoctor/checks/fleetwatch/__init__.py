"""The machine list against Fleetwatch hosts check (ticket 010): collect.sh on
each machine, judge.py here."""

import functools
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.fleetwatch import judge

_COLLECTOR = Path(__file__).resolve().parent / "collect.sh"


def check(names: tuple[str, ...]) -> Check:
    """The check, with its id "fleetwatch", for Fleet doctor's machine list.

    It runs on every machine and judges only those with a hosts file.
    """
    return Check(
        judge.CHECK,
        _COLLECTOR.read_text(),
        judge=functools.partial(judge.judge, names),
    )
