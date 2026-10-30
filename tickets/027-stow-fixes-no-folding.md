---
id: "027"
title: Stow fixes and folding
milestone: M5 Live use and fleetlog
depends_on: ["013"]
---

# 027 Stow fixes and folding

## Goal

A stow fix never folds a directory into the stow dir unless the user wants
stow's folding.

Found in 023's live run. `stow.link` for a package whose directory did not
exist yet in `$HOME` made that whole directory one link into the stow dir,
because the fixes run `stow` with its defaults. With a package that holds one
file in a directory other programs write to, such as the Fleet hosts file in
`~/.config/fleet/`, every Fleet tool would then write its own config and state
into the dotfiles repository. The Fleet repo's plan and the author's dotfiles
both say to stow such packages with `--no-folding`.

## Spec

- [Carrying out a fix](../SPEC.md#carrying-out-a-fix): `stow.link`,
  `stow.unlink`, `stow.replace`, `stow.adopt`
- [Built-in checks](../SPEC.md#built-in-checks): folded directories count as
  stowed

## Scope

- The user decided (2026-10-30), and the spec records it under Carrying
  out a fix: always `--no-folding` for `stow.link`, `stow.replace` and
  `stow.adopt`, with no setting.
- `fix-stow.sh` (when it links) and `fix-replace.sh` pass the option.
- The check keeps counting folded directories as stowed, since a user may
  have folded them by hand.
- Tests: `stow.link` for a package whose directory is missing makes a real
  directory with links in it.

## Done when

- [ ] A stow fix on a package whose directory is missing leaves a real
      directory, and the re-check reads it stowed.
- [ ] `stow.link` of a partly stowed package whose one directory is already
      folded by hand leaves that fold in place, makes its other missing
      directory real, and the re-check reads the package stowed.
- [ ] `./tests/run` passes.
