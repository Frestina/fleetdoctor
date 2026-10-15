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

- [Built-in checks](../SPEC.md#built-in-checks), the tool row and the
  "why the location check looks in three places" note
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

## Done when

- [ ] A command link pointing into an old checkout on one machine: finding
      with both paths. (Scenario 3a.)
- [ ] A plugin directory linked to an old dev path: finding. (Scenario 3b.)
- [ ] A test process started from a copy in a temp dir: finding naming its
      path; the process is still running afterwards. (Scenario 3c.)
- [ ] Versions differ across machines: finding.
- [ ] No fix offered on any of these.
