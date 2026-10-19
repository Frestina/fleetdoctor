"""The stow links check (ticket 006): collect.sh on each machine, judge.py here."""

import functools
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.stow import judge
from fleetdoctor.config import Stow

_COLLECTOR = Path(__file__).resolve().parent / "collect.sh"


def check(stow: Stow) -> Check:
    return Check(
        judge.CHECK,
        _COLLECTOR.read_text(),
        variables={"FD_DIR": stow.dir, "FD_DEPTH": str(stow.scan_depth)},
        judge=functools.partial(judge.judge, stow),
    )
