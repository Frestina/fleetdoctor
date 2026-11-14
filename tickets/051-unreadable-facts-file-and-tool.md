---
id: "051"
title: Unreadable facts in the file and tool checks
milestone: M9 Second sweep
depends_on: ["008", "009", "030"]
---

# 051 Unreadable facts in the file and tool checks

## Goal

A machine whose file or tool facts do not read can no longer make the
other machines read clean.

Found in 030. In `checks/file/judge.py` and `checks/tool/judge.py`, facts
that do not parse make that machine unknown and drop it from the
comparison. The others are then compared only with each other, and they
can read clean though one machine's file or tool is not known. Two of
three machines agreeing is a "clean" that leaves out the third. Only a far
side printing malformed facts (a hostile or broken machine), or a later
change to the facts, reaches it today. 030 closed the same gap in the repo
check, where requiring `recent` made it reachable.

## Spec

- [Config files, in detail](../SPEC.md#built-in-checks): a machine whose
  facts do not read, "cannot compare with <machine>: its facts do not
  read"
- [Tool locations, in detail](../SPEC.md#built-in-checks): the same for
  each comparison
- [Git repos, in detail](../SPEC.md#built-in-checks): the repo check's
  version of this rule, which this follows
- [What must never happen](../SPEC.md#what-must-never-happen), rule 1

## Scope

- File judge: when any machine in the rule's `machines` has facts that do
  not read, every other machine that has the file is unknown for that rule,
  "cannot compare with <machine>: its facts do not read", in place of
  being compared. A machine without the file still gets its "missing"
  finding, with no `file.copy`, since the reference group is not known.
  Findings that need no comparison (a dangling link) still report.
- Tool judge: the same for each comparison it makes across machines
  (path, command, process, version). A machine's own findings that need no
  comparison (a missing directory, a command outside its `path`) still
  report.
- With `same = false` the file judge compares nothing, so nothing changes
  there.
- Follow the repo judge's wording and shape (030), so the three read alike.

## Done when

- [ ] A test for each judge: three machines, two with the same file (or
      tool), the third's facts malformed; neither of the two reads clean,
      each unknown with the reason naming the third.
- [ ] A test: a machine without the file beside one whose facts do not
      read gets its finding, with no fix.
- [ ] With every machine's facts reading, the findings are as before: the
      file and tool tests pass unchanged.
- [ ] The whole suite passes.
