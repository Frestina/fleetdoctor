---
id: "021"
title: First run on a viewer
milestone: M4 First run
depends_on: ["018", "019"]
---

# 021 First run on a viewer

## Goal

Make a machine a viewer in one question.

## Spec

- [First run](../SPEC.md#first-run), the viewer paragraph

## Scope

- `fleetdoctor init` asks first whether this is the main machine or a viewer.
  Viewer: ask the main machine's alias, check it answers
  (`fleetdoctor --version` there), write the viewer config.
- When the main machine does not answer: show the ssh error and let the user
  give `ssh_options` (for example `-o IdentityAgent=none`) and try again.
- Then ask which machine in the main machine's list this one is, if any, and
  write it as `machine`. The viewer config accepts `machine` (an alias, as
  in `[machines]`), and a needs-key fix handed back for that machine runs
  on the viewer without ssh, inline or in a window as on the main machine
  (018's `viewer._run`). This replaces the backlog line "A needs-key fix for
  the viewer's own machine".
- Offer the notification timer (019), defaulting to yes only when Fleetwatch
  is not installed.

## Done when

- [x] A main machine that does not answer: nothing written, the ssh error
      shown.
- [x] A main machine without Fleet doctor installed: says so, nothing written.
- [x] Success writes a config holding only `main`, plus `ssh_options` when
      the user gave options that made the main machine answer, and
      `machine` when the user named one.
- [x] With `machine = "<name>"`, a needs-key fix for that machine runs on
      the viewer with no ssh call (fake `ssh` records none to it), and the
      main machine re-checks it.
