"""The systemd user timers.

On the main machine, two timers, each with its service: the hourly run
(check --scheduled) and the retry of unreachable machines every 5 minutes
(check --unreachable). On a viewer, with --notify, one: the notification
timer every 10 minutes (news --notify, notify.py). The units go in
$XDG_CONFIG_HOME/systemd/user, each starting with MARK, so remove takes away
only the units install wrote.

A service runs this fleetdoctor with this Python, by absolute path, with the
config and state directories this command uses, so it needs no shell and no
PATH. It runs at low priority (rule 3), and the hourly run and the retry
within a time limit. Exit 1 is a result (drift, unknown,
unreachable or stale), so only exit 2 marks it failed.

Without lingering, user timers stop when the user logs out. install says so
and offers to turn it on, and changes nothing without a yes (rule 2). The
notification timer needs no lingering: notifications are for a user who is
there.
"""

import os
import string
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from fleetdoctor import config, results
from fleetdoctor.show import EXIT_ATTENTION, EXIT_CLEAN, EXIT_ERROR

MARK = "# Written by fleetdoctor timers install; fleetdoctor timers remove removes it."
COMMAND = Path(__file__).resolve().parent.parent / "bin" / "fleetdoctor"
TIMEOUT = 30
WHY = ("Without lingering, user timers stop when you log out, and the hourly "
       "run and the retry with them.")

# Characters a unit file reads as themselves inside double quotes. Others,
# such as % (specifiers), $ (variables) and \ (escapes), would be read
# differently, so a path holding one is refused.
_PLAIN = frozenset(string.ascii_letters + string.digits + "/._-+,:@=~ ")


class TimersError(Exception):
    """The timers could not be installed, removed or read; says why."""


@dataclass(frozen=True)
class Timer:
    name: str
    what: str
    args: tuple[str, ...]
    schedule: tuple[str, ...]
    # Its report goes nowhere: the results file holds it, and 288 copies a
    # day in the journal would bury the errors, which still go there.
    quiet: bool = False
    # How long a run may take (TimeoutStartSec) before systemd stops it, with
    # whatever it started. A run stopped so writes no results, so its
    # machines go stale, never clean, and the next run is not kept waiting.
    limit: str | None = None

    @property
    def timer(self) -> str:
        return f"{self.name}.timer"

    @property
    def service(self) -> str:
        return f"{self.name}.service"


TIMERS = (
    Timer("fleetdoctor-check", "the hourly run", ("check", "--scheduled"),
          ("OnCalendar=hourly", "Persistent=true"), limit="30min"),
    # Off the hour, so it never queues behind the hourly run's lock. Its limit
    # ends it before the next one is due.
    Timer("fleetdoctor-retry", "the retry of unreachable machines", ("check", "--unreachable"),
          ("OnCalendar=*:02/5",), quiet=True, limit="4min"),
)
# A few minutes after the hourly run, so its news goes out within the hour.
NOTIFY = (
    Timer("fleetdoctor-notify", "the notification timer", ("news", "--notify"),
          ("OnCalendar=*:03/10",)),
)


def files(which: Sequence[Timer]) -> tuple[str, ...]:
    return tuple(f for t in which for f in (t.service, t.timer))


FILES = files(TIMERS)
# Every timer install writes, on the main machine or a viewer: uninstall's.
ALL = TIMERS + NOTIFY


def unit_dir() -> Path:
    """$XDG_CONFIG_HOME/systemd/user, else ~/.config/systemd/user."""
    return config.config_home() / "systemd" / "user"


def command() -> list[str]:
    """This Python and this fleetdoctor, by absolute path."""
    return [os.path.abspath(sys.executable), str(COMMAND)]


def environment() -> dict[str, str]:
    """The config and state homes this command uses, for the services."""
    return {
        "XDG_CONFIG_HOME": str(config.config_home()),
        "XDG_STATE_HOME": str(results.state_home()),
    }


def quoted(word: str) -> str:
    """word as one argument of a unit file line, or TimersError."""
    odd = sorted(set(word) - _PLAIN)
    if not word or odd:
        raise TimersError(f"cannot write {word!r} into a unit file: systemd would read "
                          f"{''.join(odd) or 'an empty word'} differently")
    return f'"{word}"' if " " in word else word


def units(cmd: Sequence[str], env: dict[str, str],
          which: Sequence[Timer] = TIMERS) -> dict[str, str]:
    """File name to text, for every unit of those timers."""
    out = {}
    for t in which:
        service = [
            MARK, "[Unit]", f"Description=Fleet doctor: {t.what}", "",
            "[Service]", "Type=oneshot",
            "ExecStart=" + " ".join(quoted(w) for w in (*cmd, *t.args)),
            *(f"Environment={quoted(f'{k}={v}')}" for k, v in env.items()),
            "Nice=10", "IOSchedulingClass=idle",
            *([f"TimeoutStartSec={t.limit}"] if t.limit else []),
            "# 1 is drift, unknown, unreachable or stale: a result, not a failure.",
            "SuccessExitStatus=1",
            *(["StandardOutput=null"] if t.quiet else []),
        ]
        timer = [
            MARK, "[Unit]", f"Description=Fleet doctor: {t.what}", "",
            "[Timer]", *t.schedule, "",
            "[Install]", "WantedBy=timers.target",
        ]
        out[t.service] = "\n".join(service) + "\n"
        out[t.timer] = "\n".join(timer) + "\n"
    return out


def ours(path: Path) -> bool:
    """Whether install wrote the unit at path. It never writes a link."""
    if path.is_symlink():
        return False
    try:
        with open(path) as f:
            return f.readline().rstrip("\n") == MARK
    except (OSError, UnicodeDecodeError):
        return False


def _there(path: Path) -> bool:
    """Whether anything is at path, a broken link included."""
    return path.exists() or path.is_symlink()


def _run(tool: str, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([tool, *args], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=TIMEOUT)
    except OSError as e:
        raise TimersError(f"cannot run {tool}: {e.strerror}") from None
    except subprocess.TimeoutExpired:
        raise TimersError(f"{tool} {' '.join(args)} gave no answer in {TIMEOUT}s") from None


def _why(done: subprocess.CompletedProcess) -> str:
    lines = (done.stderr or done.stdout).strip().splitlines()
    return lines[-1] if lines else f"exit {done.returncode}"


def _systemctl(*args: str) -> str:
    """systemctl --user's output, or TimersError."""
    done = _run("systemctl", "--user", *args)
    if done.returncode != 0:
        raise TimersError(f"systemctl --user {' '.join(args)}: {_why(done)}")
    return done.stdout


def timer_state(t: Timer) -> dict[str, str]:
    """The timer's UnitFileState and ActiveState, or TimersError."""
    out = _systemctl("show", "--property=UnitFileState,ActiveState", t.timer)
    state = dict(line.partition("=")[::2] for line in out.splitlines() if "=" in line)
    if not state.get("UnitFileState") or not state.get("ActiveState"):
        raise TimersError(f"systemctl --user show {t.timer} said nothing usable")
    return state


def linger() -> tuple[bool | None, str]:
    """Whether lingering is on for this user, or None and why it is not known."""
    try:
        done = _run("loginctl", "show-user", str(os.getuid()), "--property=Linger",
                    "--value")
    except TimersError as e:
        return None, str(e)
    if done.returncode != 0:
        return None, f"loginctl show-user: {_why(done)}"
    answer = done.stdout.strip()
    if answer not in ("yes", "no"):
        return None, f"loginctl show-user said {answer!r}"
    return answer == "yes", ""


def _yes(prompt: str) -> bool:
    """Ask; only y or yes is a yes, and no answer is No."""
    print(f"{prompt} [y/N] ", end="", flush=True)
    answer = sys.stdin.readline()
    if not answer.endswith("\n"):
        print()  # no line was typed, so end the prompt's
    return answer.strip().lower() in ("y", "yes")


def install(which: Sequence[Timer] = TIMERS) -> int:
    """Write the units, start the timers, and offer to turn lingering on
    (not for the notification timer)."""
    texts = units(command(), environment(), which)
    where = unit_dir()
    for name in files(which):
        path = where / name
        if _there(path) and not ours(path):
            raise TimersError(f"{path} is there and fleetdoctor did not write it; "
                              "nothing was installed")
    where.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        tmp = where / f".{name}.tmp"
        tmp.write_text(text)
        os.replace(tmp, where / name)
    _systemctl("daemon-reload")
    _systemctl("enable", "--now", *(t.timer for t in which))
    for t in which:
        print(f"installed {t.timer}: {t.what}, fleetdoctor {' '.join(t.args)}")
    print(f"the units are in {where}")
    if which == NOTIFY:
        return 0

    on, why = linger()
    if on:
        print("lingering is on, so the timers run while you are logged out")
        return 0
    print("lingering is off. " + WHY if on is False else
          f"cannot tell whether lingering is on: {why}. " + WHY)
    if not _yes("Turn lingering on now, with loginctl enable-linger?"):
        print("lingering not changed; loginctl enable-linger turns it on later")
        return 0
    done = _run("loginctl", "enable-linger")
    if done.returncode != 0:
        raise TimersError(f"loginctl enable-linger: {_why(done)}; the timers are "
                          "installed, lingering is not on")
    print("lingering is on")
    return 0


def found(which: Sequence[Timer] = TIMERS) -> tuple[list[Path], list[Path]]:
    """The units of those timers install wrote, and the files at their names
    it did not write."""
    where = unit_dir()
    mine = [where / n for n in files(which) if ours(where / n)]
    others = [where / n for n in files(which) if where / n not in mine
              and _there(where / n)]
    return mine, others


def drop(units: Sequence[Path]) -> None:
    """Stop and disable the timers among units, so no run starts after, then
    remove every one of units. Or TimersError, or OSError."""
    timers = [p.name for p in units if p.name.endswith(".timer")]
    if timers:
        _systemctl("disable", "--now", *timers)
    for path in units:
        path.unlink()
    if units:
        _systemctl("daemon-reload")


def remove(which: Sequence[Timer] = TIMERS) -> int:
    """Stop and remove the units install wrote, and only those."""
    mine, others = found(which)
    drop(mine)
    for path in mine:
        print(f"removed {path}")
    for path in others:
        print(f"left {path}: fleetdoctor did not write it")
    if not mine:
        print("no fleetdoctor units installed; nothing removed")
    if which != NOTIFY:
        print("lingering not changed")
    return 0


def status(which: Sequence[Timer] = TIMERS) -> int:
    """Say what is installed and running, and whether lingering is on (not
    for the notification timer).

    0 when the timers are installed, enabled and active and lingering is
    on, 1 when something is missing, 2 when systemd cannot tell.
    """
    where = unit_dir()
    ready, known = True, True
    for t in which:
        installed = [ours(where / n) for n in (t.service, t.timer)]
        label = f"{t.timer} ({t.what})"
        if not all(installed):
            ready = False
            missing = "partly installed" if any(installed) else "not installed"
            foreign = [str(where / n) for n, mine in zip((t.service, t.timer), installed)
                       if not mine and _there(where / n)]
            also = f"; fleetdoctor did not write {', '.join(foreign)}" if foreign else ""
            print(f"{label}: {missing}{also}")
            continue
        try:
            state = timer_state(t)
        except TimersError as e:
            known = False
            print(f"{label}: installed, state unknown: {e}")
            continue
        ready &= state["UnitFileState"] == "enabled" and state["ActiveState"] == "active"
        print(f"{label}: installed, {state['UnitFileState']}, {state['ActiveState']}")

    # Notifications are for a user who is there, so need no lingering.
    on, why = (True, "") if which == NOTIFY else linger()
    if on and which != NOTIFY:
        print("lingering: on")
    elif on is False:
        ready = False
        print("lingering: off. " + WHY + " loginctl enable-linger turns it on.")
    elif on is None:
        known = False
        print(f"lingering: unknown: {why}. " + WHY)
    if not known:
        return EXIT_ERROR
    return EXIT_CLEAN if ready else EXIT_ATTENTION
