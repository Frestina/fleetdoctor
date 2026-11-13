---
id: "048"
title: A time limit on each judge
milestone: M8 Loose ends
depends_on: ["040"]
---

# 048 A time limit on each judge

## Goal

A judge that runs too long makes its check unknown on the machines it
would have judged, and every other check still reports.

Found in the audit of 2026-11-13, and bounded by 040. A checked machine's
stow ignore lines are regular expressions Fleet doctor runs (Python `re`),
and one built to backtrack, such as `(a+)+b` against a long name, takes
hours. Since 040 the run then ends at the unit's 30-minute limit and the
results go stale: safe, but every check on every machine stops because of
one line on one machine. Python cannot stop a thread, so the limit needs
the judging done where it can be stopped.

## Spec

- [Security](../SPEC.md#security): each judge's 30-second limit, "judging
  took over 30s"
- [The check contract](../SPEC.md#the-check-contract): a machine reads
  clean only when every check came back complete and its judge found
  nothing
- [What must never happen](../SPEC.md#what-must-never-happen), rules 1
  and 3

## Scope

- `run.judge` (and the re-check in `fix`, `diff` and `init`, which judge
  too): each check's judge runs in a child process with a 30-second limit.
  One that passes it is killed, and each machine it would have judged gets
  that check unknown, "judging took over 30s". The results lock is held
  for no longer than the judges' limits allow.
- Facts and findings cross to and from the child as JSON or another plain
  format, not pickle of anything from the far side.
- The children run under the same `nice` as the run (rule 3), and no more
  of them at once than the machine has CPUs.
- A run with no slow judge takes about as long as now: measure a run of
  the test fleet before and after, and say both in the handover.

## Not in this ticket

- Limiting which regular expressions an ignore list may hold: they are
  stow's (Perl's), and refusing some would read a real layout wrong.

## Done when

- [ ] A test: one machine's `.stow-local-ignore` holds `(a+)+b` and the
      package a file of 40 `a`s; with the limit patched to 1 second, the
      run ends within a few seconds, the stow check is unknown on that
      machine with the reason, and the file, repo and other checks report
      as usual on every machine.
- [ ] A judge that raises is unknown as before.
- [ ] The before and after timings are in the handover.
- [ ] The whole suite passes, with no test slower by more than a second
      or so (say any that is).
