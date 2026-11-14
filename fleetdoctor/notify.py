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
exits 2 into the journal would read as no news (rule 1). The note in the
state dir (SAID) holds which of the two it has said, so the other is said
once too, and goes when news reads again. The main machine never raises a
notification itself.

When this machine is the one offline, as just after a resume before the
network is back, it says nothing and tries again at the next run: a timer
that passed in sleep runs at once on a resume.

Text from the main machine goes into notifications through news.line and
with markup escaped, since notification daemons may read the body as markup.
"""

import datetime
import html
import json
import shlex
import subprocess
import sys
from pathlib import Path

from fleetdoctor import collect, config, news, results, viewer
from fleetdoctor.config import Config
from fleetdoctor.show import EXIT_ATTENTION, EXIT_CLEAN, SCHEMA

SAID = "no-news-said"
UNREACHABLE, NO_NEWS = "unreachable", "no news"  # what the note says was said
NOW, BEFORE, NOT_SAID = "now", "before", "not said"  # what _say_once did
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


def run(cfg: Config) -> int:
    """One run of the timer: 0 when all news went out (or there was none to
    raise), 1 when the main machine could not be reached or some news did
    not go out, or ViewerError (NoAnswer when the main machine gave no
    news)."""
    note = results.state_dir() / SAID
    try:
        rc, out, err = viewer.ask(cfg, ["news", "--json"])
        if rc == collect.SSH_ERROR_RC:
            if err and any(o in err for o in OFFLINE):
                print(f"cannot reach {cfg.main}, this machine is offline: {err}; trying "
                      "again at the next run", file=sys.stderr)
                return EXIT_ATTENTION
            said = _say_once(note, UNREACHABLE, f"Fleet doctor: cannot reach {cfg.main}",
                             err or "ssh exited 255")
            if said == BEFORE:
                print(f"cannot reach {cfg.main}, said so already: {err}", file=sys.stderr)
            elif said == NOT_SAID:
                print(f"cannot reach {cfg.main}: {err}; the notification did not go out, "
                      "so it is tried again at the next run", file=sys.stderr)
            return EXIT_ATTENTION
        if rc != 0:
            raise viewer.NoAnswer(f"no news from {cfg.main}: {err or f'exit {rc}'}")
        notify, items = _read(cfg, out)
    except viewer.NoAnswer as e:
        _say_once(note, NO_NEWS, f"Fleet doctor: no news from {cfg.main}", str(e))
        raise
    note.unlink(missing_ok=True)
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


def _say_once(note: Path, said: str, summary: str, body: str) -> str:
    """Raise this notification unless the note says it was said; note it
    once it went out. NOW when it went out now, BEFORE when the note says
    it went out already, NOT_SAID when it did not go out, so nothing is
    noted and the next run tries again."""
    try:
        before = note.read_text().split("\n", 1)[0]
    except FileNotFoundError:
        before = None
    if before == said:
        return BEFORE
    if not send(summary, body):
        return NOT_SAID
    note.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    now = results.stamp(datetime.datetime.now(datetime.timezone.utc))
    note.write_text(f"{said}\n{now}\n")
    return NOW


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
