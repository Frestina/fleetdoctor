"""Ctrl-C while a command works (ticket 044).

Ctrl-C at a question is ask.Stopped, No. Anywhere else it stops the
command: cli.main prints one line saying so and what the command had done
by then, exits 2, and never shows a traceback. A command that knows what it
had done raises Stopped with that line; any other KeyboardInterrupt says
only "stopped". SIGHUP, the terminal or a viewer's ssh call closing, counts
as Ctrl-C.

While calls are out, in the threads a run, a fix or a diff starts, Ctrl-C
must not end the command with them still running, nor before what they did
is recorded. So inside calls() it raises nothing: it asks every call to
stop. Each ends as at its deadline, "stopped" (collect._talk), a lock not
got yet is not waited for any longer (locks.held), and a call not started
yet is not made. The block's code goes on with what the calls did, and
after it says it was stopped.

The one exception is a needs-key fix while its command runs (key.py):
there Ctrl-C goes to the command, or does nothing while a window is waited
for, so the machine's lock is held until the command is done.
"""

import signal
import threading
from collections.abc import Iterator
from contextlib import contextmanager

# Why a check or fix of a call that was stopped is unknown, or failed.
REASON = "stopped"
SIGNALS = (signal.SIGINT, signal.SIGHUP)

_asked = threading.Event()
_depth = 0


class Stopped(KeyboardInterrupt):
    """Ctrl-C ended the command. str() is the line to print, after
    "fleetdoctor: ", saying it stopped and what it had done by then."""


class Block:
    """What calls() yields: came says, after the block, whether Ctrl-C came
    during it."""

    came = False


def requested() -> bool:
    """Whether Ctrl-C came during the calls() block running now."""
    return _depth > 0 and _asked.is_set()


def _ask(signum, frame) -> None:
    _asked.set()


@contextmanager
def calls() -> Iterator[Block]:
    """For the block, Ctrl-C (or SIGHUP) asks the calls to stop instead of
    raising KeyboardInterrupt. Blocks may nest; the outermost decides.

    Signal handlers can only be set from the main thread, so elsewhere the
    block changes nothing about Ctrl-C.
    """
    global _depth
    block = Block()
    if threading.current_thread() is not threading.main_thread():
        yield block
        return
    before = {}
    if _depth == 0:
        _asked.clear()
        before = {s: signal.signal(s, _ask) for s in SIGNALS}
    _depth += 1
    try:
        yield block
    finally:
        _depth -= 1
        block.came = _asked.is_set()
        for s, handler in before.items():
            signal.signal(s, handler)


@contextmanager
def hangup() -> Iterator[None]:
    """For the block, SIGHUP raises KeyboardInterrupt, as Ctrl-C does
    (cli.main, around the whole command). Only from the main thread."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGHUP, before)
