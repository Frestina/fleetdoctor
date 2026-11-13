"""One run: collect from machines, judge, and record the results.

Each machine's call holds that machine's lock, so runs, retries and fixes
never overlap on one machine. A run that cannot get the lock within the call
deadline records the machine as unknown for this run, never as clean. The
results are then read, changed and written under the results lock, which a
run waits for up to the call deadline too, and then stops with an error,
writing nothing.

Judges see the newest facts of every machine: this run's where it reached the
machine, otherwise those of the last call that did. Only the machines this
run reached get new findings; the others keep theirs. Every finding is then
open or left as the config's "leave it" rules say.

Each judge runs in a child process with a time limit (judging.py), so the
results lock is held for no longer than the judges' limits allow.

Ctrl-C while the calls are out stops them all (stop.calls), and the run
then raises KeyboardInterrupt, writing nothing, as a run stopped by its
time limit does.
"""

import dataclasses
import datetime
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fleetdoctor import collect, judging, locks, results, stop
from fleetdoctor.checks import Check
from fleetdoctor.config import Leave, Machine
from fleetdoctor.findings import Finding, Judgement, leave
from fleetdoctor.results import MachineResult, Results

LOCKS = "locks"  # in the state dir: <machine>.lock for each machine's calls


def run(
    machines: Sequence[Machine],
    checks: Sequence[Check],
    only: Sequence[str] | None = None,
    *,
    ssh_options: Sequence[str] = (),
    leaves: Sequence[Leave] = (),
    deadline: float = collect.DEADLINE,
    limit: int = collect.OUTPUT_LIMIT,
    state_dir: Path | None = None,
) -> Results:
    """Check `only` those machines, or all of them, and record the results.

    machines is the whole machine list from the config. Returns the results
    as written. KeyboardInterrupt, with nothing written, on Ctrl-C.
    """
    names = [m.name for m in machines]
    if only is None:
        targets = list(machines)
    else:
        unknown = [n for n in only if n not in names]
        if unknown:
            raise ValueError(f"not a machine Fleet doctor checks: {', '.join(unknown)}")
        targets = [m for m in machines if m.name in only]
    state_dir = results.state_dir() if state_dir is None else state_dir
    started = _now()

    def visit(machine: Machine) -> collect.MachineFacts | None:
        return locked(machine, checks, ssh_options, deadline, limit, state_dir)

    with stop.calls() as stopped, ThreadPoolExecutor(max(len(targets), 1)) as pool:
        visits = dict(zip((m.name for m in targets), pool.map(visit, targets)))
    if stopped.came:
        raise KeyboardInterrupt

    busy = f"busy: another run or fix held the machine past the {deadline:g}s deadline"
    path = state_dir / results.FILE
    with results.writing(state_dir, deadline):
        new = record(results.load(path), machines, checks, visits, busy,
                     full=len(targets) == len(machines), now=started, leaves=leaves)
        results.save(new, path)
    return new


def lock(state_dir: Path, name: str) -> Path:
    """The lock a call to the machine named name holds."""
    return state_dir / LOCKS / f"{name}.lock"


def locked(machine: Machine, checks: Sequence[Check], ssh_options: Sequence[str],
           deadline: float, limit: int, state_dir: Path) -> collect.MachineFacts | None:
    """collect.collect, with the machine's lock held for the call. None when
    another run or fix held the lock past the deadline, or Ctrl-C came first
    (stop.calls)."""
    with locks.held(lock(state_dir, machine.name), wait=deadline) as got:
        if not got or stop.requested():
            return None
        return collect.collect(machine, checks, ssh_options, deadline, limit)


def record(
    old: Results,
    machines: Sequence[Machine],
    checks: Sequence[Check],
    visits: dict[str, collect.MachineFacts | None],
    busy: str,
    full: bool,
    now: datetime.datetime,
    leaves: Sequence[Leave] = (),
) -> Results:
    """The results after a run that started at `now`.

    visits holds None for a machine left busy. A visit older than the stored
    result for its machine counts as no visit.
    """
    names = {m.name for m in machines}
    # A run records only once all its machines are done, so a run that
    # overlapped it may already have recorded a newer result for one of them.
    # That one stays: an older view must not undo it (rule 1).
    visits = {n: v for n, v in visits.items() if not _older(v, old.machines.get(n), now)}
    reached = {n: v for n, v in visits.items() if v is not None and v.unreachable is None}

    # Machines no longer in the config, and their findings, go.
    kept = {n: r for n, r in old.machines.items() if n in names}
    newest = {n: r.facts for n, r in kept.items()}
    newest.update((n, v.facts) for n, v in reached.items())
    judged, judged_unknown = judge(machines, checks, newest)

    out: dict[str, MachineResult] = {}
    for machine in machines:
        name = machine.name
        before = kept.get(name, MachineResult(state="unknown"))
        if name not in visits:
            if name in kept:
                out[name] = dataclasses.replace(before)
            continue
        visit = visits[name]
        if visit is None:
            applicable = [c.id for c in checks if c.applies_to(machine)]
            out[name] = dataclasses.replace(
                before, state="unknown", error=busy,
                unknown=dict.fromkeys(applicable, busy),
            )
        elif visit.unreachable is not None:
            out[name] = dataclasses.replace(
                before, state="unreachable", error=visit.unreachable,
            )
        else:
            out[name] = MachineResult(
                state="unknown",  # set below, once the findings are known
                last_checked=visit.checked_at,
                facts=dict(visit.facts),
                unknown={**visit.unknown, **judged_unknown.get(name, {})},
            )

    first_seen = {f.id: f.first_seen for f in old.findings}
    fresh = {
        f.id: dataclasses.replace(f, first_seen=first_seen.get(f.id) or now)
        for f in judged
        if set(f.machines) & reached.keys()
    }
    findings = leave([
        f for f in old.findings
        if not set(f.machines) & reached.keys()
        and set(f.machines) <= names
        and f.id not in fresh
    ] + list(fresh.values()), leaves)

    for machine in machines:
        r = out.get(machine.name)
        if r is not None and r.state != "unreachable" and r.error is None:
            r.state = results.machine_state(
                machine.name, [c.id for c in checks if c.applies_to(machine)],
                r.facts, r.unknown, findings,
            )

    return Results(
        last_full_run=now if full else old.last_full_run,
        machines=out,
        findings=findings,
    )


def judge(
    machines: Sequence[Machine],
    checks: Sequence[Check],
    facts: dict[str, dict[str, tuple[str, ...]]],
) -> tuple[list[Finding], dict[str, dict[str, str]]]:
    """Run every check's judge on the facts it has, each in a child process
    with a time limit (judging.py).

    Returns the findings, and machine name to check id to why that check is
    unknown there. A judge that fails or passes its limit, or a check
    without one, makes each machine it would have judged unknown (rule 1).
    """
    asked: list[tuple[Check, dict[str, tuple[str, ...]]]] = []
    for check in checks:
        given = {
            m.name: facts[m.name][check.id]
            for m in machines
            if check.applies_to(m) and check.id in facts.get(m.name, {})
        }
        if given:
            asked.append((check, given))
    judged = iter(judging.judge_all([(c.judge, g) for c, g in asked if c.judge is not None]))
    findings: list[Finding] = []
    unknown: dict[str, dict[str, str]] = {}
    for check, given in asked:
        if check.judge is None:
            verdict = Judgement(unknown={m: "has no judge" for m in given})
        else:
            verdict = next(judged)
        for machine, reason in verdict.unknown.items():
            if machine in given:
                unknown.setdefault(machine, {})[check.id] = reason
        findings.extend(verdict.findings)
    return findings, unknown


def _older(
    visit: collect.MachineFacts | None,
    stored: MachineResult | None,
    started: datetime.datetime,
) -> bool:
    """Whether the stored result is newer than this visit.

    A visit that reached the machine is as old as its call. One that did not
    (busy, unreachable) is as old as the run, started at `started`.
    """
    if stored is None or stored.last_checked is None:
        return False
    if visit is not None and visit.unreachable is None:
        return visit.checked_at < stored.last_checked
    return stored.last_checked > started


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)
