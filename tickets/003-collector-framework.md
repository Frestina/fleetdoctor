---
id: "003"
title: Collector framework, the ssh call and "unknown"
milestone: M1 Report
depends_on: ["002"]
---

# 003 Collector framework, the ssh call and "unknown"

## Goal

Run every check for a machine in one call, local or over ssh, and turn its
output into facts per check, or "unknown" with a reason. This is where rule 1
is enforced for every check at once.

## Spec

- [The ssh call](../SPEC.md#the-ssh-call)
- [The check contract](../SPEC.md#the-check-contract)
- [What must never happen](../SPEC.md#what-must-never-happen), rules 1 and 3

## Scope

- A check interface: which machines it applies to, the bash collector, the
  variables it needs, and a judge (judges come in 004 and the check tickets).
- Build one script per machine: variables first, shell-quoted; then each
  collector in its own subshell under `timeout` (20 s default), framed as
  `@@begin <id>` ... `@@end <id> rc=<n>`.
- A bash helper for collectors, `fd_need <tool>`, that makes the check unknown
  with "<tool> not installed".
- Run it:
  - `local = true` machine: `nice -n 10 bash -s`
  - others: exactly `ssh -T -o BatchMode=yes -o ConnectTimeout=4 -o
    ForwardAgent=no [ssh_options] -- <alias> nice -n 10 bash -s`
  - all machines in parallel; 60 s deadline for the whole call
- Config (002's `_ssh_options`): also refuse options that stop the remote
  command from running or replace it: `-N`, `-n`, `-f`, `-G`, `-V`, `-W`,
  `-s`, `-O` and `-Q`. With these the call comes back with no frames, so every
  check would read unknown, "cut off", and point the user the wrong way.
- Parse into facts per check, or unknown: cut off (no `@@end`), non-zero `rc`
  or timeout (with last stderr line), printed nothing, tool missing.
- A machine with no frames at all and ssh exit 255 is unreachable, with the
  ssh error.
- Machine identity (name, alias, local) comes from the config, never from the
  output.
- **Test harness** used by every later ticket: a fake `ssh` on `PATH` that
  records its arguments and runs `bash -s` locally with `HOME` set to a
  per-machine fixture directory; helpers to build fixture homes.

## Not in this ticket

- Judging facts into findings (004 and the check tickets).
- Retrying unreachable machines (017).

## Done when

- [x] The ssh command line is asserted exactly, including `ForwardAgent=no`.
- [x] The local machine runs without ssh.
- [x] Tests for each unknown reason: cut off, non-zero exit, timeout, empty,
      `fd_need` on a missing tool.
- [x] An unreachable machine reports the ssh error and no facts.
- [x] `ssh_options` holding any of `-N`, `-n`, `-f`, `-G`, `-V`, `-W`, `-s`,
      `-O` or `-Q` is refused with a message naming the option.
- [x] Output that tries to set `label`, `alias` or a frame for another machine
      changes nothing.
- [x] All checks for one machine use exactly one ssh invocation (asserted via
      the fake `ssh`).
