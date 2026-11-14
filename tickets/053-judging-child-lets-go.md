---
id: "053"
title: A judging child lets go of the run's locks
milestone: M9 Second sweep
depends_on: ["048"]
---

# 053 A judging child lets go of the run's locks

## Goal

A run killed while a judge's child is working leaves no lock held after it
and nothing working on for long.

Found in 048's review. A judge's forked child (`judging._start`) inherits
every descriptor the run has open, the results lock and any machine lock
among them. Kill the run while a child is still matching a slow ignore list
(`kill -9`, or SIGTERM, whose default skips the cleanup that kills the
children) and the child keeps those locks for as long as the regex takes.
That can be hours. Every later run then waits the 60s call deadline and
stops, exit 2. That is safe, and the results go stale, which is news, but
checking stops. The child also keeps a CPU busy all that time, under
`nice` but on the main machine where the long-running service runs (rule 3).
systemd's time limit kills the whole unit, children included, so only a
run started by hand can be hit by this.

## Spec

- [Security](../SPEC.md#security): a judge's child keeps none of the run's
  open files but its pipe, and ends itself a few seconds after its limit
- [When it runs](../SPEC.md#when-it-runs): the locks
- [What must never happen](../SPEC.md#what-must-never-happen), rules 1
  and 3

## Scope

- In the child, right after the fork: close every descriptor but the write
  end of its pipe, and point stdin, stdout and stderr at `/dev/null`, so it
  holds no lock and no pipe a caller reads. `os.closerange` around the one
  kept is enough.
- In the child: `SIGALRM` back to its default, and `signal.alarm` set a few
  seconds past the judge's limit, so the kernel ends a child whose run is
  gone. The default action needs no Python handler to run, so it works
  while a regex holds the interpreter.
- The run still kills its children at the limit as now. The alarm only
  matters when the run is gone.

## Not in this ticket

- Holding one lock for a whole run (backlog, "A run between its locks").

## Done when

- [ ] A test: a judge that sleeps past a patched 1-second limit, started
      from a process that holds a lock file; kill that process with
      SIGKILL while the child works; the lock can be taken at once, and
      the child is gone within the limit plus the alarm's margin.
- [ ] A test: the child's open descriptors (`/proc/self/fd`) are only its
      pipe and the three standard ones on `/dev/null`.
- [ ] Judging with no slow judge takes about as long as before (say the
      timings in the handover).
- [ ] The whole suite passes.
