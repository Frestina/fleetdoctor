"""Carrying out fixes (ticket 013): one call per machine, re-checked in it, logged.

Each fix kind has a fixed bash template beside its check
(checks/<check>/fix-*.sh), and that check's fix() turns a finding into a
Step: the template and the variables it needs. Values that came from a
checked machine (paths, package names, subjects) are checked there against
what the config covers, then reach the template only as shell-quoted
variables (collect.py), never pasted into it. A finding that no longer fits
is refused, and its fix does not run.

All the fixes for one machine travel in one call, each framed like a
collector (sh/frame.sh), followed by the collectors of the checks they
affect. A finding is fixed only when its fix exited 0 and the re-check came
back complete without it; otherwise it failed, with the reason. A clean exit
alone never counts (rule 1). The results are recorded as a run of that
machine records them, with the fixed and failed findings marked, and every
attempt gets a line in the log.

Every call's script is built before any call is made, so fixes too large to
send stop the command before anything runs, never part way. file.copy reads
the file from its source first, in a call of its own that changes nothing.

A destructive fix (ticket 014) runs only for a finding whose diff the user
was shown (diff.py), and gets from it what was shown as lost (fd_lost, in
sh/shown.sh): its template checks that is still what is there before it
destroys anything, so a file edited since is never lost unseen.

A needs-key fix (ticket 015) never runs in Fleet doctor's own call, which
carries no key: apply() refuses it, failed, unless it is given in_front,
which runs it in front of the user with their own ssh (key.py). Then the
machine's call holds only its re-check, with the other fixes for it.

A call holds its machine's lock, as a run's does, so fixes never overlap a
run or another fix on the same machine. For a needs-key fix the lock is held
from before it runs in front of the user until its re-check is done. One
with a Step.then, such as git.push from a machine other than the main one,
holds the main machine's lock as well while it and its then run (ticket
024), so no run reads the main machine's clone while it fetches.

Ctrl-C while the fixes run (ticket 044) stops every call as at its
deadline (stop.calls): a fix that was running fails, "stopped", one done
fails or is fixed by its re-check as for a call cut off there, and a call
not made yet is not made. No needs-key fix starts after it, though one
running gets the Ctrl-C itself (key.py). The results are recorded and every
attempt logged all the same, and then apply raises Stopped.
"""

import base64
import contextlib
import dataclasses
import datetime
import hashlib
import math
import os
import re
import socket
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fleetdoctor import collect, locks, results, run, stop
from fleetdoctor.checks import CONTROL, Check, fields, shown
from fleetdoctor.config import Config, Machine
from fleetdoctor.findings import ACROSS, Finding, Fix

LOG = "log"
# Bytes of a file file.copy carries. The bytes travel base64 in the fix's
# bash -c argument, which collect.py keeps under 100,000 bytes with the
# template; 64 KiB is 87,384 bytes of base64.
COPY_MAX = 64 * 1024
_MODE = re.compile(r"[0-7]{1,4}")
# fd_lost and fd_show, for destructive fixes and the reads behind diffs.
SHOWN = Path(collect.__file__).resolve().parent / "sh" / "shown.sh"
# What it takes to run a needs-key fix in front of the user (key.run): its
# machine, finding, fix and step. Returns None when it exited 0, else why not.
InFront = Callable[[Machine, Finding, "Fix", "Step"], str | None]


class FixError(Exception):
    """Nothing was run. str() is the message to show."""


class Refused(Exception):
    """One fix cannot run as things stand. str() is why."""


class Stopped(stop.Stopped):
    """Ctrl-C while the fixes ran. outcomes: each fix's, as recorded and
    logged, in the order chosen."""

    def __init__(self, outcomes: Sequence["Outcome"]):
        fixed = sum(o.fixed for o in outcomes)
        super().__init__(
            f"stopped while the fixes ran: {fixed} fixed, {len(outcomes) - fixed} not, "
            "each as it says above and in the fix log; fleetdoctor check looks again")
        self.outcomes = list(outcomes)


@dataclass(frozen=True)
class Read:
    """A file to read from its source machine before a fix can run.

    code reads it there and prints `content <base64> <mode>`. The bytes must
    hash to sha256, what the check found, and reach the fix as FD_CONTENT,
    with the file's permission bits, octal, as FD_MODE.
    """

    machine: str
    code: str
    variables: Mapping[str, str]
    sha256: str


@dataclass(frozen=True)
class Then:
    """What runs on the main machine, without ssh, right after a needs-key
    fix on another machine exited 0, in front of the user like it (key.run).

    git.push has one (ticket 024): the main machine's clone fetches, so the
    re-check can place what was pushed. code may write its error to the file
    $FD_ERR names; its first line is then the reason. what names it, as
    "the fetch of origin into anvil's ~/dotfiles".
    """

    code: str
    variables: Mapping[str, str]
    what: str


@dataclass(frozen=True)
class Step:
    """One fix, ready to run on its finding's machine.

    code: the kind's template. variables: its FD_ values, set shell-quoted
        before it. recheck: the id of the check whose collector runs again
        after it. read: a file it needs from another machine first. guarded:
        the variables a destructive fix takes from the diff the user was
        shown (diff.Diff.guard), which it checks against what is there.
        then: what runs on the main machine after a needs-key fix exited 0.
    """

    code: str
    variables: Mapping[str, str | tuple[str, ...]]
    recheck: str
    read: Read | None = None
    guarded: tuple[str, ...] = ()
    then: Then | None = None


@dataclass(frozen=True)
class Outcome:
    """What one fix did. said: the lines it printed, when it ran and exited 0."""

    finding: Finding
    fix: Fix
    fixed: bool
    reason: str | None = None  # why it failed
    said: tuple[str, ...] = ()


def in_home(path: str) -> str:
    """A ~/... path, relative to $HOME, or Refused.

    No empty, . or .. parts, and no control characters: what reaches a
    template is a plain path inside $HOME.
    """
    if not path.startswith("~/") or CONTROL.search(path):
        raise Refused(f"{shown(path)} is not a path in ~")
    rel = path[2:]
    if any(p in ("", ".", "..") for p in rel.split("/")):
        raise Refused(f"{shown(path)} is not a plain path in ~ (an empty, . or .. part)")
    return rel


def step(finding: Finding, fix: Fix, config: Config) -> Step:
    """The step for one fix, from its finding and the config as it is now."""
    # Imported here: each check's module imports Step from this one.
    from fleetdoctor.checks import bin as bin_check
    from fleetdoctor.checks import file, repo, stow, user

    if finding.machine == ACROSS or finding.machine not in config.machine_names:
        raise Refused(f"{shown(finding.machine)} is not a machine in the config")
    if fix.kind.startswith("stow."):
        return stow.fix(finding, fix, config)
    if fix.kind == "file.copy":
        return file.fix(finding, fix, config)
    if fix.kind in ("git.push", "git.pull-ff"):
        return repo.fix(finding, fix, config)
    if fix.kind.startswith("bin."):
        return bin_check.fix(finding, fix, config)
    if fix.kind.startswith(user.judge.PREFIX):
        return user.fix(finding, fix, config)
    raise Refused(f"{fix.kind} is not supported yet")


def prepare(config: Config, checks: Sequence[Check], finding: Finding, fix: Fix) -> Step:
    """The step for one fix, with its re-check running on its machine, or Refused.

    What a destructive fix takes from its diff is added by apply.
    """
    s = step(finding, fix, config)
    check = next((c for c in checks if c.id == s.recheck), None)
    machine = next(m for m in config.machines if m.name == finding.machine)
    if check is None or not check.applies_to(machine):
        raise Refused(f"its check, {shown(s.recheck)}, does not run on "
                      f"{finding.machine} in the config now")
    return s


def apply(
    config: Config,
    checks: Sequence[Check],
    chosen: Sequence[tuple[Finding, Fix]],
    *,
    diffs: Mapping[str, Mapping[str, str]] | None = None,
    in_front: InFront | None = None,
    requested_from: str | None = None,
    deadline: float = collect.DEADLINE,
    limit: int = collect.OUTPUT_LIMIT,
    state_dir: Path | None = None,
) -> list[Outcome]:
    """Carry out each chosen fix, record the results and log every attempt.

    chosen holds each finding with the fix to run, which the user has
    approved. diffs maps the id of each finding whose diff the user was
    shown to that diff's guard (diff.Diff.guard); a destructive fix runs
    only for those. A needs-key fix runs only through in_front, one at a
    time, from this thread; without it, it fails. requested_from is the
    machine the user asked from, for the log: by default the main machine.
    Returns an outcome for each, in the same order. Raises
    FixError, with nothing run, when the fixes for a machine are too large
    for one call, and Stopped, with the outcomes, on Ctrl-C while they ran.
    """
    diffs = {} if diffs is None else diffs
    state_dir = results.state_dir() if state_dir is None else state_dir
    if requested_from is None:
        requested_from = next((m.name for m in config.machines if m.local),
                              socket.gethostname())
    machines = {m.name: m for m in config.machines}
    outcomes: dict[int, Outcome] = {}
    steps: dict[int, Step] = {}
    for i, (finding, fix) in enumerate(chosen):
        try:
            if fix.fix_class == "needs_key" and in_front is None:
                raise Refused("it needs your key, which Fleet doctor's own calls "
                              "never carry; fleetdoctor fix runs it in front of you")
            s = prepare(config, checks, finding, fix)
            if fix.fix_class == "destructive":
                guard = diffs.get(finding.id)
                if guard is None or any(not guard.get(v) for v in s.guarded):
                    raise Refused("it is destructive, and what it would change "
                                  "was not shown first")
                s = dataclasses.replace(
                    s, variables={**s.variables, **{v: guard[v] for v in s.guarded}})
            steps[i] = s
        except Refused as e:
            outcomes[i] = Outcome(finding, fix, False, str(e))

    calls: dict[str, _Call] = {}
    for i, s in steps.items():
        finding, fix = chosen[i]
        call = calls.setdefault(finding.machine, _Call(machines[finding.machine]))
        (call.keyed if fix.fix_class == "needs_key" else call.steps)[i] = s
    worst = {"FD_CONTENT": "A" * (4 * math.ceil(COPY_MAX / 3)), "FD_MODE": "7777"}
    for call in calls.values():
        try:
            collect.build_script(call.checks(checks, dict.fromkeys(call.steps, worst)),
                                 "0" * 32)
        except ValueError as e:
            raise FixError(f"the fixes for {call.machine.name} do not fit in one "
                           f"call ({e}); nothing was run") from None

    started = datetime.datetime.now(datetime.timezone.utc)
    with stop.calls() as stopped:
        visits = _calls(config, checks, chosen, steps, outcomes, calls, machines,
                        in_front, deadline, limit, state_dir)

    try:
        with results.writing(state_dir, deadline, "nothing was written, though the "
                             "fixes ran; fleetdoctor check looks again"):
            path = state_dir / results.FILE
            new = _record(results.load(path), config, checks, calls, visits, started)
            for name, call in calls.items():
                for i in (*call.steps, *call.keyed):
                    outcomes[i] = _outcome(i, chosen[i], call, visits.get(name), new,
                                           deadline, stopped.came)
            _mark(new, config, checks, [outcomes[i] for i in sorted(outcomes)])
            results.save(new, path)
    except BaseException as e:
        why = ("stopped before its outcome was recorded"
               if isinstance(e, KeyboardInterrupt)
               else f"its outcome could not be recorded: {type(e).__name__}: {e}")
        for i in steps:
            outcomes.setdefault(i, Outcome(*chosen[i], False, why))
        raise
    finally:
        _log(state_dir, [outcomes[i] for i in sorted(outcomes)], requested_from)
    done = [outcomes[i] for i in range(len(chosen))]
    if stopped.came:
        raise Stopped(done)
    return done


def _calls(
    config: Config,
    checks: Sequence[Check],
    chosen: Sequence[tuple[Finding, Fix]],
    steps: Mapping[int, Step],
    outcomes: dict[int, Outcome],
    calls: Mapping[str, "_Call"],
    machines: Mapping[str, Machine],
    in_front: InFront | None,
    deadline: float,
    limit: int,
    state_dir: Path,
) -> dict[str, collect.MachineFacts | None]:
    """Make the calls: the reads file.copy needs, the needs-key fixes in
    front of the user, then each machine's fix call. Returns machine name to
    what its call found, or None when it was not made (busy, or stopped)."""
    contents = _read(config, machines, chosen, steps, outcomes, deadline, limit,
                     state_dir)
    for call in calls.values():
        call.steps = {i: s for i, s in call.steps.items() if i not in outcomes}

    def lock(name: str):
        return locks.held(state_dir / "locks" / f"{name}.lock", wait=deadline)

    held: dict[str, bool] = {}  # machines whose lock is held already: whether got
    main = next((m.name for m in config.machines if m.local), None)

    def also_main(s: Step):
        # A step whose `then` runs on the main machine holds its lock too, from
        # before the step until the then is done: both may run in one window.
        # Without a main machine in the config, no run takes a lock for it.
        if s.then is None or main is None:
            return contextlib.nullcontext(True)
        return contextlib.nullcontext(held[main]) if main in held else lock(main)

    def visit(call: _Call) -> collect.MachineFacts | None:
        name = call.machine.name
        with contextlib.nullcontext(held[name]) if name in held else lock(name) as got:
            if not got or stop.requested():
                return None
            return collect.collect(
                call.machine, call.checks(checks, contents), config.ssh_options,
                deadline, limit, may_be_empty=[_fix_id(i) for i in call.steps],
            )

    todo = [c for c in calls.values() if c.steps or c.keyed]
    with contextlib.ExitStack() as stack:
        # Needs-key fixes first, one at a time, each machine's lock held from
        # before its fixes run until its call is done.
        for call in todo:
            if call.keyed:
                held[call.machine.name] = got = stack.enter_context(lock(call.machine.name))
                if got:
                    for i, s in call.keyed.items():
                        if stop.requested():
                            break
                        with also_main(s) as both:
                            call.ran[i] = in_front(call.machine, *chosen[i], s) if both else (
                                f"busy: another run or fix held {main} past the "
                                f"{deadline:g}s deadline; nothing was run")
        with ThreadPoolExecutor(max(len(todo), 1)) as pool:
            return dict(zip((c.machine.name for c in todo), pool.map(visit, todo)))


@dataclass
class _Call:
    """One machine's fix call: its steps by their place in the chosen list.

    steps run in the call. keyed are needs-key fixes, run in front of the
    user before it, and ran holds what each did (InFront's answer); the
    call only re-checks them.
    """

    machine: Machine
    steps: dict[int, Step] = field(default_factory=dict)
    keyed: dict[int, Step] = field(default_factory=dict)
    ran: dict[int, str | None] = field(default_factory=dict)

    def rechecks(self, checks: Sequence[Check]) -> list[Check]:
        """The checks to run again, in the config's order."""
        ids = {s.recheck for s in (*self.steps.values(), *self.keyed.values())}
        return [c for c in checks if c.id in ids]

    def checks(self, checks: Sequence[Check],
               contents: Mapping[int, Mapping[str, str]]) -> list[Check]:
        """The fixes, framed as checks, then the re-checks."""
        fixes = [
            Check(
                _fix_id(i), s.code,
                variables={**s.variables, **(contents[i] if s.read else {})},
                machines=(self.machine.name,),
            )
            for i, s in self.steps.items()
        ]
        return fixes + self.rechecks(checks)


def _fix_id(i: int) -> str:
    # Check ids hold no such prefix, so a fix's frame is never taken for a check's.
    return f"fix:{i}"


def _read(
    config: Config,
    machines: Mapping[str, Machine],
    chosen: Sequence[tuple[Finding, Fix]],
    steps: Mapping[int, Step],
    outcomes: dict[int, Outcome],
    deadline: float,
    limit: int,
    state_dir: Path,
) -> dict[int, dict[str, str]]:
    """Read the files steps need, one call per source machine.

    Returns step index to the variables the fix gets from the read:
    FD_CONTENT and FD_MODE. A file that cannot be read, or that changed
    since the check, fails its fix here.
    """
    sources: dict[str, dict[int, Read]] = {}
    for i, s in steps.items():
        if s.read is not None:
            sources.setdefault(s.read.machine, {})[i] = s.read
    contents: dict[int, dict[str, str]] = {}
    got = reads(config, {
        machines[name]: [Check(f"read:{i}", r.code, r.variables, machines=(name,))
                         for i, r in rs.items()]
        for name, rs in sources.items()
    }, deadline, limit, state_dir)
    for name, facts in got.items():
        for i, r in sources[name].items():
            try:
                contents[i] = _content(facts, i, r, deadline)
            except Refused as e:
                outcomes[i] = Outcome(*chosen[i], False, f"cannot copy it from {name}: {e}")
    return contents


def reads(
    config: Config,
    calls: Mapping[Machine, Sequence[Check]],
    deadline: float,
    limit: int,
    state_dir: Path,
) -> dict[str, collect.MachineFacts | None]:
    """Run code that changes nothing: one call per machine, in parallel.

    Each call holds its machine's lock, as a run's does. Returns machine
    name to its facts, or None when another run or fix held the lock past
    the deadline, or Ctrl-C came first (stop.calls).
    """
    def visit(machine: Machine) -> collect.MachineFacts | None:
        lock = state_dir / "locks" / f"{machine.name}.lock"
        with locks.held(lock, wait=deadline) as got:
            if not got or stop.requested():
                return None
            return collect.collect(machine, calls[machine], config.ssh_options,
                                   deadline, limit)

    with ThreadPoolExecutor(max(len(calls), 1)) as pool:
        return dict(zip((m.name for m in calls), pool.map(visit, calls)))


def _content(facts: collect.MachineFacts | None, i: int, r: Read,
             deadline: float) -> dict[str, str]:
    if facts is None and stop.requested():
        raise Refused(f"{stop.REASON} before it was read")
    if facts is None:
        raise Refused(f"busy: another run or fix held it past the {deadline:g}s deadline")
    if facts.unreachable is not None:
        raise Refused(f"unreachable: {facts.unreachable}")
    rid = f"read:{i}"
    if rid in facts.unknown:
        raise Refused(facts.unknown[rid])
    try:
        [line] = facts.facts[rid]
        kind, data, mode = fields(line)
        if kind != "content" or not _MODE.fullmatch(mode):
            raise ValueError(kind)
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise Refused("it did not read back as a file") from None
    if len(raw) > COPY_MAX or "sha256:" + hashlib.sha256(raw).hexdigest() != r.sha256:
        raise Refused("it has changed since the check; check again first")
    # Only the permission bits: no setuid, setgid or sticky bit travels.
    return {"FD_CONTENT": data, "FD_MODE": f"{int(mode, 8) & 0o777:o}"}


def _record(
    old: results.Results,
    config: Config,
    checks: Sequence[Check],
    calls: Mapping[str, _Call],
    visits: Mapping[str, collect.MachineFacts | None],
    started: datetime.datetime,
) -> results.Results:
    """The results after the fix calls, as a run of those machines records them.

    A machine reached keeps the facts of the checks not run again. A busy
    machine is left as it was: its fixes did not run.
    """
    seen: dict[str, collect.MachineFacts] = {}
    for name, facts in visits.items():
        if facts is None:
            continue
        if facts.unreachable is not None:
            seen[name] = facts
            continue
        again = {c.id for c in calls[name].rechecks(checks)}
        before = old.machines.get(name)
        kept = {} if before is None else before.facts
        unknown = {} if before is None else before.unknown
        seen[name] = collect.MachineFacts(
            facts.machine, facts.checked_at,
            facts={**{c: v for c, v in kept.items() if c not in again},
                   **{c: v for c, v in facts.facts.items() if c in again}},
            unknown={**{c: v for c, v in unknown.items() if c not in again},
                     **{c: v for c, v in facts.unknown.items() if c in again}},
        )
    return run.record(old, config.machines, checks, seen, busy="", full=False,
                      now=started, leaves=config.leaves)


def _outcome(
    i: int,
    chosen: tuple[Finding, Fix],
    call: _Call,
    facts: collect.MachineFacts | None,
    new: results.Results,
    deadline: float,
    stopped: bool = False,
) -> Outcome:
    """Fixed only when the fix exited 0 and a complete re-check lacks the finding.

    new is the results as recorded after the call. Where a run recorded its
    machine since, that run's call came after this one, so it judges the
    fix too. stopped: Ctrl-C came while the fixes ran, so a call not made
    was not made for that.
    """
    def failed(why: str) -> Outcome:
        return Outcome(*chosen, False, why)

    finding = chosen[0]
    if facts is None and not stopped:
        return failed(f"busy: another run or fix held {call.machine.name} past the "
                      f"{deadline:g}s deadline; nothing was run")
    if i in call.keyed:
        if i not in call.ran:
            return failed(f"{stop.REASON} before it ran" if stopped else "it did not run")
        if call.ran[i] is not None:
            return failed(call.ran[i])
    if facts is None:
        return failed(f"{stop.REASON} before its re-check" if i in call.keyed
                      else f"{stop.REASON} before it ran")
    if facts.unreachable is not None:
        return failed(f"unreachable: {facts.unreachable}")
    if _fix_id(i) in facts.unknown:
        return failed(facts.unknown[_fix_id(i)])
    recheck = (call.steps.get(i) or call.keyed[i]).recheck
    r = new.machines.get(call.machine.name)
    why = facts.unknown.get(recheck) or (r.unknown.get(recheck) if r else None)
    if why is None and (r is None or recheck not in r.facts):
        why = "it did not run"
    if why is not None:
        return Outcome(*chosen, False, f"the re-check is unknown: {why}",
                       tuple(facts.facts.get(_fix_id(i), ())))
    said = tuple(facts.facts.get(_fix_id(i), ()))
    if any(f.id == finding.id for f in new.findings):
        return Outcome(*chosen, False, "the re-check still finds it", said)
    return Outcome(*chosen, True, said=said)


def _mark(new: results.Results, config: Config, checks: Sequence[Check],
          outcomes: Sequence[Outcome]) -> None:
    """Mark each attempted finding fixed or failed, and judge the machines again."""
    where = {f.id: n for n, f in enumerate(new.findings)}
    for o in outcomes:
        state = "fixed" if o.fixed else "failed"
        n = where.get(o.finding.id)
        if n is None:
            where[o.finding.id] = len(new.findings)
            new.findings.append(dataclasses.replace(o.finding, state=state))
        else:
            new.findings[n] = dataclasses.replace(new.findings[n], state=state)
    for machine in config.machines:
        r = new.machines.get(machine.name)
        if r is not None and r.state != "unreachable" and r.error is None:
            r.state = results.machine_state(
                machine.name, [c.id for c in checks if c.applies_to(machine)],
                r.facts, r.unknown, new.findings,
            )


def _log(state_dir: Path, outcomes: Sequence[Outcome], requested_from: str) -> None:
    """One line per attempt: time, machine, fix kind, subject, from where, outcome.

    Fields are separated by tabs. Text from a checked machine has its
    control characters written \\xNN, so each attempt stays on its line.
    """
    if not outcomes:
        return
    now = results.stamp(datetime.datetime.now(datetime.timezone.utc))
    lines = []
    for o in outcomes:
        outcome = "fixed" if o.fixed else f"failed: {o.reason}"
        lines.append("\t".join(shown(x) for x in (
            now, o.finding.machine, o.fix.kind, o.finding.subject, requested_from, outcome,
        )) + "\n")
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(state_dir / LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC,
                 0o600)
    try:
        os.write(fd, "".join(lines).encode())
    finally:
        os.close(fd)
