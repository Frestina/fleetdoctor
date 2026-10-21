---
id: "018"
title: Viewer mode
milestone: M3 Run on its own
depends_on: ["016"]
---

# 018 Viewer mode

## Goal

Use Fleet doctor from any machine: on a viewer every command goes to the main
machine, which does the work.

## Spec

- [Architecture](../SPEC.md#architecture), "the same command runs everywhere"
- [Command](../SPEC.md#command), the paragraph on viewers
- [Classes](../SPEC.md#classes), needs key

## Scope

- Viewer config: `main` alias, `main_command` (default
  `~/.local/bin/fleetdoctor`) and `ssh_options`, validated by the same rules
  as the main machine's (002 refuses it in a viewer's config today).
- Every command is passed to the main machine with the check ssh options, the
  viewer's `ssh_options` and arguments quoted. Output and exit code come back
  unchanged.
- Commands that ask (destructive `fix`, `edit`) use `ssh -t`.
- Main machine unreachable (ssh exits 255): say so, with its error, and exit
  2. Never show old results as current.
- Stale results show the stale banner on the viewer too.
- Needs-key fixes from a viewer: the main machine returns the command instead
  of running it; the viewer runs it as in 015, then asks the main machine to
  re-check that machine.
- The fix log records which viewer asked.
- Review follow-ups: no test reaches a real terminal, ssh or systemd, even
  with `tests/bin` off the `PATH`.

## Done when

- [x] Argument quoting through the pass-through survives spaces and quotes.
- [x] The viewer's `ssh_options` appear in the call to the main machine, and
      `-A` or `ForwardAgent` there is refused as on the main machine.
- [x] Main unreachable: exit 2, no results shown as current.
- [x] Main off: the viewer says it cannot reach it, exit 2. Back after
      three hours off: the viewer shows "hasn't run since <time>".
      (Scenario 8.)
- [x] A fix approved from a viewer runs on the main machine, re-checks, and is
      `fixed` only if clean. (Scenario 12.)
- [x] A needs-key fix from a viewer runs in the viewer's terminal and the main
      machine re-checks.
- [x] No test reaches the real `xdg-terminal-exec`, `$TERMINAL`, `ssh`,
      `systemctl` or `loginctl`, even one that takes `tests/bin` off the
      `PATH`, in the test process or in a `bin/fleetdoctor` it starts: a
      guard refuses them, and a test shows it for a child run with
      `tests/bin` off the `PATH`.
