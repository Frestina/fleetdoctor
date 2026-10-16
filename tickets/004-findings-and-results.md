---
id: "004"
title: Findings, comparison and the results store
milestone: M1 Report
depends_on: ["003"]
---

# 004 Findings, comparison and the results store

## Goal

One model for findings and machine states, one shared way of comparing
machines, and results that survive between runs.

## Spec

- [Findings](../SPEC.md#findings)
- [Built-in checks](../SPEC.md#built-in-checks), the note on comparisons
- [Where things live](../SPEC.md#where-things-live)
- [When it runs](../SPEC.md#when-it-runs), the lock

## Scope

- Finding: `id` (`<check>:<machine>:<subject>`, `*` for across machines),
  check, machine, subject, summary, fingerprint, fix descriptor (kind, class,
  description; carried out in 013), state.
- Fingerprint: sha256 of the finding's facts in canonical JSON.
- Shared comparison helper for judges: compare with a named reference, or
  with each other (largest identical group is the reference; no largest group
  gives one `*` finding listing the groups).
- Machine states `clean`, `drift`, `unknown`, `unreachable` as the spec
  defines them. A machine is clean only if every applicable check completed
  and nothing was found.
- `results.json` in `$XDG_STATE_HOME/fleetdoctor/`, written atomically
  (temp file and rename). `first_seen` kept across runs. A run for some
  machines updates only those; an unreachable machine keeps its
  `last_checked` from the last success.
- Stale: last full run older than `stale_after`.
- `flock` per machine and on the results file. A run that cannot get a
  machine's lock within the call deadline records that machine as unknown.

## Not in this ticket

- "Leave it" state (012), `fixed`/`failed` states (013).

## Done when

- [x] Ids are stable across runs for the same drift; the fingerprint changes
      when the facts do.
- [x] Comparison tests: reference given, 2 against 1, three different values.
- [x] Machine state tests, including "one check unknown, nothing found" is
      `unknown`, not `clean`.
- [x] A crash mid-write leaves the previous `results.json` readable.
- [x] Two overlapping runs do not interleave on one machine; the waiting one
      records unknown after the deadline.
