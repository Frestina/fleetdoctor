# Acceptance

The runbook for the [acceptance scenarios](../SPEC.md#acceptance-scenarios) on
a real fleet, and the record of the run. Ticket 023.

Every step was rehearsed on a throwaway fleet (three `$HOME`s and the fake
`ssh` from `tests/`), except scenario 11, which can only be shown live. The
live run is done by the user, step by step; nothing here runs on a real
machine by itself.

## The fleet

| Label | Role |
| --- | --- |
| `anvil` | The main machine. Always on, and something long-running there must not be disturbed. |
| `bench` | A viewer, where you sit for most of the run. |
| `crate` | A second viewer, and the machine most drift is staged on. |

Use your own labels; every command below names the machine it runs on, as
`[bench]`. The stow dir is `~/dotfiles`, stowed with `--no-folding`; change the
paths if yours differ.

## Ground rules

- **Everything staged is named `fd-accept`**: packages, files, the tool, the
  checks, the commit messages ("acceptance: ..."). The cleanup at the end
  finds it all by that name.
- **Add to the dotfiles by path** (`git add fd-accept`), never `git add -A`.
  Where stow folded a directory into the dotfiles, `-A` also commits whatever
  other tools wrote there. The rehearsal did exactly that, and Fleet doctor
  reported it.
- **Never power off or restart anvil.** Scenario 8 blocks it from the viewers
  and stops its timers instead.
- **During scenario 11**, run no needs-key fix for crate and open no other
  forwarded ssh login into crate: a forwarded login of your own may repoint
  crate's agent socket, which is what the scenario checks Fleet doctor does
  not do.
- **ssh rate limits**: a firewall such as `ufw limit` refuses the 7th new
  connection in 30 seconds from one source. Fleet doctor makes one call per
  machine; your own ssh steps add to that. A sudden "Connection refused" means
  wait 30 seconds.
- **Record as you go** in [Results](#results): the date, what you saw, and
  anything the runbook or the README got wrong.

## 0. Before you start

0.1. On every machine: `python3 --version` (3.11 or newer), `git --version`,
`stow --version`, and on viewers `command -v notify-send`.

0.2. On every machine, nothing of Fleet doctor's yet:

```
ls ~/.config/fleet/ ~/.local/state/fleet/ ~/.local/bin/fleetdoctor
ls ~/.config/systemd/user/ | grep fleetdoctor
```

0.3. The dotfiles are clean and at the same commit everywhere:
`git -C ~/dotfiles status -sb` and `git -C ~/dotfiles log -1 --oneline` on
each machine. Staged findings then stand out.

0.4. The calls work the way the timers will make them, without your session's
agent, as the README's "The timers and your ssh agent" says. `<target>` is
the machine's ssh target, the second field of its line in the hosts file,
not its label. `[anvil]`, for bench's target and crate's:

```
systemd-run --user --wait --pipe -- \
  ssh -T -o BatchMode=yes -o ConnectTimeout=4 -o ForwardAgent=no <target> true
```

`[bench]` and `[crate]`, the same for anvil's target. Each should exit 0
without a prompt. If one fails, or a password manager's agent asks for
approval, try it again with `-o IdentityAgent=none` added after
`ForwardAgent=no`. Whichever options work go into `ssh_options` in that
machine's config in part 1. If it still fails, stop here: the timers would
read every machine as unreachable.

## 1. Install and first run (the README, followed)

Follow the [README](../README.md) as written, and note every place it is
wrong or unclear. This is the first box of ticket 023.

1.1. `[anvil]` Install (README, Install). Your hosts file is already there, so
`init` reads it.

1.2. `[anvil]` `fleetdoctor init`, main machine. Answer from what you know:
the dotfiles directory, and for each difference the check finds, shared or
only. Write the config. Say no to the timers for now.

1.3. `[anvil]` `fleetdoctor edit`: add `ssh_options` from 0.4 if needed, and
`skip = ["<label>"]` for any machine in the hosts file not to check.

1.4. `[anvil]` `fleetdoctor check`. Read every finding. For each one, decide:
fix it, leave it (`fleetdoctor leave`), or widen a rule. **Note any that
showed drift you did not know about**: that is the test in the spec's
[Who it is for](../SPEC.md#who-it-is-for).
Go on when every machine reads `clean`.

1.5. `[anvil]` `fleetdoctor timers install`, and yes to lingering. Then
`fleetdoctor timers`: exit 0, both timers running, lingering on.

1.6. `[bench]` and `[crate]`: install, then `fleetdoctor init` as a viewer
(README, First run on a viewer), with anvil as the main machine and
`ssh_options` from 0.4. Yes to the notification timer.

1.7. `[bench]` `fleetdoctor`: the same results as on anvil, exit 0.
`[crate]` the same.

## 2. Scenarios

In the order that lets each one stage the next. Each has what to stage, what
to do, and what to expect.

### Scenario 4: a file missing on one machine, a plain copy on another

The spec's case is the fleetdrop hosts file. A throwaway package stands in
for it, so no tool loses its file during the run.

Stage, `[bench]`:

```
cd ~/dotfiles
mkdir -p fd-accept/.config/fd-accept fd-accept-gone/.config/fd-accept-gone
printf 'a 192.0.2.1\n' > fd-accept/.config/fd-accept/hosts
echo x > fd-accept-gone/.config/fd-accept-gone/settings
git add fd-accept fd-accept-gone
git commit -m "acceptance: fd-accept packages"
git push
stow --no-folding -d ~/dotfiles -t ~ fd-accept-gone
```

`[anvil]`:

```
git -C ~/dotfiles pull --ff-only
stow --no-folding -d ~/dotfiles -t ~ fd-accept fd-accept-gone
```

`[crate]`, a plain copy with a line the package lacks:

```
git -C ~/dotfiles pull --ff-only
stow --no-folding -d ~/dotfiles -t ~ fd-accept-gone
mkdir -p ~/.config/fd-accept
printf 'a 192.0.2.1\nb 192.0.2.2\n' > ~/.config/fd-accept/hosts
```

Do, `[bench]`: `fleetdoctor check`

Expect:

- `stow:bench:fd-accept`: "fd-accept is not stowed here", fix `stow.link`
  (normal).
- `stow:crate:~/.config/fd-accept/hosts`: "a plain file where fd-accept's
  stow link should be", fix `stow.replace` (destructive), or `stow.adopt`
  (destructive).
- anvil clean. Exit 1.

Then `[bench]` `fleetdoctor diff 'stow:crate:~/.config/fd-accept/hosts'`:
a unified diff, `-b 192.0.2.2` the line that would go.

Then `[bench]` `fleetdoctor fix 'stow:crate:~/.config/fd-accept/hosts'`: the
same diff first, then `fix with which? [1/2/N]`. Answer Enter: "nothing
fixed", and `[crate]` `cat ~/.config/fd-accept/hosts` still has both lines.
Run it again and answer `1`: `fixed ...`, and on crate the path is now a link
into the package.

### Scenario 12: a fix approved from a viewer runs on the main machine

Do, `[bench]`: `fleetdoctor fix stow:bench:fd-accept`, answer `y`.

Expect: `fixed stow:bench:fd-accept`; `[bench]` `ls -l ~/.config/fd-accept/`
shows the link. `[anvil]` `tail -2 ~/.local/state/fleet/doctor/log`: one line
per fix so far, each naming bench's host name as where you asked from, and
`fixed`. The fix ran in anvil's call to bench, not from bench.

Now a fix that exits 0 and fixes nothing. `[bench]` `fleetdoctor edit`, add:

```toml
[[check]]
name = "fd-accept marker"
run = '[ -e ~/fd-accept-marker ] && echo ok || printf "finding\tmarker\tno ~/fd-accept-marker\n"'
fix = "true"
fix_class = "normal"
machines = ["crate"]
```

`[bench]` `fleetdoctor check`, then `fleetdoctor fix 'user.fd-accept
marker:crate:marker'`, answer `y`.

Expect: `failed user.fd-accept marker:crate:marker: the re-check still finds
it`, exit 1, and a `failed` line in anvil's log. `fixed` came only from a
clean re-check.

### Scenario 1: dotfiles two commits behind; the pull waits for you

Stage, `[bench]`:

```
stow --no-folding -d ~/dotfiles -t ~ -D fd-accept-gone
cd ~/dotfiles
git rm -r fd-accept-gone
git commit -m "acceptance: remove fd-accept-gone"
git commit --allow-empty -m "acceptance: second commit"
git push
```

`[anvil]`:

```
stow --no-folding -d ~/dotfiles -t ~ -D fd-accept-gone
git -C ~/dotfiles pull --ff-only
```

Leave crate alone.

Do, `[bench]`: `fleetdoctor check`

Expect: `repo:crate:~/dotfiles`: "~/dotfiles is 2 commits behind anvil, bench
here", fix `git.pull-ff` (needs key when the remote is ssh, normal
otherwise). Nothing pulls it: after the next hourly run (`[anvil]`
`journalctl --user -u fleetdoctor-check -n 5` shows it ran), `fleetdoctor`
still shows it open and `[crate]` `git -C ~/dotfiles log -1 --oneline` is
unchanged.

Then `[bench]` `fleetdoctor fix 'repo:crate:~/dotfiles'`, answer `y`. With an
ssh remote it runs in this terminal as `ssh -t` to crate, and your key prompt
appears here. Expect `fixed repo:crate:~/dotfiles`.

### Scenario 2: stale links from a removed package

crate's pull just removed `fd-accept-gone` while its link is still there.

Do, `[bench]`: `fleetdoctor check`

Expect: `stow:crate:~/.config/fd-accept-gone/settings`: "a stale link:
../../dotfiles/fd-accept-gone/.config/fd-accept-gone/settings no longer
exists", fix `stow.remove-stale-link` (normal).

Then `fleetdoctor fix 'stow:crate:~/.config/fd-accept-gone/settings'`, `y`:
`fixed`, and `[crate]` `ls -la ~/.config/fd-accept-gone/` is empty.

### Scenario 5: a package on one machine only; "leave it" as it stands

Stage, `[bench]`:

```
cd ~/dotfiles
mkdir -p fd-accept-only/.config/fd-accept-only
echo 1 > fd-accept-only/.config/fd-accept-only/one
echo 2 > fd-accept-only/.config/fd-accept-only/two
git add fd-accept-only
git commit -m "acceptance: fd-accept-only"
git push
stow --no-folding -d ~/dotfiles -t ~ fd-accept-only
```

`[anvil]` and `[crate]`: `git -C ~/dotfiles pull --ff-only`, and do not stow
it.

Do, `[bench]`:

1. `fleetdoctor edit`, under `[stow]` add `only.fd-accept-only = ["bench"]`.
   `fleetdoctor check`: no finding about fd-accept-only.
2. `fleetdoctor edit`, remove that line. `fleetdoctor check`:
   `stow:anvil:fd-accept-only` and `stow:crate:fd-accept-only`, "not stowed
   here".
3. `fleetdoctor leave stow:crate:fd-accept-only --note "acceptance: as-is"`
   and `fleetdoctor leave stow:anvil:fd-accept-only --always --note
   "acceptance: always"`. `fleetdoctor`: both gone, "2 findings left on
   purpose are hidden".

Then change the links on both, `[anvil]` and `[crate]`:

```
mkdir -p ~/.config/fd-accept-only
ln -s ../../dotfiles/fd-accept-only/.config/fd-accept-only/one ~/.config/fd-accept-only/one
```

`[bench]` `fleetdoctor check`.

Expect: `stow:crate:fd-accept-only` back, "partly stowed here: 1 of 2 files
not linked" (the as-is rule no longer matches); anvil's stays left
(`fleetdoctor --all` shows it, marked "(left)").

### Scenario 3: a tool from the wrong place, three ways

Stage, on every machine, a stand-in tool installed the right way:

```
d=~/.local/share/fd-accept/tool
mkdir -p "$d" ~/.local/bin
printf '#!/usr/bin/env bash\n# fd-accept-tool: stands in for a tool, runs until killed\nwhile :; do sleep 60; done\n' > "$d/fd-accept-tool"
chmod +x "$d/fd-accept-tool"
echo 1.0 > "$d/VERSION"
ln -s "$d/fd-accept-tool" ~/.local/bin/fd-accept-tool
```

`[bench]` `fleetdoctor edit`, add:

```toml
[[tool]]
name = "fd-accept-tool"
command = "fd-accept-tool"
path = "~/.local/share/fd-accept/tool"
version_file = "VERSION"
process = "fd-accept-tool"
```

`[bench]` `fleetdoctor check`: nothing about fd-accept-tool.

Now `[crate]`: the command link into an old checkout, the directory linked to
a dev path, and a process from an old copy:

```
mkdir -p ~/fd-accept/old-checkout ~/fd-accept/old-copy
cp ~/.local/share/fd-accept/tool/fd-accept-tool ~/fd-accept/old-checkout/
cp ~/.local/share/fd-accept/tool/fd-accept-tool ~/fd-accept/old-copy/
mv ~/.local/share/fd-accept/tool ~/fd-accept/dev-tool
ln -s ~/fd-accept/dev-tool ~/.local/share/fd-accept/tool
ln -sfn ~/fd-accept/old-checkout/fd-accept-tool ~/.local/bin/fd-accept-tool
setsid -f bash -c 'echo $$ > ~/fd-accept/tool.pid; exec ~/fd-accept/old-copy/fd-accept-tool' </dev/null >/dev/null 2>&1
```

Do, `[bench]`: `fleetdoctor check`

Expect three findings on crate, each with both paths and no fix line:

- `tool:crate:path:fd-accept-tool`: a link to `~/fd-accept/dev-tool`, not a
  directory of its own; resolves elsewhere than on anvil and bench.
- `tool:crate:command:fd-accept-tool`: resolves to
  `~/fd-accept/old-checkout/fd-accept-tool`, outside the tool's directory.
- `tool:crate:process:fd-accept-tool`: running from
  `~/fd-accept/old-copy/fd-accept-tool` (with its pid), outside it.

Then put crate right, `[crate]`:

```
kill "$(cat ~/fd-accept/tool.pid)"
rm ~/.local/share/fd-accept/tool
mv ~/fd-accept/dev-tool ~/.local/share/fd-accept/tool
ln -sfn ~/.local/share/fd-accept/tool/fd-accept-tool ~/.local/bin/fd-accept-tool
```

### Scenario 6: a failing, silent or slow check reads unknown

Needs crate otherwise clean: `[crate]` `touch ~/fd-accept-marker`, and
`[bench]` `fleetdoctor fix stow:crate:fd-accept-only`, `y`, if it is still
open.

`[bench]` `fleetdoctor edit`, add:

```toml
[[check]]
name = "fd-accept fails"
run = "exit 3"
compare = true
machines = ["crate"]

[[check]]
name = "fd-accept silent"
run = "true"
compare = true
machines = ["crate"]

[[check]]
name = "fd-accept slow"
run = "sleep 30"
compare = true
machines = ["crate"]
```

Do, `[bench]`: `fleetdoctor check` (it takes 20 seconds longer).

Expect: crate `unknown`, never `clean`, with `unknown user.fd-accept fails:
exit 3`, `unknown user.fd-accept silent: printed nothing`, and `unknown
user.fd-accept slow: timed out after 20s`. Exit 1. Within 10 minutes a
notification of them on one viewer, bench or crate, whichever timer asks
first, and not again on the other: news is shown once across all viewers.

Then `fleetdoctor edit`: remove the three checks, so the slow one does not
hold up every hourly call.

### Scenario 7: an unreachable machine, checked again when back

Do: turn crate off, or take it off the network.

`[bench]` `fleetdoctor check`: crate `unreachable, last checked <time>`, with
ssh's error, and its findings, if any, kept as they were. Exit 1.

Turn crate on. Note the time it answers ssh again.

Expect: within 5 minutes of that, `[anvil]` `journalctl --user -u
fleetdoctor-retry -n 10` shows a run, and `[bench]` `fleetdoctor --json`
shows crate's `last_checked` after the time you noted, and crate no longer
unreachable.

### Scenario 9: with the defaults, the hourly run changes nothing

The config is in manual mode with `unattended` off, as `init` wrote it. Stage
open findings that have normal fixes, `[crate]`:

```
stow --no-folding -d ~/dotfiles -t ~ -D fd-accept
rm ~/.config/fd-accept-only/one
```

`[bench]` `fleetdoctor check`: `stow:crate:fd-accept` (not stowed, `stow.link`)
and `stow:crate:fd-accept-only` (partly stowed, `stow.link`), both open.

Before the next full hour, write down:

- `[anvil]` `wc -l < ~/.local/state/fleet/doctor/log`
- `[crate]` `ls -la ~/.config/fd-accept/ ~/.config/fd-accept-only/`
- `[each]` `git -C ~/dotfiles log -1 --oneline` and `git -C ~/dotfiles status -s`

Expect, after the hourly run (`[anvil]` `journalctl --user -u
fleetdoctor-check -n 10` shows it at the hour): the same line count, the same
listings, the same commits and status, and both findings still open.

### Scenario 10: in auto mode, destructive still asks, needs key still waits

Stage. `[crate]`, a plain file where fd-accept's link should be:

```
mkdir -p ~/.config/fd-accept
printf 'a 192.0.2.1\nc 192.0.2.3\n' > ~/.config/fd-accept/hosts
```

`[bench]`, an unpushed commit: `git -C ~/dotfiles commit --allow-empty -m
"acceptance: not pushed yet"`.

`[bench]` `fleetdoctor edit`: add at the top, before the first table,

```toml
mode = "auto"
unattended = true
```

and at the end:

```toml
[[approve]]
fix = "stow.replace"
machines = ["crate"]

[[approve]]
fix = "git.push"
machines = ["bench"]

[[approve]]
fix = "stow.link"
machines = ["crate"]
```

Do: wait for the hourly run.

Expect, `[anvil]` `journalctl --user -u fleetdoctor-check -n 20`:

- `warning: the approval of stow.replace on crate is ignored for
  stow:crate:~/.config/fd-accept/hosts: it is destructive, so it always asks`
- `warning: the approval of git.push on bench is ignored for
  repo:bench:~/dotfiles: it needs your key, so it waits for you`
- `fixed stow:crate:fd-accept-only`, the normal approved fix, which did run.

And: `[crate]` `cat ~/.config/fd-accept/hosts` still has the `c` line,
`[bench]` `git -C ~/dotfiles status -sb` is still 1 ahead, and
`[bench]` `fleetdoctor` lists the push as "waiting for you". anvil's log has
the `stow.link` line, asked from anvil, and no other new line.

Then `fleetdoctor edit`: remove the two lines and the three `[[approve]]`
tables. And put things back by hand, `[bench]`:

- `fleetdoctor fix 'repo:bench:~/dotfiles'`, `y`: the push runs in this
  terminal with your key, then anvil's clone fetches through your ssh.
  `fixed`.
- `fleetdoctor fix 'stow:crate:~/.config/fd-accept/hosts'`, `1`: `fixed`.

### Scenario 8: the main machine unreachable, then stale

anvil stays on. On each viewer its address is replaced with one that answers
nothing, and anvil's timers are stopped as if it were off.

Stage, on `[bench]` and `[crate]`: in `~/.config/fleet/doctor/config.toml`
(the viewer's own, so edit it with your editor, not `fleetdoctor edit`), add
`-o HostName=192.0.2.1` to `ssh_options`, after any options it has, such as:

```toml
ssh_options = "-o IdentityAgent=none -o HostName=192.0.2.1"
```

`[anvil]` `systemctl --user stop fleetdoctor-check.timer fleetdoctor-retry.timer`.
Note the time.

Do, `[bench]` and `[crate]`: `fleetdoctor`

Expect: `fleetdoctor: cannot reach the main machine, anvil: ssh: connect to
host 192.0.2.1 port 22: Connection timed out`, exit 2, nothing on stdout.
Within 10 minutes one notification on each viewer, "Fleet doctor: cannot
reach anvil" (each viewer keeps its own note of having said it), and no second
one 10 minutes later.

Wait three hours. (Faster: before stopping the timers, set `stale_after =
"10m"` with `fleetdoctor edit` and wait 15 minutes. Record which.) Then
remove the `HostName` option on both viewers.

Expect, `[bench]` and `[crate]` `fleetdoctor`: it starts with "Fleet doctor
hasn't run since <the time of the last run>", exit 1, and a notification of it
on one viewer, whichever timer asks first, and not again on the other.

Then `[anvil]` `systemctl --user start fleetdoctor-check.timer
fleetdoctor-retry.timer` and `fleetdoctor check`; on the viewers the notice is
gone. Remove `stale_after` if you set it.

### Scenario 11: a forwarded agent session survives an hourly run

Only live. Fleet doctor's calls use `ForwardAgent=no`, so they must leave a
forwarded session's agent alone.

Do, a few minutes before the hour, `[bench]`: `ssh -A <crate's target>`
(its hosts file target, or an alias in your ssh config), and in that
session:

```
ssh-add -l
```

If your machines repoint the agent socket on each forwarded login (an
`~/.ssh/rc`), also note where that link points: `ls -l <the link>`.

Keep the session open. After the hour, `[anvil]` `fleetdoctor --json` shows
crate's `last_checked` after the hour: the hourly run reached crate.

Expect, in the same session on crate: `ssh-add -l` lists the same keys, the
link points where it did, and the agent still signs:

```
ssh-add -L | head -1 > /tmp/fd-accept.pub
echo test | ssh-keygen -Y sign -f /tmp/fd-accept.pub -n test
rm /tmp/fd-accept.pub
```

(approve the request on bench if your agent asks).

## 3. Cleanup

Leave Fleet doctor itself installed, with its timers: the two weeks of use
start here.

1. `[bench]` `fleetdoctor edit`: remove every table with `fd-accept` in it
   (the tool, the checks, the `[[leave]]` rules) and anything left from
   scenarios 8 and 10. `grep -c fd-accept ~/.config/fleet/doctor/config.toml`
   on anvil then prints 0.
2. On every machine, unstow what is stowed and remove the rest:

   ```
   stow --no-folding -d ~/dotfiles -t ~ -D fd-accept fd-accept-only 2>/dev/null
   find ~/.config/fd-accept* ! -type d     # must print nothing, or only links
   rm -rf ~/.config/fd-accept ~/.config/fd-accept-gone ~/.config/fd-accept-only
   rm -rf ~/fd-accept ~/.local/share/fd-accept ~/.local/bin/fd-accept-tool ~/fd-accept-marker
   ```

   If `find` lists a plain file, look at it before the `rm`.
3. `[bench]` remove the packages from the dotfiles:

   ```
   cd ~/dotfiles
   git rm -r fd-accept fd-accept-only
   git commit -m "acceptance: remove the fd-accept packages"
   git push
   ```

   `[anvil]` and `[crate]` `git -C ~/dotfiles pull --ff-only`.
4. `[bench]` `fleetdoctor check`: every machine clean, or only the real
   findings you chose to keep in 1.4.

## Results

Run on 2026-10-30, everything from bench over ssh; the user went to crate only
to take it off the network. Scenarios ran in the runbook's order, except 3,
which ran while 1 waited for the hourly run, and 8 before 10, so that 9 and
11 could share one hourly run.

| Scenario | Date | Result | Notes |
| --- | --- | --- | --- |
| README followed (part 1) | 2026-10-30 | pass | A working setup, with two gaps: `init` on the main machine never asks for `ssh_options` and cannot skip a machine before its check (see the backlog), so its check was declined and both were added by hand. anvil's agent was locked, which stalled each call about 45 s until `-o IdentityAgent=none`. |
| 1. Dotfiles behind, pull waits | 2026-10-30 | pass | crate "2 commits behind anvil, bench", `git.pull-ff` needs key (ssh remote); still open after the hourly run, crate's HEAD unchanged; the fix ran as `ssh -t` from bench, `fixed`. |
| 2. Stale links removed | 2026-10-30 | pass | Reported right after crate's pull; `stow.remove-stale-link` `fixed`. |
| 3. Tool from the wrong place, three ways | 2026-10-30 | pass | `path`, `command` and `process` findings on crate, both paths each, no fix. |
| 4. Missing, and a plain copy | 2026-10-30 | pass | Stand-in package, not the fleetdrop hosts file. Diff first, Enter changed nothing, `1` replaced it, `fixed`. |
| 5. Only one machine; as-is re-reports | 2026-10-30 | pass | Not reported with `only`; as-is rule re-reported "partly stowed" after the change, the always rule stayed left. |
| 6. Failing, silent or slow check is unknown | 2026-10-30 | pass | crate `unknown` with "exit 3", "printed nothing", "timed out after 20s"; news raised once, on bench only. |
| 7. Unreachable, checked again when back | 2026-10-30 | pass | crate suspended rather than powered off. Unreachable with ssh's error; checked by the retry 14 s before it answered our own ssh. |
| 8. Main machine unreachable, then stale | 2026-10-30 | pass | anvil stayed on; HostName blocked, timers stopped, `stale_after = "10m"`. "cannot reach" once on each viewer, "said so already" 10 minutes later; the stale notice on bench only. |
| 9. Defaults change nothing hourly | 2026-10-30 | pass | Fix log, crate's listings (timestamps included), every HEAD and status identical across the hourly run; both findings still open. |
| 10. Auto: destructive asks, needs key waits | 2026-10-30 | pass | Both warnings in the hourly run's journal; only the approved normal `stow.link` ran, logged as asked from anvil. |
| 11. Forwarded agent survives (live) | 2026-10-30 | pass | Across an hourly run that reached crate: 2 keys listed, the forwarded socket link unchanged, `ssh-keygen -Y sign` worked. |
| 12. Fix from a viewer, fixed only if clean | 2026-10-30 | pass | `stow.link` approved on bench `fixed`, logged with bench's host name; a fix that exits 0 and changes nothing `failed: the re-check still finds it`. |

Drift found in 1.4 that you did not know about:

- None. Every stow difference matched the dotfiles' own table of which
  package goes where, now `only` rules in the config.

Found along the way:

- **Bug, ticket 026:** a package file that is itself a link to an absolute
  path outside the package (an nvim theme file linking into the desktop
  environment's theme state) makes a machine's own link to the same place
  read as that package stowed. Left on purpose until fixed.
- **Bug, ticket 027:** the stow fixes run `stow` without `--no-folding`, so
  `stow.link` on bench folded a whole directory into the stow dir. For a
  package like the Fleet hosts file that would put every tool's own files
  into the dotfiles repo.
- **ssh rate limits bit three times**, as the ground rules warn: a viewer's
  `news --mark-shown` was refused once after a burst (the news came again
  on the other viewer, as designed), and twice our own commands met
  "cannot reach the main machine". Space your own ssh calls to the main
  machine during a run like this one.
- **An agent that remembers approvals** (until the vault locks) never asked
  for the key during needs-key fixes; they ran without a prompt.
