---
id: "035"
title: init on a viewer tries the main machine without the agent
milestone: M5 Live use
depends_on: ["021"]
---

# 035 init on a viewer tries the main machine without the agent

## Goal

When the main machine answers a viewer's `init` without the ssh agent too,
`init` offers `ssh_options = "-o IdentityAgent=none"`, so the notification
timer never waits on the agent or asks for it every 10 minutes.

Found in live use, on a new viewer after 034. `init`'s test call ran in the
user's terminal, with the agent there and unlocked, so it answered and
`init` proposed no `ssh_options`. The user manager on that viewer has the
same agent (a file in `~/.config/environment.d/` sets `SSH_AUTH_SOCK`), so
the timer used it: a locked agent makes each call wait, and one that asks
before each use of a key asks each time. Both viewers so far got the option
by hand. A test under `systemd-run --user` would not have caught it either,
since the agent was unlocked at the time: only keeping the agent out avoids
it.

## Spec

- [First run](../SPEC.md#first-run), "On a viewer, in detail": "Without the
  agent" and "Writing"
- [The ssh call](../SPEC.md#the-ssh-call), `ssh_options` on a viewer
- [Notifications](../SPEC.md#notifications), the timer's call every 10
  minutes

## Scope

- In `first_run.viewer_init`, once the main machine answered: unless the
  options in use already set `IdentityAgent` (any spelling ssh takes:
  `-o IdentityAgent=...`, `-oIdentityAgent=...`, any case), a second
  `fleetdoctor --version` call with `-o IdentityAgent=none` added to them,
  as `reach` makes the first.
- It answers: `init` says the main machine answers without the agent, why
  that matters for the timer, and asks whether to keep the option,
  `[Y/n]`. Yes adds it to the options the config holds; No keeps them as
  they were.
- Anything else (ssh exits 255, no answer in time, an answer that is not
  Fleet doctor's): `init` says the calls need the agent, that the timer
  will use it if the user manager has one, and points to the README's
  "The timers and your ssh agent". It writes no option and goes on. This
  call never stops `init`.
- Nothing else changes: the config is still shown and written only when
  accepted, so nothing is written before then (rule 2).
- The README's "The timers and your ssh agent": the user manager may have
  the agent (a file in `~/.config/environment.d/`), and then the timers use
  it, asking or waiting on each call; not only the case where they lack it.
  It says a viewer's `init` offers the option when it works.

## Not in this ticket

- The same on the main machine's `init`, once per checked machine (the
  backlog's "init on the main machine and `ssh_options`, and `skip`").
- Reading `systemctl --user show-environment`. Whether the user manager has
  an agent today does not decide it: an agent added later would be used
  too, and the option is safe whenever the call answers without it.

## Done when

- [x] With an ssh shim that answers whether or not `IdentityAgent=none` is
      passed: `init` offers the option, and on Enter or `y` the config shown
      and written holds `ssh_options = "-o IdentityAgent=none"` and loads.
- [x] The same, answered `n`: the config holds no `ssh_options`.
- [x] Options the user typed after a failed first call
      (`-o ConnectTimeout=10`, say) are kept, with the new option after
      them.
- [x] With a shim that answers only with the agent (fails with 255 when
      `IdentityAgent=none` is passed): no question, no option written,
      `init` says the timer will use the agent, and goes on to the config.
- [x] A shim that takes longer than the reach timeout on the second call,
      or answers it as something other than Fleet doctor: as above, never
      an error.
- [x] Options already setting `IdentityAgent` (`-o IdentityAgent=none`,
      `-oidentityagent=/run/x`): no second call is made.
- [x] A closed stdin at the question takes the default, and still writes
      nothing, as every other answer of `init` does.
- [x] The README's "The timers and your ssh agent" covers an agent the user
      manager has, and the offer in `init`.
