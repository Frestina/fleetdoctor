---
id: "011"
title: User-written checks
milestone: M1 Report
depends_on: ["005"]
---

# 011 User-written checks

## Goal

Let a user add a check as a bash snippet in the config, in compare form or
report form, under the same "unknown" rules as built-in checks.

## Spec

- [User-written checks](../SPEC.md#user-written-checks)
- [The check contract](../SPEC.md#the-check-contract)

## Scope

- `[[check]]` with `name`, `run`, `compare`, optional `machines` (default all),
  optional `fix` and `fix_class`. Check id `user.<name>`, fix kind
  `user.<name>`.
- Compare form: stdout is one value, compared with the helper from 004.
  Empty output is unknown.
- Report form: `ok`, or one or more `finding<TAB><subject><TAB><message>`
  lines. Nothing, or any other line, is unknown.
- Parse and validate `fix` and `fix_class` here; running fixes is 013.

## Done when

- [ ] Compare: same everywhere is clean; one differs is a finding; empty
      output and non-zero exit are unknown.
- [ ] Report: `ok` is clean; finding lines become findings with their
      subjects; nothing is unknown; a malformed line is unknown.
- [ ] A bad `fix_class` is a config error.
