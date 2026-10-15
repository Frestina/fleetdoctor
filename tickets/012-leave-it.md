---
id: "012"
title: Leave it
milestone: M2 Act
depends_on: ["006"]
---

# 012 Leave it

## Goal

Let the user mark a difference as on purpose, recorded as a rule in the config,
so it stops being reported until it changes (or never again).

## Spec

- ["Leave it"](../SPEC.md#leave-it)
- [Findings](../SPEC.md#findings), the `left` state

## Scope

- `fleetdoctor leave <finding-id> [--always] [--note TEXT]`.
- Appends a `[[leave]]` table to the end of the config: `finding`, `scope`
  (`as-is` default, or `always`), `fingerprint` (as-is only), `note`, `added`
  (today's date). Every byte already in the file stays as it was. The config
  is locked while written and re-validated after.
- Matching: a finding covered by a rule gets state `left`. `as-is` covers it
  only while the fingerprint matches.
- `left` findings are hidden from `fleetdoctor` and counted in a summary line;
  `--all` shows them. `--json` includes them with their state.
- An id that is not a current finding is an error.

## Done when

- [ ] The config before the write is an exact prefix of the config after it,
      comments included.
- [ ] `as-is`: the finding is reported again when its fingerprint changes.
      (Scenario 5, second half.)
- [ ] `always`: not reported again after a change.
- [ ] Unknown id: error, config untouched.
