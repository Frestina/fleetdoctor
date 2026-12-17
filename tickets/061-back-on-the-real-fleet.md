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

Each step says which machine it runs on. Every command below is one line
in its own box: copy the whole line and paste it into a terminal on that
machine, as it is. Words such as `dirname`, `readlink` and `grep` are
commands, not things to replace. Only one command has a part to fill in,
in step 3, and it says so.

**1. Update, on old-laptop and on xps.**

Pull main in the Fleet doctor checkout. This finds the checkout through
the link `install.sh` made, so it works wherever the checkout is:

```
git -C "$(dirname "$(readlink -f ~/.local/bin/fleetdoctor)")/.." pull --ff-only
```

Then check that the new version answers:

```
fleetdoctor --version
```

`install.sh` needs no rerun: the link points into the checkout.

Check the timers. On old-laptop:

```
fleetdoctor timers status; echo "exit $?"
```

On xps:

```
fleetdoctor timers status --notify; echo "exit $?"
```

Both should end with `exit 0`.

**2. First look, on old-laptop.**

Run a check now:

```
fleetdoctor check; echo "exit $?"
```

`exit 0` is clean, `exit 1` is something to look at, and `exit 2` is an
error. Then show everything, the findings left on purpose too:

```
fleetdoctor --all
```

Every unknown should say why (056). None should be a bare "exit 1".
Anything reported that is not real drift, or real drift that is not
reported, is a finding for this ticket.

**3. From xps.**

Show the results:

```
fleetdoctor
```

Try a fix's question, answering No, which changes nothing. It needs a
finding's id. List every finding, those left on purpose too:

```
fleetdoctor --all
```

This is the one command with a part to fill in: type `fleetdoctor fix `,
paste one id from that list (such as `stow:desktop:starship`), press
Enter, and answer `n`. With no finding listed at all, skip it.

Open the config, then quit without saving:

```
fleetdoctor edit
```

Until 062 is done, this says "cannot run vi" when old-laptop has no
`EDITOR` set over ssh (found here; see 062).

Neither `fix` nor `edit` should end with "Connection to old-laptop
closed." (057). Questions read as before, and Ctrl-C at one says what it
did not change.

**4. The agent.**

Bitwarden's agent is the ssh agent on these machines. Whether the timers
can use it depends on the user manager's environment. On old-laptop, and
then on xps, run:

```
systemctl --user show-environment | grep SSH_AUTH_SOCK
```

No output means the timers there have no agent. A line means they have
one. Then see whether the config keeps it out of the calls:

```
grep ssh_options ~/.config/fleet/doctor/config.toml
```

If the first printed a line and this one shows no `-o IdentityAgent=none`,
the timers use Bitwarden. Watch whether it asks for approval every hour,
or whether runs wait while it is locked. Each hourly run today, and how
long it took, on old-laptop:

```
journalctl --user -u fleetdoctor-check --since today
```

The notification timer today, every 10 minutes, on xps:

```
journalctl --user -u fleetdoctor-notify --since today
```

**5. Scenario 11, once, from xps.**

Shortly before a full hour (the hourly run starts at :00), open a session
into desktop with the agent forwarded. `desktop` is how you reach it with
ssh; if that is a different name, use its target from
`~/.config/fleet/hosts` (the second word on its line):

```
ssh -A desktop
```

In that session on desktop, check that the agent answers (it lists your
keys):

```
ssh-add -l
```

Leave the session open until a few minutes past the hour. On old-laptop,
in another terminal, check that the hourly run happened since:

```
journalctl --user -u fleetdoctor-check -n 5
```

Back in the session on desktop, the agent should still answer:

```
ssh-add -l
```

**6. Two weeks of leaving it alone.**

Keep both timers on, use the machines as usual, and note:

- every notification on xps: was it right, was it news, was it noise?
- any drift found by accident, by hitting it before Fleet doctor said so.
  That is the most important thing this ticket can find.
- anything on old-laptop that looks disturbed: the long-running service, or
  load during the hourly run (scenario 9 says the defaults change
  nothing).
- any journal line on either machine that says something untrue.

Every notification that went out, on xps:

```
journalctl --user -u fleetdoctor-notify --since "2 weeks ago" | grep notified
```

What each hourly run cost, on old-laptop:

```
journalctl --user -u fleetdoctor-check --since "2 weeks ago" | grep -i consumed
```

All of Fleet doctor's journal lines, on old-laptop:

```
journalctl --user -u 'fleetdoctor-*' --since "2 weeks ago"
```

And on xps:

```
journalctl --user -u fleetdoctor-notify --since "2 weeks ago"
```

**Not in this ticket:** fixing what is found. Each finding becomes a
ticket or a backlog line, through the reviewer.

## Done when

- [x] Both machines updated, and both `timers status` exit 0.
- [x] `check` and `--all` read on old-laptop; every unknown says why, or
      the ones that do not are written down.
- [x] From xps, `fleetdoctor`, a `fix` and an `edit` ran with no
      "Connection to ... closed." line.
- [x] Whether the timers use Bitwarden's agent is known on both machines,
      and if they do, whether it asks or waits.
- [x] Scenario 11 seen once: the forwarded agent still works after an
      hourly run.
- [x] Two weeks of use are over. Every notification that was wrong or
      noisy, and every drift found by accident, has been brought to the
      reviewer, or the user says there was none.
- [x] Each of those is a new ticket or a backlog line.

## What the two weeks found

Read from the journals on 2026-12-16 and 17, with the user's answers. The
journals no longer held the whole period: xps's starts on 2026-11-19 and
old-laptop's at its reboot on 2026-12-08, so step 6's `--since "2 weeks
ago"` commands could not cover it.

- **Six notifications on xps, each real drift.** Three times machines
  behind another's dotfiles, each after a real commit; once desktop's
  `alacritty.toml`, `foot.ini` and `ghostty/config` as plain files where
  the stow links should be; twice uncommitted changes in the dotfiles.
- **The uncommitted changes are noise** to the user, who sees them in
  fleetlog: `local_work = false` on the dotfiles rule, a change to the
  config on old-laptop. No ticket.
- **Desktop's terminal configs** are still reported every hour, and the
  user does not know whether they were changed on purpose. `fleetdoctor
  diff` on each settles replace, adopt or leave. No ticket. Drift notified
  once and then left drops out of sight, which is for the bar widget.
- **"Cannot reach old-laptop" on almost every lid open**, while old-laptop
  was up, and those notices left no journal line: ticket 063.
- **old-laptop:** 196 hourly runs and the retries with no failure, about
  1.6 s of CPU each; nothing disturbed, the user says. A run while xps
  slept took the 60 s deadline and gave ssh's timeout as xps's reason:
  true.
- **No drift found by accident**, the user says.
