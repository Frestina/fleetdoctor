---
id: "015"
title: Needs-key fixes
milestone: M2 Act
depends_on: ["013"]
---

# 015 Needs-key fixes

## Goal

Push and pull dotfiles with the user's key in front of the user, never through
Fleet doctor's own calls.

## Spec

- [Classes](../SPEC.md#classes), needs key
- [The ssh call](../SPEC.md#the-ssh-call), why the agent is never forwarded

## Scope

- Kinds: `git.push`, `git.pull-ff` (`--ff-only`), and `user.<name>` with
  `fix_class = "needs_key"`.
- Run as `ssh -t <alias> '<command>'` through the user's own ssh config, so the
  key prompt appears in front of them; locally, without ssh, for the machine
  they are on. From a terminal, inline; otherwise in a new terminal window
  (`xdg-terminal-exec`, falling back to `$TERMINAL`).
- Afterwards, re-check that machine and record `fixed` or `failed`.
- Never part of auto or unattended runs: listed as "waiting for you".
- Attempted through Fleet doctor's own calls anyway: `failed`, never done.
- Run from a viewer: completed in 018.

## Done when

- [x] The command is built with quoting and adds no ssh options of its own.
- [x] desktop behind xps: the pull is listed as waiting, and runs only when
      the user starts it. (Scenario 1, fix.)
- [x] Re-check after the command decides `fixed` or `failed`.
