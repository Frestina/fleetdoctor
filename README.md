# Fleet doctor

Finds drift between your Linux machines (stow links, dotfiles commits, config
files, where your tools are installed) and offers a small fix for each thing it
finds, which you approve or leave.

It checks every machine in `~/.config/fleet/hosts`, the list of machines every
[Fleet](https://github.com/Frestina/fleet) tool shares, with one read-only ssh
call per machine. One machine, the main one, holds the config and the results
and runs the checks; the machines you sit at are viewers that ask it. Nothing
changes on any machine until you approve it.

## How it works

```
  viewer (bench)             main machine (anvil)            checked machine (crate)
  fleetdoctor  ---- ssh ---> fleetdoctor, config.toml  --- ssh ---> bash: prints facts
  notification timer         results, hourly timer     <-- facts --
               <--- json --
```

- **The main machine** should be one that is always on. It reaches every
  machine over ssh, runs the checks there as plain bash that reads and prints
  facts, and judges them itself, against its config. It checks itself without
  ssh.
- **A viewer** is a machine you sit at. Every `fleetdoctor` command there is
  passed to the main machine over ssh, and a timer turns new findings into
  desktop notifications.
- **A checked machine** needs nothing installed: bash, and git and stow where
  those checks look.

## Requirements

- Python 3.11 or newer, standard library only, on the main machine and on
  every viewer.
- bash on every checked machine, plus `git` for repo checks and `stow` for
  stow checks and fixes. A machine without them reads "unknown" for that
  check, never clean.
- ssh from the main machine to every other machine, and from each viewer to
  the main machine, that works without a prompt (`ssh -o BatchMode=yes <target>
  true`). A machine that would ask for a password reads as unreachable. See
  [The timers and your ssh agent](#the-timers-and-your-ssh-agent).
- systemd user timers for the hourly run and the notifications, and
  `notify-send` on viewers. Both are optional: without them, run
  `fleetdoctor check` yourself.
- No root, and no sudo for any fix.

## Install

On the main machine and on every viewer:

```
git clone https://github.com/Frestina/fleetdoctor ~/Projects/fleetdoctor
cd ~/Projects/fleetdoctor
./install.sh              # links bin/fleetdoctor into ~/.local/bin
fleetdoctor --version
```

`install.sh` changes nothing else. The timers it may install later run this
checkout by its absolute path, so move the checkout only after
`fleetdoctor timers remove`, and install them again afterwards.

## First run on the main machine

1. **List your machines** in `~/.config/fleet/hosts`, one a line, as
   `<label> <ssh target> [<hostname>]`
   ([HOSTS.md](https://github.com/Frestina/fleet/blob/main/HOSTS.md)):

   ```
   anvil  local
   bench  bench.lan   bench
   crate  me@192.0.2.30
   ```

   The label is what Fleet doctor calls the machine everywhere; the target is
   whatever you would type after `ssh`. The line whose target is `local`, or
   whose hostname is this machine's `uname -n`, is this machine. If another
   Fleet tool already wrote the file, use it as it is. If there is none, `init`
   writes one with this machine in it, and you add the others.

2. **Run `fleetdoctor init`.** It asks whether this is the main machine (yes),
   names the machines it found, finds your dotfiles directory from where the
   links in your home lead, and proposes tool rules for your Omarchy plugins
   and the links in `~/.local/bin`. It then offers one read-only check of
   every machine and turns each difference into a question: shared (the
   others get a finding until they have it too) or only on these machines.
   It shows the config and writes it only when you say yes. Enter takes the
   default, which is no for everything that does something.

3. **Run `fleetdoctor check`.** It checks every machine now and shows the
   results. The first run usually reports a few things: read them, then fix
   each, leave it on purpose, or widen a rule with `fleetdoctor edit`.

4. **Install the timers**, if `init` did not: `fleetdoctor timers install`.
   It adds an hourly run and a retry every 5 minutes of the machines that did
   not answer, and offers to turn on lingering, without which user timers stop
   when you log out. `fleetdoctor timers` shows whether both run.

## First run on a viewer

1. Install as above, and copy the main machine's hosts file to
   `~/.config/fleet/hosts`, or stow it from your dotfiles. The viewer reaches
   the main machine, and any machine a fix needs your key for, through it.
2. Run `fleetdoctor init` and answer "v". It asks which machine is the main
   one, checks that it answers `fleetdoctor --version` over ssh, and writes a
   config holding only `main = "<label>"` (and `ssh_options` if you had to
   give some for it to answer). It then asks the main machine again without
   your ssh agent, and when that answers offers to keep
   `-o IdentityAgent=none`, so the notification timer never waits on the
   agent (see [The timers and your ssh agent](#the-timers-and-your-ssh-agent)).
3. Say yes to the notification timer: every 10 minutes it asks the main
   machine for news and raises a desktop notification for each new finding,
   once on each viewer.

From then on, every command on the viewer runs on the main machine, with its
config and results, and asks its questions in your terminal.

## Everyday use

```
fleetdoctor                       # the latest results; exit 0 clean, 1 needs attention, 2 error
fleetdoctor check [machine...]    # check now, all machines or some
fleetdoctor diff <id>             # what a fix would change
fleetdoctor fix <id>...           # fix, asking first; --use <kind> picks one of several fixes
fleetdoctor fix <id> --approve    # fix, and from now on fix this kind on that machine without asking (auto mode)
fleetdoctor fix --approved        # apply every fix you approved, without asking
fleetdoctor leave <id>            # it is on purpose: stop reporting it until it changes
fleetdoctor leave <id> --always   # stop reporting it whatever it becomes
fleetdoctor --all                 # also show what you left, and what was just fixed
fleetdoctor news                  # what has not been shown to you yet
fleetdoctor edit                  # open the config in $EDITOR
fleetdoctor --json                # any of the above, for scripts
```

A finding's id is `<check>:<machine>:<subject>`, such as
`stow:crate:starship` or `repo:bench:~/dotfiles`. A machine reads `clean`,
`drift`, `unknown` (a check could not tell, so it is not called clean) or
`unreachable` (with when it was last checked and the ssh error). When the main
machine has not checked every machine for longer than `stale_after`, the
results start with "Fleet doctor hasn't run since <time>".

A fix is `fixed` only when it exited 0 and a re-check in the same call no
longer finds the drift; otherwise it is `failed`, with the reason. Every fix
tried is logged on the main machine.

## What it checks

| Check | Reports | Fix |
| --- | --- | --- |
| Stow links (`[stow]`) | a package not stowed, or partly; stowed where a rule says it should not be; a stale link into the stow dir; a plain file or other link where a stow link should be | `stow.link`, `stow.unlink`, `stow.remove-stale-link`; `stow.replace` or `stow.adopt` (destructive) |
| Setup repos (`[[repo]]`) | uncommitted changes and unpushed commits, unless `local_work = false`; behind its upstream or another machine; diverged, detached or no upstream | `git.push` (needs key); `git.pull-ff` (needs key when the remote is ssh); none for the rest |
| Config files (`[[file]]`) | missing where it should be; content that differs; a plain file on one machine and a link on another | `file.copy` (destructive over an existing file) |
| Tools and plugins (`[[tool]]`) | a command, plugin directory or running process that resolves somewhere else than it should, or than on the other machines; versions that differ | none: updating is installing, and restarting would disturb what runs |
| Dangling commands (always on) | a link directly in `~/.local/bin` that leads to nothing, unless a `[[tool]]` rule's command or the stow check already reports it | `bin.remove-dangling-link`, which removes the link only |
| Your own (`[[check]]`) | whatever your snippet prints | your snippet, if you give one |

Repo checks read the last fetch and do not fetch, since a fetch may need your
key; machines are also compared with each other through the main machine's own
clone and the recent commits each machine reports, so a push from one machine
shows the others as behind it without a fetch. Something a check cannot read,
a check that fails, times out or prints nothing, and a missing `git` or `stow`
read "unknown", never clean.

## Fixes and permission modes

Every fix has a class:

- **normal**: links, unlinks, copies a missing file, pulls fast-forward from
  an https or local remote. May be approved to run without asking.
- **destructive**: deletes or overwrites a file, which a diff shows first.
  Always asks, default no, whatever is approved; with no terminal to ask on it
  refuses.
- **needs key**: needs your ssh key: a push, or a pull over ssh. It always
  waits for you, and runs in a terminal on the machine you sit at (`ssh -t`
  through your own ssh config), so your key prompt appears in front of you.

And the config has a mode:

- `mode = "manual"` (the default): every fix asks.
- `mode = "auto"`: after a check you start, fixes of an approved kind on an
  approved machine run without asking. Approve with `fix --approve`, or an
  `[[approve]]` table.
- `unattended = true` (with auto only): the hourly run applies approved
  fixes too. Off by default, so the hourly run only reports.

Destructive and needs-key fixes are never applied without you, even when
approved: the approval is ignored, with a warning.

## Config reference

`~/.config/fleet/doctor/config.toml` on the main machine. It holds code that
runs on every machine, so Fleet doctor refuses it when anyone but you can write
it (or the hosts file). Every key is optional; an unknown key is an error.

```toml
mode = "manual"            # manual | auto
unattended = false         # the hourly run applies approved fixes; mode = "auto" only
notify = "auto"            # auto | notification | badge | both; auto means notifications
stale_after = "2h"         # results older than this say "hasn't run since"; s, m, h, d
ssh_options = ""           # extra ssh options for every call, such as "-o IdentityAgent=none"
skip = ["pi"]              # labels in the hosts file not to check

[stow]
dir = "~/dotfiles"
packages = "all"           # or a list of package names
only.starship = ["bench"]  # stowed on these machines and no others
scan_depth = 4             # how deep the stale-link scan looks in ~/.config and ~/.local

[[repo]]
path = "~/dotfiles"
reference = "upstream"     # upstream | <machine>
fetch = false              # fetch first (only without a key: https, or a key-less ssh)
local_work = true          # false: no uncommitted or unpushed findings, left to fleetlog

[[file]]
path = "~/.config/hypr/monitors.conf"
machines = ["bench"]       # where it should exist (default every machine)
same = false               # do not compare its content

[[tool]]
name = "fleetwatch"
command = "fleetwatch"     # found in ~/.local/bin, then the PATH, links followed
path = "~/.config/omarchy/plugins/io.github.frestina.fleetwatch"
version_file = "VERSION"   # inside path
process = "fleetwatch"     # match running processes by file name
machines = ["bench"]       # where it should be (default every machine)

[[check]]
name = "neovim version"
run = "pacman -Q neovim | cut -d' ' -f2"
compare = true             # compare the output across machines
machines = ["bench", "crate"]

[[check]]
name = "no leftover build dirs"
run = '''
found=0
for d in ~/Projects/*/build-tmp; do
  [ -d "$d" ] && { printf 'finding\t%s\tleftover build dir\n' "$d"; found=1; }
done
[ "$found" = 1 ] || echo ok
'''
fix = 'rm -rf -- "$FD_SUBJECT"'
fix_class = "destructive"  # normal | destructive | needs_key; required with fix

[[approve]]
fix = "stow.link"          # a fix kind, or user.<check name>
machines = ["bench"]

[[leave]]                  # written by fleetdoctor leave
finding = "stow:crate:starship"
scope = "as-is"            # as-is: until it changes | always
fingerprint = "sha256:..."
note = "crate is the odd one out on purpose"
added = 2026-10-28
```

- With no rule, machines are compared with each other, and the largest group
  of identical machines is the reference.
- A `[[check]]` with `compare = true` prints one value. Without it, it prints
  `ok`, or one line per finding: `finding<TAB><subject><TAB><message>`.
  Printing nothing is unknown. A fix gets the subject in `$FD_SUBJECT`.
  Neither can leave a process running: what a check or fix starts in the
  background is stopped when it exits.
- `leave` and `fix --approve` append tables to the end of the file and never
  rewrite what you wrote.

A viewer's config holds only `main = "<label>"`, and optionally
`ssh_options` and `main_command` (where `fleetdoctor` is on the main machine,
default `~/.local/bin/fleetdoctor`).

The [spec](SPEC.md#config) has every rule in full.

## The timers and your ssh agent

The timers run as systemd user services, under your user manager. On the
main machine the hourly run needs to reach every machine; on a viewer the
notification timer needs to reach the main machine. Whether they get your
ssh agent depends on the user manager, not on your terminal:

- Without it (no `SSH_AUTH_SOCK` there), a call that needs the agent fails.
- With it, often from a file in `~/.config/environment.d/` that sets
  `SSH_AUTH_SOCK`, the timers use your agent on every call: a locked agent
  makes each call wait, and one that asks before each use of a key asks
  each time, every hour or every 10 minutes.

On a viewer, `fleetdoctor init` tries the main machine without the agent,
with `-o IdentityAgent=none`, and when that answers it offers to keep that
option in the viewer's config. When it does not answer, `init` says the
calls need the agent; give them a key that works without it, as below.

Try a call the way the services will, before relying on them, with each
machine's ssh target from the hosts file (its second field) and any
`ssh_options` the config will have:

```
systemd-run --user --wait --pipe -- \
  ssh -T -o BatchMode=yes -o ConnectTimeout=4 -o ForwardAgent=no <target> true
```

A call that works here may still be using your agent, unlocked right now.
If it fails, or an agent that asks before each use of a key asks now, or you
want the timers never to wait on the agent, give the calls a key that works
without your agent, try again with `-o IdentityAgent=none` added, and when
that works put
`ssh_options = "-o IdentityAgent=none"` in the config of the machine that
makes the call.

Fleet doctor's own calls never forward your agent (`ForwardAgent=no`), so an
hourly run cannot repoint the agent socket of a session you have open on a
checked machine. Only a needs-key fix uses your own ssh config, in front of
you.

## What it runs and stores

**Every check** is one call per machine:

```
ssh -T -o BatchMode=yes -o ConnectTimeout=4 -o ForwardAgent=no [ssh_options] -- <target> nice -n 10 bash -s
```

The script on stdin holds the collectors: bash that reads and prints facts
(links, file hashes, git state, processes) and changes nothing. It runs at low
priority, under a 60-second deadline for the call and 20 seconds for each
check. Fixes travel in a call of their own, only after you said yes, with a
re-check of what they fixed. Nothing restarts or signals a process.

**On the main machine:**

- `~/.config/fleet/hosts`: your machines, shared with the other Fleet tools.
- `~/.config/fleet/doctor/config.toml`: the config, mode 600.
- `~/.local/state/fleet/doctor/`: `results.json` (the last result per
  machine), `shown.json` (what notifications have shown), `log` (every fix
  tried: when, where, what, from which machine, and how it went), `handed/`
  (needs-key fixes waiting for a viewer to report back) and lock files.
- `~/.config/systemd/user/fleetdoctor-check.{service,timer}` and
  `fleetdoctor-retry.{service,timer}`, if you installed the timers, and
  lingering, if you turned it on.

**On a viewer:** the hosts file, `~/.config/fleet/doctor/config.toml` with
`main`, `~/.config/systemd/user/fleetdoctor-notify.{service,timer}` if you
installed it, and `~/.local/state/fleet/doctor/no-news-said`, a note that it
already told you it cannot reach the main machine.

**Everywhere it is installed:** the link `~/.local/bin/fleetdoctor`.

`XDG_CONFIG_HOME` and `XDG_STATE_HOME` are honoured. Nothing is stored on a
machine that is only checked.

## Removing it

On each machine, the main machine and every viewer:

```
fleetdoctor uninstall
```

It lists what Fleet doctor added there (its timers, `fleet/doctor` in the
config and state folders, `~/.config/fleet/hosts` when no other Fleet tool's
folder is left in `~/.config/fleet/`, and the link in `~/.local/bin`), asks
once, and removes it only after a `y`. It needs no config, and on a viewer it
never reaches the main machine. A folder that is a link, into your dotfiles
say, loses only the link; a unit or a link it did not write stays, and it says
so. It leaves lingering as it is (`loginctl disable-linger` turns it off, if
nothing else needs it) and the checkout, for you to delete.

When the checkout will not run, by hand, on the main machine:

```
systemctl --user disable --now fleetdoctor-check.timer fleetdoctor-retry.timer
rm ~/.config/systemd/user/fleetdoctor-{check,retry}.{service,timer}
rm ~/.local/bin/fleetdoctor
rm -r ~/.config/fleet/doctor ~/.local/state/fleet/doctor
```

On a viewer, the same with `fleetdoctor-notify` for the timers. Check each
unit starts with the line `# Written by fleetdoctor timers install` before you
remove it, and leave `~/.config/fleet/hosts` while another Fleet tool's folder
is in `~/.config/fleet/`. Then delete the checkout.

## More

- [SPEC.md](SPEC.md): what Fleet doctor is and every decision behind it. The
  source of truth.
- [docs/ACCEPTANCE.md](docs/ACCEPTANCE.md): the acceptance runbook for a real
  fleet, and its results.
- [tickets/](tickets/README.md): the work, in order, with status.
- [tickets/BACKLOG.md](tickets/BACKLOG.md): things deliberately left for later.
- [AGENTS.md](AGENTS.md): how to work in this repo, for people and coding
  agents.
