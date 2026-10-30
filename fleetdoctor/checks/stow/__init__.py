"""The stow links check (ticket 006): collect.sh on each machine, judge.py here.

Its fixes (tickets 013 and 014) are templates beside it: fix-stow.sh for
stow.link and stow.unlink, fix-remove-stale-link.sh for
stow.remove-stale-link, and fix-replace.sh for stow.replace and stow.adopt.
The diff of something in the way reads it with diff-in-the-way.sh.
"""

import functools
from collections.abc import Mapping, Sequence
from pathlib import Path

from fleetdoctor import diff as diffs
from fleetdoctor.checks import CONTROL, Check, fields, shown
from fleetdoctor.checks.stow import judge
from fleetdoctor.config import Config, Stow
from fleetdoctor.findings import Finding, Fix
from fleetdoctor.fix import HELPERS, SHOWN, Refused, Step, in_home

_HERE = Path(__file__).resolve().parent
_COLLECTOR = _HERE / "collect.sh"
_FIX_STOW = _HERE / "fix-stow.sh"
_FIX_STALE = _HERE / "fix-remove-stale-link.sh"
_FIX_REPLACE = _HERE / "fix-replace.sh"
_DIFF = _HERE / "diff-in-the-way.sh"
_IN_THE_WAY = ("stow.replace", "stow.adopt")
# What may be in the way of a stow link, as the judge and fd_show both say it.
_WAY = ("file", "dir", "link", "other")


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
    config's [stow] says belongs (stow.link, stow.replace, stow.adopt) or
    does not belong (stow.unlink) on the finding's machine; a stale link, or
    something in the way, must be a plain path in ~. stow.replace and
    stow.adopt check what is in the way is still what the diff showed.
    """
    stow = config.stow
    if stow is None:
        raise Refused("the config has no [stow] now")
    if fix.kind == "stow.remove-stale-link":
        return Step(HELPERS.read_text() + _FIX_STALE.read_text(),
                    {"FD_DIR": stow.dir, "FD_LINK": in_home(finding.subject)},
                    recheck=judge.CHECK)
    if fix.kind in _IN_THE_WAY:
        at, packages = _in_the_way(finding, stow)
        adopt = fix.kind == "stow.adopt"
        if adopt and (len(packages) != 1 or finding.facts["state"] != "file"):
            raise Refused("only a plain file in the way of one package can be adopted")
        return Step(SHOWN.read_text() + _FIX_REPLACE.read_text(),
                    {"FD_DIR": stow.dir, "FD_AT": at, "FD_PACKAGES": packages,
                     "FD_ACTION": "adopt" if adopt else "replace"},
                    recheck=judge.CHECK,
                    guarded=("FD_LOST", "FD_PKG_LOST") if adopt else ("FD_LOST",))
    if fix.kind not in ("stow.link", "stow.unlink"):
        raise Refused(f"{fix.kind} is not supported yet")

    link = fix.kind == "stow.link"
    name = _package(finding.subject, finding.machine, stow, link)
    return Step(_FIX_STOW.read_text(),
                {"FD_DIR": stow.dir, "FD_PACKAGE": name, "FD_ACTION": "-S" if link else "-D"},
                recheck=judge.CHECK)


def _package(name: str, machine: str, stow: Stow, link: bool = True) -> str:
    """A package name the config says machine should have, or not have, or Refused."""
    if (not isinstance(name, str) or not name or "/" in name or name in (".", "..")
            or name.startswith("-") or CONTROL.search(name)):
        raise Refused(f"{shown(str(name))!r} is not a stow package name")
    if stow.packages != "all" and name not in stow.packages:
        raise Refused(f"{name} is not in stow.packages now")
    expected = machine in stow.only[name] if name in stow.only else True
    if expected != link:
        should = "should have" if link else "should not have"
        raise Refused(f"the config no longer says {machine} {should} {name}")
    return name


def _in_the_way(finding: Finding, stow: Stow) -> tuple[str, tuple[str, ...]]:
    """The path in the way, relative to $HOME, and the packages that want it."""
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    packages = facts.get("packages")
    if facts.get("state") not in _WAY or not isinstance(packages, list) \
            or not packages:
        raise Refused("the finding does not say what is in the way of which package")
    return (in_home(finding.subject),
            tuple(_package(p, finding.machine, stow) for p in packages))


def diff(finding: Finding, config: Config) -> diffs.Plan:
    """What the finding's fix would change.

    Something in the way is read on its machine, with each package's own
    file there: a plain file is shown as a diff against the package's file,
    anything else in words. The other fixes change links only, which the
    finding's facts already say.
    """
    stow = config.stow
    if stow is None:
        raise Refused("the config has no [stow] now")
    kinds = [f.kind for f in finding.fixes]
    facts = finding.facts if isinstance(finding.facts, dict) else {}
    if kinds[0] in _IN_THE_WAY:
        at, packages = _in_the_way(finding, stow)
        return diffs.Plan(
            {finding.machine: (_DIFF.read_text(), {
                "FD_DIR": stow.dir, "FD_AT": at, "FD_PACKAGES": packages,
                "FD_MAX": str(diffs.READ_MAX)})},
            functools.partial(_show_in_the_way, finding, stow, at, packages, kinds),
        )

    def said(lines: Sequence[str]) -> diffs.Diff:
        return diffs.Diff(tuple(diffs.safe(line) for line in lines))

    if kinds == ["stow.remove-stale-link"]:
        text = [f"stow.remove-stale-link removes the link {finding.subject}, "
                f"to {facts.get('target')}; no file's content changes"]
    elif kinds == ["stow.link"]:
        text = [f"stow.link links these into {stow.dir}/{finding.subject}; no file's "
                "content changes:", *(f"    ~/{p}" for p in facts.get("missing", []))]
    elif kinds == ["stow.unlink"]:
        text = [f"stow.unlink removes these links into {stow.dir}/{finding.subject}; "
                "no file's content changes:", *(f"    ~/{p}" for p in facts.get("linked", []))]
    else:
        raise Refused(f"there is no diff for {', '.join(kinds)}")
    return diffs.Plan({}, lambda _: said(text))


def _show_in_the_way(finding: Finding, stow: Stow, at: str, packages: Sequence[str],
                     kinds: Sequence[str], lines: Mapping[str, Sequence[str]]) -> diffs.Diff:
    got = diffs.sides(lines[finding.machine])
    home = got.get("home")
    state = finding.facts["state"]
    want = "file:" + str(finding.facts.get("sha256", "")).removeprefix("sha256:")
    if home is None or home.kind != state or state == "file" and home.lost != want:
        raise diffs.Unavailable(f"~/{at} on {finding.machine} is no longer what the "
                                "check found; check again first")
    owns = [got.get(f"package:{p}") for p in packages]
    if None in owns:
        raise diffs.Unavailable("the read did not read right")

    here = f"~/{at} on {finding.machine}"
    text = []
    guard = {"FD_LOST": home.lost, "FD_PKG_LOST": ""}
    after = {}
    if len(packages) == 1:
        [own] = owns
        theirs = f"{stow.dir}/{packages[0]}/{at} on {finding.machine}"
        guard["FD_PKG_LOST"] = own.lost
        text += diffs.compare(home, own, here, theirs)
        after["stow.adopt"] = functools.partial(_adopted, home, own, theirs)
    else:
        text.append(f"{here}: {diffs.describe(home)[0]}")
        text += diffs.describe(home)[1:]
    lines_ = len(packages) == 1 and diffs.is_text(home) and diffs.is_text(owns[0])
    if "stow.replace" in kinds:
        gone = "the lines marked - go with it" if lines_ else (
            "a link loses no data" if home.kind == "link" else "all it holds goes with it")
        text.append(f"stow.replace deletes ~/{at}, and links {', '.join(packages)} in "
                    f"its place: {gone}")
    if "stow.adopt" in kinds:
        gone = "the lines marked + go" if lines_ else "the package's file is overwritten"
        text.append(f"stow.adopt moves ~/{at} over {packages[0]}'s file in {stow.dir}, "
                    f"and links it: {gone}")
    return diffs.Diff(tuple(text), guard, after)


def _adopted(home: diffs.Side, own: diffs.Side, theirs: str,
             said: Sequence[str]) -> str | None:
    """The change stow.adopt made to the dotfiles, from what the fix printed."""
    for line in said:
        row = fields(line)
        if row[0] != "adopted":
            continue
        if row[1:] != [home.lost]:
            return (f"changed {theirs}, but it does not hold what was shown "
                    "now; look at it there")
        return "\n".join([f"changed {theirs}, in the dotfiles:",
                          *diffs.compare(own, home, f"{theirs}, before", f"{theirs}, now")])
    return None
