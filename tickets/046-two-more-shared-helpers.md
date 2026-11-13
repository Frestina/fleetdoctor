---
id: "046"
title: Two more shared far-side helpers
milestone: M8 Loose ends
depends_on: ["041"]
---

# 046 Two more shared far-side helpers

## Goal

What a collector and its fix count as "found" and as "leads to nothing"
comes from one copy each, as 041 did for `$HOME` and the stow dir.

Found in 041. Two pairs of far-side code still repeat each other:

- `stow/collect.sh`'s `found()` and the find loop in `bin/collect.sh` read
  find's paths and exit code the same way.
- `bin/collect.sh`'s `follow()` and `bin/fix-remove-dangling-link.sh` sort
  stat's errors into "leads to nothing" the same way.

Each pair agrees today. The second matters most: a fix that read "leads to
nothing" differently from its check would remove a link the check did not
report, or refuse one it did.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), "Dangling commands, in
  detail": a link that leads to nothing, and one that cannot be followed
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix):
  `bin.remove-dangling-link`

## Scope

- `sh/helpers.sh`: `fd_found` and `fd_follow`, used by those scripts in
  place of their copies.
- If the copies turn out to differ anywhere, name it in the commit message,
  with a test that settles which is right by the spec.
- 041's `NoCopiesTest` greps for these too.

## Done when

- [ ] Neither pair keeps its own copy; `NoCopiesTest` checks it, and its
      patterns find both copies in the commit before.
- [ ] A test of `fd_follow` in bash on a dangling link, a loop, a target
      behind a file, and a directory that cannot be searched, giving the
      answers the bin check's tests expect.
- [ ] The bin and stow tests, and 039's guard tests, pass unchanged.
