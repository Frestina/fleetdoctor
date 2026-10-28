---
id: "023"
title: README and live acceptance
milestone: M5 Live use and fleetlog
depends_on: ["020", "021", "024", "025"]
---

# 023 README and live acceptance

## Goal

Someone else can install and use Fleet doctor from the README, and every
acceptance scenario has been seen to hold on a real fleet.

## Spec

- [Acceptance scenarios](../SPEC.md#acceptance-scenarios)
- [Where things live](../SPEC.md#where-things-live)

## Scope

- README: what it is, requirements, install, first run, config reference,
  permission modes, what it runs and stores, how to remove it by hand.
- Run all 12 scenarios on real machines. Scenario 11 can only be shown live:
  keep an ssh session with a forwarded agent open into a checked machine
  through an hourly run, and confirm the agent still works in it.
- Record results in `docs/ACCEPTANCE.md` with fictional machine names.
- The live run is done with the user, not alone. Write the README and a
  step-by-step runbook for the 12 scenarios in `docs/ACCEPTANCE.md` first,
  using throwaway `$HOME`s or a container only. Then stop, with nothing
  installed, staged or fixed on any real machine, this one included, and
  hand the runbook to the user. The live steps run only once the user has
  read it and is there to approve each one.
- Two comments still say summaries reach "Fleetwatch and notifications":
  `shown()` in `fleetdoctor/checks/__init__.py` and a docstring in
  `tests/test_stow.py`. Fleetwatch shows no findings since 025; say
  notifications only. (The user chose to do this here, 2026-10-28.)
- Review follow-ups, on the README and the runbook before the live run:
  news goes to one viewer, the agent preflight matches the README, the
  class of `git.pull-ff`, and one backlog line for `uninstall`.

## Done when

- [ ] README followed on a fresh machine by someone else (or an agent) gets a
      working setup.
- [ ] All 12 scenarios recorded as passing, scenario 11 live.
- [x] The runbook expects news (scenario 6's unknowns, scenario 8's stale
      notice) on one viewer, not on each; "cannot reach anvil" stays on each.
- [x] The runbook's 0.4 tries the call as the README does, without
      `-o IdentityAgent=none` first, and both name the ssh target from the
      hosts file, not the label.
- [x] The README says `git.pull-ff` needs the key when the remote is ssh.
- [x] `tickets/BACKLOG.md` has one line for an `uninstall` command.
