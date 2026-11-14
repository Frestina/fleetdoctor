---
id: "062"
title: edit with no EDITOR set
milestone: M10 Back on the real fleet
depends_on: ["005", "018"]
---

# 062 edit with no EDITOR set

## Goal

`fleetdoctor edit` opens the config from a viewer on a main machine where
no `EDITOR` is set, as long as a usual editor is installed there.

Found in 061, live. From xps, `fleetdoctor edit` said "cannot run vi: No
such file or directory". The command runs on old-laptop through ssh's
`bash -c`, which reads none of the shell setup that sets `EDITOR` for
interactive shells. `cli._edit` then falls back to `vi`, and Omarchy does
not install `vi`. So `edit` from a viewer cannot work on an Omarchy main
machine. On the main machine itself it works only where the shell sets
`EDITOR`.

## Spec

- [Config](../SPEC.md#config): `$VISUAL`, else `$EDITOR`, else the first
  of `nvim`, `vim`, `nano` and `vi` on the `PATH`; with none, say to set
  `EDITOR` there, exit 2
- [Command](../SPEC.md#command): the `edit` row

## Scope

- `cli._edit`: take `$VISUAL`, else `$EDITOR`, split as now. An empty
  value counts as unset; today `EDITOR=""` falls back to `vi`, and
  "EDITOR is set but empty" only comes from a value of spaces. With
  neither set, use the first of `nvim`, `vim`, `nano`, `vi` that
  `shutil.which` finds. With none, the error reads "no editor found on
  <this machine's name>: set EDITOR there (nvim, vim, nano and vi are not
  on the PATH)", exit 2, nothing opened, no directory made.
- An editor named by `VISUAL` or `EDITOR` that cannot run still says
  "cannot run <it>", as now. The list is only for when neither is set.
- README: the commands list says "open the config in your editor", and
  the line that explains `edit` names the order.

## Done when

- [x] A test: neither variable set, a `PATH` holding only a fake `nano`;
      `edit` runs it on the config.
- [x] A test: `VISUAL` and `EDITOR` both set; `VISUAL` wins.
- [x] A test: neither set and none of the four on the `PATH`; exit 2 with
      the message, no config directory made.
- [x] A test: from a viewer, the call passes through as now (no editor
      chosen on the viewer).
- [x] The whole suite passes.
- [ ] Live, by the user: from xps, `fleetdoctor edit` opens old-laptop's
      config in nvim.
