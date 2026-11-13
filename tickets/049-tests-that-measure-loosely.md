---
id: "049"
title: Tests that measure loosely
milestone: M8 Loose ends
depends_on: ["039"]
---

# 049 Tests that measure loosely

## Goal

Two kinds of test check less than they seem to.

Found in the audit of 2026-11-13.

- `test_collect.test_memory_stays_bounded` reads the process's memory
  high-water mark, which an earlier test in the same process may already
  have raised past what it checks, so it can pass whatever this call does.
- The bash inside Python strings (`key.py`'s window and unpack scripts,
  the fake systemd scripts in the tests) is never shellchecked, though it
  runs on the user's machines or stands in for what does.

## Spec

- [The check contract](../SPEC.md#the-check-contract): the 16 MiB limit and
  memory (rule 3)
- [Stack and repository](../SPEC.md#stack-and-repository): Tests

## Scope

- Run the memory test's call in a child process and read that child's
  high-water mark, so it measures the call alone.
- A test that writes each bash string in `fleetdoctor/` that runs on a
  machine (`key.py`'s, and any other module's) to a temp file and runs
  `bash -n` and shellcheck on it, as `./tests/run` does for `.sh` files.
  The fake systemd scripts likewise. Fix what it finds.

## Done when

- [ ] The memory test fails when the limit is removed (checked once by
      hand), and passes run alone and in the full suite.
- [ ] Every bash string that runs on a machine is shellchecked by a test,
      and the test lists them, so a new one cannot be left out silently
      (for example, by looking for `bash -c` or `"bash", "-c"` in the
      source and requiring each to be covered).
- [ ] shellcheck passes on them.
