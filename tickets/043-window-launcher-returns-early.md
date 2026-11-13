---
id: "043"
title: A needs-key fix in a terminal whose launcher returns at once
milestone: M8 Loose ends
depends_on: ["015"]
---

# 043 A needs-key fix in a terminal whose launcher returns at once

## Goal

When the terminal that runs a needs-key fix returns before its window
closes, Fleet doctor still holds the machine's lock and keeps the status
directory until the command in the window has ended, and only then
re-checks.

Found in the audit of 2026-11-13. gnome-terminal and
`kitty --single-instance` hand the window to a running instance and exit
at once. `key._in_window` waits for the launcher, finds no exit code in the
status file yet, and reads `failed`, which is safe. But it then releases
the machine's lock and removes the status directory while the push is
still running in the window, so an hourly run or another fix can start on
that machine mid-push, and the window's script writes into a directory that
is gone. The spec says the lock is held from before the command runs until
its re-check is done.

## Spec

- [Classes](../SPEC.md#classes), needs key, "In detail": the lock held
  until the re-check, the wait for the window's exit code
- [When it runs](../SPEC.md#when-it-runs): the lock that keeps runs,
  retries and fixes apart

## Scope

- `key._in_window`: after the launcher returns, wait for the window's exit
  codes in the status file, polling (a second or so), up to 10 minutes from
  when the window was opened. While waiting, say so once ("waiting for the
  window to finish").
- The window's script writes the codes so that a partial write is never
  read as an exit code (write to a temp name in the status directory and
  rename it in place, or a last line the reader requires).
- Nothing in 10 minutes: `failed`, "no exit code from the window". The
  status directory is left for the window to finish writing into, and the
  existing day-old cleanup of `handed/` (or an equivalent for this
  directory) removes it later. The lock is released then.
- A launcher that waits for its window, as now, changes nothing: the codes
  are there when it returns.
- From a viewer: the same wait on the viewer, before its second call.

## Not in this ticket

- Telling whether the window is still open: there is no portable way, so
  the wait has a limit.

## Done when

- [x] A test with a fake terminal that starts the window's script in the
      background and exits 0 at once: the fix waits, reads the script's exit
      code, and the re-check runs after the command ended. The machine's
      lock is held the whole time (a second taker waiting on it, as other
      lock tests do).
- [x] The same where the command exits 0 and the re-check no longer finds
      the finding: `fixed`.
- [x] A fake terminal that exits at once and whose script never writes:
      `failed`, "no exit code from the window", after the limit (patched
      short), and the lock is released then.
- [x] A status file written half-way is never read as an exit code.
- [x] The existing needs-key tests pass unchanged.
