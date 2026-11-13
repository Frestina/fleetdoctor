"""Asking the user (ticket 041): every question goes through here, so each
treats Ctrl-C and the end of input the same (rule 2).

yes() asks a [y/N] or [Y/n] question; only y or yes is yes, and Enter takes
the default shown. answer() asks any other, such as [S/o] or a number.

The end of input is no answer: yes() says No, even where Enter's default is
yes, and answer() gives None, for the caller to treat as No. Ctrl-C at a
question raises Stopped: the command asks nothing more, says that nothing
was changed, and exits as it does for No.
"""

import sys


class Stopped(Exception):
    """Ctrl-C at a question."""


def answer(prompt: str) -> str | None:
    """The line typed, stripped; None at the end of input. Stopped on Ctrl-C."""
    print(prompt, end="", flush=True)
    try:
        line = sys.stdin.readline()
    except KeyboardInterrupt:
        print()  # past the ^C, so what the command says next has its own line
        raise Stopped from None
    except (AttributeError, OSError, ValueError):  # no stdin, or a closed one
        line = ""
    if not line.endswith("\n"):
        print()  # no line was typed, so end the prompt's
    return line.strip() if line else None


def yes(prompt: str, default: bool = False) -> bool:
    """Whether the answer is yes. Stopped on Ctrl-C."""
    said = answer(f"{prompt} {'[Y/n]' if default else '[y/N]'} ")
    if said is None:
        return False
    if not said:
        return default
    return said.lower() in ("y", "yes")
