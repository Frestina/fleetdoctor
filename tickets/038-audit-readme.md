---
id: "038"
title: The README for a viewer, and a too-old Python
milestone: M7 After the audit
depends_on: ["023"]
---

# 038 The README for a viewer, and a too-old Python

## Goal

Someone who follows the README sets up a working viewer, and every command
and flag they can use is there. A Python older than 3.11 is an error, exit
2, not drift. All from the audit of 2026-11-13.

Two README steps break a viewer today:

- **The hosts example** lists the main machine as `anvil  local`, and the
  viewer steps say to copy that file. On bench, the `local` line and
  bench's own hostname line are both this machine (`config.py`, the
  hosts file reader), so the file is refused. On a viewer whose own line
  has no hostname, anvil is still taken as this machine and left out of
  the "which is the main machine" list.
- **"Move the checkout only after `fleetdoctor timers remove`"**: on a
  viewer, `timers` without `--notify` is passed to the main machine, so the
  step removes the main machine's hourly run and retry. Checking stops, and
  the user hears of it only as "hasn't run since" two hours later. The
  step also leaves out that the `~/.local/bin` link and the units' absolute
  paths point into the old checkout.

`bin/fleetdoctor` exits 1 on a Python older than 3.11, which means "needs
attention" (SPEC, exit codes). A viewer reaches the main machine through a
non-interactive shell whose `python3` may be older than the one the user
installed with, and then every viewer command exits 1 and reads as drift.

## Spec

- [The machine list](../SPEC.md#the-machine-list): the line that is this
  machine
- [Command](../SPEC.md#command): what stays on a viewer, exit codes,
  `--json`, `main_command`
- [When it runs](../SPEC.md#when-it-runs): the units run the checkout by
  absolute path
- [Removing it](../SPEC.md#removing-it)

## Scope

- `bin/fleetdoctor`: `sys.exit(2)` on a Python older than 3.11. A test.
- README, hosts example: the main machine by its hostname
  (`anvil  anvil  anvil`), as the file `init` writes. Say that `local` is
  only for a hosts file that is never copied to another machine.
- README, moving the checkout: the main machine's form
  (`fleetdoctor timers remove`) and a viewer's
  (`fleetdoctor timers remove --notify`), then `./install.sh` again from the
  new place, then the timers installed again.
- README, the main machine's Python: the non-interactive `python3` there
  (what `ssh <main> python3 --version` shows) must be 3.11 or newer, or
  `main_command` names a wrapper that runs the right one.
- README, commands: which commands take `--json` (the results, `check`,
  `news`), as the spec's Command table says, not "any of the above".
  Add the viewer's `timers install|remove|status --notify` with a line on
  what `timers` without it does there, and `leave --note`,
  `news --mark-shown`, `check --unreachable`.
- README, config reference: it loads when pasted as it stands with the
  README's hosts example (no `skip = ["pi"]` naming a machine that is not
  there; a comment instead). "Every key is optional" says that `[[check]]`
  needs `name` and `run`, and `fix` needs `fix_class`.
- README, first run on the main machine: `init`'s one-off check uses no
  `ssh_options`, so a machine reached only with them reads unreachable
  there, and a locked agent makes each call wait (the backlog's line on
  it stays).
- README, manual removal steps: `systemctl --user daemon-reload` after
  removing units, and a warning that `~/.config/fleet` may be a stow link
  into the dotfiles, where deleting inside it deletes the dotfiles' files.

## Not in this ticket

- The private links and clone URL (backlog, "Before publishing").
- Any change to what `timers` does on a viewer: passing it to the main
  machine is the spec's.

## Done when

- [ ] A test: `bin/fleetdoctor` run by a Python that reports itself older
      than 3.11 (a patched `sys.version_info`, or a stub interpreter) exits
      2 with its one line on stderr and nothing on stdout.
- [ ] The README's hosts example, copied to a throwaway `$HOME` on a
      machine whose `uname -n` matches bench's hostname column, loads, with
      bench as this machine and anvil offered as the main machine. A test
      reads the example out of the README so the two cannot drift apart.
- [ ] The README's config reference, pasted into a throwaway config beside
      that hosts file, loads. Checked by the same test.
- [ ] The README gives both forms of `timers remove`, `./install.sh`
      again, and the main machine's `python3` requirement.
- [ ] Every command and flag in `fleetdoctor --help` and its subcommands'
      `--help` appears in the README, and `--json` is listed only where it
      works.
- [ ] The manual removal steps have `daemon-reload` and the stow link
      warning.
