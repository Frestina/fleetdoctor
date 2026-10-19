---
id: "022"
title: Fleet doctor section in Fleetwatch
milestone: M5 Fleetwatch and release
depends_on: ["019"]
blocked_by: ["Fleetwatch v0.1.0 released", "BACKLOG: drift badge design"]
repo: omarchy-fleetwatch
---

# 022 Fleet doctor section in Fleetwatch

This work happens in the **omarchy-fleetwatch** repo and follows its
`AGENTS.md`.

## Goal

Fleetwatch users see drift in the popup and fix or leave it there.

## Spec

- [Fleetwatch](../SPEC.md#fleetwatch)
- [Notifications](../SPEC.md#notifications), the badge fetch
- [JSON](../SPEC.md#json)

## Scope

- `bin/fleetwatch` runs `fleetdoctor --json` when it is on the `PATH` and
  includes the result in its own JSON. It does not judge it, and its git
  ahead/behind column stays a plain number.
- Exit code 1 is a result like 0: the JSON is read as usual. Exit 2, or
  output that does not parse, shows as a Fleet doctor error, never as clean.
- The stale notice reads "Fleet doctor hasn't run since <time>", from
  `last_full_run`.
- `Fleetwatch.qml` shows a drift section: findings per machine with Fix and
  Leave, unknowns, unreachable machines, the stale notice. All actions go
  through `bin/fleetwatch`, which calls `fleetdoctor`.
- Destructive, interactive and needs-key fixes, and findings with
  `alternatives`, open in a floating terminal, where `fleetdoctor fix` asks
  which fix to use.
- Drift has its own badge and never raises the health status.
- The badge fetch carries news: notifications where `notify` asks for them.

## Done when

- [ ] Without `fleetdoctor` installed, Fleetwatch is unchanged.
- [ ] Fleetwatch's tests cover the merged JSON and the section's actions.
- [ ] Health status is identical with and without drift present.
- [ ] `fleetdoctor` exiting 1 with drift shows the drift; exiting 2 shows an
      error and no machine as clean.
- [ ] Stale results show "hasn't run since <time>". (Scenario 8.)
