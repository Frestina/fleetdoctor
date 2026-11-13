"""flock(2) locks, so runs, retries and fixes do not overlap.

One lock per machine, held for its call, and one on the results file, held
for each read-change-write of it. The results lock is a file of its own,
because results.json is replaced by rename and a lock on it would stay on the
old file.

A wait with a limit ends early when Ctrl-C asks the calls to stop
(stop.calls): the lock is then not got.
"""

import fcntl
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fleetdoctor import stop

_POLL = 0.05  # seconds between tries while waiting with a limit


@contextmanager
def held(path: Path, wait: float | None = None) -> Iterator[bool]:
    """Hold an exclusive lock on path, made if missing, for the with block.

    Waits at most `wait` seconds, or for as long as it takes when None, and
    no longer once the calls are asked to stop (stop.requested). Yields
    whether the lock was got; the block runs either way.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        yield _take(fd, wait)
    finally:
        os.close(fd)  # closing the last descriptor releases the lock


def _take(fd: int, wait: float | None) -> bool:
    if wait is None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return True
    end = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            left = end - time.monotonic()
            if left <= 0 or stop.requested():
                return False
            time.sleep(min(_POLL, left))
