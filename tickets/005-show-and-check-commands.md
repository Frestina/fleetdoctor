---
id: "005"
title: Show, check and edit commands, and the JSON contract
milestone: M1 Report
depends_on: ["004"]
---

# 005 Show, check and edit commands, and the JSON contract

## Goal

The first usable command: run checks and read the results, for people and for
Fleetwatch.

## Spec

- [Command](../SPEC.md#command), [JSON](../SPEC.md#json)
- [Findings](../SPEC.md#findings), machine and run states

## Scope

- `fleetdoctor`: latest results. Stale banner first when stale, then each
  machine with its state (unreachable shows "last checked <time>" and the
  error), its open findings and its unknowns.
- Every machine in the config is shown, in text and in `--json`. One with no
  entry in the results store yet (just added to the config, or
  `results.json` removed) is `unknown`, "not checked yet", never left out.
- `fleetdoctor check [machine...]`: run now, then show.
- `fleetdoctor edit`: open the config in `$EDITOR` (viewer pass-through in
  018).
- `--json` on both: schema 1, exactly the fields in the spec, including
  `last_full_run`.
- Exit codes as the spec's Command section says: 0 clean, 1 drift or unknown
  or unreachable or stale, 2 error.
- Text that came from a checked machine has control characters stripped
  before printing.

## Not in this ticket

- Fix, leave, news, init, timers commands.

## Done when

- [x] Golden-file test of `--json` for a fixture fleet with one finding, one
      unknown and one unreachable machine.
- [x] Exit codes tested for each state.
- [x] A stale result shows the "hasn't run since <time>" banner and exits 1.
- [x] Escape sequences in far-side text are not passed to the terminal.
- [x] A machine in the config with no result yet shows as `unknown`, "not
      checked yet", in text and `--json`, and the exit code is 1.
- [x] `--json` carries `last_full_run`: the time when there has been a full
      run, null when there has not. In the golden file and the field test.
