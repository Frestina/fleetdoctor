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

- Viewer config: `main` alias and `main_command` (default
  `~/.local/bin/fleetdoctor`).
- Every command is passed to the main machine with the check ssh options and
  arguments quoted. Output and exit code come back unchanged.
- Commands that ask (destructive `fix`, `edit`) use `ssh -t`.
- Main machine unreachable: say so, with its error, and exit non-zero. Never
  show old results as current.
- Stale results show the stale banner on the viewer too.
- Needs-key fixes from a viewer: the main machine returns the command instead
  of running it; the viewer runs it as in 015, then asks the main machine to
  re-check that machine.
- The fix log records which viewer asked.

## Done when

- [ ] Argument quoting through the pass-through survives spaces and quotes.
- [ ] Main unreachable: non-zero exit, no results shown as current.
- [ ] Main off for three hours: the viewer shows "hasn't run since <time>".
      (Scenario 8.)
- [ ] A fix approved from a viewer runs on the main machine, re-checks, and is
      `fixed` only if clean. (Scenario 12.)
- [ ] A needs-key fix from a viewer runs in the viewer's terminal and the main
      machine re-checks.
