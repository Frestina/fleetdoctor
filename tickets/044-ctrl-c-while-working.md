---
id: "044"
title: Ctrl-C while a command works
milestone: M8 Loose ends
depends_on: ["041"]
---

# 044 Ctrl-C while a command works

## Goal

Ctrl-C at any moment ends a command with one line saying it was stopped
and what it had done, exit 2, never a traceback.

Found in 041, which made Ctrl-C at a question No. Ctrl-C while `init`
checks the machines, while `fix` fetches a diff or runs its fixes, or
while `uninstall` removes still ends in a traceback and exit 130:
`cli.main` catches `Exception`, which does not include
`KeyboardInterrupt`. A viewer reads 130 as "fleetdoctor did not run
there", which is wrong when it ran part way. `uninstall` already catches
it while it waits for the locks.

## Spec

- [Questions](../SPEC.md#questions): Ctrl-C while a command works
- [Command](../SPEC.md#command): exit codes
- [Removing it](../SPEC.md#removing-it): running it again carries on
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix): every attempt is
  written to the log

## Scope

- `cli.main`: catch `KeyboardInterrupt` around the command, print
  "stopped" with what the command had done (each command says its own:
  see below), exit 2. Never a traceback, never 130.
- `fix`: fixes that ran report their outcomes as now; one running when
  Ctrl-C came is logged `failed: stopped`, and its finding stays as the
  re-check left it, or unchanged when there was none. The results are
  written as for a fix cut off at its deadline.
- `init`: nothing is written before the config is (as now); stopped after
  the config was written, it says the config is there and the timers were
  not installed.
- `uninstall`: says what it removed and what is left, and that running it
  again carries on.
- Not while a needs-key command runs, inline or in a window (043): there
  Ctrl-C goes to the command or does nothing, as the spec's Questions
  says, so the lock is held until the command is done.
- On the far side nothing changes: the ssh call ends, and a fix there is
  cut off as at its deadline.
- From a viewer: the viewer's own Ctrl-C ends its ssh call; the main
  machine sees the call closed and reads it as above. The viewer exits 2.

## Done when

- [ ] For `init` during its check, `fix` during the diff fetch and during
      its fixes, and `uninstall` during its removal: a test sending SIGINT
      (to the process, or `KeyboardInterrupt` raised from a patched step)
      sees one "stopped" line, exit 2, no traceback on stderr.
- [ ] The fix test: the log has the running fix as `failed: stopped`, and
      no finding reads `fixed` that was not re-checked.
- [ ] The uninstall test: running it again removes the rest.
- [ ] 041's Ctrl-C at a question tests pass unchanged.
