"""The tool and plugin locations check (ticket 009): collect.sh on each
machine, judge.py here."""

import functools
from pathlib import Path

from fleetdoctor.checks import Check
from fleetdoctor.checks.tool import judge
from fleetdoctor.config import Tool

_COLLECTOR = Path(__file__).resolve().parent / "collect.sh"


def check(tool: Tool) -> Check:
    """The check for one [[tool]] rule, with its id "tool:<name>".

    It runs only on the rule's machines, where the tool is expected.
    """
    return Check(
        f"{judge.CHECK}:{tool.name}",
        _COLLECTOR.read_text(),
        variables={
            "FD_NAME": tool.name,
            "FD_COMMAND": tool.command or "",
            "FD_PATH": tool.path or "",
            "FD_VERSION_FILE": tool.version_file or "",
            "FD_PROCESS": tool.process or "",
        },
        machines=tool.machines,
        judge=functools.partial(judge.judge, tool),
    )
