"""The dangling commands check (ticket 032): collect.sh on each machine,
judge.py here.

It needs no config and runs on every machine. Its fix,
bin.remove-dangling-link, is fix-remove-dangling-link.sh beside it; its diff
says in words which link goes.
"""

import functools
from pathlib import Path

from fleetdoctor import diff as diffs
from fleetdoctor.checks import Check
from fleetdoctor.checks.bin import judge
from fleetdoctor.config import Config
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import HELPERS, Refused, Step

_HERE = Path(__file__).resolve().parent
_COLLECTOR = _HERE / "collect.sh"
_FIX = _HERE / "fix-remove-dangling-link.sh"


def check(config: Config) -> Check:
    """The check, id "bin". The config's tool rules and [stow] say which
    dangling links are another check's to report."""
    stow = config.stow
    return Check(
        judge.CHECK,
        _COLLECTOR.read_text(),
        variables={"FD_STOW": stow.dir if stow else "",
                   "FD_DEPTH": str(stow.scan_depth) if stow else ""},
        judge=functools.partial(judge.judge, config.tools, stow.dir if stow else None),
    )


def fix(finding: Finding, fix: Fix, config: Config) -> Step:
    """The step for bin.remove-dangling-link, or Refused.

    The subject came from the checked machine: it must read back as one name
    directly in ~/.local/bin, which reaches the template as a variable.
    """
    if fix.kind != judge.KIND:
        raise Refused(f"{fix.kind} is not supported yet")
    name = _name(finding)
    return Step(HELPERS.read_text() + _FIX.read_text(),
                {"FD_NAME": name, "FD_SHOWN": finding.subject,
                 "FD_STOW": config.stow.dir if config.stow else ""},
                recheck=judge.CHECK)


def diff(finding: Finding, config: Config) -> diffs.Plan:
    """What the fix would change, in words: the finding's facts say it all."""
    _name(finding)
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    text = (f"{judge.KIND} removes the link {finding.subject}, to "
            f"{facts.get('target')}; no file's content changes")
    return diffs.Plan({}, lambda _: diffs.Diff((diffs.safe(text),)))


def _name(finding: Finding) -> str:
    try:
        return judge.name(finding.subject)
    except ValueError as e:
        raise Refused(str(e)) from None
