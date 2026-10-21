---
id: "010"
title: Machine list against Fleetwatch hosts check
milestone: M1 Report
depends_on: ["005"]
---

# 010 Machine list against Fleetwatch hosts check

## Goal

Notice when Fleet doctor's machine list and a Fleetwatch hosts file disagree,
so a machine is not watched by one tool and forgotten by the other.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), the last row

## Scope

- Collector: `~/.config/fleetwatch/hosts` on each machine where it exists
  (`<label> <ssh target> [<hostname>]` per line, `#` comments).
- Judge: match lines to machines by ssh target, then label; a line with target
  `local`, or whose hostname matches, maps to that machine. A machine missing
  from the hosts file, or a hosts line with no machine, is a finding. No fix.
- No hosts file on a machine: the check does not apply there. That is not
  unknown; absence is known.

## Done when

- [x] Matching lists: clean.
- [x] A machine missing from the hosts file, and an extra hosts line: one
      finding each.
- [x] No hosts file: no finding and no unknown.
