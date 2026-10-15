---
id: "017"
title: Timers on the main machine
milestone: M3 Run on its own
depends_on: ["016"]
---

# 017 Timers on the main machine

## Goal

Run hourly without the user, and check a machine as soon as it comes back.

## Spec

- [When it runs](../SPEC.md#when-it-runs)
- [Command](../SPEC.md#command), `timers` and `check --unreachable`

## Scope

- `fleetdoctor check --unreachable`: try only machines currently unreachable.
  The attempt is the full check, so a machine that answers is checked in the
  same connection.
- `fleetdoctor timers install|remove|status` on the main machine: systemd user
  units for the hourly `check --scheduled` and the 5-minute
  `check --unreachable`.
- Lingering: `status` and `install` say whether it is on, and explain that
  without it user timers stop at logout. `install` offers to run
  `loginctl enable-linger` and does nothing without a yes.
- `remove` removes only the units it installed.

## Done when

- [ ] Unit files are tested for content (paths resolved, no shell needed).
- [ ] `--unreachable` touches no reachable machine (fake `ssh`).
- [ ] A machine that comes back is checked by the next retry and its state
      updates. (Scenario 7.)
- [ ] Without a yes, linger is not changed.
