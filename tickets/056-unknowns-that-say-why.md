---
id: "056"
title: Unknowns that say why
milestone: M9 Second sweep
depends_on: ["036", "048", "055"]
---

# 056 Unknowns that say why

## Goal

Two places where Fleet doctor already reads unknown, rightly, now also say
why, so the user can act on it.

- **The stow collector's silent exits.** Where a `readlink` fails in
  `checks/stow/collect.sh`, the collector exits 1 without a word, since
  GNU `readlink` says nothing without `-v`. The machine reads unknown,
  "exit 1", and neither the user nor a test can tell which path failed.
  Found in 036, where it hid the cause.
- **init and a stow judge that could not tell.** Where the stow judge in
  `init` is unknown, the stow packages are not asked about and no note
  says why. Since 048 that includes a judge past its time limit. Found in
  048.

## Spec

- [The check contract](../SPEC.md#the-check-contract): unknown with the
  last line of stderr
- [First run](../SPEC.md#first-run), on the main machine: The check, a
  machine where it cannot tell named with why

## Scope

- `checks/stow/collect.sh`: each `|| exit 1` first prints one line on
  stderr naming what failed and the path (shell-quoted with `%q`), so the
  unknown's reason is that line. Look for other silent `exit 1`s in the
  built-in collectors while there, and give each a line the same way.
- `first_run`: when the stow judge is unknown on a machine, or on all of
  them, the packages question says which machines are not known and why
  (the unknown's reason, as the results would show it). When it is unknown
  everywhere, `init` says the stow packages were not asked about and why,
  and goes on.

## Done when

- [ ] A test: a stow fixture where the `readlink` fails (an unreadable
      directory on the way); the stow check is unknown with a reason that
      names the path.
- [ ] A test: `init` with the judge's limit patched low and a slow ignore
      list; the output says the stow packages were not asked about,
      "judging took over ...", and `init` goes on to write the config when
      accepted.
- [ ] The whole suite passes.
