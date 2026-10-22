---
id: "020"
title: First run on the main machine
milestone: M4 First run
depends_on: ["007", "009", "010", "017"]
---

# 020 First run on the main machine

## Goal

Someone with no config gets a working one by answering questions about what
Fleet doctor found, not by reading a reference.

## Spec

- [First run](../SPEC.md#first-run)
- [The machine list](../SPEC.md#the-machine-list)
- [Defaults](../SPEC.md#defaults)

## Scope

- `fleetdoctor init` with plain terminal prompts (no `gum`).
- Machines: proposed from `~/.ssh/config` (concrete `Host` entries; no
  wildcards, no `Match`) and any Fleetwatch hosts file; the user picks.
- Dotfiles dir: where existing links in `$HOME` point, then `~/dotfiles`,
  `~/.dotfiles`. Its stow packages and git repo become rules.
- Tool rules for Omarchy plugins and every link in `~/.local/bin`, with where
  each resolves here.
- With permission, one read-only check against the picked machines. Each
  difference becomes a question: shared, or only on these machines (an `only`
  rule).
- Shows the proposed config; writes it only on accept, with `open(..., "x")`
  and mode 600.
- Then offers, one at a time: the timers and lingering (017).
- Nothing is changed on any machine before the config is accepted, and the
  check it runs is read-only.
- Review follow-ups: the shared-or-only question says only what the check
  will do. With `packages = "all"` each machine is judged on its own stow
  dir, so a machine whose stow dir lacks the package gets no finding for it
  until the package is there and not stowed.

## Done when

- [x] Scripted-input test from an empty fixture home to an accepted config.
- [x] `~/.ssh/config` parsing skips wildcards and `Match` blocks.
- [x] A starship package stowed only on one fixture machine produces the
      shared-or-only question, and "only" writes `only.starship`.
- [x] Declining at the end writes nothing.
- [x] An existing config is never replaced.
- [x] A package stowed on one machine and missing from another's stow dir:
      the question's "shared" line does not promise that machine a finding
      now, and a `check` after answering "shared" reports what the question
      said, tested. The spec's "The check" bullet says so.
