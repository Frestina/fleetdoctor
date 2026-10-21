---
id: "023"
title: README and live acceptance
milestone: M5 Fleetwatch and release
depends_on: ["020", "021", "024"]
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

## Done when

- [ ] README followed on a fresh machine by someone else (or an agent) gets a
      working setup.
- [ ] All 12 scenarios recorded as passing, scenario 11 live.
