---
id: "039"
title: Tests for the checks a fix makes before it changes anything
milestone: M7 After the audit
depends_on: ["014", "016", "032"]
---

# 039 Tests for the checks a fix makes before it changes anything

## Goal

Every refusal a fix template makes right before it changes something is
tested, and `./tests/run` says "all passed" only when every test ran. From
the audit of 2026-11-13.

These guards are what keeps rule 2 when the home changed between the check
and the fix, and no test triggers them:

- `stow/fix-remove-stale-link.sh`: "exists again", and "no longer points
  into" the stow dir
- `repo/fix-git.sh`: "has no upstream now" (only "no longer on <branch>" is
  tested, through the push path in `test_key.py`)
- `stow/fix-replace.sh`: the checks before it moves anything aside, and
  before it deletes what it moved
- `file/fix-copy.sh`: the checks that the target is still missing, or
  still the plain file that was shown, and that the source still hashes to
  what the check found

`stow.remove-stale-link` and `git.pull-ff` can run unattended, so a
regression in one of these removes a working link or pulls a branch the
user switched to since the check, with nobody asked.

## Spec

- [What must never happen](../SPEC.md#what-must-never-happen), rules 1 to 3
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix): "changed since it was
  shown", "check again first", a link already gone
- [Stack and repository](../SPEC.md#stack-and-repository), Tests:
  `./tests/run` and skips
- [Acceptance scenarios](../SPEC.md#acceptance-scenarios), 9

## Scope

- One test per refusal branch above: run the check, change the home in the
  way the branch guards against, run the fix, and assert that it fails
  with its reason and that nothing in the fixture moved (every path's
  kind, target, content and mode as before).
- A test of a fix cut off at its deadline (`fix._outcome`): `failed`,
  never `fixed`.
- Machine-level unknown, tested now only with "exit 3": a check that times
  out, and one that prints nothing, each make the machine unknown and
  never clean.
- Scenario 9 ("the hourly run changes nothing") with every built-in rule
  plus a `[[check]]`, not only a stow config, and the snapshot taking
  `st_mode` and `mtime_ns` as well as content, `.git` included.
- `tests/test_init.py`,
  `test_no_answer_in_time_without_it_is_never_an_error`: the patched 0.5 s
  limit applies to the first call too, and it fails under load (15 of 18
  concurrent runs in the audit). Patch the limit for the second call only.
- `./tests/run`: fail when a test was skipped or shellcheck is missing,
  unless run with `--allow-skips`, as the spec now says. `test_key.py`'s
  login shell subtests use `skipTest` for a missing shell, so it counts.
- The fake `ssh` (`tests/bin/ssh`) exits 255 for a call made with `-T`
  that lacks `-o ForwardAgent=no` or `-o BatchMode=yes`. `ssh -t` calls
  (needs-key fixes, a viewer's `fix` and `edit`) are the user's own and
  are left as they are.
- `FakeFleet` and the other fakes drop the caller's `GIT_*` and `SSH_*`
  variables, `GIT_SSH_COMMAND` included, so a git inside a fixture never
  reaches a real ssh; pin `LC_ALL=C` where tests assert git's English
  messages; set `EDITOR` to a stand-in.

## Not in this ticket

- Shared shell helpers (041). Write these tests first, so 041 refactors
  with them in place.
- `test_memory_stays_bounded` and shellchecking bash inside Python strings
  (backlog).

## Done when

- [ ] Each refusal branch listed in Goal has a test that asserts the
      reason and that the fixture is unchanged, and each test fails when
      its guard is removed from the template (checked by hand once, said
      in the commit message).
- [ ] A fix cut off at its deadline reads `failed`.
- [ ] A timed-out check and a silent check each make their machine unknown.
- [ ] Scenario 9 runs with every built-in rule and a `[[check]]`, and
      compares modes and modification times, `.git` included.
- [ ] The init test passes 20 times running concurrently.
- [ ] `./tests/run` exits non-zero with a skipped test or no shellcheck,
      and zero with `--allow-skips`; a missing login shell shows as a skip.
- [ ] The fake ssh refuses a `-T` call without `ForwardAgent=no` or
      `BatchMode=yes`, and the whole suite passes with it.
- [ ] No test sees the caller's `GIT_*` or `SSH_*` variables.
