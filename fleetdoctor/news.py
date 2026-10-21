"""News (ticket 019): what the user has not been shown yet, on the main machine.

News is the open findings (failed ones too: they are still drift), the
unknowns and the stale notice, less what shown.json says went out already.
Each item has a key, which is what shown.json records:

    finding <fingerprint> <finding id>   so a finding that changes is news again
    unknown <machine> <check id>         whatever its reason says this time
    stale <last full run, or never>      once for each time the results go stale

"not checked yet" is not news: no run has had its say yet, and when none
comes the stale notice is the news. Keys of things no longer current are
dropped from shown.json each time news is read, so a finding or an unknown
that goes away and comes back is news again.

The main machine never raises a notification itself. A viewer asks for news
(news --json), raises it where the user is, and then marks exactly the keys
that went out (news --mark-shown KEY...), so news that came in between is
still news. shown.json is replaced whole under its lock, as results.json is.
"""

import datetime
import json
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from fleetdoctor import locks, results, show
from fleetdoctor.findings import DRIFT

FILE = "shown.json"
LOCK = "shown.lock"
VERSION = 1


class NewsError(Exception):
    """shown.json cannot be read or written. str() is the message to show."""


def current(rep: show.Report) -> list[dict]:
    """Every item that is news unless shown already: the stale notice, the
    findings, then the unknowns, each as news --json lists it."""
    items = []
    if rep.stale:
        when = None if rep.last_full_run is None else results.stamp(rep.last_full_run)
        items.append({"key": f"stale {when or 'never'}", "kind": "stale",
                      "last_full_run": when})
    for f in rep.findings:
        if f.state in DRIFT:
            items.append({"key": f"finding {f.fingerprint} {f.id}", "kind": "finding",
                          "id": f.id, "machine": f.machine, "summary": f.summary,
                          "fingerprint": f.fingerprint})
    for m in rep.machines:
        for check, reason in m.unknown.items():
            if reason != show.NOT_CHECKED:
                items.append({"key": f"unknown {m.name} {check}", "kind": "unknown",
                              "machine": m.name, "check": check, "reason": reason})
    return items


def read(rep: show.Report, mark: Sequence[str] | None = None,
         path: Path | None = None) -> tuple[list[dict], list[str]]:
    """The news, and with mark, record it shown.

    mark None marks nothing and returns all the news. An empty mark marks
    all of it. Keys in mark mark only those that are news now, and the news
    returned is what was marked. Also returns the keys in mark that are not
    current, which nothing marks.
    """
    path = results.state_dir() / FILE if path is None else path
    items = current(rep)
    keys = {i["key"] for i in items}
    with locks.held(path.parent / LOCK):
        shown = load(path)
        kept = {k: t for k, t in shown.items() if k in keys}
        news = [i for i in items if i["key"] not in kept]
        gone = []
        if mark:
            wanted = set(mark)
            gone = [k for k in dict.fromkeys(mark) if k not in keys]
            news = [i for i in news if i["key"] in wanted]
        if mark is not None:
            now = results.stamp(datetime.datetime.now(datetime.timezone.utc))
            kept.update((i["key"], now) for i in news)
        if kept != shown:
            save(kept, path)
    return news, gone


def load(path: Path) -> dict[str, str]:
    """Key to when it was marked shown. A missing file is nothing shown yet."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise NewsError(f"cannot read {path}: {e.strerror}") from None
    try:
        data = json.loads(text)
        if data.get("version") != VERSION:
            raise ValueError(f"version {data.get('version')!r}, this fleetdoctor reads "
                             f"{VERSION}")
        shown = data["shown"]
        if not all(isinstance(k, str) and isinstance(t, str) for k, t in shown.items()):
            raise TypeError("a key or a time that is not a string")
        return dict(shown)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        # Guessing what was shown could keep news back: say so instead.
        raise NewsError(f"{path}: cannot read it ({type(e).__name__}: {e}); remove it "
                        "and every current finding is news again") from None


def save(shown: dict[str, str], path: Path) -> None:
    """Replace shown.json in one step. Call with its lock held."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = json.dumps({"version": VERSION, "shown": shown}, indent=1) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".shown-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def to_json(news: Sequence[dict], notify: str, now: datetime.datetime) -> str:
    data = {"schema": show.SCHEMA, "generated_at": results.stamp(now),
            "notify": notify, "news": list(news)}
    return json.dumps(data, indent=2) + "\n"


def line(item: dict) -> str:
    """One item for people, its far-side text made plain."""
    if item["kind"] == "stale":
        when = item["last_full_run"]
        if when is None:
            return "Fleet doctor hasn't made a full run yet."
        t = datetime.datetime.fromisoformat(when)
        return f"Fleet doctor hasn't run since {t.astimezone():%Y-%m-%d %H:%M}."
    if item["kind"] == "unknown":
        return (f"unknown {show.plain(item['check'])} on {show.plain(item['machine'])}: "
                f"{show.plain(item['reason'])}")
    return f"{show.plain(item['id'])}: {show.plain(item['summary'])}"
