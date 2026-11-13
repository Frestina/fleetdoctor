---
id: "050"
title: Small Python cleanups
milestone: M8 Loose ends
depends_on: ["041", "048"]
---

# 050 Small Python cleanups

## Goal

Copies and dead code the audit found in the Python are gone, with nothing
changing in what Fleet doctor does.

Found in the audit of 2026-11-13, and in 040. It comes last because 048
touches `run.py` and the judges.

## Spec

None changes. Nothing user-visible changes, and `tests/golden/show.json`
stays as it is.

## Scope

- Judge helpers copied across the check modules (`_finding`, `_known`,
  `_line`, `_path`/`_rel`, the sha regexes) move to `checks/__init__.py`.
- The main machine's name, computed inline in several places (one more in
  `approve.ignored` since 040), becomes a `Config.local_machine` property.
- Lock plus collect, repeated in `run.py` and `fix.py`, becomes one helper,
  and `uninstall.py` uses the lock paths those modules define, not its own
  spelling.
- `cli.py` builds the current report in one `_report(cfg, wanted)`.
- The needs-key script building in `cli._to_hand_back` and `key.py` is
  kept in `key.py` only.
- Unreachable "not supported yet" branches (`fix.py`,
  `checks/file/__init__.py`, `checks/bin/__init__.py`,
  `checks/stow/__init__.py`) go, and `("git.push", "git.pull-ff")` is
  written once beside `_ACTIONS`.
- Stale comments at `findings.py` ("Carried out in 013") and `show.py`
  (above the wrong constant) are fixed.
- Tests: unused imports in `tests/test_leave.py`, f-strings without
  placeholders in `tests/test_bin.py` and `tests/test_show.py`, `states()`
  and `log()` copied across test files into `tests/fleet.py`, and the
  `# noqa: BLE001:` comments written so ruff reads them.

## Done when

- [x] Each item above is done, or, where one turns out not to be a pure
      cleanup, left as it is with why in the handover.
- [x] `ruff check` (if installed) reports nothing new, and the noqa
      comments are read by it.
- [x] The whole suite passes with no test changed except to use the moved
      helpers.
