"""Built-in checks, and the Check every check is described by.

Each built-in check has its own directory here, with its bash collector
(collect.sh) and its Python judge (judge.py) side by side.
"""

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from fleetdoctor.config import Config, Machine
from fleetdoctor.findings import Finding

CHECK_TIMEOUT = 20  # seconds, for one collector

# Collector variables start with FD_, so they cannot replace PATH, HOME or IFS.
_VARIABLE = re.compile(r"FD_[A-Z0-9_]+")
# Check ids hold paths from the config, so they refuse what the config does:
# C0 and DEL. Text from machines is held to CONTROL.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# C0, DEL and C1, as show.plain() strips them.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_ESCAPE = re.compile(r"\\(.?)", re.DOTALL)
_UNESCAPE = {"\\": "\\", "t": "\t", "n": "\n"}
# A git commit, sha1 or sha256, and a sha256 of content.
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
SHA256 = re.compile(r"[0-9a-f]{64}")


def fields(line: str) -> list[str]:
    """One line of facts as fd_put (sh/helpers.sh) writes it, split and unescaped.

    Raises ValueError on an escape fd_put does not write.
    """
    def unescape(m: re.Match) -> str:
        if m[1] not in _UNESCAPE:
            raise ValueError(f"escape \\{m[1]} in {line!r}")
        return _UNESCAPE[m[1]]
    return [_ESCAPE.sub(unescape, field) for field in line.split("\t")]


def shown(text: str) -> str:
    """Text from a machine, for a summary: control characters written \\xNN,
    format characters as formats() writes them.

    Summaries quote what machines report and reach notifications as well as
    the terminal. Facts keep the text as it was.
    """
    return formats(CONTROL.sub(lambda m: f"\\x{ord(m[0]):02x}", text))


# Every format character (category Cf) is at U+00AD or above.
_MAYBE_FORMAT = re.compile("[\u00ad-\U0010ffff]")


def formats(text: str) -> str:
    """text with Unicode format characters (category Cf: bidi overrides and
    isolates, zero-width ones) written \\u{NNNN}, since they can reorder
    or hide what is shown around them."""
    def one(m: re.Match) -> str:
        c = m[0]
        return f"\\u{{{ord(c):04x}}}" if unicodedata.category(c) == "Cf" else c
    return _MAYBE_FORMAT.sub(one, text)


def finding(check: str, machine: str, subject: str, summary: str, facts, **kw) -> Finding:
    """A finding whose summary holds no control characters (shown)."""
    return Finding(check, machine, subject, shown(summary), facts, **kw)


def one_line(text: str) -> str:
    """text from a fact, or ValueError when it holds a control character."""
    if CONTROL.search(text):
        raise ValueError(f"{text!r} holds a control character")
    return text


def home_path(path: str) -> str:
    """A path relative to $HOME, without . or .. parts, or ValueError."""
    parts = one_line(path).split("/")
    if not path or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"path {path!r}")
    return path


def known(lines: list[str] | None, what: str) -> list[str]:
    """lines, or ValueError for a line of what before the line that starts it."""
    if lines is None:
        raise ValueError(f"a line of {what} before it")
    return lines


@dataclass(frozen=True)
class Check:
    """One check: a collector that runs on a checked machine, and its judge.

    id: names the check in frames, unknowns and finding ids, such as "stow" or
        "repo:~/dotfiles".
    collector: bash that prints facts on the checked machine. It must print at
        least one line: printing nothing reads unknown. It may call fd_need.
    variables: what the collector needs from the config, set as shell-quoted
        bash variables before it runs. A tuple becomes a bash array.
    machines: the machine names it applies to; None means every machine.
    judge: turns facts from all machines into findings. It is called with
        machine name to that machine's facts, for each machine the check
        applies to and has facts from, and returns a findings.Judgement. It
        may use findings.compare() to compare machines.
    """

    id: str
    collector: str
    variables: Mapping[str, str | tuple[str, ...]] = field(default_factory=dict)
    machines: tuple[str, ...] | None = None
    timeout: int = CHECK_TIMEOUT
    judge: Callable | None = None

    def __post_init__(self):
        if not self.id or _CONTROL.search(self.id):
            raise ValueError(f"check id must be non-empty, on one line: {self.id!r}")
        for name, value in self.variables.items():
            if not _VARIABLE.fullmatch(name):
                raise ValueError(f"{self.id}: variable {name!r} must match FD_[A-Z0-9_]+")
            values = value if isinstance(value, tuple) else (value,)
            if not all(isinstance(v, str) and "\0" not in v for v in values):
                raise ValueError(f"{self.id}: {name} must be text without NUL bytes")
        if self.timeout < 1:
            raise ValueError(f"{self.id}: timeout must be 1 second or more")

    def applies_to(self, machine: Machine) -> bool:
        return self.machines is None or machine.name in self.machines


def for_config(config: Config) -> list[Check]:
    """Every check the config asks for: the built-in ones, then the user's.

    Each built-in check adds its own here. The bin check needs no rule and
    is always there.
    """
    # Imported here: each check's module imports Check from this one.
    from fleetdoctor.checks import bin as bin_check
    from fleetdoctor.checks import file, repo, stow, tool, user

    wanted = []
    if config.stow is not None:
        wanted.append(stow.check(config.stow))
    main = config.local_machine
    wanted.extend(repo.check(r, main) for r in config.repos)
    wanted.extend(file.check(f, config.stow, main) for f in config.files)
    wanted.extend(tool.check(t) for t in config.tools)
    wanted.append(bin_check.check(config))
    wanted.extend(user.check(c) for c in config.checks)
    return wanted
