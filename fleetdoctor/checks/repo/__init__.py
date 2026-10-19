"""The git repos check (ticket 007): collect.sh on each machine, judge.py here."""

import functools
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.repo import judge
from fleetdoctor.config import Repo

_COLLECTOR = Path(__file__).resolve().parent / "collect.sh"


def check(repo: Repo) -> Check:
    """The check for one [[repo]] rule, with its id "repo:<path>"."""
    return Check(
        f"{judge.CHECK}:{repo.path}",
        _COLLECTOR.read_text(),
        variables={"FD_PATH": repo.path, "FD_FETCH": "yes" if repo.fetch else "no"},
        judge=functools.partial(judge.judge, repo, judge.Clone(repo.path)),
    )
