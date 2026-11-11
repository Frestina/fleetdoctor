---
id: "034"
title: fleetdoctor uninstall
milestone: M6 On its own
depends_on: ["017", "019", "023"]
---

# 034 fleetdoctor uninstall

## Goal

`fleetdoctor uninstall` lists what Fleet doctor added on this machine and,
after asking, removes it, as Fleet's conventions ask of every tool.

It waited for the decision on merging into fleetlog, whose uninstall would
have covered it. Fleet doctor stays a tool of its own, so it needs its own.
fleetlog's `fleetlog/uninstall.py` (in `../fleetlog`) is the pattern to
follow, less its plugin.

## Spec

- [Removing it](../SPEC.md#removing-it)
- [Where things live](../SPEC.md#where-things-live)
- [Command](../SPEC.md#command): the `uninstall` row and the commands a
  viewer does not pass through
- [When it runs](../SPEC.md#when-it-runs): the marker line `timers install`
  writes

## Scope

- The `uninstall` command, run on this machine on a main machine and on a
  viewer alike: never passed through to the main machine. It needs no
  config.
- The list: the units `timers install` wrote (by their marker line), the
  `fleet/doctor` config and state folders, the hosts file only when no
  other Fleet tool's folder is left in `~/.config/fleet/`, and
  `~/.local/bin/fleetdoctor` when it links to this checkout. Only what is
  there.
- One `[y/N]` question; only `y` or `yes` is yes. No terminal: refused,
  exit 2, nothing removed.
- Order: the timers stopped, disabled and removed (as `timers remove`
  does), then the locks of a run, retry or fix in progress waited for,
  then the folders and the hosts file, then the link.
- A folder or file that is a link loses only the link. A unit without the
  marker, a link to another checkout, and anything else Fleet doctor did
  not write stay, and the output says so.
- Lingering left as it is, with how to turn it off. The checkout left, with
  a line saying to delete it. On the main machine, a line saying viewers
  still name it and each runs its own `uninstall`.
- Exit codes as the spec says: 0, 1 when something listed could not be
  removed, 2 on an error.
- The README's "Removing it" uses the command, keeping the by-hand lines
  for a checkout that will not run.
- `notify.py`'s module docstring no longer mentions a badge in fleetlog's
  panel after the merge, as the spec's Notifications no longer does.

## Not in this ticket

- Removing Fleet doctor from other machines. A checked machine holds
  nothing of it, and each viewer removes itself.

## Done when

- [ ] On a throwaway `$HOME` set up as a main machine (config, results,
      timers written by `timers install` with `systemctl` faked): the list
      names every item, and after `yes` none of them is left and the exit
      is 0.
- [ ] The same on a viewer's `$HOME`, with the notification timer: it
      makes no ssh call.
- [ ] An answer other than `y` or `yes`, an empty answer, and a closed
      stdin remove nothing. No terminal: exit 2, nothing removed.
- [ ] The hosts file stays while another Fleet tool's folder is in
      `~/.config/fleet/`, and is listed and removed when none is.
- [ ] A config folder that is a link into a dotfiles tree: the link goes
      and the tree is unchanged.
- [ ] A unit without the marker line, and a `~/.local/bin/fleetdoctor`
      linking elsewhere, stay and are named as left.
- [ ] A broken config does not stop it.
- [ ] While a fix holds a machine's lock, it waits, and removes the state
      folder only after.
- [ ] The README's "Removing it" shows the command.
