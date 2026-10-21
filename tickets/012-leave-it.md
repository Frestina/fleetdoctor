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
- Content in two fingerprints, so an `as-is` rule notices an edit and not
  only a change of state. Do it here, before any rule exists, because
  changing what a fingerprint holds later re-reports every `as-is` rule.
  - Stow check: a plain file in the way of a stow link adds its sha256 to
    the finding's facts. A link in the way already carries its target; a
    directory in the way stays by kind only, since hashing a tree is too
    slow for an hourly call.
  - Repo check: the `uncommitted:` finding adds a sha256 of
    `git diff --binary --no-ext-diff --no-textconv HEAD`, taken on the far
    side under the same `GIT_OPTIONAL_LOCKS=0` and no fsmonitor as
    `git status`, so no user-configured diff program runs and nothing is
    written. Untracked files stay in by name only. A hash that cannot be
    taken makes that repo unknown on that machine, never clean.

## Done when

- [x] The config before the write is an exact prefix of the config after it,
      comments included.
- [x] `as-is`: the finding is reported again when its fingerprint changes.
      (Scenario 5, second half.)
- [x] `always`: not reported again after a change.
- [x] Unknown id: error, config untouched.
- [x] `as-is` on a plain file in the way of a stow link: editing the file
      reports it again.
- [x] `as-is` on uncommitted changes: editing an already-changed tracked
      file reports it again, binary files included.
