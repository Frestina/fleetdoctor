---
id: "001"
title: Project scaffold
milestone: M1 Report
depends_on: []
---

# 001 Project scaffold

## Goal

Give every later ticket a place to land: the layout, the command entry point,
the installer and the test runner.

## Spec

- [Stack and repository](../SPEC.md#stack-and-repository)

## Scope

- Layout:
  - `bin/fleetdoctor`: the command. Finds its package by resolving its own
    path through symlinks, so a link in `~/.local/bin` works.
  - `fleetdoctor/`: the Python package.
  - `fleetdoctor/checks/`: one place per built-in check, its bash collector
    and its Python judge side by side.
  - `tests/`: `unittest` tests, run by `tests/run`.
- `fleetdoctor --version` and `--help`. Subcommands are added by later tickets.
- Exits with a one-line message on Python older than 3.11.
- `install.sh` links `bin/fleetdoctor` into `~/.local/bin`. It refuses to
  replace a file that is not already a link, and says so.
- `tests/run` runs the unit tests, `bash -n` on every `.sh` file, and
  `shellcheck` when it is installed.
- `LICENSE` (MIT, Frestina).

## Not in this ticket

- Any real subcommand.

## Done when

- [x] `./install.sh`, then `fleetdoctor --version` works from another directory.
- [x] Running `install.sh` again is harmless; with a regular file at
      `~/.local/bin/fleetdoctor` it refuses and changes nothing.
- [x] Python 3.10 gets a one-line error, not a traceback.
- [x] `./tests/run` passes and fails when a `.sh` file has a syntax error.
