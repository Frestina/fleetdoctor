---
id: "040"
title: What a hostile checked machine can still do
milestone: M7 After the audit
depends_on: ["014", "016", "017"]
---

# 040 What a hostile checked machine can still do

## Goal

A checked machine that prints whatever it likes can no longer hang every
run, put escape sequences in the user's terminal, or write a file onto
another machine that nobody saw. From the audit of 2026-11-13.

- **Stow ignore lines are run as regular expressions.** A far-side
  `.stow-local-ignore` line such as `(a+)+b`, and a file name of about 40
  `a`s, makes `checks/stow/judge.py`'s matching take hours. The judge runs
  while the run holds the results lock (`run.py`), which waits with no
  limit, and the units have no time limit, so every later run, retry, fix
  and `init` waits behind it. Checking stops on every machine: stale, not
  falsely clean, but stopped.
- **Raw far-side text in error messages.** `diff.py` puts `frame.stderr`
  and the ssh error line into `Unavailable` messages without escaping, and
  `cli.main` prints them. A hostile machine can put OSC 52 (a clipboard
  write) or a screen clear in front of the user at `fleetdoctor diff`, or
  at `fix` on a destructive finding there. Unicode bidi and format
  characters are not escaped anywhere in shown text.
- **`file.copy` to a machine without the file shows nothing.** It is
  class normal, so no diff is shown, and in auto mode with `unattended =
  true` it runs with nobody asked. When a hostile machine holds the only
  copy, or wins the vote, its file becomes the source, and a shell rc file
  or a Hyprland `exec` line gives it code execution on the machine it is
  copied to. Decided with the user: show the content before asking, and
  copy without asking only from the main machine.

## Spec

- [When it runs](../SPEC.md#when-it-runs): the time limits, the results
  lock's wait
- [Permission modes](../SPEC.md#permission-modes): `file.copy` without
  asking only from the main machine
- [Built-in checks](../SPEC.md#built-in-checks), "Diffs at fix time"
- [JSON](../SPEC.md#json): `approved`
- [Security](../SPEC.md#security)

## Scope

- `timers.py`: `TimeoutStartSec=30min` on the hourly service and
  `TimeoutStartSec=4min` on the retry. Units already installed are
  rewritten by `timers install`, as now.
- Every taker of the results lock (`run.py`, `fix.py`) waits at most the
  call deadline, and one that does not get it stops with an error, exit 2,
  writing nothing ("another run is still writing the results").
- Escape far-side text once where it comes in: `frame.stderr` and the ssh
  error line in `collect.parse`. `cli.main` prints every error through
  `show.plain`. `show.plain`, `diff.safe` and the notification text escape
  Unicode bidi and format characters (category `Cf`) as `\u{NNNN}` or the
  like, beside control characters.
- `approve.chosen` (and so `pending`, `fix --approved`, auto mode and
  `approved` in the JSON): a `file.copy` whose finding's `source` is not
  the main machine is not chosen, and `pending` warns, as for a destructive
  approval: "the approval of file.copy on <m> is ignored for <id>: it
  copies from <source>, not the main machine, so it asks".
- `cli._fix`: a `file.copy` to a machine without the file fetches its diff
  (from nothing to the source's file) with the destructive ones, and
  `_ask` shows it before asking. A source over 1 MiB or not text is
  described by size and hash, as in every diff.
- From a viewer the same, since `fix` runs on the main machine.

## Not in this ticket

- A time limit on each judge in Python, which would need a child process
  per judge (backlog).
- `file.copy` over an existing file, which is destructive and already
  shows its diff.

## Done when

- [x] The installed hourly and retry units carry their `TimeoutStartSec`,
      and the test of the unit text says so.
- [x] A test holding the results lock: a `check` started meanwhile waits
      at most the deadline (patched short), then exits 2 with the message
      and writes nothing.
- [x] A test: a machine whose `diff` read prints an escape sequence (ESC,
      OSC 52) and a bidi override on stderr; `fleetdoctor diff` prints them
      escaped.
- [x] A test: auto mode, an approval of `file.copy` on a machine, and the
      file's source another checked machine: nothing is copied, the
      warning is printed, and `approved` is false in the JSON. With the
      main machine as the source, it is copied as before.
- [x] A test: `fleetdoctor fix <id>` on a `file.copy` to a missing file
      shows the source's content before the question, and No copies
      nothing.
