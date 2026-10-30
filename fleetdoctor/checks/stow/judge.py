"""The stow links judge: collect.sh's facts and the config's [stow] to findings.

Each machine is judged on its own stow dir. Which packages it should have
comes from `packages` and `only`; which of a package's files stow would link
comes from stow's ignore lists, applied here as GNU Stow 2.4 applies them.

Findings, by subject:
- a package: not stowed or partly stowed (stow.link), stowed where `only`
  excludes the machine (stow.unlink), or expected and not in the stow dir
- a path, ~/...: something in the way of a stow link (stow.replace, and
  stow.adopt for a plain file where one package has its own file), or a
  stale link into the stow dir
  (stow.remove-stale-link). A plain file in the way carries its sha256 in
  the facts, so its fingerprint changes when it is edited.
- the stow dir itself, when it is missing on the machine

The fixes run stow --no-folding, which refuses a whole package over one
absolute link it would have to link. So a package with such a file not yet
linked gets no fix that links, and its findings name the file.

Facts come from the checked machine and are not trusted. Facts that do not
read as collect.sh writes them make that machine unknown, never clean.
"""

import functools
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from fleetdoctor.checks import CONTROL, fields, shown
from fleetdoctor.config import Stow
from fleetdoctor.findings import Finding, Fix, Judgement

CHECK = "stow"

# GNU Stow's built-in ignore list (2.4), used for a package without a
# .stow-local-ignore on a machine without ~/.stow-global-ignore.
DEFAULT_IGNORE = r"""
RCS
.+,v

CVS
\.\#.+       # CVS conflict files / emacs lock files
\.cvsignore

\.svn
_darcs
\.hg

\.git
\.gitignore
\.gitmodules

.+~          # emacs backup files
\#.*\#       # emacs autosave files

^/README.*
^/LICENSE.*
^/COPYING
""".splitlines()

_SHA256 = re.compile(r"[0-9a-f]{64}")
# What collect.sh may say is at a package file's path.
_IN_THE_WAY = ("file", "dir", "link", "other", "other-package")
_STATES = ("linked", "missing", *_IN_THE_WAY)
_WHAT = {
    "file": "a plain file",
    "dir": "a directory",
    "other": "a special file",
}


@dataclass(frozen=True)
class _File:
    path: str    # relative to the package, and to $HOME
    state: str
    at: str      # where the state was found: path, or a parent directory
    target: str  # for link and other-package


@dataclass
class _Package:
    files: list[_File] = field(default_factory=list)
    ignore: list[str] | None = None  # its .stow-local-ignore, when it has one
    absolute: set[str] = field(default_factory=set)  # files that are absolute links


@dataclass
class _Facts:
    dir: str
    packages: dict[str, _Package] = field(default_factory=dict)
    global_ignore: list[str] | None = None
    stale: dict[str, str] = field(default_factory=dict)  # path to link target
    content: dict[str, str] = field(default_factory=dict)  # plain file to sha256


def judge(stow: Stow, facts: Mapping[str, Sequence[str]]) -> Judgement:
    verdict = Judgement()
    for machine, lines in facts.items():
        try:
            verdict.findings.extend(_machine(stow, machine, _parse(lines)))
        except ValueError as e:
            verdict.unknown[machine] = f"unreadable facts: {e}"
    return verdict


def _machine(stow: Stow, machine: str, facts: _Facts) -> list[Finding]:
    if facts.dir != "ok":
        return [_finding(machine, stow.dir, f"{stow.dir} is {facts.dir} here",
                         {"dir": facts.dir})]

    names = (sorted(facts.packages.keys() | stow.only.keys())
             if stow.packages == "all" else stow.packages)
    findings = []
    in_the_way: dict[str, dict] = {}
    for name in names:
        expected = machine in stow.only[name] if name in stow.only else True
        package = facts.packages.get(name)
        if package is None:
            if expected:
                findings.append(_finding(
                    machine, name, f"{name} is not in {stow.dir} here",
                    {"package": name, "in_dir": False},
                ))
            continue

        ignored = ignorer(package.ignore, facts.global_ignore)
        files = [f for f in package.files if not ignored(f.path)]
        linked = sorted(f.path for f in files if f.state == "linked")
        # A stale link in the way is stow's own: stow removes it and links.
        missing = {f.path for f in files if f.state == "missing"
                   or f.state == "link" and f.at in facts.stale}
        if not expected:
            if linked:
                findings.append(_unlink(stow, machine, name, linked))
            continue
        refused = sorted(f.path for f in files
                         if f.path in package.absolute and f.state != "linked")
        if missing:
            findings.append(_link(machine, name, linked, sorted(missing), len(files),
                                  refused))
        for f in files:
            if f.state in _IN_THE_WAY and f.path not in missing:
                way = in_the_way.setdefault(
                    f.at, {"packages": [], "state": f.state, "target": f.target})
                if f.state == "file":
                    # Its content, so a "leave it" rule as it stands notices an edit.
                    way["sha256"] = "sha256:" + facts.content[f.at]
                if name not in way["packages"]:
                    way["packages"].append(name)
                # The package's own file is there, not a directory of it.
                way["own"] = way.get("own", False) or f.path == f.at
                if refused:
                    way["absolute"] = sorted({*way.get("absolute", ()), *refused})

    for at, way in sorted(in_the_way.items()):
        findings.append(_in_the_way(stow, machine, at, way))
    for path, target in sorted(facts.stale.items()):
        findings.append(_finding(
            machine, f"~/{path}",
            f"~/{path} is a stale link: {target} no longer exists",
            {"target": target},
            fix=Fix("stow.remove-stale-link", "normal", "remove the link"),
        ))
    return findings


def _link(machine: str, name: str, linked: list[str], missing: list[str],
          total: int, absolute: list[str]) -> Finding:
    if linked:
        summary = (f"{name} is partly stowed here: {len(missing)} of {total} "
                   "files not linked")
    else:
        summary = f"{name} is not stowed here"
    facts = {"package": name, "linked": linked, "missing": missing}
    if absolute:
        return _finding(machine, name, summary + _refused(absolute),
                        {**facts, "absolute": absolute})
    return _finding(
        machine, name, summary, facts,
        fix=Fix("stow.link", "normal", f"link {name}'s files"),
    )


def _unlink(stow: Stow, machine: str, name: str, linked: list[str]) -> Finding:
    only = stow.only[name]
    should = f"only {', '.join(only)} should have it" if only else "no machine should have it"
    return _finding(
        machine, name, f"{name} is stowed here but {should}",
        {"package": name, "linked": linked},
        fix=Fix("stow.unlink", "normal", f"remove {name}'s links"),
    )


def _in_the_way(stow: Stow, machine: str, at: str, way: dict) -> Finding:
    packages = ", ".join(way["packages"])
    state, target = way["state"], way["target"]
    facts = {k: way[k] for k in ("packages", "state", "target", "sha256", "absolute")
             if k in way}
    if state == "other-package":
        # Two packages want the same path; which one should have it is the
        # user's call.
        return _finding(
            machine, f"~/{at}",
            f"~/{at} is another package's file ({target}) where {packages}'s "
            "stow link should be", facts,
        )
    what = f"a link to {target}" if state == "link" else _WHAT[state]
    summary = f"~/{at} is {what} where {packages}'s stow link should be"
    if "absolute" in way:
        return _finding(machine, f"~/{at}", summary + _refused(way["absolute"]), facts)
    replace = Fix("stow.replace", "destructive",
                  f"delete ~/{at} and link {packages} in its place")
    adopt = Fix("stow.adopt", "destructive",
                f"move ~/{at} into {packages} in {stow.dir}, over the copy there, "
                "and link it")
    return _finding(
        machine, f"~/{at}", summary, facts,
        fix=replace,
        alternatives=(adopt,) if state == "file" and len(way["packages"]) == 1
        and way["own"] else (),
    )


def _refused(absolute: list[str]) -> str:
    """Why a finding has no fix that links, for the end of its summary."""
    what = "is an absolute link" if len(absolute) == 1 else "are absolute links"
    return f", and stow will not link it: {', '.join(absolute)} {what}"


def _finding(machine: str, subject: str, summary: str, facts, **fix) -> Finding:
    """A finding whose summary holds no control characters (checks.shown)."""
    return Finding(CHECK, machine, subject, shown(summary), facts, **fix)


def _parse(lines: Sequence[str]) -> _Facts:
    rows = [fields(line) for line in lines]
    if not rows or rows[0][0] != "dir" or len(rows[0]) != 3:
        raise ValueError("does not start with the stow dir")
    facts = _Facts(dir=rows[0][1])
    if facts.dir not in ("ok", "missing", "not a directory"):
        raise ValueError(f"stow dir state {facts.dir!r}")

    for row in rows[1:]:
        kind, values = row[0], row[1:]
        if kind == "global-ignore" and not values:
            facts.global_ignore = []
        elif kind == "global-ignore-line" and len(values) == 1:
            _known(facts.global_ignore, "~/.stow-global-ignore").append(values[0])
        elif kind == "package" and len(values) == 1:
            facts.packages[_name(values[0])] = _Package()
        elif kind == "local-ignore" and len(values) == 1:
            _package(facts, values[0]).ignore = []
        elif kind == "local-ignore-line" and len(values) == 2:
            package = _package(facts, values[0])
            _known(package.ignore, f"{values[0]}/.stow-local-ignore").append(values[1])
        elif kind == "absolute" and len(values) == 2:
            _package(facts, values[0]).absolute.add(_path(values[1]))
        elif kind == "file" and len(values) == 5:
            name, path, state, at, target = values
            if state not in _STATES:
                raise ValueError(f"file state {state!r}")
            _path(path)
            if at != path and not path.startswith(_path(at) + "/"):
                raise ValueError(f"{at!r} is not on the way to {path!r}")
            if state == "file" and at not in facts.content:
                raise ValueError(f"plain file {at!r} without its content")
            _package(facts, name).files.append(_File(path, state, at, target))
        elif kind == "stale" and len(values) == 2:
            facts.stale[_path(values[0])] = values[1]
        elif kind == "content" and len(values) == 2:
            if not _SHA256.fullmatch(values[1]):
                raise ValueError(f"sha256 {values[1]!r}")
            facts.content[_path(values[0])] = values[1]
        else:
            raise ValueError(f"line {_line(kind)!r} with {len(values)} fields")
    return facts


def _known(lines: list[str] | None, what: str) -> list[str]:
    if lines is None:
        raise ValueError(f"a line of {what} before it")
    return lines


def _package(facts: _Facts, name: str) -> _Package:
    if name not in facts.packages:
        raise ValueError(f"package {name!r} before its package line")
    return facts.packages[name]


def _line(text: str) -> str:
    if CONTROL.search(text):
        raise ValueError(f"{text!r} holds a control character")
    return text


def _name(name: str) -> str:
    if not name or "/" in _line(name):
        raise ValueError(f"package name {name!r}")
    return name


def _path(path: str) -> str:
    """A path relative to $HOME, without . or .. parts."""
    parts = _line(path).split("/")
    if not path or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"path {path!r}")
    return path


def ignorer(local: Sequence[str] | None,
            global_: Sequence[str] | None) -> Callable[[str], bool]:
    """Whether stow would skip a path in a package, as stow picks the list.

    local is the package's .stow-local-ignore and global_ the machine's
    ~/.stow-global-ignore, None where there is none: the first there is
    applies, else stow's built-in list.
    """
    lines = local if local is not None else global_ if global_ is not None else DEFAULT_IGNORE
    return _ignorer(tuple(lines))


@functools.lru_cache(maxsize=64)
def _ignorer(lines: tuple[str, ...]) -> Callable[[str], bool]:
    """Whether stow would skip a path, from one ignore list.

    As stow reads the list: comments and blank lines dropped, \\# for #, and
    the list's own .stow-local-ignore always ignored. A pattern holding / is
    matched against the path from the package's top, others against each
    name in it, whole.
    """
    patterns = {}
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"\s+#.+", "", line, count=1).replace("\\#", "#")
        patterns[line] = None
    patterns[r"^/\.stow\-local\-ignore$"] = None
    names = [p for p in patterns if "/" not in p]
    paths = [p for p in patterns if "/" in p]
    try:
        name_re = re.compile(f"^({'|'.join(names)})$") if names else None
        path_re = re.compile(f"(^|/)({'|'.join(paths)})(/|$)") if paths else None
    except re.error as e:
        raise ValueError(f"stow ignore pattern: {e}") from None

    def ignored(path: str) -> bool:
        parts = path.split("/")
        # stow skips an ignored directory with all it holds.
        for i in range(1, len(parts) + 1):
            if path_re and path_re.search("/" + "/".join(parts[:i])):
                return True
            if name_re and name_re.search(parts[i - 1]):
                return True
        return False
    return ignored
