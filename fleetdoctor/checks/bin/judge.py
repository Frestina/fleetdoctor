"""The dangling commands judge: collect.sh's facts to findings.

Each machine is judged on its own, with no comparison: every machine having
the same dangling link does not make it right. One finding per link directly
in ~/.local/bin that leads to nothing, subject ~/.local/bin/<name>, with
bin.remove-dangling-link, unless it is the dotfiles': ~/.local/bin resolves
into the stow dir, or the link's first step into the stow dir finds a link
there (a stow link to a package's own file that is a link to nothing), so
removing it would unstow that file.
Its facts are what the link points at, so its fingerprint is that.

A link is reported once: one whose name is the `command` of a tool rule that
runs on the machine is the tool check's, and one the stow check reports as a
stale link is the stow check's.

A name may hold any character but / and NUL. The subject writes a backslash
\\\\ and a control character \\xNN, so it is one line, and two names never
share it; name() reads it back for the fix.

Facts come from the checked machine and are not trusted. Facts that do not
read as collect.sh writes them make that machine unknown, never clean, and
so does a link it could not follow.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from fleetdoctor.checks import CONTROL, fields, shown
from fleetdoctor.config import Tool
from fleetdoctor.findings import Finding, Fix, Judgement

CHECK = "bin"
KIND = "bin.remove-dangling-link"
DIR = "~/.local/bin"
_BIN = ("there", "missing", "other")
_STATES = ("resolves", "nothing", "unseen")
_WRITTEN = re.compile(r"\\(\\|x[0-9a-f]{2})")


@dataclass(frozen=True)
class _Link:
    name: str
    target: str
    state: str
    stow: str  # "stale": the stow check's stale link; "dotfiles": stowed
    why: str


def judge(tools: Sequence[Tool], stow_dir: str | None,
          facts: Mapping[str, Sequence[str]]) -> Judgement:
    verdict = Judgement()
    for machine, lines in facts.items():
        try:
            inside, links = _parse(lines)
        except ValueError as e:
            verdict.unknown[machine] = f"unreadable facts: {e}"
            continue
        commands = {t.command for t in tools if t.command
                    and (t.machines is None or machine in t.machines)}
        unseen = []
        for link in links:
            if link.state == "unseen":
                unseen.append(link)
            elif link.state == "nothing" and link.name not in commands \
                    and link.stow != "stale":
                verdict.findings.append(_finding(machine, link, inside, stow_dir))
        if unseen:
            more = f", and {len(unseen) - 1} more" if len(unseen) > 1 else ""
            verdict.unknown[machine] = shown(
                f"cannot look at where {subject(unseen[0].name)} leads: "
                f"{unseen[0].why or 'stat failed'}{more}")
    return verdict


def _finding(machine: str, link: _Link, inside: bool, stow_dir: str | None) -> Finding:
    at = subject(link.name)
    summary = f"{at} leads to nothing: it points at {link.target}"
    if inside:
        return Finding(CHECK, machine, at,
                       shown(f"{summary}, and {DIR} is in {stow_dir}, so it is "
                             "the dotfiles' to remove"),
                       {"target": link.target})
    if link.stow == "dotfiles":
        return Finding(CHECK, machine, at,
                       shown(f"{summary}, through a link in {stow_dir}, so it is "
                             "the dotfiles' to remove"),
                       {"target": link.target})
    return Finding(CHECK, machine, at, shown(summary), {"target": link.target},
                   fix=Fix(KIND, "normal", "remove the link"))


def subject(name: str) -> str:
    """~/.local/bin/<name>, a backslash written \\\\ and a control character \\xNN."""
    written = name.replace("\\", "\\\\")
    return f"{DIR}/" + CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}", written)


def name(subject_: str) -> str:
    """The name subject() wrote, or ValueError when it is not one it writes."""
    if not subject_.startswith(f"{DIR}/"):
        raise ValueError(f"{shown(subject_)} is not in {DIR}")
    written = subject_[len(DIR) + 1:]
    raw = _WRITTEN.sub(lambda m: "\\" if m[1] == "\\" else chr(int(m[1][1:], 16)),
                       written)
    if subject(raw) != subject_ or not _plain(raw):
        raise ValueError(f"{shown(subject_)} is not a name directly in {DIR}")
    return raw


def _plain(name_: str) -> bool:
    return bool(name_) and "/" not in name_ and "\0" not in name_ \
        and name_ not in (".", "..")


def _parse(lines: Sequence[str]) -> tuple[bool, list[_Link]]:
    rows = [fields(line) for line in lines]
    if not rows or rows[0][0] != "bin" or len(rows[0]) != 3:
        raise ValueError(f"does not start with {DIR}")
    state, inside = rows[0][1:]
    if state not in _BIN or inside not in ("", "stow"):
        raise ValueError(f"{DIR} line {rows[0][1:]!r}")
    links = []
    for row in rows[1:]:
        if state != "there" or row[0] != "link" or len(row) != 6:
            raise ValueError(f"line {shown(row[0])!r} with {len(row) - 1} fields")
        name_, target, link_state, stow, why = row[1:]
        if not _plain(name_):
            raise ValueError(f"link name {shown(name_)!r}")
        if link_state not in _STATES or stow not in ("", "stale", "dotfiles") \
                or stow and link_state != "nothing":
            raise ValueError(f"link state {link_state!r} {stow!r}")
        links.append(_Link(name_, target, link_state, stow, why))
    return inside == "stow", links
