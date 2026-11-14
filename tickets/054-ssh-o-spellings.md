---
id: "054"
title: The -o spellings of options that stop the remote command
milestone: M9 Second sweep
depends_on: ["003", "018"]
---

# 054 The -o spellings of options that stop the remote command

## Goal

`ssh_options` that would keep the checks from running are refused when the
config loads, however they are written.

Found in 003. `config._ssh_options` refuses `-N`, `-n`, `-f`, `-G`, `-V`,
`-W`, `-s`, `-O` and `-Q`, but `-o SessionType=none`, `-o StdinNull=yes`,
`-o ForkAfterAuthentication=yes` and `-o RemoteCommand=...` do the same.
Every check then reads unknown, "cut off". That is safe under rule 1, but
it points the user at their machines when the cause is their config.

## Spec

- [The ssh call](../SPEC.md#the-ssh-call): what `ssh_options` may not hold

## Scope

- `config._ssh_options`, next to the `ForwardAgent` check: refuse
  `SessionType` other than `default`, `StdinNull` and
  `ForkAfterAuthentication` set to anything that is yes to ssh (`yes`,
  `true`), and any `RemoteCommand` but `none`. Match keywords without case,
  in every form ssh takes (`-oKey=value`, `-o Key=value`, `-o "Key value"`),
  as `_keyword` already does for `ForwardAgent`. The message names the
  option and says ssh would not run the checks with it.
- The viewer's `ssh_options` uses the same function, so it is refused there
  too. Say so in a test.

## Done when

- [ ] A test: each of the four, in each spelling, is refused on the main
      machine's config and a viewer's, with the message.
- [ ] `-o SessionType=default`, `-o StdinNull=no`, `-o RemoteCommand=none`
      and `-o IdentityAgent=none` load.
- [ ] The whole suite passes.
