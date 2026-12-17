---
id: "064"
title: The machines of a finding across machines, in the JSON
milestone: M11 The bar widget
depends_on: ["005"]
---

# 064 The machines of a finding across machines, in the JSON

## Goal

Every finding in `fleetdoctor --json` lists the machines it concerns, so
the bar widget can show a finding across machines under each machine it
names, as it shows every other finding.

Found while building the widget (`../fleetdoctor-omarchy`, its
ARCHITECTURE.md, "For Fleet doctor"). A finding across machines has
`machine` `*`, and only its `summary` names its machines, so the popup
can only put it under "across machines". 061 showed that drift notified
once and then left drops out of sight, and the widget is what keeps it in
sight: a finding that is not shown with the machine it is on is easy to
miss there too.

`Finding.machines` already holds the list (`fleetdoctor/findings.py`), and
`results.json` already stores it. Only `show.to_json` leaves it out.

## Spec

- [JSON](../SPEC.md#json): `machines` in the example and its bullet
- [The bar widget](../SPEC.md#the-bar-widget): what it needs that the JSON
  lacks is a Fleet doctor ticket, within schema 1's rules

## Scope

- `show.to_json`: each finding gets `machines`, a list, right after
  `machine`: `[machine]` for a finding on one machine, and for one across
  machines the machines in the groups it lists, in that order, as
  `Finding.machines` holds them. `schema` stays 1: a field is added, none
  changed.
- Results stored before this ticket read as now, since `results.json` has
  held `machines` from the start.
- The README's JSON part, if it lists the fields, gets the new one.
- Nothing else changes: not the text report, not `news --json`, not
  `results.json`.

## Not in this ticket

- The widget's use of it. That is in `../fleetdoctor-omarchy`, after this
  ticket is ready.

## Done when

- [x] `test_exactly_the_spec_fields` lists `machines` after `machine`, and
      the golden `tests/golden/show.json` holds it.
- [x] A test: a finding on one machine has `machines` `[<that machine>]`.
- [x] A test: a finding across machines (three machines, three values of
      a compare-form user check) has `machine` `*` and `machines` naming
      all three, in the order of the groups in its summary.
- [x] The whole suite passes.
