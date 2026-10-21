"""The config files check (ticket 008): collect.sh on each machine, judge.py here.

Its fix (ticket 013), file.copy to a machine where the file is missing, is two
templates beside it: fix-copy-read.sh on the source, fix-copy.sh where it goes.
"""

import functools
import re
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.file import judge
from fleetdoctor.config import Config, File, Stow
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import COPY_MAX, Read, Refused, Step, in_home

_HERE = Path(__file__).resolve().parent
_COLLECTOR = _HERE / "collect.sh"
_READ = _HERE / "fix-copy-read.sh"
_COPY = _HERE / "fix-copy.sh"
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
    """The step for file.copy to a machine where the file is missing, or Refused.

    The path is the config's own [[file]] rule, in ~, expected the same on
    the finding's machine and on the source.
    """
    if fix.kind != "file.copy":
        raise Refused(f"{fix.kind} is not supported yet")
    rule = next((f for f in config.files if f.path == finding.subject), None)
    if rule is None:
        raise Refused(f"the config has no [[file]] for {finding.subject} now")
    if not rule.same or finding.machine not in rule.machines:
        raise Refused(f"the config no longer expects {rule.path} the same on "
                      f"{finding.machine}")
    in_home(rule.path)
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    source, sha = facts.get("source"), facts.get("reference")
    if facts.get("state") != "missing":
        raise Refused("only a copy to a machine without the file is supported yet")
    if source not in rule.machines or source == finding.machine:
        raise Refused(f"{source!r} is not a machine to copy {rule.path} from")
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha):
        raise Refused("the finding holds no sha256 of the file to copy")
    return Step(
        _COPY.read_text(), {"FD_PATH": rule.path, "FD_SHA256": sha},
        recheck=f"{judge.CHECK}:{rule.path}",
        read=Read(source, _READ.read_text(),
                  {"FD_PATH": rule.path, "FD_MAX": str(COPY_MAX)}, "sha256:" + sha),
    )
