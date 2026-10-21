"""The config files check (ticket 008): collect.sh on each machine, judge.py here.

Its fix, file.copy, to a machine where the file is missing (ticket 013) or
over a plain file there (014), is two templates beside it: fix-copy-read.sh
on the source, fix-copy.sh where it goes. Its diff reads both with
diff-read.sh.
"""

import functools
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from fleetdoctor import diff as diffs
from fleetdoctor.checks import Check
from fleetdoctor.checks.file import judge
from fleetdoctor.config import Config, File, Stow
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import COPY_MAX, SHOWN, Read, Refused, Step, in_home

_HERE = Path(__file__).resolve().parent
_COLLECTOR = _HERE / "collect.sh"
_READ = _HERE / "fix-copy-read.sh"
_COPY = _HERE / "fix-copy.sh"
_DIFF = _HERE / "diff-read.sh"
_SHA256 = re.compile(r"[0-9a-f]{64}")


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


def fix(finding: Finding, fix: Fix, config: Config) -> Step:
    """The step for file.copy, or Refused.

    The path is the config's own [[file]] rule, in ~, expected the same on
    the finding's machine and on the source. A copy over the file there
    (destructive) checks that file is still what the diff showed.
    """
    if fix.kind != "file.copy":
        raise Refused(f"{fix.kind} is not supported yet")
    rule, source, sha, over = _copy(finding, config)
    return Step(
        (SHOWN.read_text() if over else "") + _COPY.read_text(),
        {"FD_PATH": rule.path, "FD_SHA256": sha, "FD_LOST": ""},
        recheck=f"{judge.CHECK}:{rule.path}",
        read=Read(source, _READ.read_text(),
                  {"FD_PATH": rule.path, "FD_MAX": str(COPY_MAX)}, "sha256:" + sha),
        guarded=("FD_LOST",) if over else (),
    )


def _copy(finding: Finding, config: Config) -> tuple[File, str, str, bool]:
    """The rule, the source, the sha256 to copy, and whether it goes over a file."""
    rule = next((f for f in config.files if f.path == finding.subject), None)
    if rule is None:
        raise Refused(f"the config has no [[file]] for {finding.subject} now")
    if not rule.same or finding.machine not in rule.machines:
        raise Refused(f"the config no longer expects {rule.path} the same on "
                      f"{finding.machine}")
    in_home(rule.path)
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    source, sha = facts.get("source"), facts.get("reference")
    over = facts.get("state") != "missing"
    if over and not _SHA256.fullmatch(str(facts.get("sha256"))):
        raise Refused("the finding holds no sha256 of the file it would overwrite")
    if source not in rule.machines or source == finding.machine:
        raise Refused(f"{source!r} is not a machine to copy {rule.path} from")
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
        raise Refused("the finding holds no sha256 of the file to copy")
    return rule, source, sha, over


def diff(finding: Finding, config: Config) -> diffs.Plan:
    """What file.copy would change: the source's file, and the one it goes over.

    Both are read, in a call to each machine, and must still be what the
    check found.
    """
    rule, source, sha, over = _copy(finding, config)
    reads = {source: (_DIFF.read_text(), {"FD_PATH": rule.path, "FD_FOLLOW": "yes",
                                          "FD_MAX": str(diffs.READ_MAX)})}
    if over:
        reads[finding.machine] = (_DIFF.read_text(), {
            "FD_PATH": rule.path, "FD_FOLLOW": "no", "FD_MAX": str(diffs.READ_MAX)})
    return diffs.Plan(reads, functools.partial(_show, finding, rule, source, sha, over))


def _show(finding: Finding, rule: File, source: str, sha: str, over: bool,
          lines: Mapping[str, Sequence[str]]) -> diffs.Diff:
    def side(machine: str, sha: str) -> diffs.Side:
        got = diffs.sides(lines[machine]).get("path")
        if got is None or got.lost != f"file:{sha}":
            raise diffs.Unavailable(f"{rule.path} on {machine} is no longer what the "
                                    "check found; check again first")
        return got

    theirs = side(source, sha)
    here = f"{rule.path} on {finding.machine}"
    if not over:
        return diffs.Diff((*diffs.compare(diffs.NOTHING, theirs, f"{here}, missing",
                                          f"{rule.path} on {source}"),
                           f"file.copy creates it with {source}'s copy"))
    mine = side(finding.machine, finding.facts["sha256"])
    text = diffs.compare(mine, theirs, here, f"{rule.path} on {source}")
    gone = ("the lines marked - go" if diffs.is_text(mine) and diffs.is_text(theirs)
            else "all it holds goes")
    text.append(f"file.copy writes {source}'s copy over it: {gone}")
    return diffs.Diff(tuple(text), {"FD_LOST": mine.lost})
