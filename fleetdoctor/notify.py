"""The notification timer on a viewer (ticket 019): news where the user is.

Every 10 minutes the timer runs news --notify here. It asks the main machine
for its news without marking it (news --json), raises it with notify-send,
one notification an item, or one for all of it when there are more than
GROUP, and only then marks exactly the items that went out as shown (news
--mark-shown KEY...), in a second call made only when something went out.
So news is never marked shown on a desktop where nothing appeared (a locked
session, no notification daemon), and news that came in between stays news.

notify comes from the main machine's answer and is decided here: auto is
notifications, since nothing shows a badge. A badge only raises nothing and
marks nothing, leaving the news to a script that reads news --json.

When the main machine cannot be reached, it says so in one notification,
once for each time it goes away. So it does when the main machine answers
without news (an error there, no answer in time, news that does not read):
nothing is being checked, or nothing gets through, and a timer that only
exits 2 into the journal would read as no news (rule 1). The main machine
never raises a notification itself.

"Cannot reach" waits for WAIT seconds of this machine being awake: a resume
can leave the network up and the route to the main machine not yet there
(Tailscale), and ssh then fails just as it does when the main machine is
off. The first run that cannot reach it notes when the outage began (its
Clocks) and says nothing; a run that still cannot reach it WAIT seconds of
awake time on, with no sleep or reboot since, says so. A sleep or a reboot
since makes the run the first of its outage. Clocks that cannot be read say
it at once, as before the wait: held back while they cannot be read, the
notice could be held back for good (rule 1).

The note in the state dir (SAID) holds which of the two it has said, if
either, so the other is said once too, and the start of an outage not said
yet. It goes when news reads again. Each notice that goes out prints a
"notified:" line, as news does, and a run that holds one back says so.

When this machine is the one offline, as just after a resume before the
network is back, it says nothing and tries again at the next run: a timer
that passed in sleep runs at once on a resume. The note stays as it was.

Text from the main machine goes into notifications through news.line and
with markup escaped, since notification daemons may read the body as markup.
"""

import dataclasses
import datetime
import html
import json
import math
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

from fleetdoctor import collect, config, news, results, viewer
from fleetdoctor.config import Config
from fleetdoctor.show import EXIT_ATTENTION, EXIT_CLEAN, SCHEMA

SAID = "no-news-said"
UNREACHABLE, NO_NEWS = "unreachable", "no news"  # what the note says was said
OUTAGE = "outage"  # the note's line for when an outage not said yet began
WAIT = 300  # seconds awake that the main machine stays unreachable before it is said
_SLEPT = 1.0  # seconds of boot time over awake time that are a sleep, not rounding
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_BOOT_ID = re.compile(r"[0-9a-f-]{1,64}")
OFFLINE = ("Network is unreachable", "Temporary failure in name resolution")  # ssh's words
APP = "Fleet doctor"
GROUP = 3  # more news than this goes in one notification
_GROUP_LINES = 10  # items a grouped notification spells out
_TIMEOUT = 30
# Bytes of keys in one --mark-shown call, so the command fits (key.packed).
_MARK_BYTES = 60_000
_FIELDS = {
    "finding": {"id": str, "machine": str, "summary": str, "fingerprint": str},
    "unknown": {"machine": str, "check": str, "reason": str},
    "stale": {"last_full_run": (str, type(None))},
}


def how(notify: str) -> str:
    """badge, notification or both: the config's notify as it holds here."""
    if notify == "auto":
        return "notification"
    return notify


@dataclasses.dataclass(frozen=True)
class Clocks:
    """This machine's clocks at one moment: which boot, the seconds it has
    been awake (CLOCK_MONOTONIC, which stops in a suspend), and the seconds
    it has slept (CLOCK_BOOTTIME less CLOCK_MONOTONIC)."""

    boot: str
    awake: float
    asleep: float


def clocks() -> Clocks | None:
    """The clocks now, or None when any of them cannot be read."""
    try:
        boot = BOOT_ID.read_text().strip()
        awake = time.clock_gettime(time.CLOCK_MONOTONIC)
        asleep = time.clock_gettime(time.CLOCK_BOOTTIME) - awake
    except (OSError, UnicodeDecodeError, AttributeError):
        return None
    if not _BOOT_ID.fullmatch(boot):
        return None
    return Clocks(boot, awake, asleep)


@dataclasses.dataclass(frozen=True)
class Note:
    """What SAID holds: which notice was said (UNREACHABLE or NO_NEWS) and
    when, and the clocks when an outage not said yet began, and when."""

    said: str | None = None
    said_at: str = ""
    since: Clocks | None = None
    since_at: str = ""


def read_note(path: Path) -> Note:
    """The note, or an empty one when there is none or it does not read.

    It is up to two parts, each optional: the notice said, on one line, and
    when, on the next; then the line "outage <boot id> <awake> <asleep>
    <when>". A note from before ticket 063 is only the first part."""
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return Note()
    except UnicodeDecodeError:
        return Note()
    note = Note()
    if lines and lines[0] in (UNREACHABLE, NO_NEWS):
        if len(lines) < 2 or not _is_stamp(lines[1]):
            return Note()
        note, lines = Note(lines[0], lines[1]), lines[2:]
    if not lines:
        return note
    parts = lines[0].split(" ")
    if len(lines) != 1 or len(parts) != 5 or parts[0] != OUTAGE \
            or not _BOOT_ID.fullmatch(parts[1]) or not _is_stamp(parts[4]):
        return Note()
    try:
        awake, asleep = float(parts[2]), float(parts[3])
    except ValueError:
        return Note()
    if not (math.isfinite(awake) and math.isfinite(asleep)):
        return Note()
    return dataclasses.replace(note, since=Clocks(parts[1], awake, asleep), since_at=parts[4])


def write_note(path: Path, note: Note) -> None:
    """Write the note, or remove it when it holds nothing."""
    if note == Note():
        path.unlink(missing_ok=True)
        return
    lines = [note.said, note.said_at] if note.said else []
    if note.since:
        s = note.since
        lines.append(f"{OUTAGE} {s.boot} {s.awake!r} {s.asleep!r} {note.since_at}")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text("".join(f"{line}\n" for line in lines))


def run(cfg: Config) -> int:
    """One run of the timer: 0 when all news went out (or there was none to
    raise), 1 when the main machine could not be reached or some news did
    not go out, or ViewerError (NoAnswer when the main machine gave no
    news)."""
    path = results.state_dir() / SAID
    try:
        rc, out, err = viewer.ask(cfg, ["news", "--json"])
        if rc == collect.SSH_ERROR_RC:
            if err and any(o in err for o in OFFLINE):
                print(f"cannot reach {cfg.main}, this machine is offline: {err}; trying "
                      "again at the next run", file=sys.stderr)
                return EXIT_ATTENTION
            _cannot_reach(cfg, path, err or "ssh exited 255")
            return EXIT_ATTENTION
        if rc != 0:
            raise viewer.NoAnswer(f"no news from {cfg.main}: {err or f'exit {rc}'}")
        notify, items = _read(cfg, out)
    except viewer.NoAnswer as e:
        note = read_note(path)
        if note.said != NO_NEWS and _say(path, note, NO_NEWS,
                                         f"Fleet doctor: no news from {cfg.main}", str(e)):
            reason = str(e).removeprefix(f"no news from {cfg.main}: ")
            print(f"notified: no news from {cfg.main}: {reason}")
        raise
    path.unlink(missing_ok=True)
    if how(notify) == "badge":
        return EXIT_CLEAN
    went = []
    for group in [[i] for i in items] if len(items) <= GROUP else [items]:
        if send(*_text(group)):
            went += [i["key"] for i in group]
            for i in group:
                print(f"notified: {news.line(i)}")
    for batch in _batches(went):
        rc, _, err = viewer.ask(cfg, ["news", "--mark-shown", *batch])
        if rc != 0:
            print(f"fleetdoctor: what went out is not marked shown on {cfg.main}, so it "
                  f"comes again: {err or f'exit {rc}'}", file=sys.stderr)
            return EXIT_ATTENTION
    return EXIT_CLEAN if len(went) == len(items) else EXIT_ATTENTION


def _cannot_reach(cfg: Config, path: Path, err: str) -> None:
    """ssh could not reach the main machine, and not because this machine
    is offline: say so once the outage has lasted WAIT seconds awake, or
    note when it began and hold it back."""
    note = read_note(path)
    if note.said == UNREACHABLE:
        print(f"cannot reach {cfg.main}, said so already: {err}", file=sys.stderr)
        return
    now, since = clocks(), note.since
    why = ""
    if now is None:
        # Held back while the clocks cannot be read, it could be held back
        # for good (rule 1): said at once, as before the wait.
        why = " (this machine's clocks do not read, so it is said without waiting)"
    elif since is None or now.boot != since.boot or now.awake < since.awake \
            or now.asleep - since.asleep > _SLEPT:
        # The first run of this outage.
        write_note(path, dataclasses.replace(note, since=now, since_at=_now()))
        since = now
    if now is not None and now.awake - since.awake < WAIT:
        print(f"cannot reach {cfg.main}: {err}; says so if it still cannot in "
              f"{WAIT // 60} minutes", file=sys.stderr)
        return
    if _say(path, note, UNREACHABLE, f"Fleet doctor: cannot reach {cfg.main}", err):
        print(f"notified: cannot reach {cfg.main}: {err}{why}")
    else:
        print(f"cannot reach {cfg.main}: {err}; the notification did not go out, "
              "so it is tried again at the next run", file=sys.stderr)


def _say(path: Path, note: Note, said: str, summary: str, body: str) -> bool:
    """Raise this notification and, once it went out, note it was said,
    keeping the outage start. Whether it went out: when it did not, the
    note is left as it was, so the next run tries again."""
    if not send(summary, body):
        return False
    write_note(path, dataclasses.replace(note, said=said, said_at=_now()))
    return True


def _now() -> str:
    return results.stamp(datetime.datetime.now(datetime.timezone.utc))


def _is_stamp(text: str) -> bool:
    try:
        datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def send(summary: str, body: str) -> bool:
    """Raise one notification; whether notify-send says it went out."""
    argv = ["notify-send", f"--app-name={APP}", "--", summary, html.escape(body, quote=False)]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=_TIMEOUT)
    except OSError as e:
        print(f"fleetdoctor: cannot run notify-send: {e.strerror}", file=sys.stderr)
        return False
    except subprocess.TimeoutExpired:
        print(f"fleetdoctor: notify-send gave no answer in {_TIMEOUT}s", file=sys.stderr)
        return False
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        print(f"fleetdoctor: notify-send exited {done.returncode}"
              f"{': ' + lines[-1] if lines else ''}", file=sys.stderr)
        return False
    return True


def _text(group: list[dict]) -> tuple[str, str]:
    """A notification's summary and body, for one item or a group."""
    if len(group) == 1:
        return APP, news.line(group[0])
    lines = [news.line(i) for i in group[:_GROUP_LINES]]
    if len(group) > _GROUP_LINES:
        lines.append(f"and {len(group) - _GROUP_LINES} more; fleetdoctor shows them")
    return f"{APP}: {len(group)} new", "\n".join(lines)


def _read(cfg: Config, out: bytes) -> tuple[str, list[dict]]:
    """notify and the news from news --json, or NoAnswer."""
    try:
        data = json.loads(out)
        if data["schema"] != SCHEMA or data["notify"] not in config.NOTIFY:
            raise ValueError(f"schema {data['schema']!r}, notify {data['notify']!r}")
        items = data["news"]
        for i in items:
            if not isinstance(i["key"], str):
                raise TypeError("a key that is not a string")
            for name, kind in _FIELDS[i["kind"]].items():
                if not isinstance(i[name], kind):
                    raise TypeError(f"{name} {i[name]!r}")
            news.line(i)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise viewer.NoAnswer(f"the news from {cfg.main} does not read ({type(e).__name__}"
                              f": {e}); nothing of it was raised") from None
    return data["notify"], items


def _batches(keys: list[str]):
    """keys in batches, each small enough for one call."""
    batch, size = [], 0
    for k in keys:
        n = len(shlex.quote(k).encode()) + 1
        if batch and size + n > _MARK_BYTES:
            yield batch
            batch, size = [], 0
        batch.append(k)
        size += n
    if batch:
        yield batch
