---
id: "009"
title: Tool and plugin locations check
milestone: M1 Report
depends_on: ["005"]
---

# 009 Tool and plugin locations check

## Goal

Catch a tool that comes from the wrong place: a command link into an old
checkout, a plugin directory linked to an old dev path, or a process still
running from an old copy.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), the tool row, the "why the
  location check looks in three places" note and the "tool locations, in
  detail" note
- [Config](../SPEC.md#config), `[[tool]]`

## Scope

- Collector, per tool:
  - `command`: resolved with `readlink -f`. Look in `~/.local/bin` as well as
    `PATH`, since a non-interactive ssh shell often lacks it.
  - `path`: where the plugin directory resolves to.
  - `version_file`: its first line.
  - `process`: the user's own processes whose executable or command line
    matches, read from `/proc`, with their paths. Read only; never signal.
- Judge: a location outside the configured `path` is a finding; with no
  `path`, locations are compared across machines; versions are compared
  across machines. No fixes (report only).
- Review follow-ups:
  - `machines` on `[[tool]]`, as on `[[file]]`: where the tool is expected,
    default all. The check runs only there.
  - With `path`, a directory that resolves anywhere other than its own place
    (`readlink -f` of the path against that of its parent plus its name) is
    a finding on that machine, besides the comparison across machines.
  - The script rule for processes applies only when the executable is an
    interpreter (`sh`, `bash`, `dash`, `zsh`, `python*`, `perl`, `ruby`,
    `node`), so an editor or viewer with the file open does not match.

## Done when

- [x] A command link pointing into an old checkout on one machine: finding
      with both paths. (Scenario 3a.)
- [x] A plugin directory linked to an old dev path: finding. (Scenario 3b.)
- [x] A test process started from a copy in a temp dir: finding naming its
      path; the process is still running afterwards. (Scenario 3c.)
- [x] Versions differ across machines: finding.
- [x] No fix offered on any of these.
- [x] A plugin directory linked to an old dev path on the only machine that
      has the tool: finding. All machines linked to the same old path:
      a finding on each.
- [x] A tool rule with `machines` set: not checked, and not reported
      missing, on the machines outside the list.
- [x] `tail -f` or an editor on a file with the tool's name, in a dev
      checkout: no process finding. A shebang script run from a copy still
      is one (scenario 3c).
