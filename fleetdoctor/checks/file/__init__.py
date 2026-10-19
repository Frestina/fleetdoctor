"""The config files check (ticket 008): collect.sh on each machine, judge.py here."""

import functools
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.file import judge
from fleetdoctor.config import File, Stow

_COLLECTOR = Path(__file__).resolve().parent / "collect.sh"


def check(file: File, stow: Stow | None = None, main: str | None = None) -> Check:
    """The check for one [[file]] rule, with its id "file:<path>".

    It runs only on the rule's machines. stow is the config's [stow], whose
    packages the stow check judges: paths they hold are left to it. main is
    the main machine's name in the config, the preferred source of a copy.
    """
    return Check(
        f"{judge.CHECK}:{file.path}",
        _COLLECTOR.read_text(),
        variables={"FD_PATH": file.path, "FD_STOW": stow.dir if stow else ""},
        machines=file.machines,
        judge=functools.partial(judge.judge, file, stow, main),
    )
