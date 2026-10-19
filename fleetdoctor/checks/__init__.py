"""Built-in checks, and the Check every check is described by.

Each built-in check has its own directory here, with its bash collector
(collect.sh) and its Python judge (judge.py) side by side.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from fleetdoctor.config import Config, Machine

CHECK_TIMEOUT = 20  # seconds, for one collector

# Collector variables start with FD_, so they cannot replace PATH, HOME or IFS.
_VARIABLE = re.compile(r"FD_[A-Z0-9_]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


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
    """Every check the config asks for. Each built-in check adds its own here."""
    # Imported here: each check's module imports Check from this one.
    from fleetdoctor.checks import stow

    wanted = []
    if config.stow is not None:
        wanted.append(stow.check(config.stow))
    return wanted
