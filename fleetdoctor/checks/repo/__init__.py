"""The git repos check (ticket 007): collect.sh on each machine, judge.py here.

The diff of its fixes (ticket 014), the commits they would move, is read with
diff-commits.sh. The fixes themselves (ticket 015), git.push and git.pull-ff,
are fix-git.sh. After a push from another machine, the main machine's clone
fetches it with fetch-main.sh (ticket 024).
"""

import functools
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from fleetdoctor import diff as diffs
from fleetdoctor.checks import CONTROL, Check, fields, shown
from fleetdoctor.checks.repo import judge
from fleetdoctor.config import Config, Repo
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import Refused, Step, Then

_HERE = Path(__file__).resolve().parent
_COLLECTOR = _HERE / "collect.sh"
_DIFF = _HERE / "diff-commits.sh"
_FIX = _HERE / "fix-git.sh"
_FETCH = _HERE / "fetch-main.sh"
_ACTIONS = {"git.push": "push", "git.pull-ff": "pull"}
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_COUNT = re.compile(r"0|[1-9][0-9]{0,8}")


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


def fix(finding: Finding, fix: Fix, config: Config) -> Step:
    """The step for git.push or git.pull-ff on one machine, or Refused.

    The branch and HEAD come from the finding's facts, and the fix runs only
    while the repo is still there. A needs-key one runs in front of the user
    (key.py), where git may ask for their key; FD_ASK says which. A push from
    a machine other than the main one is followed by the main machine's
    clone fetching it (_fetch_main).
    """
    if not any(r.path == finding.subject for r in config.repos):
        raise Refused(f"the config has no [[repo]] for {finding.subject} now")
    if fix.kind not in _ACTIONS:
        raise Refused(f"{fix.kind} is not a git fix")
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    head, branch = facts.get("head"), facts.get("branch")
    if not isinstance(head, str) or not _SHA.fullmatch(head):
        raise Refused("its facts hold no commit to start from")
    if not isinstance(branch, str) or not branch or CONTROL.search(branch):
        raise Refused("its facts hold no branch")
    return Step(_FIX.read_text(), {
        "FD_PATH": finding.subject,
        "FD_ACTION": _ACTIONS[fix.kind],
        "FD_BRANCH": branch,
        "FD_HEAD": head,
        "FD_ASK": "yes" if fix.fix_class == "needs_key" else "no",
    }, recheck=f"{judge.CHECK}:{finding.subject}", then=_fetch_main(finding, fix, config))


def _fetch_main(finding: Finding, fix: Fix, config: Config) -> Then | None:
    """After a push from another machine, the main machine's clone fetches.

    Its clone places commits across machines (judge.Clone), and without the
    commits just pushed the re-check could not place that machine's HEAD.
    None for a push from the main machine itself, for anything but a push
    in front of the user, and when the main machine has no clone at the
    repo's path or its branch follows no remote: then the re-check decides.
    """
    if fix.kind != "git.push" or fix.fix_class != "needs_key":
        return None
    main = next((m.name for m in config.machines if m.local), None)
    if finding.machine == main:
        return None
    remote = judge.Clone(finding.subject, main).remote()
    if remote is None:
        return None
    return Then(_FETCH.read_text(), {"FD_PATH": finding.subject},
                f"the fetch of {shown(remote)} into {main or 'the main machine'}'s "
                f"{finding.subject}")


def diff(finding: Finding, config: Config) -> diffs.Plan:
    """The commits git.push or git.pull-ff would move, as the last fetch left them."""
    if not any(r.path == finding.subject for r in config.repos):
        raise Refused(f"the config has no [[repo]] for {finding.subject} now")
    kind = finding.fix.kind
    if kind not in ("git.push", "git.pull-ff"):
        raise Refused(f"there is no diff for {kind}")
    return diffs.Plan(
        {finding.machine: (_DIFF.read_text(), {
            "FD_PATH": finding.subject,
            "FD_RANGE": "push" if kind == "git.push" else "pull"})},
        functools.partial(_show, finding),
    )


def _show(finding: Finding, lines: Mapping[str, Sequence[str]]) -> diffs.Diff:
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    head, count, commits = None, None, []
    try:
        for line in lines[finding.machine]:
            row = fields(line)
            if row[0] == "head" and len(row) == 2 and _SHA.fullmatch(row[1]):
                head = row[1]
            elif row[0] == "count" and len(row) == 2 and _COUNT.fullmatch(row[1]):
                count = int(row[1])
            elif row[0] == "commit" and len(row) == 3 and _SHA.fullmatch(row[1]):
                commits.append((row[1], row[2]))
            else:
                raise ValueError(line)
    except ValueError:
        raise diffs.Unavailable("the read did not read right") from None
    if head is None or count is None:
        raise diffs.Unavailable("the read did not read right")
    if head != facts.get("head"):
        raise diffs.Unavailable(f"{finding.subject} on {finding.machine} is at another "
                                "commit since the check; check again first")

    upstream = facts.get("upstream")
    if finding.fix.kind == "git.push":
        text = [f"git.push pushes {_commits(count)} to {upstream}:"]
    elif count:
        text = [f"git.pull-ff brings {_commits(count)} from {upstream}, as "
                f"{finding.machine} last fetched it:"]
    else:
        ahead = ", ".join(sorted(facts.get("behind", {}).get("machines", {})))
        text = [f"{finding.machine}'s last fetch of {upstream} holds nothing to pull; "
                f"the pull fetches first, and brings what {ahead or 'the others'} "
                "pushed"]
    text += [f"    {sha[:7]} {diffs.safe(subject)}" for sha, subject in commits]
    if count > len(commits):
        text.append(f"    and {count - len(commits)} more")
    return diffs.Diff(tuple(text))


def _commits(n: int) -> str:
    return "1 commit" if n == 1 else f"{n} commits"
