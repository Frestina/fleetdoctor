---
id: "014"
title: Destructive fixes and diff
milestone: M2 Act
depends_on: ["013"]
---

# 014 Destructive fixes and diff

## Goal

Fixes that delete or overwrite data, always asked for, with what will be lost
shown first.

## Spec

- [Classes](../SPEC.md#classes), destructive
- [Command](../SPEC.md#command), `diff` and `fix --use`
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix), choosing among fixes
- [Built-in checks](../SPEC.md#built-in-checks), "diffs at fix time"

## Scope

- `fleetdoctor diff <finding-id>`: fetch the contents involved, one call per
  machine, and show a unified diff (`difflib`), or the commits for git.
- A destructive fix always asks, in any mode, after showing the diff. The
  default answer is No. With no terminal to ask on, it refuses; it never
  assumes yes.
- Choosing among fixes: asking about a finding with alternatives offers each
  fix, default No. `fleetdoctor fix <id>... --use <kind>` picks one, and is
  refused before anything runs unless every finding named offers that kind.
- Kinds:
  - `stow.replace`: remove the plain file, then link.
  - `stow.adopt`: `stow --adopt`, then show the change it made to the dotfiles
    repo.
  - `file.copy` over an existing file.
  - `user.<name>` with `fix_class = "destructive"`.

## Done when

- [x] Plain-copy hosts file: diff shown, confirmed, replaced by the link,
      re-checked clean. (Scenario 4, fix.)
- [x] Empty answer and no terminal both leave the file untouched.
- [x] `stow.adopt` reports the dotfiles change it caused.
- [x] Plain-copy hosts file: asking offers `stow.replace` and `stow.adopt`;
      `--use stow.adopt` adopts without the choice; `--use` with a kind the
      finding does not offer changes nothing.
