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
  same connection. It applies no fix, whatever `mode` and `unattended` say.
- `fleetdoctor timers install|remove|status` on the main machine: systemd user
  units for the hourly `check --scheduled` and the 5-minute
  `check --unreachable`.
- Lingering: `status` and `install` say whether it is on, and explain that
  without it user timers stop at logout. `install` offers to run
  `loginctl enable-linger` and does nothing without a yes.
- The services run with `Nice=10` and `IOSchedulingClass=idle`.
- `remove` removes only the units it installed.
- Tests never reach the real systemd: `tests/bin` gets stand-ins for
  `systemctl` and `loginctl` that run nothing and fail loudly, as
  `tests/bin/xdg-terminal-exec` does, unless a test puts its own fake first.
  Unit files go only under the fixture's `$XDG_CONFIG_HOME`.

## Done when

- [ ] Unit files are tested for content (paths resolved, no shell needed).
- [ ] `--unreachable` touches no reachable machine (fake `ssh`).
- [ ] A machine that comes back is checked by the next retry and its state
      updates. (Scenario 7.)
- [ ] Without a yes, linger is not changed.
- [ ] `--unreachable` applies no fix in auto mode with unattended on, even
      for an approved fix on the machine that came back.
- [ ] The services set `Nice=10` and `IOSchedulingClass=idle`.
- [ ] No test can reach the real `systemctl` or `loginctl`: inside the fake
      fleet both are stand-ins that fail loudly.
