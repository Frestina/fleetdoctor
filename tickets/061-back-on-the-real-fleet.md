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

Each step says which machine it runs on. Commands go in a terminal on
that machine.

**1. Update, on old-laptop and on xps.** Pull main in the Fleet doctor
checkout. This finds the checkout from the link `install.sh` made, so it
works wherever the checkout is:

```
cd "$(dirname "$(readlink -f ~/.local/bin/fleetdoctor)")/.." && git pull --ff-only
fleetdoctor --version
```

`install.sh` needs no rerun: the link points into the checkout. Then check
the timers. On old-laptop:

```
fleetdoctor timers status; echo "exit $?"
```

On xps:

```
fleetdoctor timers status --notify; echo "exit $?"
```

Both should say `exit 0`.

**2. First look, on old-laptop.**

```
fleetdoctor check; echo "exit $?"
fleetdoctor --all
```

`exit 0` is clean, `exit 1` is something to look at, and `exit 2` is an
error. Every unknown should say why (056). None should be a bare
"exit 1". Anything reported that is not real drift, or real drift that is
not reported, is a finding for this ticket.

**3. From xps.**

```
fleetdoctor
fleetdoctor fix <id>
fleetdoctor edit
```

For `fix`, copy an id from the first command's output, such as
`stow:desktop:starship`, and answer No when it asks. If nothing is listed,
skip it. In `edit`, quit without saving. Neither should end with
"Connection to old-laptop closed." (057). Questions read as before, and
Ctrl-C at one says what it did not change.

**4. The agent.** Bitwarden's agent is the ssh agent on these machines.
Whether the timers can use it depends on the user manager's environment.

On old-laptop:

```
systemctl --user show-environment | grep SSH_AUTH_SOCK
grep ssh_options ~/.config/fleet/doctor/config.toml
```

No `SSH_AUTH_SOCK` line means the timers have no agent. A line there, with
`ssh_options` lacking `-o IdentityAgent=none`, means they use Bitwarden.
Then watch whether it asks for approval every hour, or whether runs wait
while it is locked. Each run, and how long it took:

```
journalctl --user -u fleetdoctor-check --since today
```

On xps, the same for the notification timer, which runs every 10 minutes:

```
systemctl --user show-environment | grep SSH_AUTH_SOCK
grep ssh_options ~/.config/fleet/doctor/config.toml
journalctl --user -u fleetdoctor-notify --since today
```

**5. Scenario 11, once, from xps.** Shortly before a full hour (the hourly
run starts at :00), open a session into desktop with the agent forwarded,
and check that the agent answers there. `desktop` here is how you reach it
with ssh; if that differs, use its target from `~/.config/fleet/hosts`
(the second field on its line):

```
ssh -A desktop
ssh-add -l
```

Leave that session open until a few minutes past the hour. On old-laptop,
check that the hourly run has happened since:

```
journalctl --user -u fleetdoctor-check -n 5
```

Then, back in the session on desktop, the agent should still answer:

```
ssh-add -l
```

**6. Two weeks of leaving it alone.** Keep both timers on, use the
machines as usual, and note:

- every notification on xps: was it right, was it news, was it noise? To
  list what went out:

  ```
  journalctl --user -u fleetdoctor-notify --since "2 weeks ago" | grep notified
  ```

- any drift found by accident, by hitting it before Fleet doctor said so.
  That is the most important thing this ticket can find.
- anything on old-laptop that looks disturbed: the long-running service, or load
  during the hourly run (scenario 9 says the defaults change nothing).
  What each run cost:

  ```
  journalctl --user -u fleetdoctor-check --since "2 weeks ago" | grep -i consumed
  ```

- any journal line on either machine that says something untrue. To read
  all of them on old-laptop:

  ```
  journalctl --user -u 'fleetdoctor-*' --since "2 weeks ago"
  ```

  and on xps:

  ```
  journalctl --user -u fleetdoctor-notify --since "2 weeks ago"
  ```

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
