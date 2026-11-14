---
id: "059"
title: A stow dir that can be read but not searched
milestone: M9 Second sweep
depends_on: ["006", "013", "056"]
---

# 059 A stow dir that can be read but not searched

## Goal

A stow dir, or a directory in it, that can be listed but not searched
makes the stow check unknown on that machine. A stale-link fix never
removes a link because a target could not be looked at.

Found in 056, and reproduced in its review. With `~/dotfiles` at mode 600
(read without search), stat of anything inside it fails with EACCES, and
bash's `-e`, `-L`, `-d` and the `*/` glob read that as "not there". The
stow collector then exits 0 having listed no packages. It reports every
working stow link into the dir as a stale link (`stale .vimrc
dotfiles/vim/.vimrc` for a `~/.vimrc` that works), each with
`stow.remove-stale-link`. That is a normal fix, so an approval with
unattended runs on applies it hourly. Its guard, `[[ -e $link ]]`, fails
the same way, so it would remove every one of those links. A package
directory at mode 600 makes the package read "not stowed". Neither reads
clean, but both say the wrong thing, and the first does damage.

`fd_seen` in `sh/helpers.sh` already does this for the dangling-command
check: stat's own error, other than "No such file or directory" or "Not a
directory", ends the script with it.

## Spec

- [Stale-link scan](../SPEC.md#built-in-checks): a target is gone only when
  looking says so
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix):
  `stow.remove-stale-link` only when the nothing was seen
- [What must never happen](../SPEC.md#what-must-never-happen), rules 1 and
  2

## Scope

- Stow collector: `fd_seen` the stow dir's contents and each package
  directory before relying on what the tests after them say, so one that
  cannot be searched ends the collector with stat's error ("Permission
  denied"). The check is then unknown on that machine. Where a link's
  target is judged gone (a stale link), first `fd_seen` the target, so a
  directory on the way that cannot be searched is unknown, not stale.
- File collector: a `[[file]]` path that is a link into such a dir reads
  as "a link to ..., which is not there" today. `fd_seen` its target the
  same way, so it is unknown.
- `stow/fix-remove-stale-link.sh`: before removing, `fd_seen` the link's
  target, so the fix fails and changes nothing when it cannot tell. Look
  at `stow/fix-replace.sh` and `stow/fix-stow.sh` the same way: any guard
  there that reads "not there" from a test that EACCES can fail.
- While in those fixes: their silent `readlink ... || exit 1` become
  `fd_fail`, as 056 did for the collectors (the backlog line "Silent
  readlink exits in fixes and a diff read", which also names
  `file/fix-copy.sh` and `file/diff-read.sh`; do those four too, and take
  the line out of the backlog).
- Mind the room in a `file.copy` call: a change to `sh/helpers.sh` counts
  against it. Say in the handover how much is left.

## Done when

- [x] A test: a fixture with a working stow link and the stow dir at mode
      600; the stow check is unknown on that machine with "Permission
      denied", and no stale-link finding is given. Before this ticket the
      same fixture gave `stale .vimrc` (show it fails on the old code).
- [x] The same with one package directory at mode 600: unknown, not "not
      stowed".
- [x] A test: `stow.remove-stale-link` run on a working link while the
      stow dir is at mode 600 fails, and the link is still there.
- [x] With the dir at its usual mode, the stow tests pass unchanged.
- [x] The whole suite passes.
