"""First run: fleetdoctor init (tickets 020 and 021).

It asks first whether this is the main machine or a viewer. On a viewer
(viewer_init) it asks for the main machine's alias, checks that Fleet
doctor answers there, asks which machine in the main machine's list this
one is, writes the viewer's config, and offers the notification timer.

On the main machine it looks around this machine and proposes a starting config, asking about
what it found rather than having the user read a reference:

1. the machine list, picked from the concrete Host entries of ~/.ssh/config
   and the machines in Fleetwatch's hosts file
2. the dotfiles directory: where links in $HOME point, else ~/dotfiles or
   ~/.dotfiles. Its stow packages and its git repo become rules
3. a tool rule for each Omarchy plugin and each link in ~/.local/bin, with
   where it resolves here
4. with the user's permission, one read-only check of the machines picked,
   each difference a question: shared, or only on the machines that have it
5. the config, shown and written only when accepted; then the timers, offered

Nothing changes on any machine before the config is accepted (rule 2): the
check runs the collectors alone, takes no lock and records no results. The
config is a new file, mode 600, never written over one (config.create).

What is read here, on this machine, is the user's own; it is still shown
with control characters stripped or escaped, as text from a checked machine
is.
"""

import glob
import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import checks, collect, config, notify, run, show, timers, viewer
from fleetdoctor.checks import fields, shown
from fleetdoctor.checks.stow import judge as stow_judge
from fleetdoctor.config import Config, Stow

PLUGINS = ".config/omarchy/plugins"
BIN = ".local/bin"
# Where stow dirs usually are, tried when no link in $HOME leads to one.
DOTFILES = ("dotfiles", ".dotfiles")
# Where links into a stow dir usually are, relative to $HOME: its top level
# and these directories' entries.
_LINKED_FROM = (".config", BIN)
# ssh's own limit on nested Include.
_INCLUDE_DEPTH = 16
_SSH_LINE = re.compile(r"(\S+?)(?:\s*=\s*|\s+)(.*)")
_SSH_PATTERN = re.compile(r"[*?!]")
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_NAME = re.compile(r"[^\x00-\x1f\x7f-\x9f:]+")
# Seconds the main machine has to answer fleetdoctor --version, which an
# agent that asks before each use of a key can hold up.
_REACH_TIMEOUT = 60


class InitError(Exception):
    """init stopped, and why. Nothing was written."""


# Reading what is here.


def ssh_hosts(path: Path, home: Path, _depth: int = 0) -> list[str]:
    """The concrete Host names in an ssh config, in order, with its Includes.

    A pattern (*, ?, a negation) is no machine, and a Match block's criteria
    name none either. Names that cannot be an alias in the config are left
    out. A file that cannot be read holds none.
    """
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return []
    hosts: list[str] = []
    for line in text.splitlines():
        # "Keyword value" or "Keyword=value"
        m = _SSH_LINE.fullmatch(line.strip())
        if m is None or m[1].startswith("#"):
            continue
        try:
            args = shlex.split(m[2], comments=True)
        except ValueError:
            continue
        keyword = m[1].lower()
        if keyword == "host":
            hosts.extend(a for a in args
                         if not _SSH_PATTERN.search(a) and config.is_alias(a))
        elif keyword == "include" and _depth < _INCLUDE_DEPTH:
            for pattern in args:
                if pattern.startswith("~/"):
                    pattern = str(home / pattern[2:])
                elif not pattern.startswith("/"):
                    pattern = str(home / ".ssh" / pattern)
                for found in sorted(glob.glob(pattern)):
                    hosts.extend(ssh_hosts(Path(found), home, _depth + 1))
    return list(dict.fromkeys(hosts))


def fleetwatch_hosts(path: Path, hostname: str) -> tuple[str | None, list[str]]:
    """This machine's label in a Fleetwatch hosts file, and the other machines.

    Read as Fleetwatch reads it: "#" starts a comment, and a line is
    `<label> <ssh target> [<hostname>]`. A line whose target is local, or
    whose hostname is this machine's, is this machine. Another names the
    machine its target does, user@ dropped, as the Fleetwatch hosts check
    maps it.
    """
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None, []
    here, others = None, []
    for line in text.splitlines():
        words = line.split("#", 1)[0].split()
        if len(words) < 2:
            continue
        label, target, host = (words + [None])[:3]
        if target == "local" or host == hostname:
            if here is None and config.is_alias(label):
                here = label
        elif config.is_alias(name := target.rpartition("@")[2]):
            others.append(name)
    return here, list(dict.fromkeys(others))


def fleetwatch_path(home: Path) -> Path:
    """Fleetwatch's hosts file, found as Fleetwatch finds it."""
    base = os.environ.get("XDG_CONFIG_HOME", "")
    return (Path(base) if os.path.isabs(base) else home / ".config") / "fleetwatch" / "hosts"


def in_home(path: str, home: Path) -> str:
    """path written ~/... when it is inside home (links in home followed)."""
    real = os.path.realpath(home)
    if path == real:
        return "~"
    if path.startswith(real + "/"):
        return "~/" + path[len(real) + 1:]
    return path


def dotfiles(home: Path) -> tuple[str | None, int]:
    """The stow dir, written ~/..., and how many links in home lead into it.

    A link at ~/<rel> that resolves to <dir>/<package>/<rel> is stow's, and
    <dir> its stow dir; the dir most links lead to wins. With none, the
    first of ~/dotfiles and ~/.dotfiles that is a directory, with 0 links.
    """
    found: Counter[str] = Counter()
    places = [home, *(home / d for d in _LINKED_FROM)]
    for place in places:
        try:
            entries = sorted(place.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.is_symlink():
                continue
            rel = str(entry.relative_to(home))
            target = os.path.realpath(entry)
            if target.endswith("/" + rel):
                parent = os.path.dirname(target[:-len(rel) - 1])  # above the package
                if parent not in ("", "/") and os.path.isdir(parent):
                    found[parent] += 1
    names = {os.path.realpath(home / d): f"~/{d}" for d in DOTFILES}
    for parent, count in found.most_common(1):
        return names.get(parent, in_home(parent, home)), count
    for d in DOTFILES:
        if (home / d).is_dir():
            return f"~/{d}", 0
    return None, 0


def expand(path: str, home: Path) -> Path:
    return home / path[2:] if path.startswith("~/") else home if path == "~" else Path(path)


def packages(stow_dir: Path) -> list[str]:
    """The stow packages in a stow dir, as the stow check finds them."""
    try:
        return sorted(e.name for e in stow_dir.iterdir()
                      if not e.name.startswith(".") and e.is_dir())
    except OSError:
        return []


@dataclass
class ToolRule:
    name: str
    command: str | None = None
    command_here: str | None = None
    path: str | None = None
    path_here: str | None = None
    version_file: str | None = None
    machines: list[str] | None = None

    @property
    def looked_at(self) -> list[str]:
        return [what for what, value in (("command", self.command), ("path", self.path))
                if value is not None]


def tools(home: Path) -> list[ToolRule]:
    """A rule for each Omarchy plugin and each link in ~/.local/bin.

    A link that resolves into a plugin is that plugin's command, and names
    its rule. Each says where it resolves here.
    """
    rules: list[ToolRule] = []
    plugins: list[tuple[str, ToolRule]] = []  # where each resolves, its rule
    for entry in _entries(home / PLUGINS):
        if not entry.is_dir():
            continue
        resolves = os.path.realpath(entry)
        rule = ToolRule(entry.name, path=f"~/{PLUGINS}/{entry.name}",
                        path_here=_here(resolves, home))
        if (entry / "VERSION").is_file():
            rule.version_file = "VERSION"
        plugins.append((resolves, rule))
        rules.append(rule)
    for entry in _entries(home / BIN):
        if not entry.is_symlink():
            continue
        resolves = os.path.realpath(entry)
        owner = next((r for root, r in plugins
                      if resolves.startswith(root + "/") and r.command is None), None)
        if owner is None:
            owner = ToolRule(entry.name)
            rules.append(owner)
        else:
            owner.name = entry.name
        owner.command, owner.command_here = entry.name, _here(resolves, home)
    taken: set[str] = set()
    for rule in rules:
        base, n = rule.name, 1
        while rule.name in taken:
            n += 1
            rule.name = f"{base}-{n}"
        taken.add(rule.name)
    return rules


def _entries(where: Path) -> list[Path]:
    """Entries whose names a rule can hold as they are."""
    try:
        return sorted(e for e in where.iterdir()
                      if _NAME.fullmatch(e.name) and e.name not in (".", ".."))
    except OSError:
        return []


def _here(resolves: str, home: Path) -> str:
    there = "" if os.path.exists(resolves) else " (not there)"
    return in_home(resolves, home) + there


# The proposal.


@dataclass
class Proposal:
    main: str
    others: list[str] = field(default_factory=list)
    stow_dir: str | None = None
    packages: list[str] = field(default_factory=list)
    repo: bool = False
    only: dict[str, list[str]] = field(default_factory=dict)
    tools: list[ToolRule] = field(default_factory=list)

    @property
    def machines(self) -> list[str]:
        return [self.main, *self.others]

    def text(self) -> str:
        out = [
            "# Fleet doctor's config, proposed by fleetdoctor init. What is not",
            "# set has its default: manual mode, and the hourly run only reports.",
            "",
            "[machines]",
            f"{_key(self.main)} = {{ local = true }}  # this machine, the main one",
            *(f"{_key(m)} = {{}}" for m in self.others),
        ]
        if self.stow_dir is not None:
            here = ", ".join(self.packages) or "none yet"
            out += ["", "[stow]", f"dir = {_str(self.stow_dir)}",
                    f'packages = "all"  # here: {shown(here)}']
            out += [f"only.{_key(p)} = {_list(ms)}" for p, ms in self.only.items()]
        if self.repo:
            out += ["", "[[repo]]", f"path = {_str(self.stow_dir)}"]
        for t in self.tools:
            out += ["", "[[tool]]", f"name = {_str(t.name)}"]
            if t.command is not None:
                out.append(f"command = {_str(t.command)}  # here: {shown(t.command_here)}")
            if t.path is not None:
                out.append(f"path = {_str(t.path)}  # here: {shown(t.path_here)}")
            if t.version_file is not None:
                out.append(f"version_file = {_str(t.version_file)}")
            if t.machines is not None:
                out.append(f"machines = {_list(t.machines)}")
        return "\n".join(out) + "\n"

    def config(self) -> Config:
        return config.from_text(self.text())


def _str(text: str) -> str:
    return config.quoted(text, "value")


def _key(key: str) -> str:
    return key if _BARE_KEY.fullmatch(key) else _str(key)


def _list(items: Sequence[str]) -> str:
    return "[" + ", ".join(_str(i) for i in items) + "]"


# The read-only check, and the questions it raises.


@dataclass
class Seen:
    """What the read-only check saw.

    facts: machine to check id to its lines, for each machine reached.
    unknown: machine to check id to why it is not known there.
    unreachable: machine to the ssh error.
    """

    facts: dict[str, dict[str, tuple[str, ...]]] = field(default_factory=dict)
    unknown: dict[str, dict[str, str]] = field(default_factory=dict)
    unreachable: dict[str, str] = field(default_factory=dict)

    def known(self, machine: str, check: str) -> bool:
        return (check in self.facts.get(machine, {})
                and check not in self.unknown.get(machine, {}))


def look(cfg: Config) -> Seen:
    """One read-only call to each machine, with the checks the config asks for.

    Collectors only: no lock taken, no results recorded, no fix.
    """
    seen = Seen()
    for v in collect.collect_all(cfg.machines, checks.for_config(cfg), cfg.ssh_options):
        name = v.machine.name
        if v.unreachable is not None:
            seen.unreachable[name] = v.unreachable
            continue
        seen.facts[name] = dict(v.facts)
        if v.unknown:
            seen.unknown[name] = dict(v.unknown)
    return seen


def judged(cfg: Config, seen: Seen):
    """The findings, and machine to check id to why unknown, of cfg's checks
    on what was seen."""
    found, unknown = run.judge(cfg.machines, checks.for_config(cfg), seen.facts)
    for machine, why in seen.unknown.items():
        unknown.setdefault(machine, {}).update(why)
    return found, unknown


@dataclass
class Question:
    what: str                # "starship is stowed", "fleetdrop is there"
    have: list[str]
    lack: list[str]
    unknown: list[str]       # where the check could not tell
    rule: str                # what "only" writes, as the config says it
    only: Callable[[], None]  # writes it into the proposal
    # Where its stow dir does not hold the package: no finding there under
    # packages = "all" until it does (stow_dir names it).
    absent: list[str] = field(default_factory=list)
    stow_dir: str = ""


def questions(p: Proposal, cfg: Config, seen: Seen) -> tuple[list[Question], list[str]]:
    """A question for each stow package and tool on some machines and not
    others, among the machines where the check could tell; and notes on
    what kept it from telling."""
    asked, notes = [], []
    names = cfg.machine_names
    if cfg.stow is not None:
        asked += _stow_questions(p, cfg.stow, seen, names, notes)
    found, unknown = judged(cfg, seen)
    for rule in p.tools:
        asked += _tool_question(rule, found, unknown, seen, names)
    return asked, notes


def _stow_questions(p: Proposal, stow: Stow, seen: Seen, names: Sequence[str],
                    notes: list[str]) -> list[Question]:
    lines: dict[str, tuple[str, ...]] = {}
    union: set[str] = set()
    for m in names:
        if not seen.known(m, stow_judge.CHECK):
            continue
        try:
            rows = [fields(line) for line in seen.facts[m][stow_judge.CHECK]]
        except ValueError:
            continue
        lines[m] = seen.facts[m][stow_judge.CHECK]
        union |= {r[1] for r in rows if r[0] == "package" and len(r) == 2}
    union = {name for name in union if config.is_package(name)}
    # Every package any machine has, expected everywhere, so a machine
    # without it in its stow dir says so.
    verdict = stow_judge.judge(Stow(stow.dir, tuple(sorted(union))), lines)
    no_dir = [m for m in lines if any(f.machine == m and f.subject == stow.dir
                                      for f in verdict.findings)]
    notes += [f"{m}: no {stow.dir} there, so it is not asked about" for m in no_dir]
    known = [m for m in lines if m not in verdict.unknown and m not in no_dir]
    unknown = [m for m in names if m not in known and m not in no_dir]
    asked = []
    for package in sorted(union):
        mine = {f.machine: f.facts for f in verdict.findings if f.subject == package}
        absent = [m for m in known if mine.get(m, {}).get("in_dir") is False]
        lack = [m for m in known if m in mine and m not in absent
                and not mine[m].get("linked")]
        have = [m for m in known if m not in lack and m not in absent]
        if have and (lack or absent):
            asked.append(Question(
                f"{package} is stowed", have, lack, unknown,
                f"only.{_key(package)} = {_list(have)}",
                lambda package=package, have=have: p.only.__setitem__(package, have),
                absent, stow.dir))
    return asked


def _tool_question(rule: ToolRule, found, unknown, seen: Seen,
                   names: Sequence[str]) -> list[Question]:
    check = f"tool:{rule.name}"
    known = [m for m in names if seen.known(m, check) and check not in unknown.get(m, {})]
    missing = {(f.machine, f.subject) for f in found if f.check == "tool"
               and isinstance(f.facts, dict) and f.facts.get("state") == "missing"}
    gone = {m: [w for w in rule.looked_at if (m, f"{w}:{rule.name}") in missing]
            for m in known}
    have = [m for m in known if not gone[m]]
    lack = [m for m in known if len(gone[m]) == len(rule.looked_at)]
    if not have or not lack:
        return []
    return [Question(
        f"{rule.name} is there", have, lack, [m for m in names if m not in known],
        f"machines = {_list(have)}, in its [[tool]]",
        lambda: setattr(rule, "machines", have))]


# Asking.


def _answer(prompt: str) -> str | None:
    """The line typed, stripped, or None when there is no more input."""
    print(prompt, end="", flush=True)
    line = sys.stdin.readline()
    if not line.endswith("\n"):
        print()  # no line was typed, so end the prompt's
    return line.strip() if line else None


def _yes(prompt: str, default: bool = False) -> bool:
    answer = _answer(f"{prompt} {'[Y/n]' if default else '[y/N]'} ")
    if not answer:
        return default
    return answer.lower() in ("y", "yes")


def _main_name(default: str | None) -> str:
    """This machine's name, default (a valid one) on Enter."""
    offered = f" [{default}]" if default is not None else ""
    while True:
        answer = _answer(f"This machine's name in the machine list{offered}: ")
        if not answer:
            if default is not None:
                return default
            if answer is None:
                raise InitError("no name given for this machine; nothing written")
            continue
        if config.is_alias(answer):
            return answer
        print(f"  {show.plain(answer)!r} cannot be a name in the list: letters, digits, "
              "'.', '_' and '-', starting with a letter or digit")


def _pick(candidates: dict[str, list[str]]) -> list[str]:
    if not candidates:
        print("No other machines in ~/.ssh/config or Fleetwatch's hosts file, so the "
              "list holds this machine only; add others later with fleetdoctor edit.")
        return []
    print("Other machines, from ~/.ssh/config and Fleetwatch's hosts file. Pick those "
          "Fleet doctor should check; hosts that are not part of your fleet, such as "
          "a git server, are best left out.")
    width = max(len(n) for n in candidates)
    for i, (name, where) in enumerate(candidates.items(), 1):
        print(f"  {i}) {name:<{width}}  {', '.join(where)}")
    names = list(candidates)
    while True:
        answer = _answer("Numbers, such as 1 3, or Enter for none: ")
        if not answer:
            return []
        try:
            picked = [int(w) for w in answer.replace(",", " ").split()]
        except ValueError:
            picked = [0]
        if all(1 <= n <= len(names) for n in picked):
            return [names[n - 1] for n in dict.fromkeys(picked)]
        print(f"  numbers from 1 to {len(names)} only")


def _stow_dir(home: Path) -> str | None:
    found, links = dotfiles(home)
    if found is not None:
        why = (f"{links} link{'s' if links != 1 else ''} in your home lead there"
               if links else "nothing links into it yet")
        if _yes(f"Your dotfiles look to be in {show.plain(found)} ({why}). "
                "Check them as a stow dir?", default=True):
            return found
    answer = _answer("Stow dir, such as ~/dotfiles, or Enter for none: ")
    if not answer:
        return None
    if not (answer.startswith(("~/", "/")) and expand(answer, home).is_dir()):
        print(f"  {show.plain(answer)} is not a directory here; no stow dir for now")
        return None
    return answer


def _ask(q: Question) -> bool:
    """Whether the user says "only" (True) or "shared" (False)."""
    where = show.plain(q.stow_dir)
    said = [f"not on {', '.join(q.lack)}"] if q.lack else []
    if q.absent:
        said.append(f"not in {_owners(q.absent)} {where}")
    if q.unknown:
        said.append(f"not known on {', '.join(q.unknown)}")
    print(f"\n{show.plain(q.what)} on {', '.join(q.have)}, {'; '.join(said)}.")
    # Under packages = "all" a machine is judged on its own stow dir, so one
    # without the package gets a finding only once it holds it.
    promised = []
    if q.lack:
        promised.append(f"{', '.join(q.lack)} {_s('gets', q.lack)} a finding until it "
                        "is there too")
    if q.absent:
        promised.append(f"{', '.join(q.absent)} {_s('gets', q.absent)} one only once "
                        f"{_s('its', q.absent)} {where} holds it and it is not stowed")
    print(f"  s) shared: {'; '.join(promised)}")
    print(f"  o) only on {', '.join(q.have)}: {show.plain(q.rule)}")
    while True:
        answer = _answer("Shared or only? [S/o] ")
        if not answer or answer.lower() in ("s", "shared"):
            return False
        if answer.lower() in ("o", "only"):
            return True
        print("  s or o")


def _owners(machines: Sequence[str]) -> str:
    """crate's, or crate's and dock's."""
    names = [f"{m}'s" for m in machines]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _s(word: str, machines: Sequence[str]) -> str:
    """word for one machine, its plural for several."""
    return word if len(machines) == 1 else {"gets": "get", "its": "their"}[word]


def _check(p: Proposal) -> None:
    """With the user's permission, check once and ask about each difference."""
    if not p.others:
        return
    if not _yes(f"\nCheck {', '.join(p.machines)} once now, to ask about what differs "
                "between them? One read-only call to each; it changes nothing."):
        return
    cfg = p.config()
    print("checking...")
    seen = look(cfg)
    asked, notes = questions(p, cfg, seen)
    for name, why in seen.unreachable.items():
        print(f"  {name}: unreachable: {show.plain(why)}")
    for note in notes:
        print(f"  {show.plain(note)}")
    if not asked:
        print("Where the check could tell, no stow package or tool is on some of "
              "them and not the others.")
    for q in asked:
        if _ask(q):
            q.only()
    found, unknown = judged(p.config(), seen)
    unsure = sum(len(why) for why in unknown.values())
    print(f"\nWith this config, that check finds {len(found)} thing"
          f"{'s' if len(found) != 1 else ''} to look at"
          + (f", {unsure} check{'s' if unsure != 1 else ''} unknown" if unsure else "")
          + (f", {len(seen.unreachable)} machine{'s' if len(seen.unreachable) != 1 else ''}"
             " unreachable" if seen.unreachable else "")
          + "; fleetdoctor check lists them once the config is written.")


# On a viewer.


def viewer_text(main: str, ssh_options: str = "", machine: str | None = None) -> str:
    """A viewer's config: main, and ssh_options and machine when given."""
    out = ["# Fleet doctor's config on a viewer, written by fleetdoctor init. Every",
           "# command goes to the main machine, which holds the full config.",
           "",
           f"main = {_str(main)}"]
    if ssh_options:
        out.append(f"ssh_options = {_str(ssh_options)}")
    if machine is not None:
        out.append(f"machine = {_str(machine)}  # this machine, in the main machine's list")
    return "\n".join(out) + "\n"


def reach(cfg: Config) -> tuple[bool, str]:
    """Whether the main machine answered fleetdoctor --version, and what it
    said, or why not.

    ssh exiting 255, or no answer in time, is not answered: other
    ssh_options can change that. InitError when it answered without Fleet
    doctor, which they cannot.
    """
    try:
        done = subprocess.run(viewer.command(cfg, ["--version"]), capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=_REACH_TIMEOUT)
    except OSError as e:
        raise InitError(f"cannot run ssh: {e.strerror}; nothing written") from None
    except subprocess.TimeoutExpired:
        return False, f"no answer in {_REACH_TIMEOUT}s"
    lines = [show.plain(x).strip()
             for x in done.stderr.decode(errors="replace").split("\n") if x.strip()]
    said = show.plain(done.stdout.decode(errors="replace")).strip()
    if done.returncode == collect.SSH_ERROR_RC:
        return False, lines[-1] if lines else "ssh exited 255"
    if done.returncode != 0 or not said.startswith("fleetdoctor "):
        why = lines[-1] if lines else f"it exited {done.returncode}"
        raise InitError(f"Fleet doctor is not installed on {cfg.main}: nothing answered "
                        f"as fleetdoctor at {cfg.main_command} ({why}). Install it "
                        "there and run fleetdoctor init again; nothing written")
    return True, said


def listed(cfg: Config) -> tuple[list[str] | None, str]:
    """The machines in the main machine's list, from its fleetdoctor --json,
    or None and why not."""
    try:
        rc, out, err = viewer.ask(cfg, ["--json"])
    except viewer.ViewerError as e:
        return None, str(e)
    if rc not in (0, 1):
        return None, err or f"it exited {rc}"
    try:
        names = [m["name"] for m in json.loads(out)["machines"]]
        if not all(config.is_alias(n) for n in names):
            raise ValueError("a name that is not an alias")
    except (ValueError, KeyError, TypeError) as e:
        return None, f"its answer does not read ({type(e).__name__})"
    return names, ""


def _main_alias() -> str:
    while True:
        answer = _answer("The main machine's ssh alias, as you would ssh to it: ")
        if answer is None:
            raise InitError("no main machine given; nothing written")
        if config.is_alias(answer):
            return answer
        if answer:
            print(f"  {show.plain(answer)!r} cannot be an alias: letters, digits, '.', "
                  "'_' and '-', starting with a letter or digit")


def _ssh_options(main: str, path: Path) -> str | None:
    """Options to try, which the config takes; None to stop."""
    while True:
        answer = _answer("ssh options to try, such as -o IdentityAgent=none, or Enter "
                         "to stop: ")
        if not answer:
            return None
        try:
            config.from_text(viewer_text(main, answer), path)
        except config.ConfigError as e:
            print(f"  {show.plain(str(e))}")
            continue
        return answer


def _this_one(cfg: Config) -> str | None:
    """Which machine in the main machine's list this one is, or None."""
    names, why = listed(cfg)
    if names is None:
        print(f"{cfg.main} gave no machine list ({show.plain(why)}), so this machine is "
              "not named in the config; add machine = \"<name>\" later if it is "
              "checked too.")
        return None
    names = [n for n in names if n != cfg.main]
    if not names:
        return None
    print(f"\nIs this machine one that {cfg.main} checks? Name it, and a fix that needs "
          "your key runs here for it, without ssh.")
    for i, name in enumerate(names, 1):
        print(f"  {i}) {name}")
    while True:
        answer = _answer("Number, or Enter for none: ")
        if not answer:
            return None
        if answer.isdigit() and 1 <= int(answer) <= len(names):
            return names[int(answer) - 1]
        print(f"  a number from 1 to {len(names)}, or Enter")


def viewer_init(path: Path) -> int:
    """First run on a viewer."""
    main = _main_alias()
    options = ""
    while True:
        cfg = config.from_text(viewer_text(main, options), path)
        print(f"asking {main} for fleetdoctor --version...", flush=True)
        answered, said = reach(cfg)
        if answered:
            print(f"{main} answers: {said}")
            break
        print(f"cannot reach {main}: {said}")
        options = _ssh_options(main, path)
        if options is None:
            raise InitError(f"{main} did not answer; nothing written")

    machine = _this_one(cfg)
    text = viewer_text(main, options, machine)
    print(f"\nThe config for {path}:\n")
    print(text)
    if not _yes(f"Write it to {path}?"):
        print("Nothing written.")
        return 0
    config.create(text, path)
    print(f"Written to {path}; every fleetdoctor command here now goes to {main}.")

    there = notify.fleetwatch_here()
    if _yes("\nInstall the notification timer, which raises "
            f"{main}'s news here as desktop notifications every 10 minutes?"
            + (" Fleetwatch is installed here, and shows it in its badge already."
               if there else ""), default=not there):
        try:
            timers.install(timers.NOTIFY)
        except timers.TimersError as e:
            raise InitError(f"{e}; the config is written, and fleetdoctor timers "
                            "install --notify tries again") from None
    else:
        print("Not installed; fleetdoctor timers install --notify installs it later.")
    return 0


def _is_viewer() -> bool:
    while True:
        answer = _answer("Is this the main machine, which holds the config and checks "
                         "the others, or a viewer, which asks the main machine? [M/v] ")
        if not answer or answer.lower() in ("m", "main"):
            return False
        if answer.lower() in ("v", "viewer"):
            return True
        print("  m or v")


def init() -> int:
    path = config.config_path()
    if os.path.lexists(path):
        raise InitError(f"there is a config at {path} already, and init never replaces "
                        "one; fleetdoctor edit changes it")
    if _is_viewer():
        return viewer_init(path)
    print()
    home = Path.home()
    print("Fleet doctor looks around this machine and proposes a config for you to "
          "read. Nothing changes until you accept it.\n")

    hostname = os.uname().nodename
    here, watched = fleetwatch_hosts(fleetwatch_path(home), hostname)
    main = _main_name(here or (hostname if config.is_alias(hostname) else None))
    candidates: dict[str, list[str]] = {}
    for name in ssh_hosts(home / ".ssh" / "config", home):
        candidates.setdefault(name, []).append("~/.ssh/config")
    for name in watched:
        candidates.setdefault(name, []).append("Fleetwatch hosts")
    candidates.pop(main, None)
    p = Proposal(main, _pick(candidates))

    print()
    p.stow_dir = _stow_dir(home)
    if p.stow_dir is not None:
        where = expand(p.stow_dir, home)
        p.packages = packages(where)
        p.repo = (where / ".git").exists()
    p.tools = tools(home)

    _check(p)
    text = p.text()
    p.config()  # it loads, or this stops here
    print(f"\nThe proposed config, for {path}:\n")
    print(text)
    if not _yes(f"Write it to {path}?"):
        print("Nothing written.")
        return 0
    config.create(text, path)
    print(f"Written to {path}; fleetdoctor edit changes it, fleetdoctor check checks.")

    if _yes("\nInstall the timers: the hourly run, and the retry of unreachable "
            "machines every 5 minutes?"):
        try:
            timers.install()
        except timers.TimersError as e:
            raise InitError(f"{e}; the config is written, and fleetdoctor timers "
                            "install tries again") from None
    else:
        print("Not installed; fleetdoctor timers install installs them later.")
    return 0
