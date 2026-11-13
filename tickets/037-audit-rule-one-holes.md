---
id: "037"
title: Two ways a machine reads clean without knowing
milestone: M7 After the audit
depends_on: ["003", "008"]
---

# 037 Two ways a machine reads clean without knowing

## Goal

Close the two rule 1 holes the audit of 2026-11-13 found: a stowed config
file that cannot be read, and a collector's background job printing into
the next check's frame. After this, both read unknown.

**An unreadable stowed file.** In `checks/file/judge.py`, a `[[file]]` path
that a stow package owns on a machine counts in the comparison only when
its content was read, and is otherwise skipped with no unknown. A dotfile
in the stow dir made root-owned with mode 600 (by `sudo vim`, say) drops
that machine out of the comparison: the stow check reads it stowed, the
others are compared among themselves, and every machine can read clean
while nobody has seen what that one holds. The unstowed branch already
makes the same case unknown.

**A background job in a check.** `fd_run` in `sh/frame.sh` waits only for
the collector's stderr to close. A background child with its stderr
redirected keeps the call's stdout and goes on printing after `@@end`.
Reproduced with `frame.sh` alone:

```
fd_nonce=N
source fleetdoctor/sh/frame.sh
fd_run a 5 'echo a; (sleep 0.5; echo injected) 2>/dev/null &'
fd_run b 5 'sleep 1'
```

prints `injected` inside check `b`'s frame with `rc=0`, so `b` reads
complete with a fact it never printed, where it should be unknown,
"printed nothing". It takes a user `[[check]]` or fix snippet that starts a
background job, so it is rare, but it can also make a fix's re-check read
`fixed`.

## Spec

- [What must never happen](../SPEC.md#what-must-never-happen), rule 1
- [The check contract](../SPEC.md#the-check-contract): a collector's output
  ends with it
- [Built-in checks](../SPEC.md#built-in-checks), "Config files, in detail":
  a file that exists but cannot be read is unknown on that machine
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix): each fix is framed
  like a collector

## Scope

- `checks/file/judge.py`: where the stow check owns the path, it leads to
  the package's own entry, and it resolves to a file with `unreadable` set,
  the machine is unknown, "cannot read <path>: <reason>", when
  `rule.same`, as in the unstowed branch. With `same = false` nothing
  changes.
- `sh/frame.sh`: when a collector exits, stop what it left running, and
  close its frame only once nothing it started can still write to the
  call's stdout. GNU `timeout` already puts the collector in a process
  group of its own, which can be killed once it exits. A process that
  leaves that group (`setsid`) must not get through either: give each
  collector's stdout a pipe that `fd_run` drains to its end, so such a
  process holds the frame open until the call's deadline cuts it off,
  unknown. Only coreutils and bash on the far side, as the spec allows.
- Stop only the collector's own processes: nothing outside what it started
  is signalled (rule 3).
- The same applies to fixes, which go through the same framing.
- The 16 MiB cap and the stderr tail still work as now.

## Not in this ticket

- A time limit on each judge on the main machine (backlog).
- Other far-side hardening (040).

## Done when

- [x] A test: three machines, one with the `[[file]]` path stowed and its
      package file unreadable, the other two with agreeing plain copies.
      The stowed machine reads unknown, "cannot read ...", and no machine
      reads clean on the strength of the comparison without it.
- [x] The same with `same = false`: no unknown, as before.
- [x] A test in `tests/test_collect.py` through the fake fleet: check `a`
      runs `echo a; (sleep 0.5; echo injected) 2>/dev/null &`, check `b`
      runs `sleep 1`. `b` is unknown, "printed nothing", and `injected`
      appears in no frame.
- [x] A test with a background job that calls `setsid` (where the test
      machine has it) or otherwise leaves the process group: the call is
      cut off at its deadline and the checks after it are unknown, never
      complete.
- [x] A test that a fix snippet starting a background job does not print
      into the re-check's frame.
- [x] The existing collect tests (truncation, caps, deadline, empty frame)
      still pass unchanged.
