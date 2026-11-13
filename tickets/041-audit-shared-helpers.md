---
id: "041"
title: One copy of the shell preamble and the stow dir logic, one prompt
milestone: M7 After the audit
depends_on: ["034", "039"]
---

# 041 One copy of the shell preamble and the stow dir logic, one prompt

## Goal

What a collector and its fix believe about `$HOME` and the stow dir comes
from one place, and every y/N question is asked by one function. From the
audit of 2026-11-13.

- **The shell preamble and the stow dir logic are copied.** The "HOME is
  not an absolute path" block and the `~` expansion are in all 16 far-side
  scripts (`checks/*/collect.sh`, `fix-*.sh`, `diff-*.sh`,
  `fetch-main.sh`); `expand`, `seen` and `lines` are in two each; and the
  stow "roots plus `owned()`" logic is in 5 copies that already differ
  (some skip packages under a root, some do not). A fix must agree with
  its collector on what is in the stow dir, or it acts on a different
  picture than the one the user approved.
- **Four y/N prompts** (`timers.py`, `uninstall.py`, `first_run.py`,
  `cli.py`). This is the rule 2 gate, and the copies already differ: only
  `uninstall` catches Ctrl-C, so elsewhere Ctrl-C at a prompt ends in a
  traceback and exit 130 (`cli.main` catches `Exception`, which does not
  include `KeyboardInterrupt`). Nothing is changed, but it reads as a
  crash.

## Spec

- [What must never happen](../SPEC.md#what-must-never-happen), rule 2
- [Built-in checks](../SPEC.md#built-in-checks), "Stow links, in detail"
- [Carrying out a fix](../SPEC.md#carrying-out-a-fix): only `y` or `yes` is
  yes

## Scope

- `sh/helpers.sh`, which already reaches every script: `fd_home`,
  `fd_expand`, `fd_seen`, `fd_lines`, `fd_stow_roots` and `fd_owned`, and
  every script uses them in place of its copy.
- Before merging the 5 stow copies, find where they differ and which is
  right by the spec; where a difference changes what a fix does, a test
  shows it (with 039's tests in place first).
- The stow and bin fix templates send `helpers.sh` once, not twice
  (`checks/stow/__init__.py`, `checks/bin/__init__.py` add it again).
- One `yes()` (and `answer()` for prompts with a default other than No) in
  one module, used by all four. Ctrl-C or end of input is No, with a line
  saying nothing was changed, exit as each command says for No.
- `_there()`, duplicated in `timers.py` and `uninstall.py`, kept once.

## Not in this ticket

- The judge helpers copied across the check modules, `Config.local_machine`
  and the other small Python cleanups (backlog).

## Done when

- [x] No far-side script holds its own copy of the HOME check, the `~`
      expansion, or the stow roots and `owned()` logic; a grep in a test
      or the commit shows it.
- [x] Each difference found between the stow copies is named in the commit
      message, with the test that settles it.
- [x] `helpers.sh` appears once in a stow and a bin fix script.
- [x] A test for each of the four prompts: Ctrl-C and a closed stdin are
      No, with no traceback and nothing changed.
- [x] 039's tests pass unchanged.
