---
id: "063"
title: No "cannot reach" on every lid open
milestone: M10 Back on the real fleet
depends_on: ["019", "029"]
---

# 063 No "cannot reach" on every lid open

## Goal

Opening the lid on a viewer no longer raises "Fleet doctor: cannot reach
<main>" while the route to the main machine comes back, and a main
machine that is really off is still heard about, about 10 minutes on.
Every notice that goes out leaves a line in the journal.

Found in 061, live. On xps, "cannot reach old-laptop" came up on almost
every lid open, while old-laptop was up and checking. The timer runs at
once on a resume, and its first ssh call fails with "Connection timed
out": the network is up, the Tailscale route is not yet. That is not one
of the words 029 counts as offline, and it cannot become one, since a
main machine that is off over Tailscale times out the same way and would
then never be heard about (rule 1).

The same use showed that `notify.run` prints nothing when the notice
goes out (`_say_once` returns `NOW`) and exits 1, which the journal shows
as a clean, silent run. So the notices left no line, `grep notified`
could not count them, and the next run's "said so already" looked like
it came after a clean one (12-01 12:19 and 14:28, 12-13 18:42 and 18:43).

## Spec

- [Notifications](../SPEC.md#notifications): the bullet on a resume that
  leaves the route not yet there, and the one on the viewer offline
- [Where things live](../SPEC.md#where-things-live): `no-news-said`

## Scope

- `notify.run`, when ssh exits 255 with words that are not offline:
  - With no outage noted, or one noted before a sleep or a reboot, note
    when this one began and say nothing. Print one line on stderr: `cannot
    reach <main>: <err>; says so if it still cannot in 5 minutes`. Exit 1.
  - With an outage noted in this boot, no sleep since, and at least 5
    minutes of being awake since it began, say "cannot reach" once, as
    now. Before the 5 minutes are up, the same line as the first run.
  - Awake time is `CLOCK_MONOTONIC`, which stops in a suspend. A sleep
    shows as `CLOCK_BOOTTIME` less `CLOCK_MONOTONIC` having grown (allow a
    second for rounding); a reboot as a new
    `/proc/sys/kernel/random/boot_id`. Where either cannot be read, say
    "cannot reach" at once, as before 063, and say why in its journal
    line: held back while they cannot be read, the notice could be held
    back for good (rule 1).
- The start lives in the note, `no-news-said`, alongside what was said, so
  a "no news" already said is not said again because an outage began
  after it. A note that does not read as either is taken as no note.
- A run that gets news removes the note, as now, outage start included.
  An offline run leaves it as it was.
- Every notice that goes out prints a journal line: `notified: cannot
  reach <main>: <err>` and `notified: no news from <main>: <reason>`, so
  `grep notified` counts them with the news.
- The module docstring and the README's line on `no-news-said` say what
  the note now holds. The README's notification timer step says a lid
  open does not raise "cannot reach" and a main machine that is off is
  heard about about 10 minutes on.
- Review follow-ups: clocks that cannot be read say "cannot reach" at
  once instead of holding it back on every run.

## Not in this ticket

- "No news" (the main machine answers, but with an error) keeps being said
  at the first run: a resume does not cause it.
- Treating "Connection timed out" or any other ssh error as offline.

## Done when

- [x] A test: a first run that cannot reach the main machine raises
      nothing, prints the held-back line, exits 1, and notes the start.
- [x] A test: a run 5 minutes of awake time later, still unreachable,
      raises "cannot reach" once, and prints its `notified:` line; the run
      after that says "said so already".
- [x] A test: a run under 5 minutes after the start raises nothing.
- [x] A test: a sleep between the two runs (boot time grown, awake time
      not), and in another a new boot id, makes the second run the first
      of its outage: nothing raised.
- [x] A test: a run that gets news after a held-back run removes the note
      and raises no "cannot reach".
- [x] A test: an offline run between two failing runs leaves the start as
      it was, so the third run raises the notice 5 minutes after the first.
- [x] A test: a "no news" already said, then an outage: the outage is held
      back as above, and "no news" is not said again while the note stays.
- [x] A test: "no news" going out prints its `notified:` line.
- [x] Review: with clocks that cannot be read, the first failing run
      raises "cannot reach" once, its `notified:` line says the clocks did
      not read, and the next run says "said so already".
- [x] The whole suite passes.
- [ ] Live, by the user: on xps, a few lid opens over a day raise no
      "cannot reach old-laptop", and
      `journalctl --user -u fleetdoctor-notify --since today | grep "says so if"`
      shows the runs that held it back.
