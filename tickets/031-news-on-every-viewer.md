---
id: "031"
title: News on every viewer
milestone: M5 Live use and fleetlog
depends_on: ["019"]
---

# 031 News on every viewer

## Goal

Every viewer shows each item once, in place of the first viewer to ask.

Found in the two weeks of use. Both viewers' timers run at :03, whichever asks
first takes the item, and a notification lasts 30 seconds at most. A finding
went to a desktop nobody was at while the user worked on the laptop, and it
never came again. The user decided: every viewer, and no setting for it.
Showing on fewer machines is not installing the timer there.

## Spec

- [Notifications](../SPEC.md#notifications), which says the opposite today:
  "so a finding seen on xps does not pop up again on desktop"
- [Where things live](../SPEC.md#where-things-live), `shown.json`

## Scope

- `shown.json` records what went out per viewer, by the name in
  `--from-viewer`. A new version of the file. The old file reads as nothing
  shown, or is carried over: to be decided here, and no compatibility code
  stays afterwards.
- `news` and `news --mark-shown` read and write the asking viewer's items. On
  the main machine `news` keeps its own name.
- A viewer's items are dropped when they stop being current, as today.
- The stale notice goes to every viewer too.
- The spec, the runbook's scenarios 6 and 8 ("not again on the other"), and
  the README.

## Done when

- [ ] An item goes out once on each viewer, and not again on either.
- [ ] A viewer that was off gets the news that is still current when it next
      asks.
- [ ] A finding that goes away and comes back is news again on each.
