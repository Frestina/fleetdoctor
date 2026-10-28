---
id: "025"
title: Notifications without Fleetwatch's badge
milestone: M5 Live use and fleetlog
depends_on: ["019", "021"]
---

# 025 Notifications without Fleetwatch's badge

## Goal

News reaches every viewer whose timer is installed, Fleetwatch or not.

019 made `notify = "auto"` a badge wherever Fleetwatch's plugin directory
is, for the section 022 was to add to Fleetwatch. That section will not be
built: Fleetwatch shows machine health only, and findings go to fleetlog's
panel after the merge. On a viewer with Fleetwatch, such as the author's
laptop, `auto` now raises nothing and marks nothing, so the live run (023)
would hear no news there.

## Spec

- [Notifications](../SPEC.md#notifications), `notify = "auto"`
- [Defaults](../SPEC.md#defaults)
- [First run](../SPEC.md#first-run), the notification timer on a viewer

## Scope

- `notify.how`: `auto` is `notification` on every viewer. Remove
  `fleetwatch_here` and `FLEETWATCH`, and the module docstring's word on
  them.
- `init` on a viewer offers the notification timer defaulting to yes,
  without the line about Fleetwatch's badge.
- `badge` and `both` stay valid values, as the spec says.
- 019's tests on Fleetwatch present or not: replace with `auto` raising
  notifications whatever is installed.

## Done when

- [x] `notify = "auto"` raises notifications on a viewer with Fleetwatch's
      plugin directory, and marks them shown.
- [x] `init` on a viewer with Fleetwatch installed defaults the timer to yes.
- [x] Nothing in `fleetdoctor/` names Fleetwatch's plugin directory.
