---
id: "061"
title: Back on the real fleet
milestone: M10 Back on the real fleet
depends_on: ["051", "052", "053", "054", "055", "056", "057", "058", "059", "060"]
---

# 061 Back on the real fleet

## Goal

The version on main has run on the author's own machines for about two
weeks, and what that use found is written down: as new tickets, as backlog
lines, or as "nothing".

The last time Fleet doctor met a real fleet was 023. Since then M7, M8
and M9 have changed what is reported unknown, what `init` asks, what a fix
refuses, and what reaches the journal and the notifications. All of it was
tested only against fake machines. The success test in the spec, "if
something drifted, Fleet doctor showed it first", can only be seen in use.
Most of the backlog waits "for a layout or a user that needs it", and
only use can say which of those, if any, come up.

## Who does it

The user, on their own machines. No implementer session runs anything
here, and no session runs anything on a real machine or a real `$HOME`.
The user ticks the boxes below as they go. They bring what they see to
the reviewer session, which turns it into tickets or backlog lines and
sets this ticket to `done` when the user says the period is over.

## Spec

- [What must never happen](../SPEC.md#what-must-never-happen)
- [When it runs](../SPEC.md#when-it-runs) and
  [Notifications](../SPEC.md#notifications)
- [Acceptance scenarios](../SPEC.md#acceptance-scenarios), 9 to 11 above
  all

## Scope

**Update.** On old-laptop (the main machine) and xps (the viewer), pull
main in the Fleet doctor checkout. `install.sh` needs no rerun: the link
in `~/.local/bin` points into the checkout. Run `fleetdoctor timers
status` on old-laptop and `fleetdoctor timers status --notify` on xps.
Both should exit 0.

**First look, on old-laptop.**

- `fleetdoctor check`, then `fleetdoctor --all`. Every unknown should say
  why (056). None should be a bare "exit 1".
- Anything reported that is not real drift, or real drift that is not
  reported, is a finding for this ticket.

**From xps.**

- `fleetdoctor`, then one `fleetdoctor fix <id>` (answer No if nothing
  needs fixing) and one `fleetdoctor edit` (quit without saving). Neither
  should end with "Connection to old-laptop closed." (057).
- Questions read as before, and Ctrl-C at one says what it did not
  change.

**The agent.** Bitwarden's agent is the ssh agent on these machines.

- On old-laptop: `grep -h SSH_AUTH_SOCK ~/.config/environment.d/*` tells
  whether the timers have it. If they do and `ssh_options` has no `-o
  IdentityAgent=none`, watch whether Bitwarden asks for approval every
  hour, or whether runs wait while it is locked
  (`journalctl --user -u fleetdoctor-check` shows each run and how long it
  took).
- On xps, the same for the notification timer every 10 minutes
  (`journalctl --user -u fleetdoctor-notify`).
- Scenario 11, once: keep an ssh session with a forwarded agent open from
  xps into desktop across one hourly run. The agent should still work in
  that session afterwards.

**Two weeks of leaving it alone.** Keep both timers on, use the machines
as usual, and note:

- every notification on xps: was it right, was it news, was it noise?
- any drift found by accident, by hitting it before Fleet doctor said so.
  That is the most important thing this ticket can find.
- anything on old-laptop that looks disturbed: the long-running service, load
  during the hourly run (scenario 9 says the defaults change nothing).
- any journal line on either machine that says something untrue.

**Not in this ticket:** fixing what is found. Each finding becomes a
ticket or a backlog line, through the reviewer.

## Done when

- [ ] Both machines updated, and both `timers status` exit 0.
- [ ] `check` and `--all` read on old-laptop; every unknown says why, or
      the ones that do not are written down.
- [ ] From xps, `fleetdoctor`, a `fix` and an `edit` ran with no
      "Connection to ... closed." line.
- [ ] Whether the timers use Bitwarden's agent is known on both machines,
      and if they do, whether it asks or waits.
- [ ] Scenario 11 seen once: the forwarded agent still works after an
      hourly run.
- [ ] Two weeks of use are over. Every notification that was wrong or
      noisy, and every drift found by accident, has been brought to the
      reviewer, or the user says there was none.
- [ ] Each of those is a new ticket or a backlog line.
