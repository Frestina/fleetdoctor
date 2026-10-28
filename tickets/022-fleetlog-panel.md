---
id: "022"
title: Findings in fleetlog's panel
milestone: M5 Live use and fleetlog
depends_on: ["019"]
blocked_by: ["the merge into fleetlog, after two weeks of live use", "Open question: how findings look in the panel"]
repo: fleetlog
---

# 022 Findings in fleetlog's panel

This work happens in the **fleetlog** repo, as part of merging Fleet doctor
into it, and follows its `AGENTS.md`. It is planned in detail with the merge,
and only if Fleet doctor is kept after its two weeks of live use.

Until 2026-10-28 this ticket was a section in Fleetwatch's popup. Fleetwatch
now shows machine health only, and git state is fleetlog's, so the findings
go to fleetlog's panel instead (see [Fleet tools](../SPEC.md#fleet-tools)).

## Goal

Users see drift in fleetlog's panel and fix or leave it there.

## Spec

- [Fleet tools](../SPEC.md#fleet-tools)
- [Notifications](../SPEC.md#notifications), `notify = "auto"` and the badge
- [JSON](../SPEC.md#json)

## Scope

- The panel reads the findings JSON the way it reads fleetlog's own, and
  only displays: the command decides.
- Exit code 1 is a result like 0: the JSON is read as usual. Exit 2, or
  output that does not parse, shows as an error, never as clean.
- The stale notice reads "Fleet doctor hasn't run since <time>" (or the
  merged tool's name), from `last_full_run`.
- A drift section: findings per machine with Fix and Leave, unknowns,
  unreachable machines, the stale notice. All actions go through the
  command.
- Destructive, interactive and needs-key fixes, and findings with
  `alternatives`, open in a floating terminal, where `fix` asks which fix
  to use.
- `notify = "auto"` becomes the badge where the panel is.

## Done when

- [ ] Without drift findings, the panel is unchanged.
- [ ] Tests cover the merged JSON and the section's actions.
- [ ] Exiting 1 with drift shows the drift; exiting 2 shows an error and no
      machine as clean.
- [ ] Stale results show "hasn't run since <time>". (Scenario 8.)
