---
id: "057"
title: Four lines that say the wrong thing
milestone: M9 Second sweep
depends_on: ["018", "019", "043", "045"]
---

# 057 Four lines that say the wrong thing

## Goal

Four lines the user or the journal sees are now true, or gone. What Fleet
doctor does stays as it is.

- **"said so already" when it was not said.** When the notification timer
  cannot reach the main machine and `notify-send` fails, `notify.run`
  prints "cannot reach <main>, said so already" to the journal, though
  nothing went out and no note was written. `_say_once` returns False in
  both cases. Found in 023's rehearsal.
- **A late window's stray error line.** When a needs-key window starts
  after Fleet doctor stopped waiting and its directory is gone, bash prints
  "No such file or directory" above "Fleet doctor stopped waiting for this
  window; nothing was run.". In `key._WINDOW`, `2>/dev/null` comes after
  the redirection that fails. Found in 043.
- **An approval of `file.copy` already there, for a copy from
  elsewhere.** `fix --approve` on a copy whose source is not the main
  machine, where `file.copy` is approved on that machine already, says
  "file.copy is approved on <m> already; nothing written". It does not say
  that the approval does not cover this copy. Since 045 only the line for a
  new approval says so. Found in 045.
- **"Connection to <main> closed."** ssh prints it at the end of every
  `ssh -t` session, so it follows every `fix` and `edit` from a viewer.
  Found in 018.

## Spec

- [Notifications](../SPEC.md#notifications): said once per outage
- [Classes](../SPEC.md#classes): a window that starts late runs nothing
  and says so
- [Permission modes](../SPEC.md#permission-modes): `fix --approve` on a
  `file.copy` from elsewhere, whether the approval was written or found
- [Command](../SPEC.md#command): a viewer's `-t` call adds `-o
  LogLevel=ERROR`

## Scope

- `notify`: `_say_once` tells "said before" from "could not say". The
  journal line for the second says the notification did not go out, and
  that it is tried again next time (which is what happens now).
- `key._WINDOW`: `2>/dev/null` before the redirection that can fail, so
  the late window prints only its own line. Check the other redirections
  in that script the same way.
- `cli._approve`: for a `file.copy` from a machine other than the main
  one, the line for an approval already there says it covers only copies
  from the main machine, so not this one from <source>, as the line for a
  new one does.
- `viewer`: the `ssh -t` pass-through call adds `-o LogLevel=ERROR`. The
  `-T` calls stay as they are, and so do the needs-key fixes' own `ssh -t`
  calls, which add only `-t` (see Classes).

## Done when

- [ ] A test: an unreachable main machine and a failing `notify-send`; the
      journal line says it did not go out, and the next run with
      `notify-send` working raises the notification.
- [ ] A test: a late window whose directory is gone prints exactly the one
      line.
- [ ] A test: `fix --approve` on a copy from another machine, with
      `file.copy` approved there already, says the approval does not cover
      it.
- [ ] A test: a viewer's `fix <id>` from a terminal passes `-o
      LogLevel=ERROR` with `-t`, and a `-T` call does not.
- [ ] The whole suite passes.
