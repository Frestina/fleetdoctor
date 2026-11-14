---
id: "055"
title: init on the main machine asks skip and ssh options, and tries without the agent
milestone: M9 Second sweep
depends_on: ["020", "035"]
---

# 055 init on the main machine asks skip and ssh options, and tries without the agent

## Goal

`init` on the main machine writes a config whose hourly calls work as its
own check did: it calls only the machines the user keeps, with the options
they need, and finds out whether the timers will need the agent.

Found in 020 and 023, and in the backlog's note on the ssh agent under the
timers, whose viewer half 035 did. Today the main machine's `init`:

- never asks for `ssh_options`, so a machine reached only with extra
  options reads unreachable and is not asked about. An agent that waits
  for approval stalls each call: a locked password manager took about 45
  seconds a call in 023's live run.
- checks every machine in the hosts file before `skip` can leave any out,
  so a Pi server the user never wants checked is called anyway.
- runs its check in the user's terminal, with their agent there and
  unlocked, while the hourly timer runs under the user manager. That agent
  may be locked, may ask before each use of a key, or may not be there at
  all. A config that worked in `init` can then read every machine
  unreachable at the first hourly run, or ask for the key every hour.

023 declined the check and wrote both settings by hand.

## Spec

- [First run](../SPEC.md#first-run), on the main machine: The machines
  (`skip`), ssh options, The check
- [First run](../SPEC.md#first-run), on a viewer: Without the agent, which
  this follows
- [The ssh call](../SPEC.md#the-ssh-call): `ssh_options` and what is
  refused

## Scope

- **skip**: after the machines are listed, ask which to leave out, by
  label, separated by spaces or commas, Enter for none. An unknown label
  asks again. The answer becomes `skip`
  in the proposed config, and those machines are not called.
- **ssh options**: before the check, ask once for options, Enter for none,
  refused as the config refuses them (a refused answer asks again). The
  check uses them, and they are written as `ssh_options` when given.
- **Without the agent**: after the check, unless the options set
  `IdentityAgent`, call each machine that answered once more with `-o
  IdentityAgent=none` added, running only `true`, all at once, with the
  check's deadline. When all answer, offer to keep the option (`[Y/n]`).
  When some do not, name them, say their calls need the agent and the
  timers have one only if the user manager does, keep no option, and go
  on. Errors in this step never stop `init`. Without the check, there is
  no such call.
- Answers as every `init` question: end of input takes the default, Ctrl-C
  ends `init` with nothing written (see [Questions](../SPEC.md#questions)).
- The README's first-run section says what the three questions are for.

## Not in this ticket

- Asking for `main_command` on a viewer (backlog).
- Reading `systemctl --user show-environment` to say whether the user
  manager has an agent. The second call shows what matters without it.

## Done when

- [ ] A test: three machines, one skipped at the question; the fake ssh
      sees no call to it, and the config has `skip = ["<it>"]`.
- [ ] A test: a machine the fake ssh lets in only with `-o
      IdentityAgent=none` reads unreachable without options and is asked
      about once they are given; the config holds them.
- [ ] A test: every machine answers without the agent, so `init` offers
      the option and, on Enter, writes it. Another: one does not, so `init`
      names it and writes no option.
- [ ] A test: with the check declined, no call is made at all.
- [ ] A closed stdin at each new question writes what the defaults say,
      and Ctrl-C at each writes nothing.
- [ ] The whole suite passes.
