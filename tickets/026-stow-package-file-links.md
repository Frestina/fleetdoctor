---
id: "026"
title: A package file that is a link counts as stowed elsewhere
milestone: M5 Live use and fleetlog
depends_on: ["006"]
---

# 026 A package file that is a link counts as stowed elsewhere

## Goal

A path in `$HOME` counts as stowed only when it leads to the package's own
entry, not when it merely ends at the same file as that entry.

Found in 023's live run. A package held `.config/nvim/lua/plugins/theme.lua`
as a link to an absolute path outside the stow dir (a theme file the desktop
environment manages). A machine that keeps its own nvim config, not stowed,
had its own link at that path to the same place. Following both to the end,
the stow check took the machine's link for the package's, and reported the
package as stowed (partly) where an `only` rule says it should not be. The
`stow.unlink` it offered would not remove that link, since it is not stow's.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), "Stow links, in detail": "A
  file counts as stowed when its path in `$HOME` resolves to the package's
  file, so folded directories count."

## Scope

- Decide what "resolves to the package's file" means when that file is a
  link: resolve the path's parent directories (so folded directories still
  count) and compare the last component itself, or compare the link chain up
  to the package entry. Say it in the spec in the same commit.
- The same reading in the stale-link scan and the config files check, where
  they ask whether a path is stow's.
- Tests with a fixture package holding a link to an absolute path outside
  the stow dir: stowed (the path is stow's link), not stowed (a plain own
  link to the same target), and inside a folded directory.

## Done when

- [x] A machine's own link to the same target as a package's link reads as
      not stowed, and a real stow link to that package file still reads as
      stowed.
- [x] The spec says what counts as stowed for a package file that is a link.
- [x] `./tests/run` passes.
