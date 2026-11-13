---
id: "036"
title: Why the stow test that asks paths one by one fails now and then
milestone: M5 Live use
depends_on: ["006"]
---

# 036 Why the stow test that asks paths one by one fails now and then

## Goal

Find out why
`test_stow.StowedTest.test_paths_asked_one_by_one_give_the_same_answers`
fails about one full `./tests/run` in six, and fix the cause: in the test
if the machines read unknown, in the stow check if one read clean.

Found in 009, seen again in 020, and moved here from the backlog. When it fails it finds nothing where it
expects four findings, and it passes on its own. The test's `found` looks
at findings only, not at the machines' states, so a failure cannot say
whether the machines read unknown, which rule 1 allows, or clean, which
it forbids. A check that finds nothing under load and reads clean would be
a false all-clear on a busy machine, such as the main machine while the
user runs something heavy there.

## Spec

- [The check contract](../SPEC.md#the-check-contract): what is unknown
- [What must never happen](../SPEC.md#what-must-never-happen), rule 1
- [Built-in checks](../SPEC.md#built-in-checks), "Stow links, in detail"

## Scope

- Make it fail on purpose: the test alone in a loop, the full run in a
  loop, or the test under load (several copies at once), until it fails
  at least once. Record each machine's state and unknown reasons in the
  run that failed.
- The two likely causes in the backlog, neither verified: a per-check
  timeout under load, or "text file busy" from running the `readlink`
  wrapper the test writes just before, while another thread forks.
- The test asserts every machine's state as well as its findings, so a
  failure says which run lost the findings and why.
- If the machines read unknown: fix the test so it no longer fails for that
  reason (for example, the wrapper written and closed before any thread
  starts, or a per-check timeout the test sets), and nothing in
  `fleetdoctor/` changes.
- If any machine read clean while its findings went missing: fix the stow
  check or the framework so that case reads unknown, with a test that
  reproduces it without depending on timing.

## Not in this ticket

- Other slow or flaky tests, unless the same cause explains them. Those
  go to the backlog with what was seen.

## Done when

- [x] The ticket's commit message, or a comment in the test, says what
      made it fail and how it was reproduced (how many runs, under what
      load), with the unknown reason that showed.
- [x] The test asserts each machine's state in both runs, not only the
      findings.
- [x] The cause is fixed where it lies, as in Scope. If it was a false
      clean, a test that does not depend on timing shows that case now
      reads unknown.
- [x] The test passes in a loop at least as long as the one that made it
      fail (at least 50 runs alone, and under the load that made it
      fail), and the full `./tests/run` passes 10 times in a row.
