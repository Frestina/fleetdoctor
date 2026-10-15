---
id: "008"
title: Config files check
milestone: M1 Report
depends_on: ["005"]
---

# 008 Config files check

## Goal

Report config files that are missing, different, or a different kind of file
on some machines.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), the config files rows and the
  "diffs at fix time" note
- [Config](../SPEC.md#config), `[[file]]`

## Scope

- Collector: per path: exists, file type, link target, sha256, size. No
  contents.
- Judge, with `machines` (where it should exist, default all) and `same`
  (default true), using the comparison helper from 004:
  - missing where expected: `file.copy` (normal)
  - content differs from the reference: `file.copy` over it (destructive),
    source is the reference
  - plain file on one machine, link on another: a finding; when the stow check
    owns the path, leave it to the stow finding so it is not reported twice
  - `same = false`: only existence is checked

## Done when

- [ ] Identical everywhere: clean.
- [ ] Missing on one machine: `file.copy` normal.
- [ ] Two match, one differs: finding on the odd one, source named.
- [ ] Three different: one `*` finding listing the groups.
- [ ] Link on one, plain file on another, path owned by stow: one finding,
      from stow.
- [ ] A desktop-only monitor file with `same = false`: not compared, not
      expected elsewhere.
