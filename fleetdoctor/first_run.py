"""First run: fleetdoctor init (tickets 020 and 021).

It asks first whether this is the main machine or a viewer. The machines are
the hosts file every Fleet tool shares, ~/.config/fleet/hosts, and init asks
for no list of its own. On a viewer (viewer_init) it asks which machine in
the hosts file is the main one, checks that Fleet doctor answers there,
writes the viewer's config, and offers the notification timer.

On the main machine it looks around this machine and proposes a starting config, asking about
what it found rather than having the user read a reference:

1. the machines in the hosts file, and which to leave out (skip), before
   any is called. With no hosts file, this machine alone, and the hosts
   file is written with it when the config is
2. the dotfiles directory: where links in $HOME point, else ~/dotfiles or
   ~/.dotfiles. Its stow packages and its git repo become rules
3. a tool rule for each Omarchy plugin and each link in ~/.local/bin, with
   where it resolves here
4. ssh options for the calls, then, with the user's permission, one
   read-only check of the machines picked, each difference a question:
   shared, or only on the machines that have it. Each machine that answered
   is then called once more without the agent (IdentityAgent=none), as the
   timers may have none, and the option is offered when all answer
5. the config, shown and written only when accepted; then the timers, offered

Nothing changes on any machine before the config is accepted (rule 2): the
check runs the collectors alone, takes no lock and records no results. The
config is a new file, mode 600, never written over one (config.create), and
so is the hosts file (config.ensure_hosts).

Ctrl-C while init works (its check, the timers) stops it with one line
(stop.Stopped): nothing written, or, once the config is, that it is there
and the timers are not installed.

What is read here, on this machine, is the user's own; it is still shown
with control characters stripped or escaped, as text from a checked machine
is.
"""

import contextlib
import functools
import os
import re
import subprocess
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import (ask, checks, collect, config, judging, run, show, stop,
                         timers, viewer)
from fleetdoctor.checks import fields, shown
from fleetdoctor.checks.stow import judge as stow_judge
from fleetdoctor.config import Config, Machine, Stow

PLUGINS = ".config/omarchy/plugins"
BIN = ".local/bin"
# Where stow dirs usually are, tried when no link in $HOME leads to one.
DOTFILES = ("dotfiles", ".dotfiles")
# Where links into a stow dir usually are, relative to $HOME: its top level
# and these directories' entries.
_LINKED_FROM = (".config", BIN)
_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_NAME = re.compile(r"[^\x00-\x1f\x7f-\x9f:]+")
# Seconds the main machine has to answer fleetdoctor --version, which an
# agent that asks before each use of a key can hold up.
_REACH_TIMEOUT = 60
_NO_AGENT = "-o IdentityAgent=none"


class InitError(Exception):
    """init stopped, and why. Nothing was written."""


# Reading what is here.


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
    hosts: tuple[Machine, ...]  # the hosts file's lines, or this machine alone
    stow_dir: str | None = None
    packages: list[str] = field(default_factory=list)
    repo: bool = False
    only: dict[str, list[str]] = field(default_factory=dict)
    tools: list[ToolRule] = field(default_factory=list)
    skip: list[str] = field(default_factory=list)
    ssh_options: str = ""

    @property
    def machines(self) -> list[str]:
        """The machines checked: the hosts file's, without skip."""
        return [m.name for m in self.hosts if m.name not in self.skip]

    def text(self) -> str:
        out = [
            "# Fleet doctor's config, proposed by fleetdoctor init. What is not",
            "# set has its default: manual mode, and the hourly run only reports.",
            "#",
            f"# The machines are those in {shown(str(config.hosts_path()))}, which",
            "# every Fleet tool shares; skip = [\"<label>\"] leaves some out.",
        ]
        if self.skip:
            out.append(f"skip = {_list(self.skip)}")
        if self.ssh_options:
            out.append(f"ssh_options = {_str(self.ssh_options)}")
        if self.stow_dir is not None:
            here = ", ".join(self.packages) or "none yet"
            out += ["", "[stow]", f"dir = {_str(self.stow_dir)}",
                    f'packages = "all"  # here: {shown(here)}']
            out += [f"only.{_key(p)} = {_list(ms)}" for p, ms in self.only.items()]
        if self.repo:
            out += ["", "[[repo]]", f"path = {_str(self.stow_dir)}",
                    "local_work = true  # false leaves uncommitted and unpushed work to fleetlog"]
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
        return config.from_text(self.text(), machines=self.hosts)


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
    unknown: dict[str, str]  # where the check could not tell, and why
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
    why: dict[str, str] = {}
    union: set[str] = set()
    for m in names:
        if not seen.known(m, stow_judge.CHECK):
            why[m] = _why(seen, m, stow_judge.CHECK)
            continue
        lines[m] = seen.facts[m][stow_judge.CHECK]
        try:
            rows = [fields(line) for line in lines[m]]
        except ValueError:
            continue  # the judge says why
        union |= {r[1] for r in rows if r[0] == "package" and len(r) == 2}
    union = {name for name in union if config.is_package(name)}
    # Every package any machine has, expected everywhere, so a machine
    # without it in its stow dir says so.
    verdict = judging.judge_one(
        functools.partial(stow_judge.judge, Stow(stow.dir, tuple(sorted(union)))),
        lines)
    no_dir = [m for m in lines if any(f.machine == m and f.subject == stow.dir
                                      for f in verdict.findings)]
    notes += [f"{m}: no {stow.dir} there, so it is not asked about" for m in no_dir]
    why |= verdict.unknown
    known = [m for m in lines if m not in verdict.unknown and m not in no_dir]
    unknown = {m: why[m] for m in names if m not in known and m not in no_dir}
    # With fewer than two machines known there is nothing to compare.
    if unknown and len(known) < 2:
        notes.append(f"the stow packages were not asked about: not known on "
                     f"{_not_known(unknown)}")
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
    why = {m: unknown[m][check] if check in unknown.get(m, {}) else _why(seen, m, check)
           for m in names if m not in known}
    missing = {(f.machine, f.subject) for f in found if f.check == "tool"
               and isinstance(f.facts, dict) and f.facts.get("state") == "missing"}
    gone = {m: [w for w in rule.looked_at if (m, f"{w}:{rule.name}") in missing]
            for m in known}
    have = [m for m in known if not gone[m]]
    lack = [m for m in known if len(gone[m]) == len(rule.looked_at)]
    if not have or not lack:
        return []
    return [Question(
        f"{rule.name} is there", have, lack, why,
        f"machines = {_list(have)}, in its [[tool]]",
        lambda: setattr(rule, "machines", have))]


def _why(seen: Seen, machine: str, check: str) -> str:
    """Why the check is not known on the machine, as the results say it."""
    if machine in seen.unreachable:
        return "unreachable"
    return seen.unknown.get(machine, {}).get(check, "not checked")


def _not_known(why: Mapping[str, str]) -> str:
    """crate (unreachable); anvil, bench (judging took over 30s) when all
    share one reason; else anvil (x), crate (y)."""
    if len(set(why.values())) == 1:
        return f"{', '.join(why)} ({show.plain(next(iter(why.values())))})"
    return ", ".join(f"{m} ({show.plain(w)})" for m, w in why.items())


# Asking, through ask: Ctrl-C at any question before the config is written
# ends init there, with nothing written (init and viewer_init).


def _stow_dir(home: Path) -> str | None:
    found, links = dotfiles(home)
    if found is not None:
        why = (f"{links} link{'s' if links != 1 else ''} in your home lead there"
               if links else "nothing links into it yet")
        if ask.yes(f"Your dotfiles look to be in {show.plain(found)} ({why}). "
                "Check them as a stow dir?", default=True):
            return found
    answer = ask.answer("Stow dir, such as ~/dotfiles, or Enter for none: ")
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
        said.append(f"not known on {_not_known(q.unknown)}")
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
        answer = ask.answer("Shared or only? [S/o] ")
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
    if len(p.machines) < 2:
        return
    if not ask.yes(f"\nCheck {', '.join(p.machines)} once now, to ask about what differs "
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
    _without_agent_main(p, [m for m in cfg.machines if not m.local and m.name in seen.facts])


def _skip(hosts: Sequence[Machine]) -> list[str]:
    """The machines to leave out, by label, asked before anything is called."""
    names = [m.name for m in hosts]
    if len(names) < 2:
        return []
    while True:
        answer = ask.answer("Leave any of them out, so they are never checked (skip)? "
                            "Labels, separated by spaces or commas, or Enter for none: ")
        if not answer:
            return []
        said = {w for w in re.split(r"[\s,]+", answer) if w}
        unknown = sorted(said - set(names))
        if unknown:
            print(f"  not in the hosts file: {', '.join(show.plain(w) for w in unknown)}; "
                  f"the labels are {', '.join(names)}")
        elif len(said) == len(names):
            print("  that leaves none to check")
        else:
            return [n for n in names if n in said]


def _main_ssh_options(p: Proposal, path: Path) -> str:
    """Options for the calls to the checked machines, asked once when one of
    them is reached over ssh; refused as the config refuses them."""
    called = [m.name for m in p.hosts if m.name in p.machines and not m.local]
    if not called:
        return ""
    print(f"\nThe calls to {', '.join(called)} use your ssh config. A machine reached "
          "only with extra options needs them here, and -o IdentityAgent=none keeps "
          "your ssh agent out of the calls.")
    while True:
        answer = ask.answer("ssh options for those calls, or Enter for none: ")
        if not answer:
            return ""
        try:
            config.from_text(f"ssh_options = {_str(answer)}\n", path, machines=p.hosts)
        except config.ConfigError as e:
            print(f"  {show.plain(str(e))}")
            continue
        return answer


def _bare_call(machine: Machine, options: Sequence[str]) -> str | None:
    """None when the machine answers a call with these options that runs
    only true, within the check's deadline; else why not."""
    cmd = [*collect.SSH, *options, "--", machine.ssh_target, "true"]
    try:
        done = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=collect.DEADLINE)
    except subprocess.TimeoutExpired:
        return f"no answer in {collect.DEADLINE}s"
    except OSError as e:
        return f"cannot run ssh: {e.strerror}"
    if done.returncode == 0:
        return None
    lines = [x.strip() for x in done.stderr.decode(errors="replace").split("\n") if x.strip()]
    if lines:
        return show.plain(lines[-1])
    return (f"ssh exited {done.returncode}" if done.returncode == collect.SSH_ERROR_RC
            else f"true exited {done.returncode}")


def _without_agent_main(p: Proposal, answered: Sequence[Machine]) -> None:
    """Call each machine that answered the check once more without the
    agent, and offer to keep IdentityAgent=none when every one answers.

    The check ran in the user's terminal, with the agent there and unlocked;
    the timers run under the user manager, whose agent may be locked, ask
    before each use of a key, or be missing. This call never stops init.
    """
    options = p.config().ssh_options
    if not answered or config.sets_option(options, "IdentityAgent"):
        return
    names = ", ".join(m.name for m in answered)
    print(f"\ncalling {names} again, without your ssh agent ({_NO_AGENT})...", flush=True)
    tried = [*options, "-o", "IdentityAgent=none"]
    with ThreadPoolExecutor(len(answered)) as pool:
        why = dict(zip((m.name for m in answered),
                       pool.map(lambda m: _bare_call(m, tried), answered)))
    failed = {name: said for name, said in why.items() if said is not None}
    if not failed:
        print(f"{names} {'answers' if len(answered) == 1 else 'answer'} without your ssh "
              "agent too. The timers run under your user manager, which may have the same "
              "agent: a locked agent would make each call wait, and one that asks before "
              "each use of a key would ask every hour. With "
              f"{_NO_AGENT} the calls never use it.")
        if ask.yes(f"Keep {_NO_AGENT} in the config?", default=True):
            p.ssh_options = f"{p.ssh_options} {_NO_AGENT}".strip()
        else:
            print("Not kept.")
        return
    print("Without your ssh agent "
          + ("this machine does" if len(failed) == 1 else "these machines do")
          + " not answer, so "
          + ("its calls need" if len(failed) == 1 else "their calls need") + " it:")
    for name, said in failed.items():
        print(f"  {name}: {said}")
    print("The timers have your agent only if your user manager does: then they wait "
          "while it is locked, or ask each time if it asks before each use of a key. "
          f"No {_NO_AGENT} is kept; see \"The timers and your ssh agent\" in the README.")


# On a viewer.


def viewer_text(main: str, ssh_options: str = "") -> str:
    """A viewer's config: main, and ssh_options when given."""
    out = ["# Fleet doctor's config on a viewer, written by fleetdoctor init. Every",
           "# command goes to the main machine, which holds the full config.",
           "",
           f"main = {_str(main)}"]
    if ssh_options:
        out.append(f"ssh_options = {_str(ssh_options)}")
    return "\n".join(out) + "\n"


def _version(cfg: Config) -> tuple[bool | None, str]:
    """Whether the main machine answered fleetdoctor --version: True and
    what it said; False and why not, when ssh exited 255 or gave no answer
    in time; None and why, when it answered as something else. OSError
    when ssh cannot be run."""
    try:
        done = subprocess.run(viewer.command(cfg, ["--version"]), capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=_REACH_TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"no answer in {_REACH_TIMEOUT}s"
    lines = [show.plain(x).strip()
             for x in done.stderr.decode(errors="replace").split("\n") if x.strip()]
    said = show.plain(done.stdout.decode(errors="replace")).strip()
    if done.returncode == collect.SSH_ERROR_RC:
        return False, lines[-1] if lines else "ssh exited 255"
    if done.returncode != 0 or not said.startswith("fleetdoctor "):
        return None, lines[-1] if lines else f"it exited {done.returncode}"
    return True, said


def reach(cfg: Config) -> tuple[bool, str]:
    """Whether the main machine answered fleetdoctor --version, and what it
    said, or why not.

    ssh exiting 255, or no answer in time, is not answered: other
    ssh_options can change that. InitError when it answered without Fleet
    doctor, which they cannot.
    """
    try:
        answered, said = _version(cfg)
    except OSError as e:
        raise InitError(f"cannot run ssh: {e.strerror}; nothing written") from None
    if answered is None:
        raise InitError(f"Fleet doctor is not installed on {cfg.main}: nothing answered "
                        f"as fleetdoctor at {cfg.main_command} ({said}). Install it "
                        "there and run fleetdoctor init again; nothing written")
    return answered, said


def _without_agent(main: str, options: str, path: Path) -> str:
    """The options, with IdentityAgent=none added when the main machine
    answers without the agent too and the user keeps it.

    The first call ran in the user's terminal, with the agent there and
    unlocked; the notification timer runs under the user manager, which may
    have the same agent. This call never stops init.
    """
    if config.sets_option(config.from_text(viewer_text(main, options), path).ssh_options,
                          "IdentityAgent"):
        return options
    tried = f"{options} {_NO_AGENT}" if options else _NO_AGENT
    print(f"asking {main} again, without your ssh agent ({_NO_AGENT})...", flush=True)
    try:
        answered, said = _version(config.from_text(viewer_text(main, tried), path))
    except OSError as e:
        answered, said = False, f"cannot run ssh: {e.strerror}"
    if answered:
        print(f"{main} answers without your ssh agent too. The notification timer runs "
              "under your user manager, which may have the same agent: a locked agent "
              "would make each call wait, and one that asks before each use of a key "
              f"would ask every 10 minutes. With {_NO_AGENT} the calls never use it.")
        if ask.yes(f"Keep {_NO_AGENT} in the config?", default=True):
            return tried
        print("Not kept.")
        return options
    if answered is None:
        said = f"it answered, but not as fleetdoctor: {said}"
    print(f"Without your ssh agent {main} does not answer ({said}), so the calls need "
          "it. The notification timer will use it if your user manager has it, "
          "waiting while it is locked, or asking each time if it asks before each use "
          'of a key: see "The timers and your ssh agent" in the README.')
    return options


def _main_label() -> str:
    """The main machine, picked from the other lines of the hosts file."""
    try:
        listed = config.hosts()
    except config.ConfigError as e:
        raise InitError(f"{e}. A viewer names the main machine there: copy the main "
                        "machine's hosts file here, which every Fleet tool shares, then "
                        "run fleetdoctor init again; nothing written") from None
    names = [m.name for m in listed if not m.local]
    if not names:
        raise InitError(f"{config.hosts_path()} lists no machine but this one; add the "
                        "main machine to it, then run fleetdoctor init again; nothing "
                        "written")
    print(f"Machines in {show.plain(str(config.hosts_path()))}:")
    for i, name in enumerate(names, 1):
        print(f"  {i}) {name}")
    while True:
        answer = ask.answer("Which one is the main machine? Number: ")
        if answer is None:
            raise InitError("no main machine given; nothing written")
        if answer.isdigit() and 1 <= int(answer) <= len(names):
            return names[int(answer) - 1]
        if answer:
            print(f"  a number from 1 to {len(names)}")


def _ssh_options(main: str, path: Path) -> str | None:
    """Options to try, which the config takes; None to stop."""
    while True:
        answer = ask.answer("ssh options to try, such as -o IdentityAgent=none, or Enter "
                         "to stop: ")
        if not answer:
            return None
        try:
            config.from_text(viewer_text(main, answer), path)
        except config.ConfigError as e:
            print(f"  {show.plain(str(e))}")
            continue
        return answer


def viewer_init(path: Path) -> int:
    """First run on a viewer."""
    main = _main_label()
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
    options = _without_agent(main, options, path)

    if cfg.machine is not None:
        print(f"This machine is {cfg.machine} in the hosts file, so a fix that needs your "
              "key runs here for it, without ssh.")
    text = viewer_text(main, options)
    print(f"\nThe config for {path}:\n")
    print(text)
    if not ask.yes(f"Write it to {path}?"):
        print("Nothing written.")
        return 0
    config.create(text, path)
    print(f"Written to {path}; every fleetdoctor command here now goes to {main}.")

    with _written(path, timers.NOTIFY, "fleetdoctor timers install --notify"):
        if _after_writing("\nInstall the notification timer, which raises "
                          f"{main}'s news here as desktop notifications every 10 "
                          "minutes?", default=True):
            try:
                timers.install(timers.NOTIFY)
            except timers.TimersError as e:
                raise InitError(f"{e}; the config is written, and fleetdoctor timers "
                                "install --notify tries again") from None
        else:
            print("Not installed; fleetdoctor timers install --notify installs it later.")
    return 0


def _machines() -> tuple[Machine, ...]:
    """The hosts file's machines, said aloud; this machine alone when there is
    no hosts file, which is written with the config."""
    path = config.hosts_path()
    where = show.plain(str(path))
    if not os.path.lexists(path):
        here = config.this_machine()
        if not config.is_alias(here.name):
            raise InitError(f"this machine's hostname, {show.plain(here.name)!r}, cannot be "
                            f"a machine's name in Fleet doctor; write {where} yourself "
                            "(HOSTS.md in the Fleet repo), then run fleetdoctor init again; "
                            "nothing written")
        print(f"There is no list of machines yet, {where}, which every Fleet tool "
              f"shares. It is written with this machine, {here.name}, when the config "
              "is; add your other machines to it then.\n")
        return (here,)
    try:
        listed = config.hosts()
    except config.ConfigError as e:
        raise InitError(f"{e}; nothing written") from None
    if not listed:
        raise InitError(f"{where} lists no machines; add them, then run fleetdoctor "
                        "init again; nothing written")
    said = ", ".join(f"{m.name} (this machine)" if m.local else m.name for m in listed)
    print(f"The machines are those in {where}, which every Fleet tool shares: {said}.")
    if not any(m.local for m in listed):
        print("None of them is this machine (a line with its hostname, or target "
              "local), so this machine is not checked.")
    print()
    return listed


def _is_viewer() -> bool:
    while True:
        answer = ask.answer("Is this the main machine, which holds the config and checks "
                         "the others, or a viewer, which asks the main machine? [M/v] ")
        if not answer or answer.lower() in ("m", "main"):
            return False
        if answer.lower() in ("v", "viewer"):
            return True
        print("  m or v")


def _after_writing(prompt: str, default: bool = False) -> bool:
    """ask.yes, for a question after the config is written: Ctrl-C is No."""
    try:
        return ask.yes(prompt, default)
    except ask.Stopped:
        return False


@contextlib.contextmanager
def _written(path: Path, which: Sequence[timers.Timer], install: str) -> Iterator[None]:
    """Ctrl-C in the block, after the config was written: stop.Stopped,
    saying the config is there and whether the timers are."""
    try:
        yield
    except stop.Stopped:
        raise
    except KeyboardInterrupt:
        try:
            some = bool(timers.found(which)[0])
        except OSError:
            some = True
        how = (f"the timers may be installed only in part: {install} installs them"
               if some else f"the timers were not installed: {install} installs them")
        raise stop.Stopped(f"stopped; the config is written to {path}, and {how}") from None


def init() -> int:
    path = config.config_path()
    if os.path.lexists(path):
        raise InitError(f"there is a config at {path} already, and init never replaces "
                        "one; fleetdoctor edit changes it")
    try:
        return viewer_init(path) if _is_viewer() else _main_init(path)
    except ask.Stopped:
        print("Nothing written.")
        return 0
    except stop.Stopped:
        raise
    except KeyboardInterrupt:
        raise stop.Stopped(_nothing(path)) from None


def _nothing(path: Path) -> str:
    """What Ctrl-C outside _written leaves: nothing, unless it came just as
    the config was written."""
    if os.path.lexists(path):
        return f"stopped; the config is written to {path}, and the timers were not installed"
    return "stopped; nothing written"


def _main_init(path: Path) -> int:
    """First run on the main machine."""
    print()
    home = Path.home()
    print("Fleet doctor looks around this machine and proposes a config for you to "
          "read. Nothing changes until you accept it.\n")

    p = Proposal(_machines())
    p.skip = _skip(p.hosts)

    print()
    p.stow_dir = _stow_dir(home)
    if p.stow_dir is not None:
        where = expand(p.stow_dir, home)
        p.packages = packages(where)
        p.repo = (where / ".git").exists()
    p.tools = tools(home)

    p.ssh_options = _main_ssh_options(p, path)
    _check(p)
    text = p.text()
    p.config()  # it loads, or this stops here
    print(f"\nThe proposed config, for {path}:\n")
    print(text)
    hosts = config.hosts_path()
    new_hosts = not os.path.lexists(hosts)
    also = f", and the list of machines to {hosts}" if new_hosts else ""
    if not ask.yes(f"Write it to {path}{also}?"):
        print("Nothing written.")
        return 0
    if new_hosts:
        try:
            config.ensure_hosts()
        except config.ConfigError as e:
            raise InitError(f"{e}; nothing written") from None
        print(f"Written {hosts}, with this machine in it; add your other machines there.")
    config.create(text, path)
    print(f"Written to {path}; fleetdoctor edit changes it, fleetdoctor check checks.")

    with _written(path, timers.TIMERS, "fleetdoctor timers install"):
        if _after_writing("\nInstall the timers: the hourly run, and the retry of "
                          "unreachable machines every 5 minutes?"):
            try:
                timers.install()
            except timers.TimersError as e:
                raise InitError(f"{e}; the config is written, and fleetdoctor timers "
                                "install tries again") from None
        else:
            print("Not installed; fleetdoctor timers install installs them later.")
    return 0
