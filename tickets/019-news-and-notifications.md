---
id: "019"
title: News and notifications
milestone: M3 Run on its own
depends_on: ["017", "018"]
---

# 019 News and notifications

## Goal

Tell the user about new drift once, on the machine they are sitting at.

## Spec

- [Notifications](../SPEC.md#notifications)
- [Defaults](../SPEC.md#defaults), `notify`

## Scope

- `shown.json` on the main machine, keyed by finding id and fingerprint.
- `fleetdoctor news [--mark-shown]`: open findings, new unknowns and the stale
  notice not yet shown. `--mark-shown` records them.
- `notify`: `auto` resolves per viewer: badge where Fleetwatch is installed
  (its plugin directory exists), otherwise notification.
- `fleetdoctor timers install --notify` on a viewer: a user timer every 10
  minutes running `news --mark-shown` and `notify-send`, one notification per
  item, grouped into one when there are more than three.
- The main machine never notifies other machines.

## Done when

- [ ] A finding shown via one viewer is not news on another.
- [ ] A finding whose fingerprint changes is news again.
- [ ] A new unknown and the stale notice are news, the stale notice once.
- [ ] `notify = "auto"` resolves to badge with Fleetwatch present, notification
      without.
