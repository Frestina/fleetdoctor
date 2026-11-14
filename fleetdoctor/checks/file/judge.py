"""The config files judge: collect.sh's facts and one [[file]] rule to findings.

The rule's `machines` are where the file is expected; the check runs on no
other machine, so a copy elsewhere is never reported. Existence is judged
first, then content, and content only among the machines that have the file
and only with `same = true`. Content is the sha256, links followed, so a link
and a plain file with the same bytes agree on content; that they are not the
same kind of file is a finding of its own, with no fix.

A path that belongs to a stow package on a machine is the stow check's there,
whatever state it is in: this judge reports no state for it on that machine.
The stow check does not compare content, though. Where the path is that
package's own file (stowed, or in a folded directory), its content counts in
the comparison, so a stale copy on a machine whose stow dir lacks the file is
not compared with nothing, and such a machine outside the reference gets the
finding, with no fix: a copy would write into the dotfiles. When that file
cannot be read, the machine is unknown, as with a plain file. A plain file or
another link in stow's way does not count: stray copies must not outvote the
right file. Whether a link or a plain file is compared only among the
machines stow does not own. On a machine an `only` rule leaves a package
off, the package holds the path only where the path is its own file, which
the stow check reports; anything else there is judged as on any other machine.

Findings, all with the rule's path as subject:
- missing: file.copy (normal) from the source, or no fix when no machine has
  the file, the machines that have it do not agree, or `same = false`
- a link to nothing: no fix
- content differs from the reference group: file.copy over it (destructive)
  where it is a plain file stow does not own, else no fix
- no reference group: one finding across machines listing the groups, stowed
  ones too, with no fix
- a plain file where the others have a link, or the other way: no fix

A machine whose file cannot be read, or is not a file, is unknown, and could
hold anything. The others are compared as before only when the largest group
stays the largest whatever the unknown machines hold (findings.could_change);
otherwise every machine with the file is unknown too, and a machine without
it gets its finding with no fix. Three machines with one unreadable still
compare; two do not. Whether a link or a plain file is a comparison of its
own, among the machines whose content agrees, and an unreadable copy stow
does not own could join it: the same rule applies there.

A machine whose facts do not read is unknown, and with `same = true` so is
every machine with the file, which cannot be compared with it, as in the repo
check: two machines agreeing is not clean while a third's file is not known.
A machine without the file still gets its finding, with no fix, since which
copy is right is not known.

The source of a copy is the main machine when it is in the reference group,
else the group's first machine in config order.

Facts come from the checked machine and are not trusted. Facts that do not
read as collect.sh writes them make that machine unknown, never clean.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from fleetdoctor.checks import (
    SHA256,
    fields,
    finding,
    home_path,
    known,
    one_line,
    shown,
)
from fleetdoctor.checks.stow import judge as stow_judge
from fleetdoctor.config import File, Stow
from fleetdoctor.findings import (
    ACROSS,
    Comparison,
    Finding,
    Fix,
    Group,
    Judgement,
    could_change,
    group,
)

CHECK = "file"
_SIZE = re.compile(r"0|[1-9][0-9]{0,18}")
_KINDS = ("missing", "file", "link", "dir", "other")
_RESOLVES = ("missing", "file", "dir", "other")
_WHAT = {"file": "a plain file", "dir": "a directory", "other": "a special file"}


@dataclass
class _Facts:
    kind: str
    target: str | None = None    # for a link, ~/... when inside $HOME
    resolves: str | None = None  # what the path is, links followed
    content: dict | None = None  # {"sha256", "size"}
    unreadable: str | None = None
    stow: str | None = None      # the path relative to $HOME, for the stow lines
    packages: dict[str, list[str] | None] = field(default_factory=dict)  # to local ignore
    linked: set[str] = field(default_factory=set)  # packages whose file the path is
    global_ignore: list[str] | None = None


def judge(rule: File, stow: Stow | None, main: str | None,
          facts: Mapping[str, Sequence[str]]) -> Judgement:
    """main is the main machine's name in the config, the preferred source."""
    verdict = Judgement()
    have: dict[str, _Facts] = {}  # machines with the file, in config order
    missing: list[str] = []
    stows: set[str] = set()  # machines where the stow check judges the path
    unread: list[str] = []  # machines whose facts do not read
    unsure: dict[str, str] = {}  # machines whose content is not known, to why
    copies: list[str] = []  # of those, unreadable files stow does not own
    for machine, lines in facts.items():
        try:
            f = _parse(lines)
        except ValueError as e:
            verdict.unknown[machine] = f"unreadable facts: {e}"
            unread.append(machine)
            continue
        owners = _owners(stow, machine, f)
        if owners:
            stows.add(machine)
            if f.linked & owners and f.resolves == "file":
                # The package's own file counts, so one nobody could read is
                # unknown: left out, it would let the others read clean.
                if f.content is not None:
                    have[machine] = f
                elif rule.same:
                    verdict.unknown[machine] = f"cannot read {rule.path}: {f.unreadable}"
                    unsure[machine] = f"cannot read {rule.path} there"
            continue
        if f.kind == "missing":
            missing.append(machine)
        elif f.resolves == "missing":
            verdict.findings.append(finding(
                CHECK, machine, rule.path,
                f"{rule.path} is a link to {f.target}, which is not there",
                {"state": "dangling", "target": f.target},
            ))
        elif f.resolves != "file":
            verdict.unknown[machine] = f"{rule.path} is {_WHAT[f.resolves]}, not a file"
            unsure[machine] = f"{rule.path} is {_WHAT[f.resolves]} there, not a file"
        elif f.unreadable is not None and rule.same:
            verdict.unknown[machine] = f"cannot read {rule.path}: {f.unreadable}"
            unsure[machine] = f"cannot read {rule.path} there"
            copies.append(machine)
        else:
            have[machine] = f

    if not rule.same:
        for machine in missing:
            verdict.findings.append(finding(
                CHECK, machine, rule.path, f"{rule.path} is missing here",
                {"state": "missing"},
            ))
        return verdict

    if unread:
        # Its file may differ from all of theirs: not known is not clean (rule 1).
        for machine in have:
            for other in unread:
                verdict.add(Judgement(unknown={
                    machine: f"cannot compare with {other}: its facts do not read"}))
        for machine in missing:
            verdict.findings.append(finding(
                CHECK, machine, rule.path,
                f"{rule.path} is missing here, and which copy is right is not known "
                f"while the facts of {', '.join(unread)} do not read",
                {"state": "missing"},
            ))
        return verdict

    c = group({m: f.content for m, f in have.items()})
    if could_change(c, len(unsure)):
        # The unknown copies could make another group the largest, or none.
        for machine in have:
            for other, why in unsure.items():
                verdict.add(Judgement(unknown={machine: f"cannot compare with {other}: {why}"}))
        for machine in missing:
            verdict.findings.append(finding(
                CHECK, machine, rule.path,
                f"{rule.path} is missing here, and which copy is right is not known "
                f"without the content on {', '.join(unsure)}",
                {"state": "missing"},
            ))
        return verdict
    ref = c.reference
    source = None
    if ref is not None:
        source = main if main in ref.machines else ref.machines[0]
    for machine in missing:
        verdict.findings.append(_missing(rule.path, machine, have, ref, source))
    if c.split:
        listed = "; ".join(f"{', '.join(g.machines)}: {_content(g.value)}"
                           for g in c.groups)
        verdict.findings.append(finding(
            CHECK, ACROSS, rule.path,
            f"{rule.path} differs with no majority ({listed})",
            {"groups": [{"machines": list(g.machines), **g.value} for g in c.groups]},
            machines=tuple(m for g in c.groups for m in g.machines),
        ))
        return verdict
    if ref is None:
        return verdict

    for machine, content in c.outside:
        verdict.findings.append(finding(
            CHECK, machine, rule.path,
            f"{rule.path} differs here ({_content(content)}) from "
            f"{', '.join(ref.machines)} ({_content(ref.value)})",
            {**content, "reference": ref.value["sha256"], "source": source},
            # Over a plain file only: through a link it would change a file
            # elsewhere, and in place of one the path's kind would change. Inside
            # a folded directory the path is no link, but it is in the dotfiles.
            fix=Fix("file.copy", "destructive",
                    f"copy {rule.path} from {source} over the one here")
            if have[machine].kind == "file" and machine not in stows else None,
        ))
    agree = {m: have[m] for m in ref.machines if m not in stows}
    kinds = group({m: f.kind for m, f in agree.items()})
    if could_change(kinds, len(copies)):
        # An unreadable copy could hold the same content, and so join the
        # links and plain files compared here.
        for machine in agree:
            for other in copies:
                verdict.add(Judgement(unknown={
                    machine: f"cannot compare with {other}: {unsure[other]}"}))
        return verdict
    verdict.findings.extend(_kinds(rule.path, agree, kinds))
    return verdict


def _missing(path: str, machine: str, have: Mapping[str, _Facts],
             ref: Group | None, source: str | None) -> Finding:
    if ref is not None:
        return finding(
            CHECK, machine, path, f"{path} is missing here; {', '.join(ref.machines)} "
            f"{'has' if len(ref.machines) == 1 else 'have'} it",
            {"state": "missing", "reference": ref.value["sha256"], "source": source},
            fix=Fix("file.copy", "normal", f"copy {path} from {source}"),
        )
    if have:
        return finding(
            CHECK, machine, path, f"{path} is missing here, and the machines that have "
            "it do not agree on its content", {"state": "missing"},
        )
    return finding(
        CHECK, machine, path, f"{path} is missing here and on every machine that "
        "should have it", {"state": "missing"},
    )


def _kinds(path: str, agree: Mapping[str, _Facts], c: Comparison) -> list[Finding]:
    """Links and plain files among machines whose content agrees, grouped
    by kind in c."""
    if not c.groups:
        return []
    if c.split:
        listed = "; ".join(f"{', '.join(g.machines)}: {_kind(agree[g.machines[0]])}"
                           for g in c.groups)
        return [finding(
            CHECK, ACROSS, path,
            f"{path} has the same content everywhere but is not the same kind of "
            f"file ({listed})",
            {"groups": [{"machines": list(g.machines), "kind": g.value} for g in c.groups]},
            machines=tuple(m for g in c.groups for m in g.machines),
        )]
    ref = c.reference
    what = "a link" if ref.value == "link" else _WHAT["file"]
    return [
        finding(
            CHECK, machine, path,
            f"{path} is {_kind(agree[machine])} here and {what} on "
            f"{', '.join(ref.machines)}",
            {"kind": kind, "target": agree[machine].target, "reference": ref.value},
        )
        for machine, kind in c.outside
    ]


def _owners(stow: Stow | None, machine: str, f: _Facts) -> set[str]:
    """The packages the stow check judges on this machine that hold the path.

    A package `only` keeps off the machine holds it only where the path leads
    to the package's own entry: the stow check reports nothing else there.
    """
    if stow is None:
        return set()
    return {
        name for name, local in f.packages.items()
        if (stow.packages == "all" or name in stow.packages)
        and (name not in stow.only or machine in stow.only[name] or name in f.linked)
        and not stow_judge.ignorer(local, f.global_ignore)(f.stow)
    }


def _kind(f: _Facts) -> str:
    return f"a link to {f.target}" if f.kind == "link" else _WHAT["file"]


def _content(content: dict) -> str:
    return f"{content['size']} bytes, sha256 {content['sha256'][:12]}"


def _parse(lines: Sequence[str]) -> _Facts:
    rows = [fields(line) for line in lines]
    if not rows or rows[0][0] != "path" or len(rows[0]) != 3:
        raise ValueError("does not start with the path")
    if rows[0][1] not in _KINDS:
        raise ValueError(f"path kind {rows[0][1]!r}")
    f = _Facts(kind=rows[0][1])
    if f.kind != "link":
        f.resolves = f.kind

    for row in rows[1:]:
        kind, values = row[0], row[1:]
        if kind == "link" and len(values) == 2 and f.kind == "link" and f.resolves is None:
            f.target = one_line(values[0])
            if values[1] not in _RESOLVES:
                raise ValueError(f"link resolves to {values[1]!r}")
            f.resolves = values[1]
        elif kind == "content" and len(values) == 2 and f.content is None:
            sha, size = values
            if not SHA256.fullmatch(sha) or not _SIZE.fullmatch(size):
                raise ValueError(f"content {sha!r} {size!r}")
            f.content = {"sha256": sha, "size": int(size)}
        elif kind == "unreadable" and len(values) == 1 and f.unreadable is None:
            f.unreadable = shown(values[0]) or "could not read it"
        elif kind == "stow" and len(values) == 1 and f.stow is None:
            f.stow = home_path(values[0])
        elif kind == "global-ignore" and not values and f.global_ignore is None:
            f.global_ignore = []
        elif kind == "global-ignore-line" and len(values) == 1:
            known(f.global_ignore, "~/.stow-global-ignore").append(values[0])
        elif kind == "package" and len(values) == 2:
            if f.stow is None:
                raise ValueError("a package before the stow line")
            name, linked = one_line(values[0]), values[1]
            if not name or "/" in name or name in f.packages:
                raise ValueError(f"package name {name!r}")
            if linked not in ("linked", "not-linked"):
                raise ValueError(f"package {name!r} {one_line(linked)!r}")
            f.packages[name] = None
            if linked == "linked":
                f.linked.add(name)
        elif kind == "local-ignore" and len(values) == 1:
            if f.packages.get(_package(f, values[0])) is not None:
                raise ValueError(f"{values[0]}/.stow-local-ignore twice")
            f.packages[values[0]] = []
        elif kind == "local-ignore-line" and len(values) == 2:
            known(f.packages[_package(f, values[0])],
                   f"{values[0]}/.stow-local-ignore").append(values[1])
        else:
            raise ValueError(f"line {one_line(kind)!r} with {len(values)} fields")

    if f.resolves is None:
        raise ValueError("a link without its target")
    if f.resolves == "file" and (f.content is None) == (f.unreadable is None):
        raise ValueError("a file without its content, or with two")
    if f.resolves != "file" and (f.content is not None or f.unreadable is not None):
        raise ValueError(f"content for {f.resolves}")
    return f


def _package(f: _Facts, name: str) -> str:
    if name not in f.packages:
        raise ValueError(f"package {name!r} before its package line")
    return name

