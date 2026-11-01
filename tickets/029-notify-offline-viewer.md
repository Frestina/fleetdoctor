---
id: "029"
title: No "cannot reach" notification when the viewer is offline
milestone: M5 Live use and fleetlog
depends_on: ["019"]
---

# 029 No "cannot reach" notification when the viewer is offline

## Goal

A viewer that has no network says nothing about the main machine.

Found in the two weeks of use. A timer whose time passed in sleep runs at
once on a resume, before the network is back, so a laptop's lid opening
raises "Fleet doctor: cannot reach <main>" though the main machine is fine.
The next run takes the note away, so the next resume says it again. fleetlog
had the same thing and solved it the same way (its `weekly.Offline`).

## Spec

- [Notifications](../SPEC.md#notifications)

## Scope

- `notify.run`: when ssh failed with "Network is unreachable" or "Temporary
  failure in name resolution", print why to the journal, raise nothing,
  leave the note as it is, and exit as an unreachable main machine does.
- The spec says so.

## Not in this ticket

- Waiting for the network after a resume. The next run is at most 10 minutes
  away.
- Other ssh errors just after a resume, such as "No route to host". They
  also mean a main machine that is really gone, so they keep notifying.

## Done when

- [x] With either error, the timer raises nothing, writes no note, exits 1
      and says why in the journal.
- [x] Any other ssh error still raises "cannot reach <main>" once.
- [x] A note written before going offline stays, so a main machine that was
      already reported as gone is not reported again.
- [x] `fleetdoctor` on a viewer that is offline still says it cannot reach
      the main machine, exit 2.
