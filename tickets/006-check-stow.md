---
id: "006"
title: Stow links check
milestone: M1 Report
depends_on: ["005"]
---

# 006 Stow links check

## Goal

Report every way a machine's stow links differ from what the config expects.

## Spec

- [Built-in checks](../SPEC.md#built-in-checks), the stow rows and the
  stale-link scan note
- [Config](../SPEC.md#config), `[stow]`

## Scope

- Collector (bash, `find` and `readlink`; the `stow` binary is not needed to
  check): for each package under `dir`, for each file, whether its target in
  `$HOME` is a link into the package, missing, or something else. Links that
  point into `dir` at something that no longer exists, scanned in `$HOME`,
  `~/.config` and `~/.local` to `scan_depth`, on one filesystem, plus every
  path a package would manage.
- Judge, with `packages` (`"all"` or a list) and `only.<package>`:
  - expected and not stowed, or partly stowed: fix `stow.link`
  - stowed where `only` excludes it: fix `stow.unlink`
  - stale link (subject is the link path): fix `stow.remove-stale-link`
  - plain file or other link where a stow link should be: fixes `stow.replace`
    and `stow.adopt`, both destructive
  - `dir` missing on a machine: a finding, not unknown (it is known)
- Fix descriptors only; carrying fixes out is 013 and 014.

## Done when

Fixture tests, each a throwaway `$HOME`:

- [ ] Fully stowed: clean.
- [ ] Partly stowed and not stowed: `stow.link` findings.
- [ ] `only.starship = ["xps"]`: starship stowed on xps is clean, stowed on
      desktop is a `stow.unlink` finding. (Scenario 5, first half.)
- [ ] A package removed from `dir` with its links left behind: one stale-link
      finding per link. (Scenario 2, detection.)
- [ ] A plain copy of the fleetdrop hosts file where the link should be:
      destructive finding; the file missing entirely: `stow.link` finding.
      (Scenario 4, detection.)
- [ ] Runs on a machine without `stow` installed.
