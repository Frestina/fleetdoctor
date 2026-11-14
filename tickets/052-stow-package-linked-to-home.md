---
id: "052"
title: A stow package linked to $HOME or above
milestone: M9 Second sweep
depends_on: ["006", "026", "032"]
---

# 052 A stow package linked to $HOME or above

## Goal

A stow package directory that is a link to `$HOME`, or to a directory
above it, makes the checks that read stow ownership unknown on that
machine, never clean.

Found in 026. Where a package directory's link points counts as part of
the stow dir (`fd_stow_roots` in `sh/helpers.sh`). A package linked to
`$HOME` or `/home` makes all of `$HOME` stow's. Stale links then go
unreported, since nothing under `$HOME` is "outside" the stow dir. A plain
file in the way reads as another package's file. The file check takes
paths stow owns as the stow check's, and the dangling-command check
treats `~/.local/bin` links as the dotfiles'. No real layout does this,
but the result is a quiet clean, and the guard is a few lines.

## Spec

- [Stow links, in detail](../SPEC.md#built-in-checks): a package
  directory that resolves to `$HOME` or above
- [What must never happen](../SPEC.md#what-must-never-happen), rule 1

## Scope

- Where the stow roots are worked out: a package directory that resolves
  to `$HOME` itself or a directory holding `$HOME` makes the stow, file and
  dangling-command checks unknown on that machine, "<package> in ~/dotfiles
  links to <where>, which holds all of ~". Put it where all three already
  share the roots, so they cannot disagree.
- A package linked to a directory inside `$HOME` but outside the stow dir
  (`~/Projects`) stays as now: broken links into it read as stale stow
  links. That is drift, never clean.
- Mind the room in a `file.copy` call (backlog, "Room left in a
  `file.copy` call"): a change to `sh/helpers.sh` counts against it. Keep
  the change small, and say in the handover how much room is left.

## Done when

- [ ] A test: a package directory that is a link to the fixture's `$HOME`;
      the stow check is unknown on that machine with the reason, and so are
      a `[[file]]` rule and the dangling-command check there. The fixture
      holds a stale link that read clean before this ticket.
- [ ] The same with a link to `$HOME`'s parent.
- [ ] A package linked into `~/Projects` reads as before.
- [ ] The file-copy tests still pass, and the handover says how many bytes
      are left under `collect.prepared`'s cap.
- [ ] The whole suite passes.
