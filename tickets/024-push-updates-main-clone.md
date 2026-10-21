---
id: "024"
title: A push updates the main machine's clone
milestone: M2 Act
depends_on: ["015"]
---

# 024 A push updates the main machine's clone

## Goal

A `git.push` that worked reads `fixed`, also when it was run from a machine
other than the main one.

Today the re-check compares the pushed machine's new HEAD using the main
machine's clone, which has not fetched the new commits. It cannot place
them, so the repo is unknown and the push reads `failed`. On a fleet whose
main machine is always-on and rarely used (old-laptop), every push from
another machine would look like a failure.

## Spec

- [Carrying out a fix](../SPEC.md#carrying-out-a-fix), the `git.push`
  bullet
- [Classes](../SPEC.md#classes), needs key
- [Built-in checks](../SPEC.md#built-in-checks), "Git without fetching" and
  "Git repos, in detail"

## Scope

- After a `git.push` that exited 0 on a machine other than the main one,
  the main machine's clone of that repo fetches its upstream's remote, then
  the re-check runs as before.
- The fetch runs in front of the user, like the push: in the same terminal,
  or in the same window when the push opened one, so its key prompt appears
  there too. It runs on the main machine without ssh.
- It holds the main machine's lock while it fetches, as well as the pushed
  machine's lock, so no run reads the clone mid-fetch.
- It fetches only. The main machine's branch, work tree and index are not
  touched, and its own repo finding stays as the next run judges it.
- No fetch when the main machine has no clone at the repo's path, or its
  branch has no upstream: the re-check decides as it does today.
- A fetch that fails leaves the push `failed`, with the fetch's error in the
  reason, so the user knows the push itself may have worked.
- The backlog line "A push from a machine whose commits the main machine's
  clone lacks" goes.
- Review follow-ups: no test can open a real terminal window.

## Not in this ticket

- Fetching the main clone after a pull, or on every run. `fetch = true` on
  the repo rule already does the latter.

## Done when

- [x] A push from a machine other than the main one, whose commits the main
      clone lacked, reads `fixed` (fake `ssh`, an ssh-like remote as in
      015's tests).
- [x] The fetch runs only after the push exited 0, and changes nothing on
      the main machine but its remote-tracking refs.
- [x] A fetch that fails gives `failed` with the fetch's error in the
      reason, and is logged.
- [x] A push from the main machine itself makes no extra fetch.
- [x] No test can open a real terminal window: inside the fake fleet,
      `xdg-terminal-exec` and `$TERMINAL` are a stand-in that runs nothing
      and fails loudly, unless a test puts its own fake terminal first.
