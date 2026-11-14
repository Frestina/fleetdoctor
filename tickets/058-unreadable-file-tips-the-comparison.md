---
id: "058"
title: An unreadable file that could tip the comparison
milestone: M9 Second sweep
depends_on: ["051"]
---

# 058 An unreadable file that could tip the comparison

## Goal

A machine whose config file or version file cannot be read no longer lets
the others read clean when its copy could have changed the verdict.

Found in 051. A machine whose facts read but say its file cannot be read
(a dotfile made root-only by `sudo vim`, `unreadable`), or its tool's
version file (`version-unreadable`), is unknown itself, and the others are
compared among themselves. With three machines that is right: two that
agree are the largest group whatever the third holds. With two machines,
or a 2-2 split waiting on one more, the unread copy could make it a
comparison with no majority. That would be one finding across the
machines, covering the ones that now read clean.
`UnknownTest.test_an_unreadable_file_is_unknown_there` asserts today's
behaviour.

## Spec

- [Config files, in detail](../SPEC.md#built-in-checks): a file that
  cannot be read, and when the others still compare
- [Tool locations, in detail](../SPEC.md#built-in-checks): a version file
  that cannot be read, a directory that is not one
- [What must never happen](../SPEC.md#what-must-never-happen), rule 1

## Scope

- File judge: a machine unknown for the rule's content (the file cannot be
  read, or it resolves to something that is not a file) counts as unknown
  in the content comparison. Let `a` be the largest group's size, `b` the
  next group's (0 with none) and `k` the unknown machines. When `a > b +
  k`, compare as now. Otherwise every machine in the comparison is
  unknown, "cannot compare with <machine>: cannot read <path> there" (or
  the reason it is unknown), and a machine without the file gets its
  finding with no copy, as in 051.
- Tool judge: the same for the version comparison with a version file that
  cannot be read, and for the path comparison with a directory that is not
  one. Put the rule where both judges can use it (beside `findings.group`),
  so it is written once.
- 051's case, facts that do not read at all, stays as it is: every machine
  in the comparison is unknown.
- `same = false` compares nothing, so nothing changes there.
- Review follow-ups: the link-or-plain-file comparison (`_kinds`) among
  the machines whose content agrees falls under the same rule. An
  unreadable copy outside the stow check could hold the reference's
  content and so join that comparison.

## Done when

- [x] A test: three machines, one unreadable, two that agree; the two read
      clean, as now.
- [x] A test: two machines, one unreadable; the other is unknown with the
      reason.
- [x] A test: four machines, one unreadable, two that agree and one that
      differs; all three are unknown, and a fifth without the file gets its
      finding with no copy.
- [x] The same three cases for a tool's version file.
- [x] `test_an_unreadable_file_is_unknown_there` changes only where its
      machines now fall under the rule (say so in the handover).
- [x] The whole suite passes.
- [x] A test: four machines, two links and one plain file with the same
      content, and one unreadable plain file outside the stow check; the
      two links are not clean (unknown, with the reason), where today they
      read clean beside the plain file's finding.
