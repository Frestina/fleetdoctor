---
id: "060"
title: A stow dir that can be searched but not read, and a locked directory in $HOME
milestone: M9 Second sweep
depends_on: ["059"]
---

# 060 A stow dir that can be searched but not read, and a locked directory in $HOME

## Goal

The two cases 059 left now read unknown: a stow dir whose names cannot be
listed, and a directory in `$HOME` that cannot be searched on the way to a
package's path.

Both were found in 059. The first was reproduced in its review.

- **A stow dir at mode 300** (search, no read). The `*` glob in
  `fd_stow_roots` and the stow collector lists nothing, and no error says
  so. Links into the dir still resolve, so none is stale. The collector
  exits 0 with only `dir ok ~/dotfiles`, and the stow check reads clean on
  that machine without having looked at anything (rule 1). A package
  directory at 300 is already unknown: find fails on it.
- **`~/a` at mode 600 with `~/a/b/c` a working stow link.** The stow
  collector's walk down from `$HOME` reads `[[ ! -e $p ]]` as missing, so
  the package reads "not stowed" with `stow.link`. stow would fail on the
  same directory, so the fix changes nothing, but the finding is wrong. The
  stale-link scan's find catches it only when the locked directory is one
  it scans.

## Spec

- [Stale-link scan](../SPEC.md#built-in-checks): a stow dir whose names
  cannot be read, and a directory in `$HOME` that cannot be searched
- [What must never happen](../SPEC.md#what-must-never-happen), rule 1

## Scope

- `fd_stow_roots`: a stow dir that cannot be read (`[[ -r ]]`, or listing
  it with `fd_found`, which fails on it) ends the script with a line naming
  it, through `fd_fail`. Every stow and bin collector and fix, and the file
  collector, go through it, so all of them are unknown there as in 059.
- The stow collector's walk from `$HOME` to each package path:
  `fd_seen -- "$p"` before a path is taken as missing, so a directory it
  cannot search ends the collector with stat's error.
- Room in a `file.copy` call is down to 1586 bytes (059's measure). Keep
  the helpers' change to a few lines and say in the handover what is left.
  If it does not fit, stop and say so rather than raise the cap: that
  backlog line is its own decision.

## Done when

- [x] A test: a working stow link and the stow dir at mode 300; the stow
      check is unknown on that machine with the reason, where the old code
      reads clean (show it fails on the old code).
- [x] A test: `~/a` at mode 600 with a stow link at `~/a/b/c`; the stow
      check is unknown, not "not stowed".
- [x] With every directory at its usual mode, the stow tests pass
      unchanged.
- [x] The whole suite passes, and the handover gives the room left.
