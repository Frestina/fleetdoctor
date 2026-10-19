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

- [Built-in checks](../SPEC.md#built-in-checks), the config files rows, the
  "config files, in detail" note and the "diffs at fix time" note
- [Config](../SPEC.md#config), `[[file]]`

## Scope

- Collector: per path: exists, file type, link target written relative to
  `~` when it is inside `$HOME`, sha256 (of the content, following links),
  size. No contents. Also whether the path belongs to a package in the stow
  dir from `[stow]`, tested on that machine's filesystem: the 008 judge only
  sees 008's facts (`run.judge`), so stow ownership has to come from them.
  A path that exists but cannot be hashed (unreadable, a directory, `sha256sum`
  failing) is unknown for that path, never a value to compare.
- Judge, with `machines` (where it should exist, default all) and `same`
  (default true), using the comparison helper from 004. Existence first, then
  content:
  - paths stow owns on a machine are left to the stow check there: missing,
    plain file or link, 008 reports nothing for them, so nothing is reported
    twice
  - missing where expected: a finding per machine, `file.copy` (normal) from
    the source below; missing on every expected machine: a finding per
    machine with no fix, never clean
  - content is compared only among the machines in `machines` that have the
    file, so missing machines never form a group (with two machines, one
    missing is a missing finding, not a `*` one)
  - content differs from the reference: `file.copy` over it (destructive)
  - the source of a copy is a machine in the reference group: the main
    machine when it is in the group, else the first in config order
  - plain file on one machine, link on another (not owned by stow): a finding
    with no fix
  - `same = false`: only existence is checked
  - the file on a machine outside `machines`: ignored

## Done when

- [x] Identical everywhere: clean.
- [x] Missing on one machine: `file.copy` normal, with three machines and
      with two.
- [x] Missing on every machine: a finding on each, no fix, not clean.
- [x] Two match, one differs: finding on the odd one, source named, the main
      machine when it is in the reference group.
- [x] Three different: one `*` finding listing the groups.
- [x] Same content under different `$HOME` paths (link targets differing only
      by home): clean.
- [x] Unreadable file on one machine: that path unknown there, not a finding.
- [x] Link on one, plain file on another, path owned by stow: no 008 finding
      (the stow check reports it). Missing on one, path owned by stow: no
      008 finding.
- [x] Link on one, plain file on another, not owned by stow: one finding, no
      fix.
- [x] A desktop-only monitor file with `same = false`: not compared, not
      expected elsewhere, and a copy on another machine is not reported.
