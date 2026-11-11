---
id: "033"
title: Where work was left is a setting
milestone: M6 On its own
depends_on: ["007", "020"]
---

# 033 Where work was left is a setting

## Goal

A `[[repo]]` rule can turn off the uncommitted and unpushed findings with
`local_work = false`, and keep the rest of the repo check.

Found in the two weeks of use. Uncommitted dotfiles were news again at every
edit, since that finding's fingerprint is a hash of the changes, and where
work was left is what fleetlog already shows. Fleet doctor stays a tool of
its own (Fleet's plan, task 16), so the findings that repeat fleetlog become
a setting rather than going: Fleet doctor works without fleetlog too.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks): the "Setup repos" rows,
  "Git repos, in detail" and "Where work was left"
- [Config](../SPEC.md#config), the `[[repo]]` example
- [First run](../SPEC.md#first-run), "The dotfiles directory"
- [Fleet tools](../SPEC.md#fleet-tools)

## Scope

- `local_work` on a `[[repo]]` rule: a boolean, `true` by default, in
  `config.Repo` and `_repo`'s known keys. Anything but a boolean is refused
  as `fetch` is.
- The repo judge: with `local_work = false`, no `uncommitted:<path>`
  finding, and no "unpushed" finding with `git.push`. Everything else is
  judged as now: behind its upstream or another machine with
  `git.pull-ff`, diverged, detached, no upstream, an upstream that is gone,
  ahead of or unplaced against a reference machine, and the unknowns.
  Today an unpushed machine returns early from `_branch`; with the setting
  off it goes on to the comparisons, placed by what it has pushed.
- The collector is unchanged, so stored facts read under either setting.
- `init`'s proposed `[[repo]]` rule writes `local_work = true`, with a
  comment that `false` leaves uncommitted and unpushed work to fleetlog.
- The README: the setting in the config example and the checks table's
  "Setup repos" row.

## Not in this ticket

- Collecting less with the setting off (see the backlog's "Clean filters
  run while checking").
- Turning the setting off on the author's machines, and their `only` rules
  (Fleet's plan, after the tickets).

## Done when

- [x] Without `local_work`, every existing repo test passes unchanged, and
      uncommitted changes and unpushed commits are reported as before.
- [x] With `local_work = false`: a machine with uncommitted or untracked
      files gets no `uncommitted:` finding, and one with only unpushed
      commits reads clean for that repo.
- [x] With `local_work = false`: a machine behind its upstream, behind
      another machine, diverged from its upstream, detached, or with no
      upstream is reported as with it on, `git.pull-ff` included.
- [x] With `local_work = false`: a machine with unpushed commits while
      another machine has pushed commits it lacks never reads clean (a
      finding or an unknown). (Rule 1.)
- [x] With `local_work = false` and `reference = "<machine>"`: a machine
      ahead of the reference is still reported.
- [x] `local_work = "no"` is refused when the config loads, naming the key.
- [x] Results stored with the setting on read with it off, and the other
      way round, with no unknown from the change alone.
- [x] `init`'s proposed config with a git repo has `local_work = true` and
      its comment, and loads.
- [x] The README shows the setting.
