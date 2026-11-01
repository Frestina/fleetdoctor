---
id: "030"
title: Behind another machine, when the main machine's clone lacks the commit
milestone: M5 Live use and fleetlog
depends_on: ["007"]
---

# 030 Behind another machine, when the main machine's clone lacks the commit

## Goal

A plain `git push` from one machine makes the others read "behind", not
"unknown".

Found in the two weeks of use. A push from a viewer puts a commit in no clone
but that viewer's and the remote. The main machine's clone cannot place it,
so every machine following that branch reads unknown, "lacks a401e14; pull
there or set fetch = true", and the user was never told that two machines
were behind. `fetch = true` is no way out for a private repo over ssh: the
fetch runs with no agent, on every machine.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), "Git repos, in detail"

## Scope

- The repo collector prints the HEAD's recent commit ids (a fixed number, say
  200, first parent or not to be decided here), as facts, with no fetch and no
  key.
- When the clone cannot place two HEADs, the judge looks for each in the
  other machine's list. A HEAD found there is behind by its place in the list,
  and the finding names the machine ahead, as the clone's answer would.
- Found in neither list stays unknown, as today (rule 1).
- The spec says so, and what the reason says when it stays unknown.
- Whether a finding that came from a list offers `git.pull-ff`, and what its
  diff can show, to be decided here.

## Done when

- [ ] A commit pushed from one machine reads "1 commit behind <machine>" on
      the others, with the main machine's clone lacking it, on the main
      machine too.
- [ ] Two machines that diverged, or apart by more than the list holds, read
      unknown, never clean.
- [ ] A far side that prints a malformed list reads unknown.
