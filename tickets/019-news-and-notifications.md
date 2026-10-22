---
id: "019"
title: News and notifications
milestone: M3 Run on its own
depends_on: ["017", "018"]
---

# 019 News and notifications

## Goal

Tell the user about new drift once, on the machine they are sitting at.

## Spec

- [Notifications](../SPEC.md#notifications)
- [Defaults](../SPEC.md#defaults), `notify`

## Scope

- `shown.json` on the main machine, keyed by finding id and fingerprint.
- `fleetdoctor news [--mark-shown [KEY...]]`: open findings, new unknowns and
  the stale notice not yet shown, each with a `key` (what `shown.json`
  records: the finding id and fingerprint, or what identifies the unknown or
  the stale notice) in `--json`. `--mark-shown` records them: only the keys
  given, else everything listed.
- `notify`: `auto` resolves on the viewer: badge where Fleetwatch is
  installed there (its plugin directory exists), otherwise notification. The
  timer takes `notify` from the main machine's answer.
- `fleetdoctor timers install --notify` on a viewer: a user timer every 10
  minutes. It runs `news --json`, raises one notification per item with
  `notify-send` (grouped into one when there are more than three), and only
  when `notify-send` succeeded runs `news --mark-shown` with exactly those
  keys. Badge only: no notification, nothing marked.
- The main machine unreachable from the timer: one notification, "Fleet
  doctor: cannot reach <main>", per outage. The viewer notes it in
  `~/.local/state/fleetdoctor/unreachable-said` and removes the note when
  the main machine answers again.
- Review follow-ups: the main machine answering without news (an error
  there, no answer in time, news that does not read) is said once, "Fleet
  doctor: no news from <main>", like "cannot reach". One note,
  `no-news-said` in place of `unreachable-said`, holds which of the two
  was said; the other is said once too, and the note goes when news reads.
  A test of `notify._batches`.
- `notify-send` joins the test guard (`tests/guard/sitecustomize.py`), with
  a loud stand-in in `tests/bin`, so no test raises a real notification.
- The main machine never notifies other machines.

## Done when

- [x] A finding shown via one viewer is not news on another.
- [x] A finding whose fingerprint changes is news again.
- [x] A new unknown and the stale notice are news, the stale notice once.
- [x] `notify = "auto"` resolves to badge with Fleetwatch present on the
      viewer, notification without.
- [x] A `notify-send` that fails marks nothing shown: the next timer run
      raises the same news again.
- [x] News that arrives between the two calls is not marked shown.
- [x] The main machine unreachable: one notification for the outage, not
      one per timer run, and one again after it answered and went away.
- [x] No test reaches the real `notify-send`: the guard refuses it.
- [x] The main machine answering with an error, with no `fleetdoctor` at
      `main_command`, with news that does not read, and giving no answer in
      time: one "no news from <main>" notification with the error, not one
      per timer run, and exit 2.
- [x] Unreachable, then answering with an error: "cannot reach" and then
      "no news from" once each. News that reads removes the note, and the
      next outage is said again.
- [x] A "no news from" notification that does not go out is tried again on
      the next run.
- [x] `notify._batches` is tested: keys split into calls under
      `_MARK_BYTES`, none lost, a single long key still sent.
