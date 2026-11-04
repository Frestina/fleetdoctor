---
id: "032"
title: Dangling links in ~/.local/bin
milestone: M5 Live use and fleetlog
depends_on: ["009", "013"]
---

# 032 Dangling links in ~/.local/bin

## Goal

A link in `~/.local/bin` that leads to nothing is reported on its machine,
with a fix that removes it, whether or not a tool rule names it.

Found in the two weeks of use. A session left four `python3.x` links in a
viewer's `~/.local/bin` pointing into `/tmp`, a reboot wiped their targets,
and the user found them by accident. Nothing could catch them: the tool
check sees only commands a rule names, `init` proposes rules only when it
runs, and the stow check sees only links into the stow dir.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), the "Dangling commands" row
  and "Dangling commands, in detail"
- [Classes](../SPEC.md#classes): removing a symlink is not destructive
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix)
- [Rejected](../SPEC.md#rejected), every `PATH` directory and links into
  `/tmp`

## Scope

- A built-in check `bin` that needs no config and runs on every checked
  machine. Its collector prints a first line saying what it looked at
  (`~/.local/bin`, there or missing), then one fact per link directly in
  it: the name, what it points at, and whether it leads to nothing, cannot
  be looked at, or resolves. Fields with `fd_put`, so a name with a tab,
  newline or backslash reads right. A missing target and a loop are
  "nothing"; any other failure to look is unknown on that machine (rule 1).
- The judge: one finding per dangling link, `bin:<machine>:~/.local/bin/<name>`,
  naming what it points at, with that as the fingerprint. No comparison
  across machines.
- Reported once: a name that is the `command` of a tool rule running on
  that machine is left to the tool check; with `[stow]`, a link pointing
  into the stow dir is left to the stow check. Leaving one out may at worst
  report a link twice, never miss one.
- `~/.local/bin` resolving into the stow dir: the finding has no fix.
- The fix kind `bin.remove-dangling-link`, class normal, in `FIX_KINDS`, so
  `[[approve]]` takes it and auto mode applies it. Its template removes the
  path only while it is still a link directly in `~/.local/bin` that leads
  to nothing, with the name passed as a quoted variable and validated (one
  path component, not `.` or `..`). A link already gone is nothing to do.
  The re-check in the same call decides `fixed`.
- `fleetdoctor diff` on it says in words which link goes and what it points
  at, as `stow.remove-stale-link` does.
- The README's checks table gets the row.
- Review follow-ups: a link whose first step into the stow dir finds
  something there (a stow link to a package's own entry, which is itself a
  link to nothing) is the dotfiles' link, and its finding has no fix, as
  with `~/.local/bin` in the stow dir. The fix template refuses it too.

## Not in this ticket

- Other directories on the `PATH`, and links into `/tmp` that still work
  (both under Rejected).
- `init` and links that dangle when it runs.

## Done when

- [x] A link in `~/.local/bin` to a missing target: a finding on that
      machine naming the link and its target, with `bin.remove-dangling-link`
      (normal). The same link on every machine: a finding on each.
- [x] A link loop in `~/.local/bin`: a finding.
- [x] A link that resolves, a plain file, a directory, and a dangling link
      in a subdirectory of `~/.local/bin`: no finding. No `~/.local/bin`:
      clean.
- [x] A link whose target cannot be looked at (a directory on the way with
      no search permission): unknown on that machine, never clean, with no
      finding.
- [x] With no `[stow]`, `[[tool]]` or other rule in the config, the check
      still runs and reports.
- [x] A dangling link whose name a tool rule's `command` covers on that
      machine: only the tool check's finding. The same name on a machine
      outside the rule's `machines`: the `bin` finding.
- [x] With `[stow]`, a dangling link in `~/.local/bin` into the stow dir:
      only the stow check's stale-link finding.
- [x] `~/.local/bin` a link into the stow dir, with a dangling link in it:
      a finding with no fix.
- [x] `fleetdoctor fix` removes the link and the result is `fixed`; a link
      that resolves again by the time the fix runs, or was replaced by a
      plain file, is left as it is.
- [x] A name with a tab, a newline and a backslash: reported, and the fix
      removes that link and nothing else.
- [x] An approval of `bin.remove-dangling-link` loads, and auto mode applies
      it after a check.
- [x] An `as-is` "leave it" rule re-reports the link when its target changes.
- [x] `fleetdoctor diff` on the finding describes the link in words.
- [x] The README's checks table has the row.
- [x] With `[stow]`, a stow link in `~/.local/bin` to a package's own
      entry that is a link to nothing: a `bin` finding with no fix, and the
      stow check still reads the package stowed. Whatever `scan_depth` and
      the filesystem say. The fix template, run on such a link, removes
      nothing and fails.
