---
id: "007"
title: Dotfiles and git repos check
milestone: M1 Report
depends_on: ["005"]
---

# 007 Dotfiles and git repos check

## Goal

Report uncommitted, unpushed, behind and diverged repos, against the upstream
or another machine.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), the git rows and the
  "git without fetching" note
- [Config](../SPEC.md#config), `[[repo]]`

## Scope

- Collector: `fd_need git`; per repo: exists, branch, HEAD, upstream and its
  URL, ahead/behind against the last fetch, uncommitted and untracked file
  names (capped, with a count).
- `fetch = true` fetches first with `GIT_TERMINAL_PROMPT=0` and an ssh command
  using `BatchMode=yes`. A failed fetch makes that repo's upstream comparison
  unknown; the rest still reports.
- Judge, with `reference = "upstream" | "<machine>"`:
  - uncommitted changes: no fix
  - unpushed commits: `git.push` (needs key)
  - behind upstream or the reference machine: `git.pull-ff` (needs key when
    the remote URL is ssh, otherwise normal)
  - diverged, detached, no upstream: no fix
  - repo missing on a machine: a finding
- Across machines, compare HEADs with the main machine's own clone
  (`merge-base --is-ancestor`, `rev-list --count`); when it lacks a commit,
  fall back to the far side's own counts, as Fleetwatch does.

## Done when

Fixture tests with a local bare repo as the remote:

- [x] Clean; dirty; ahead; behind; diverged; detached; no upstream.
- [x] desktop two commits behind xps: a finding on desktop naming xps.
      (Scenario 1, detection.)
- [x] `git` missing: unknown, never clean.
- [x] A fetch that fails: upstream comparison unknown, uncommitted changes
      still reported.
