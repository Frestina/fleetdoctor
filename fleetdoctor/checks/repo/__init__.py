"""The git repos check (ticket 007): collect.sh on each machine, judge.py here."""

import functools
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.repo import judge
from fleetdoctor.config import Repo

_COLLECTOR = Path(__file__).resolve().parent / "collect.sh"


def check(repo: Repo, main: str | None = None) -> Check:
    """The check for one [[repo]] rule, with its id "repo:<path>".

    main is the main machine's name in the config, when it is in the list:
    its clone of the repo places commits across machines.
    """
    return Check(
        f"{judge.CHECK}:{repo.path}",
        _COLLECTOR.read_text(),
        variables={"FD_PATH": repo.path, "FD_FETCH": "yes" if repo.fetch else "no"},
        judge=functools.partial(judge.judge, repo, judge.Clone(repo.path, main)),
    )
