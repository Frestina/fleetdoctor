---
id: "045"
title: --json where it does nothing, and an approval that will not cover the copy
milestone: M8 Loose ends
depends_on: ["040"]
---

# 045 --json where it does nothing, and an approval that will not cover the copy

## Goal

Two places where Fleet doctor quietly does less than the command line
suggests now say so.

- **`--json` with a command that has none.** `fleetdoctor --json fix <id>`
  accepts the global `--json` and ignores it, so a script gets text where
  it asked for JSON. Found in 038.
- **`fix --approve` on a copy from another machine.** Saying yes to a
  `file.copy` whose source is not the main machine, with `--approve`,
  writes an approval of `file.copy` on that machine as for any normal fix.
  Since 040 it covers only copies from the main machine, so not the one
  just said yes to, and nothing says so. Found in 040.

## Spec

- [Command](../SPEC.md#command): `--json` refused with other commands
- [Permission modes](../SPEC.md#permission-modes): `fix --approve`, and
  `file.copy` without asking only from the main machine

## Scope

- `cli`: the global `--json` given with a command whose own parser has no
  `--json` is an error, exit 2, nothing run: "--json works with the
  results, check and news, not with <command>". On a viewer it is refused
  there, before the call.
- `cli._approve`: for a `file.copy` whose source is not the main machine,
  the approval is written as now, and the line says "approved file.copy on
  <m>; it covers only copies from the main machine, so not this one from
  <source>". Use `approve.copied_from` and `approve.ignored`.

## Done when

- [x] A test: `fleetdoctor --json fix <id>`, `--json leave <id>` and
      `--json timers` each exit 2 with the message and run nothing, on the
      main machine and on a viewer (no call made).
- [x] `fleetdoctor --json`, `check --json` and `news --json` work as
      before.
- [x] A test: `fix --approve` on a copy from another machine writes the
      approval and prints the line naming the source; on a copy from the
      main machine the line is as before.
