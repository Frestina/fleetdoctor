---
id: "047"
title: CI on Python 3.11, and the hosts format in the README
milestone: M8 Loose ends
depends_on: ["039"]
---

# 047 CI on Python 3.11, and the hosts format in the README

## Goal

Every push runs `./tests/run` on Python 3.11 and the newest Python, so the
minimum the spec promises is tested. The README describes the hosts file
in full, so it does not depend on a link a reader may not be able to open.

Found in the audit of 2026-11-13. Only the newest Python is installed
where the tests run today; 3.11 is never tried, and library calls added
after it would go unnoticed (the audit parsed every file with the 3.11
grammar, but that does not catch them). The README and every hosts file
`init` writes link to the Fleet repo's HOSTS.md, and the Fleet repo is
private, so for anyone else the link is a 404.

## Spec

- [Stack and repository](../SPEC.md#stack-and-repository): Tests, and CI
- [The machine list](../SPEC.md#the-machine-list): the hosts file format

## Scope

- `.github/workflows/tests.yml`: on push and pull request, a matrix of
  Python 3.11 and the newest stable, on ubuntu-latest. Install `stow`,
  `shellcheck`, `dash`, `zsh` and `fish`, so `./tests/run` runs with no
  skips, and run it without `--allow-skips`. Pin each action to a full
  commit SHA, with the version in a comment. No secrets.
- Fix whatever 3.11 turns up, each in this ticket only when small; a larger
  one goes to the backlog with what failed.
- README: a short section on the hosts file format, as the spec's The
  machine list gives it (the three columns, which line is this machine,
  comments and blank lines, what is refused), so the README stands alone.
  The HOSTS.md link stays, as the format's home.
- `config.HOSTS_TEMPLATE` stays as it is: its header already says the
  format, and the link is the shared one every Fleet tool writes.

## Not in this ticket

- Making the Fleet or Fleet doctor repo public. That is the user's call.

## Done when

- [ ] The workflow runs on a push and passes on both Pythons, with no
      skips; a link to the passing run is in the commit message or the
      handover.
- [ ] The run fails when a test is broken on purpose in a throwaway branch
      (checked once, said in the handover).
- [ ] The README describes the hosts format well enough to write one
      without the link, and test_readme checks its example loads.
