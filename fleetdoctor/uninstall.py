"""fleetdoctor uninstall (ticket 034): what Fleet doctor added on this
machine, removed after asking.

It lists what is there: the units timers install wrote (by their first
line, as timers remove finds them), fleet/doctor in the config and state
folders, the shared hosts file when no other Fleet tool's folder is left
beside it, and ~/.local/bin/fleetdoctor when it links to this checkout.
Then it asks once, and only a yes removes anything (rule 2). With no
terminal to ask on it refuses.

The timers go first, stopped and disabled, so no run starts after. Then it
takes the locks a run, retry or fix takes, waiting for any in progress, and
holds them while the folders go, so none writes there again after. The link
goes last. Ctrl-C while it removes stops it with one line (stop.Stopped)
saying what it removed and what is still there; run again, it removes the
rest, as what is gone is no longer listed.

It removes only what it wrote. A folder or file that is a link loses only
the link. A folder reached through a link (a fleet folder stowed from the
dotfiles, say) stays, since it lives in that other tree. A unit without the
mark, a link to another checkout, and the hosts file while another Fleet
tool uses it stay, and the list says so. Lingering and the checkout stay
too, with a line on each.

It needs no config, so a config that does not load never keeps Fleet doctor
in place, and it runs on this machine only: on a viewer it never reaches the
main machine.
"""

import os
import shutil
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import ask, config, locks, news, results, stop, timers
from fleetdoctor.run import LOCKS
from fleetdoctor.show import EXIT_ATTENTION, EXIT_CLEAN

# Seconds between tries while a run, retry or fix holds a lock.
POLL = 0.2


class UninstallError(Exception):
    """Nothing was removed; says why."""


@dataclass
class Item:
    what: str
    remove: Callable[[], object]
    # The fleet folder it was in, removed after it when nothing else is left there.
    tidy: Path | None = None
    # What it is, short, for the line Ctrl-C ends with: a path, or "the timers".
    name: str = ""


@dataclass
class Plan:
    timers: Item | None = None
    files: list[Item] = field(default_factory=list)  # removed with the locks held
    link: Item | None = None
    left: list[str] = field(default_factory=list)
    main: bool = False  # this is the main machine, as far as can be told

    @property
    def items(self) -> list[Item]:
        return [i for i in (self.timers, *self.files, self.link) if i is not None]


def tilde(path: Path | str) -> str:
    home, path = str(Path.home()), str(path)
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def _through_link(path: Path, base: Path) -> Path | None:
    """The link path is reached through, from its parent up to base, or None."""
    for p in path.parents:
        if p.is_symlink():
            return p
        if p == base or not str(p).startswith(str(base)):
            return None
    return None


def link_path() -> Path:
    """The link install.sh makes."""
    return Path.home() / ".local" / "bin" / "fleetdoctor"


def checkout() -> Path:
    return timers.COMMAND.parent.parent


def other_tools() -> list[Path]:
    """The other Fleet tools' folders beside the hosts file, such as fleet/watch."""
    fleet = config.hosts_path().parent
    ours = config.config_path().parent
    try:
        return sorted(p for p in fleet.iterdir() if p.is_dir() and p != ours)
    except OSError:
        return []


def _folder(plan: Plan, path: Path, base: Path, what: str) -> None:
    if not timers.there(path):
        return
    if via := _through_link(path, base):
        plan.left.append(f"{tilde(path)}: it is in {tilde(path.resolve())}, through the "
                         f"link {tilde(via)}; remove it there if you want it gone")
    elif path.is_symlink():
        plan.files.append(Item(f"{tilde(path)}, only the link to "
                               f"{tilde(os.readlink(path))}", path.unlink, path.parent,
                               tilde(path)))
    elif path.is_dir():
        plan.files.append(Item(f"{tilde(path)}/, {what}",
                               lambda: shutil.rmtree(path), path.parent, f"{tilde(path)}/"))
    else:
        plan.left.append(f"{tilde(path)}: not a folder, so Fleet doctor did not make it")


def _hosts(plan: Plan) -> None:
    hosts = config.hosts_path()
    if not timers.there(hosts):
        return
    if others := other_tools():
        plan.left.append(f"{tilde(hosts)}, for the other Fleet tools here "
                         f"({', '.join(tilde(p) for p in others)})")
    elif via := _through_link(hosts, config.config_home()):
        plan.left.append(f"{tilde(hosts)}: it is in {tilde(hosts.resolve())}, through "
                         f"the link {tilde(via)}; remove it there if you want it gone")
    elif hosts.is_symlink():
        plan.files.append(Item(f"{tilde(hosts)}, only the link to "
                               f"{tilde(os.readlink(hosts))} (no other Fleet tool "
                               "uses it)", hosts.unlink, hosts.parent, tilde(hosts)))
    else:
        plan.files.append(Item(f"{tilde(hosts)}, your list of machines (no other Fleet "
                               "tool uses it)", hosts.unlink, hosts.parent, tilde(hosts)))


def _main_machine() -> bool:
    """Whether this is the main machine: its config says so, or, when that
    does not load, the results or the main machine's timers are here."""
    try:
        return not config.load().is_viewer
    except config.ConfigError:
        pass
    return (timers.there(results.state_dir() / results.FILE)
            or bool(timers.found(timers.TIMERS)[0]))


def plan() -> Plan:
    """What Fleet doctor added on this machine, and what it leaves."""
    out = Plan(main=_main_machine())
    mine, others = timers.found(timers.ALL)
    if mine:
        names = [t for t in timers.ALL if any(p.stem == t.name for p in mine)]
        out.timers = Item(
            f"the timers in {tilde(timers.unit_dir())} that timers install wrote: "
            + ", ".join(f"{t.name} ({t.what})" for t in names),
            lambda: timers.drop(mine), name="the timers")
    out.left += [f"{tilde(p)}: fleetdoctor timers install did not write it" for p in others]
    _folder(out, config.config_path().parent, config.config_home(), "the config")
    _folder(out, results.state_dir(), results.state_home(),
            "the results, the fix log and other state" if out.main else "its state")
    _hosts(out)
    link = link_path()
    if link.is_symlink():
        if os.path.realpath(link) == os.path.realpath(timers.COMMAND):
            out.link = Item(f"{tilde(link)}, the link to this checkout's command",
                            link.unlink, name=tilde(link))
        else:
            out.left.append(f"{tilde(link)}: it links to {tilde(os.readlink(link))}, "
                            "not to this checkout")
    elif link.exists():
        out.left.append(f"{tilde(link)}: not a link, so install.sh did not make it")
    return out


def _lock_paths(state: Path) -> list[Path]:
    """The locks runs, retries and fixes take that are there, in the order
    they take them: machines first, then the results and the shown news.
    Only those there, so none is made in a folder that stays."""
    paths = [*sorted((state / LOCKS).glob("*.lock")), state / results.LOCK,
             state / news.LOCK]
    return [p for p in paths if p.is_file()]


def _busy(lock: Path) -> str:
    if lock.parent.name == LOCKS:
        return f"a run, retry or fix on {lock.stem}"
    return "a run or fix writing the results" if lock.name == results.LOCK \
        else "news being marked shown"


def _wait(state: Path) -> ExitStack:
    """Every lock in state held, once all are free together. Takes none while
    another is held, so nothing in progress waits on this."""
    said = None
    while True:
        stack = ExitStack()
        busy = None
        try:
            for lock in _lock_paths(state):
                if not stack.enter_context(locks.held(lock, wait=0)):
                    busy = lock
                    break
        except BaseException:
            stack.close()
            raise
        if busy is None:
            return stack
        stack.close()
        if busy != said:
            print(f"waiting for {_busy(busy)} to finish...", flush=True)
            said = busy
        time.sleep(POLL)


def _why(e: Exception) -> str:
    if isinstance(e, OSError) and e.strerror:
        return f"{e.strerror}: {e.filename}" if e.filename else e.strerror
    return str(e)


def _terminal() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except ValueError:  # closed
        return False


def run() -> int:
    """List, ask, remove. 0 when it removed what it listed or the answer was
    No, 1 when something listed could not be removed."""
    if not _terminal():
        raise UninstallError("uninstall asks before it removes anything, and there is "
                             "no terminal to ask on; nothing was removed")
    p = plan()
    if p.items:
        print("Fleet doctor added on this machine:")
        for i in p.items:
            print(f"  - {i.what}")
    else:
        print("Fleet doctor has nothing left to remove on this machine.")
    if p.left:
        print("\nIt leaves:" if p.items else "It leaves:")
        for line in p.left:
            print(f"  - {line}")
    if not p.items:
        _notes(p)
        return EXIT_CLEAN
    print()
    try:
        said = ask.yes("Remove all of what it added?")
    except ask.Stopped:
        said = False
    if not said:
        print("nothing removed")
        return EXIT_CLEAN
    removed: list[Item] = []
    try:
        status = _remove_all(p, removed)
    except KeyboardInterrupt:
        raise stop.Stopped(_part_way(p, removed)) from None
    return status


def _remove_all(p: Plan, removed: list[Item]) -> int:
    """Remove what p lists, adding each item to removed once it is gone,
    then say what stays."""
    if p.timers:
        try:
            p.timers.remove()
        except (OSError, timers.TimersError) as e:
            print(f"fleetdoctor: could not remove the timers: {_why(e)}; nothing else was "
                  "removed, so no run starts with its state gone", file=sys.stderr)
            return EXIT_ATTENTION
        print(f"removed {p.timers.what}")
        removed.append(p.timers)

    status = EXIT_CLEAN
    state = results.state_dir()
    with _wait(state) if state.is_dir() else ExitStack():
        for i in p.files:
            status = max(status, _remove(i, removed))
    if p.link:
        status = max(status, _remove(p.link, removed))
    _notes(p)
    return status


def _part_way(p: Plan, removed: list[Item]) -> str:
    """The line for Ctrl-C while removing: what went, and what is still there."""
    gone = ", ".join(i.name for i in removed) or "nothing"
    left = ", ".join(i.name for i in p.items if i not in removed)
    return (f"stopped part way; removed: {gone}; still there: {left}; "
            "fleetdoctor uninstall again removes the rest")


def _remove(i: Item, removed: list[Item]) -> int:
    try:
        i.remove()
    except OSError as e:
        print(f"fleetdoctor: could not remove {i.what}: {_why(e)}", file=sys.stderr)
        return EXIT_ATTENTION
    removed.append(i)
    print(f"removed {i.what}")
    if i.tidy is not None:
        try:
            i.tidy.rmdir()  # only when empty
        except OSError:
            pass
    return EXIT_CLEAN


def _notes(p: Plan) -> None:
    """What stays for the user to remove, or to keep."""
    print()
    on, _ = timers.linger()
    if on is not False:
        print(("lingering is on" if on else "lingering may be on") + ", and stays as it "
              "is; loginctl disable-linger turns it off, if nothing else needs it")
    print(f"the checkout stays: delete {tilde(checkout())} when you no longer want it")
    if p.main:
        print("viewers still name this machine as their main machine; on each, "
              "fleetdoctor uninstall removes Fleet doctor there")
