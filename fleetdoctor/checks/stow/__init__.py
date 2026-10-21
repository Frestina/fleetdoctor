"""The stow links check (ticket 006): collect.sh on each machine, judge.py here.

Its fixes (ticket 013) are templates beside it: fix-stow.sh for stow.link and
stow.unlink, fix-remove-stale-link.sh for stow.remove-stale-link.
"""

import functools
from pathlib import Path

from fleetdoctor.checks import CONTROL, Check, shown
from fleetdoctor.checks.stow import judge
from fleetdoctor.config import Config, Stow
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import Refused, Step, in_home

_HERE = Path(__file__).resolve().parent
_COLLECTOR = _HERE / "collect.sh"
_FIX_STOW = _HERE / "fix-stow.sh"
_FIX_STALE = _HERE / "fix-remove-stale-link.sh"


def check(stow: Stow) -> Check:
    return Check(
        judge.CHECK,
        _COLLECTOR.read_text(),
        variables={"FD_DIR": stow.dir, "FD_DEPTH": str(stow.scan_depth)},
        judge=functools.partial(judge.judge, stow),
    )


def fix(finding: Finding, fix: Fix, config: Config) -> Step:
    """The step for one of this check's fixes, or Refused.

    The subject came from the checked machine. A package must be one the
    config's [stow] says belongs (stow.link) or does not belong (stow.unlink)
    on the finding's machine; a stale link must be a plain path in ~.
    """
    stow = config.stow
    if stow is None:
        raise Refused("the config has no [stow] now")
    if fix.kind == "stow.remove-stale-link":
        return Step(_FIX_STALE.read_text(),
                    {"FD_DIR": stow.dir, "FD_LINK": in_home(finding.subject)},
                    recheck=judge.CHECK)
    if fix.kind not in ("stow.link", "stow.unlink"):
        raise Refused(f"{fix.kind} is not supported yet")

    name = finding.subject
    if (not name or "/" in name or name in (".", "..") or name.startswith("-")
            or CONTROL.search(name)):
        raise Refused(f"{shown(name)!r} is not a stow package name")
    if stow.packages != "all" and name not in stow.packages:
        raise Refused(f"{name} is not in stow.packages now")
    link = fix.kind == "stow.link"
    expected = finding.machine in stow.only[name] if name in stow.only else True
    if expected != link:
        should = "should have" if link else "should not have"
        raise Refused(f"the config no longer says {finding.machine} {should} {name}")
    return Step(_FIX_STOW.read_text(),
                {"FD_DIR": stow.dir, "FD_PACKAGE": name, "FD_ACTION": "-S" if link else "-D"},
                recheck=judge.CHECK)
