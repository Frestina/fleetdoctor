---
id: "013"
title: Fix engine and normal fixes
milestone: M2 Act
depends_on: ["006", "008", "011"]
---

# 013 Fix engine and normal fixes

## Goal

Carry out approved fixes safely: built on the main machine from templates,
batched into one call per machine, verified by re-checking in the same call,
and logged.

## Spec

- [Carrying out a fix](../SPEC.md#carrying-out-a-fix)
- [Classes](../SPEC.md#classes)
- [Security](../SPEC.md#security)

## Scope

- A template per fix kind. Paths and names from the far side are normalised
  and checked (inside `$HOME`, within what the rule covers, such as a stale
  link's target being inside the stow dir) and passed as quoted variables,
  never pasted into the script.
- All fixes for one machine in one ssh call; the same call then re-runs the
  affected collectors. `fixed` only if the re-check no longer produces the
  finding; otherwise `failed`, with the reason.
- One log line per attempt in `$XDG_STATE_HOME/fleetdoctor/log`: time,
  machine, fix kind, subject, requested from, outcome.
- `fleetdoctor fix <finding-id>...`: in manual mode asks per fix, default No.
  Destructive and needs-key fixes are refused here with "not yet supported"
  until 014 and 015.
- Normal kinds:
  - `stow.link`, `stow.unlink`: need `stow` on that machine; missing is
    `failed` with the reason.
  - `stow.remove-stale-link`: removes only a symlink, and fails if the path has
    become anything else.
  - `file.copy` to a machine where the file is missing: read from the source
    in one call, write in another. Fails if the file appeared meanwhile; never
    overwrites.
  - `user.<name>` with `fix_class = "normal"`, subject in `$FD_SUBJECT`.
    A `fix` snippet travels in the same call as the re-check, so it gets the
    same 64 KiB limit as `run`, refused when the config loads, as 011 does
    for `run`. A call whose fixes together would still be too large is
    refused with a message before anything runs, never cut short.
- No fix touches a running process.
- Review follow-ups: `stow.link` and `stow.unlink` do not run stow where a
  `~/.stowrc` could change what it does; `file.copy` never makes a file more
  readable than its source.

## Done when

- [x] Stale links removed and re-checked clean. (Scenario 2, fix.)
- [x] A fix whose re-check still finds the drift is `failed`.
- [x] Paths with `..`, outside `$HOME`, or containing `$(touch pwned)` are
      rejected or stay inert; nothing is created.
- [x] Three fixes on one machine use one ssh call (fake `ssh`).
- [x] Every attempt is logged, failures included.
- [x] Empty input at the manual prompt does nothing.
- [x] A `fix` snippet over 64 KiB is a config error naming the check.
- [x] With a `~/.stowrc` on the machine (for example one holding `--adopt`),
      `stow.link` and `stow.unlink` fail with a reason naming it, and nothing
      in `$HOME` or the stow dir changes.
- [x] `file.copy` of a source file with mode 600 gives a copy no more
      readable than 600; the spec says what mode a copy gets.
