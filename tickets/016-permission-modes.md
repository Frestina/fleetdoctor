---
id: "016"
title: Permission modes and approvals
milestone: M2 Act
depends_on: ["014", "015"]
---

# 016 Permission modes and approvals

## Goal

Manual and auto modes, approvals per fix kind and machine, and the hard rules
that no setting can override.

## Spec

- [Permission modes](../SPEC.md#permission-modes)
- [Classes](../SPEC.md#classes)
- [Defaults](../SPEC.md#defaults)

## Scope

- `mode` (`manual`, `auto`) and `unattended` from the config.
- `[[approve]]`: `fix` kind and `machines`. `fleetdoctor fix <id> --approve`
  appends an approval for that kind on that finding's machine only (same
  append rules as 012).
- `fleetdoctor fix --approved`: apply every open finding covered by an
  approval.
- A fix applied without asking is the finding's first offered fix (`fix`,
  then `alternatives`) that an approval covers. `--approve` with `--use`
  records the kind used.
- Auto mode: after a run the user started, apply approved normal fixes without
  asking.
- `fleetdoctor check --scheduled`: the hourly run's entry point (017 adds the
  timer that calls it). It applies approved normal fixes only when
  `unattended` is on, which it is not by default.
- An approval for a destructive kind is ignored with a warning. Needs-key fixes
  are never applied automatically.
- Only open findings are fixed without asking: a `left` one (012) is on
  purpose, and an approval for its kind does not undo that.
- `approved` in `--json`.
- Review follow-ups: a fix that keeps failing is tried once per run, as the
  spec now says, and a test holds it.

## Done when

- [x] Defaults: a scheduled run changes nothing on any machine. (Scenario 9.)
- [x] Auto with unattended on: a destructive fix still asks, a needs-key fix
      still waits. (Scenario 10.)
- [x] `--approve` records the kind for that one machine only.
- [x] Approved kinds on unapproved machines still ask.
- [x] An unattended hourly run tries a failing approved fix again on each
      run: three scheduled runs give three attempts in the log, each
      `failed`, and one fix call per machine per run on top of the check's.
