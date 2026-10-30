---
id: "028"
title: A config file on a machine an only rule leaves out
milestone: M5 Live use and fleetlog
depends_on: ["008"]
---

# 028 A config file on a machine an only rule leaves out

## Goal

A file a `[[file]]` rule covers is judged on every machine the rule names,
never dropped because a stow package holding the path is not meant for that
machine.

Found reviewing 026. In `file/judge.py`, `_owners` gives the path to the stow
check on any machine whose stow dir has a package holding it, whatever `only`
says. On a machine `only` leaves out, the stow check reports nothing unless
the package is stowed there, and the config files check has already stepped
aside. So a copy with other content, or a link to one, reads clean there.
Reproduced on the code before and after 026:

- `[stow]` with `only.fleetdrop = ["anvil", "bench"]`, and a `[[file]]` rule
  for `~/.config/fleetdrop/hosts` on all three machines.
- anvil and bench have it stowed. crate has the package in its stow dir, and
  at the path a plain file with other content, or a link to one.
- `fleetdoctor check`: every machine `clean`, no findings.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), "Config files, in detail": "A
  stow package holds the path only where the stow check judges it"
- [What must never happen](../SPEC.md#what-must-never-happen), rule 1

## Scope

- `_owners` also leaves out a package `only` keeps off this machine, unless the
  path is that package's own there (`linked`), which the stow check reports as
  stowed where it should not be.
- The user decided (2026-10-30), and the spec's "Config files, in detail"
  records it: such a machine is judged like any other, so one without the
  file gets a finding unless the rule's `machines` leaves it out.
- Tests: on a machine `only` leaves out, a plain copy with other content and an
  own link to one each give the content finding, no file there gives the
  missing finding, and the package stowed there gives the stow finding once
  and no file finding.

## Done when

- [x] A file with other content on a machine `only` leaves out is reported.
- [x] A machine `only` leaves out, without the file, gets the missing finding
      when the rule's `machines` includes it.
- [x] A package stowed where `only` says it should not be is still reported
      once, by the stow check.
- [x] `./tests/run` passes.
