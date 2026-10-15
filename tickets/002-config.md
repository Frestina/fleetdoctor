---
id: "002"
title: Config loading and validation
milestone: M1 Report
depends_on: ["001"]
---

# 002 Config loading and validation

## Goal

Read the config into one validated object with every default filled in, so no
other code reads TOML or guesses a default.

## Spec

- [Config](../SPEC.md#config), [Defaults](../SPEC.md#defaults),
  [The machine list](../SPEC.md#the-machine-list)
- [Security](../SPEC.md#security)

## Scope

- Path: `$XDG_CONFIG_HOME/fleetdoctor/config.toml`, falling back to
  `~/.config/fleetdoctor/config.toml`. Read with `tomllib`.
- Two shapes:
  - **main:** has `[machines]`
  - **viewer:** has `main = "<alias>"` and optionally `main_command`
  - both, or neither: error
- Every key in the spec's config example, with type checks and the spec's
  defaults: `mode`, `unattended`, `notify`, `stale_after` (durations such as
  `"2h"`, `"90m"`), `ssh_options`, `[machines]` (with `local = true`),
  `[stow]`, `[[repo]]`, `[[file]]`, `[[tool]]`, `[[check]]`, `[[approve]]`,
  `[[leave]]`.
- An unknown key is an error naming its full path (`stow.onyl`), so typos do
  not silently switch rules off.
- Paths stay as written (`~/...`). They are expanded on the machine they apply
  to, not here.
- Refuses to run, with the reason, if the file is not owned by the user or is
  writable by group or others: it holds code that runs on every machine.
- No config: one line pointing at `fleetdoctor init`.

## Not in this ticket

- Writing the config (012, 016, 020).
- Meaning of each rule beyond its shape (the check tickets).

## Done when

- [x] Tests cover: both shapes, both-or-neither error, every default, a
      bad type, an unknown key, a bad duration, group-writable refusal,
      missing file message.
- [x] Loading returns one object; nothing outside this module imports `tomllib`.
