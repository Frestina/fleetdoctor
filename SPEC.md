# Fleet doctor spec

This is the source of truth for Fleet doctor. It replaces the kindling idea
"Fleet doctor" (its brief, refined document and answered questions as of
2026-10-15), and nothing in kindling needs reading to build from it. Change
this file when a decision changes.

## The problem

The author runs several Linux machines (xps, desktop, old-laptop) and they
drift apart in ways found only by accident:

- the dotfiles repo sits at different commits on each machine
- a stow package was deleted on one machine and is still linked on another
- a plugin is still running from an old location
- the fleetdrop hosts file is missing on one machine and a plain copy, not a
  stow link, on another

Today these turn up when something breaks, and then a whole session goes on
working out which machine is in which state.

## What Fleet doctor is

Fleet doctor watches a set of Linux machines for drift in the setup the user
already has (stow links, git repos, config files, tools and plugins) and reports what it
finds. Each finding comes with a small fix the user can approve or leave. One
machine, the **main machine**, holds the config and does the checking. It
reaches the others over ssh with one call per machine per run. The config says
what is supposed to be shared, what is supposed to differ and on which machine,
and which fixes may be applied without asking. Fleet doctor runs on demand,
every hour, and as soon as an unreachable machine answers again. It ships as
its own command, `fleetdoctor`, and tells the user about new drift with
desktop notifications; on Omarchy a bar widget from its own repo can show the
results too (see The bar widget). It is one of the Fleet tools, and stays a
tool of its own beside fleetlog (see Fleet tools).

### Terms

- **Main machine**: holds the config, runs the checks, keeps the results and
  carries out fixes. For the author, old-laptop, because it is always on.
- **Checked machine**: any machine in the config's machine list, the main
  machine included (it checks itself locally, without ssh).
- **Viewer**: a machine where the user looks at results, through `fleetdoctor`
  and its notifications. It asks the main machine for results and never
  checks anything itself.
- **Finding**: one piece of drift on one subject (a stow package, a repo, a
  file), on one machine or across machines.
- **Fix kind**: a named kind of fix, such as `stow.link`. Approvals are given
  per fix kind.
- **Unknown**: the result of a check that could not say whether there is drift.

## Who it is for

The author first, with the three machines above. Also anyone else with a few
Linux machines reachable over ssh, with or without the other Fleet tools, and with a
layout that is not the author's. Nothing may assume the author's paths,
package names or machine names; they are only defaults that the first run
proposes after looking around.

**It is working when drift is no longer found by accident:** if something
drifted, Fleet doctor showed it first.

## Where it stops

Fleet doctor watches the setup it finds and never replaces it. Its fixes are
small and local: re-link a package, remove a stale link, copy a file, push a
commit. It does not install packages, provision machines, restart processes or
own the dotfiles. That line keeps it from becoming a weaker chezmoi or Ansible.

It asks nothing of checked machines beyond bash, coreutils and sshd (plus
`git` and `stow` where the config has checks that use them). It never asks the
user to change their ssh config or their firewall. It never uses sudo.

Not in the first version: severities on findings, macOS or other non-Linux
machines, a web UI, event-driven checks, fixes for plugin versions.

## What must never happen

Three rules, equal in weight. Every design choice below is checked against
them.

1. **It never says "fine" when it does not know.** A check that errors, times
   out, exits early or prints nothing reports "unknown", never "clean". A
   machine it cannot reach reads "unreachable, last checked <time>". Results
   that are too old read as stale. One false all-clear and the tool stops being
   trusted, and the success test rests on this rule.
2. **It never changes anything the user did not approve.** Proposing,
   checking and first-run setup change nothing on any machine.
3. **It never disturbs what the user is running:** their ssh sessions, or a
   long-running process on old-laptop.

## Architecture

```
  viewer (xps)                 main machine (old-laptop)            checked machines
 ┌──────────────────┐  ssh   ┌──────────────────────────────┐  ssh  ┌──────────────┐
 │ fleetdoctor (cli)│──────▶ │ fleetdoctor                  │─────▶ │ desktop      │
 │ notify timer     │        │  config.toml (source of truth│ bash  │ (bash only)  │
 │                  │ ◀───── │  results, shown, log         │ ◀──── │              │
 └──────────────────┘  json  │  hourly + retry timer        │ facts └──────────────┘
                             │  checks itself locally       │
                             └──────────────────────────────┘
```

- **Checking and viewing are separate.** The main machine runs checks and keeps
  results. Viewers ask it for them. Fixes approved on a viewer are carried out
  by the main machine.
- **The same command runs everywhere.** `fleetdoctor` on the main machine has
  the full config. On a viewer its config names the main machine
  (`main = "<label>"`) and holds little else, and every command is passed
  through to the main machine over one ssh call.
- **Far side reports facts, main machine judges.** The bash that runs on a
  checked machine collects facts and prints them. All comparison and judgement
  happens on the main machine in Python. Fields that identify a machine always
  come from the main machine's hosts file, never from the far side's output.

### The ssh call

All of one machine's checks travel in one call and run there:

```
ssh -T -o BatchMode=yes -o ConnectTimeout=4 -o ForwardAgent=no [ssh_options] -- <target> nice -n 10 bash -s
```

- One call per machine per run keeps under Omarchy's `ufw limit 22/tcp` (6 new
  connections per 30 seconds per source) and under stricter setups such as
  fail2ban, without touching anyone's firewall.
- `ForwardAgent=no` is required, not a preference. On the author's machines
  every forwarded login repoints the far side's agent socket, so a forwarded
  hourly call would cut off a live session (rule 3).
- `BatchMode=yes` means it never prompts. A machine that would ask for a
  password reads as unreachable with the ssh error.
- The whole call has a deadline (60 seconds by default). Each check inside it
  has its own timeout (20 seconds by default).
- `nice` keeps a check from competing with the user's processes (rule 3).
- `ssh_options` is a config setting for extra options, for example
  `-o IdentityAgent=none` to keep a password manager's agent from asking for
  approval on every hourly call. It may hold only ssh options: a config with
  `-A`, a `ForwardAgent` option, a bare word, or an option that stops the
  remote command from running (such as `-N`, `-n` or `-f`, or the same
  written with `-o` in any spelling ssh takes: `SessionType` other than
  `default`, `StdinNull` or `ForkAfterAuthentication` set to `yes` or
  `true`, `RemoteCommand` other than `none`) is refused. A
  viewer has its own `ssh_options`, under the same rules, for its call to the
  main machine: that call uses the viewer's agent, and the notification
  timer makes it every 10 minutes.

This is the pattern Fleetwatch already uses to collect, and the code may follow
it closely.

### When it runs

- **On demand:** `fleetdoctor check`.
- **Hourly:** a systemd user timer on the main machine. Without lingering
  (`loginctl enable-linger`), user timers stop when the user logs out, so the
  first run offers to enable it and explains why. It does not enable it
  without asking.
- **When an unreachable machine answers again:** a second timer on the main
  machine every 5 minutes tries only the machines currently unreachable. The
  retry call is the full check for that machine, so a machine that answers is
  checked in the same connection. A retry only checks: it applies no fix
  whatever `mode` and `unattended` say, and a machine that came back gets its
  approved fixes from the next hourly run or the user's next `check`. Fixes
  then happen at few, predictable times, and a fix that keeps failing on a
  machine that keeps dropping off is not tried every 5 minutes.
- Both timers' services run at low priority (`Nice=10`,
  `IOSchedulingClass=idle`), so the Python on the main machine does not
  compete with what the user runs there either, such as the long-running service on
  old-laptop (rule 3).
- The retry tries the machines whose last result is unreachable. One never
  checked yet is left to the hourly run. With none unreachable it makes no
  call and writes nothing.
- `fleetdoctor timers install` writes the units to
  `$XDG_CONFIG_HOME/systemd/user`: `fleetdoctor-check` hourly (`Persistent`,
  so an hour missed while off runs at boot) and `fleetdoctor-retry` at 2
  minutes past and every 5 minutes after, off the hour so it never waits on
  the hourly run's lock. Each service runs the installing Python and that
  checkout's `bin/fleetdoctor` by absolute path, with the `XDG_CONFIG_HOME`
  and `XDG_STATE_HOME` the install saw, so it needs no shell and no `PATH`;
  a path systemd would read differently (holding `%`, `$`, `\` or `"`) is
  refused. Exit 1 counts as success (`SuccessExitStatus=1`): drift is a
  result, and only an error marks the service failed. The retry's report goes
  to `/dev/null`, so the journal does not hold 288 reports a day; its errors
  still reach it.
- Each unit starts with a line saying `timers install` wrote it. `install`
  will not overwrite a unit without it, and `remove` takes away only units
  with it. `remove` leaves lingering as it is.
- Each service has a time limit (`TimeoutStartSec`): 30 minutes for the
  hourly run, 4 minutes for the retry, so the retry ends before the next one
  is due. systemd stops a run that passes it, with whatever it started. A
  run stopped there writes no results, so its machines keep their last
  results and, if no later run finishes, the results go stale: never clean.
- A lock (`flock`) keeps runs, retries and fixes from overlapping on the same
  machine. A run that finds the lock held waits up to the call deadline and
  then reports that machine as unknown for this run, never as clean. Writing
  the results takes a lock of its own, which a run or fix waits for up to
  the call deadline too; one that does not get it stops with an error, exit
  2, writing nothing, rather than waiting on a run that hangs.

### Where things live

On the main machine:

- `~/.config/fleet/hosts`: the machines, the list every
  [Fleet](https://github.com/Frestina/fleet) tool shares (see The machine
  list).
- `~/.config/fleet/doctor/config.toml`: the config, including user checks,
  approvals and "leave it" rules.
- `~/.local/state/fleet/doctor/results.json`: the last result per machine,
  with the facts from its last call that reached it. It is replaced whole (a
  temp file, then a rename), so a run that dies mid-write leaves the previous
  results readable.
- `~/.local/state/fleet/doctor/shown.json`: which findings, unknowns and
  stale notices have been shown on each viewer, so a notification does not
  pop up there twice (see Notifications). It is replaced whole under its own
  lock.
- `~/.local/state/fleet/doctor/log`: one line per fix attempted: when, which
  machine, which fix kind, which subject, from which machine the user asked
  (a viewer's host name, or the main machine's name), and the outcome
  (`fixed`, or `failed: <reason>`), separated by tabs. Text from a checked
  machine has its control characters written `\xNN`, so each attempt stays on
  its line.
- `~/.local/state/fleet/doctor/handed/`: needs-key fixes handed back to a
  viewer (see Classes), each kept until the viewer says how it went, and
  removed after a day if it never does.

On a viewer: `~/.config/fleet/hosts`, the same list, where the main
machine and any machine a needs-key fix runs on are looked up (see
Classes), and `~/.config/fleet/doctor/config.toml` holding
`main = "<label>"`, the main machine's label there, and optionally
`main_command` (see Command) and `ssh_options` (see The ssh call). With the
notification timer, `~/.local/state/fleet/doctor/no-news-said` notes that
the viewer has already said it cannot reach the main machine, or gets no
news from it, or when an outage it has not said yet began (see
Notifications). Nothing else that matters lives there.
`$XDG_CONFIG_HOME` and `$XDG_STATE_HOME` are honoured.

## Checks

### The check contract

Every check, built-in or user-written, has two halves:

- a **collector**: bash that runs on the checked machine and prints facts
- a **judge**: logic on the main machine that turns facts from all machines,
  plus the config, into findings

The main machine wraps every collector in the call's script so that each one
runs in its own subshell under `timeout`, and its output is framed:

```
@@begin <nonce> <check-id>
...facts...
@@stderr <nonce> <check-id> <last line of stderr, when there is one>
@@end <nonce> <check-id> rc=<exit code>
```

The nonce is random and new for every call, and collectors cannot see it. A
fact that happens to look like a frame line (a file name, a line of a file)
therefore cannot end a frame early or fake another check's. Each collector
reads stdin from `/dev/null`, so it cannot swallow the rest of the script.
A collector's output ends with it: when it exits, the processes it started
and left running (a background job in a user check) are stopped, and its
frame closes only once nothing it started can still print into it. One
that cannot close before the call's deadline is cut off, unknown, so
nothing a check left behind can print into the next check's frame and make
it read complete. The same holds for each fix, framed like a collector.

Every collector prints at least one line, even when it has nothing to report
(a built-in collector starts with a line saying what it looked at), so an
empty frame always means something went wrong.

The main machine reads at most 16 MiB of output from one call, and the far
side keeps only the end of each collector's stderr. A call that prints more
is stopped, and every check without a complete frame is unknown, "output over
16 MiB". A runaway collector, such as a `find /` in a user check, must not
fill the main machine's memory and have the kernel kill something the user
is running (rule 3).

How "unknown" is decided is part of the framework, not left to each check,
because bash checks are easy to get wrong silently (rule 1):

- no `@@end` line (the call was cut off, the deadline passed): unknown, "cut off"
- `rc` not 0, or the check timed out: unknown, with the last line of stderr.
  A built-in collector never ends non-zero without a word: where a command
  fails silently (`readlink` without `-v`), it first prints one line naming
  what failed and the path, shell-quoted, so the reason says where
- the frame is empty: unknown, "printed nothing"
- the call printed more than 16 MiB: unknown, "output over 16 MiB", for every
  check without a complete frame
- a tool the check needs is missing on that machine (`git`, `stow`): unknown,
  "git not installed", never clean

A machine reads clean only when every check that applies to it came back
complete and its judge found nothing.

### Built-in checks

| Check | Facts collected | Drift reported | Fix kind (class) |
| --- | --- | --- | --- |
| Stow links | For each package in the stow dir: for each file, whether its target in `$HOME` is a link into the package, missing, or something else. Links in `$HOME` that point into the stow dir at something that no longer exists. | Expected package not stowed, or partly stowed | `stow.link` (normal) |
| | | Package stowed where the config says it should not be | `stow.unlink` (normal, removes links only) |
| | | Stale link into the stow dir pointing at nothing | `stow.remove-stale-link` (normal) |
| | | A plain file or other link where a stow link should be | `stow.replace` or `stow.adopt` (destructive) |
| Setup repos (dotfiles) | Exists, branch, HEAD, its recent commits, upstream, ahead/behind against the last fetch, uncommitted and untracked files (names, capped). | Uncommitted changes (unless `local_work = false`) | none: a commit needs a message from the user |
| | | Unpushed commits (unless `local_work = false`) | `git.push` (needs key) |
| | | Behind its upstream, or behind the reference machine | `git.pull-ff` (needs key when the remote is ssh) |
| | | Diverged, detached, or no upstream | none: rebasing rewrites history, report only |
| Config files | For each listed path: exists, file type, link target, sha256, size. | Missing on a machine where it should exist | `file.copy` (normal: creates a file, destroys nothing) |
| | | Content differs from the reference | `file.copy` over an existing file (destructive) |
| | | Plain file on one machine, link on another | report, or `stow.replace` when the stow check owns it |
| Tool and plugin locations | For each listed tool or plugin: where its command on the `PATH` resolves to (following links such as `~/.local/bin/fleetwatch`), where its plugin directory resolves to, its version, and any running process whose executable or command line matches it, with that process's path. | Command, directory or process resolves somewhere other than the configured location, or somewhere different from the other machines; version differs across machines | none: updating is installing, restarting disturbs what is running (rule 3) |
| Dangling commands | For each link directly in `~/.local/bin`: what it points at, and whether following it reaches anything. | A link there that leads to nothing | `bin.remove-dangling-link` (normal, removes the link only) |

Notes on the table:

- **Comparisons.** Where a rule names a reference (the git upstream, a named
  machine), machines are compared with it. Where no rule says, machines are
  compared with each other: the largest group of identical machines is the
  reference, and each machine outside it gets a finding. With no largest group
  (three machines, three different files), one finding covers the subject and
  lists the groups.
- **Git without fetching.** Checks read the last fetch and do not fetch by
  default, because a fetch may need the user's key. A repo rule can set
  `fetch = true` (useful for https remotes). Across machines, HEADs are
  compared using the main machine's own copy of the repo, and where it lacks
  a commit, each machine's list of its recent commits. Fleet doctor says
  "clean", so HEADs neither can place are unknown, never taken as clean.
- **Which repos.** The repo check is for the repos that hold the setup, the
  dotfiles above all, where a machine at another commit has drifted. Project
  repos, and where work was left in them, are fleetlog's to show (see Fleet
  tools), so `init` proposes the dotfiles repo only. Nothing stops a
  `[[repo]]` rule for another repo; it is just not what the check is for.
- **Where work was left.** Uncommitted changes and unpushed commits in the
  dotfiles are work left on one machine, which fleetlog shows too. A
  `[[repo]]` rule with `local_work = false` reports neither, and the rest of
  the check stays: behind, diverged, detached, no upstream, an upstream that
  is gone, the comparisons across machines and `git.pull-ff`. It is `true`
  by default, so both report until the user turns them off; removing the
  rule turns off the whole check. With it off, the `uncommitted:<path>`
  finding is gone, and a machine with unpushed commits is judged on the
  rest as before: what it has pushed places it against the others, where
  the main machine's clone holds both sides it may have diverged from
  another machine (see Git repos, in detail), and where it cannot be placed
  it is unknown, never clean. The collector still gathers the same facts,
  so results stored under either setting read under the other.
- **Git repos, in detail.** Each machine is judged against its own upstream
  as it last fetched it. With `reference = "upstream"`, a machine is also
  behind any machine whose branch follows the same upstream branch and whose
  HEAD holds its HEAD and more; commits another machine has not pushed yet
  do not count, since a pull cannot bring them. A machine whose HEAD and
  what another machine has pushed each hold commits the other lacks, such
  as its own unpushed commits on an older upstream, has diverged from that
  machine: a finding with no fix, as diverging from its upstream is. With
  `reference = "<machine>"`, each other machine is compared with that
  machine's HEAD: behind, ahead, diverged, or at a commit neither the main
  machine's copy nor the lists below can place, which is drift too. Where
  the copy lacks a commit, each machine's last 200 commits by first parent,
  which it reports with no fetch and no key, are looked in. A list follows one line, so two
  commits in one list are never diverged, and how far apart they are is the
  count, where a merge counts as one. A plain push from one machine then
  reads as the others behind it, the main machine included, with
  `git.pull-ff`, and the diff says the pull fetches first. Two HEADs that
  diverged are in neither list, as are two more than 200 commits apart or a
  commit that came in by a merge's second parent. With `reference =
  "upstream"`, two machines whose branches follow the same upstream branch,
  at HEADs neither can place, are unknown on both, and the reason names the
  commit the copy lacks and what to do: "cannot compare with xps:
  old-laptop's ~/dotfiles lacks a1b2c3d; pull there or set fetch = true".
  A machine whose facts do not read, such as stored facts from before an
  update while it is off, cannot be compared with: with `reference =
  "upstream"` the machines that would be are unknown too, "cannot compare
  with xps: its facts do not read", never clean. A machine's
  own unpushed commits do not count here either: when the copy lacks only
  those, the machine is placed by what it has pushed. Their own counts
  against their upstreams still report. Two findings per repo
  and machine at most: where the branch stands, with the repo's path as
  subject (`repo:desktop:~/dotfiles`), and uncommitted or untracked files,
  as `uncommitted:<path>` (`repo:desktop:uncommitted:~/dotfiles`), so pulling
  can fix one while the other stays; with `local_work = false`, only the
  first. A missing repo, a directory that is not
  the top of its own work tree, no commits yet, and an upstream that is gone
  are findings with no fix. `git.pull-ff` needs the key unless the remote
  is a local path or an `https`, `http`, `git` or `file` URL. Checking
  writes nothing: `git status` runs with `GIT_OPTIONAL_LOCKS=0` and no
  fsmonitor. The hash of the uncommitted changes (see Fingerprint) is of
  `git diff-index -p --binary --no-ext-diff --no-textconv HEAD`, under the
  same two, which is the patch `git diff --binary HEAD` prints: `git diff`
  itself refreshes the index even with `GIT_OPTIONAL_LOCKS=0`. No diff
  program or textconv the user configured runs. Before the first commit it
  is taken against the empty tree. `fetch = true` fetches the upstream's
  remote first, with `GIT_TERMINAL_PROMPT=0`, ssh in batch mode with no agent
  (`IdentityAgent=none`, so a password manager's agent is never asked), no
  background maintenance and a 10-second limit; a fetch that fails makes
  that machine's upstream comparison unknown, and the rest still reports.
- **Stale-link scan.** Scanning all of `$HOME` is too slow for an hourly call.
  The scan covers `$HOME` itself (its top level) and `~/.config` and
  `~/.local` to a depth set in the config (default 4), stays on one
  filesystem, and also covers every directory holding a path a stow package
  would manage. Links inside the stow dir itself, such as those seen through
  a folded directory, are never stale links, and neither is a link in `$HOME`
  that reaches one: its first step into the stow dir finds something there,
  and what that link points at is the dotfiles' business. When the stow dir
  is missing on a machine, that is the one finding: its links are not
  reported as stale. A target is gone only when looking says so: where the
  stow dir, or a directory in it on the way to the target, cannot be
  searched (mode 600, say), nothing in it can be looked at, so the stow
  check is unknown on that machine, never a stale link, and never "not
  stowed". A stow dir whose names cannot be read (mode 300) is unknown
  too, never a stow dir with no packages, and so is a directory in
  `$HOME` on the way to a package's path that cannot be searched, never
  "not stowed".
- **Stow links, in detail.** Each machine is judged on its own stow dir. A
  file counts as stowed when its path in `$HOME` leads to the package's own
  entry: followed one link at a time, with parent directories resolved so
  folded directories count, it reaches that entry. Ending at the same file is
  not enough. A package file may itself be a link, and a machine's own link
  to that link's target is not stowed: it is another link in the way, or
  nothing at all where the package does not belong. A path whose first thing
  in the stow dir is not the package's entry is another package's file, even
  when that thing is a link leading out of the stow dir. A package directory
  may be a link, and where it points counts as part of the stow dir; one
  that resolves to `$HOME` or a directory above it would make all of
  `$HOME` stow's, so every check that reads what stow owns there (stow,
  config files, dangling commands) is unknown on that machine, naming the
  package, never clean. The
  stow check's collector and every stow and `bin` fix take what is in the
  stow dir, and `$HOME`, from one copy on the checked machine
  (`sh/helpers.sh`), so a fix acts on the stow dir its check saw. Files
  stow would ignore are
  skipped, with stow's own rules: the package's `.stow-local-ignore`, else
  `~/.stow-global-ignore`, else stow's built-in list. Not stowed and partly
  stowed are one finding per package, and so is a package the config expects
  that is not in the stow dir (no fix). Something in the way is one finding
  per path, `~/...`: `stow.replace` for a plain file, directory or other
  link, with `stow.adopt` beside it for a plain file at the path of one
  package's own file (not a plain file where a package has a directory).
  Another package's file
  in the way is reported with no fix: which package should have the path is
  the user's call.
- **Config files, in detail.** Existence is judged first, then content. A
  machine in `machines` without the file gets a finding, even when no machine
  has it, in which case there is no copy to offer as a fix. Content is
  compared only among the machines that have the file, by sha256 following
  links, with link targets read relative to `~`. A file that exists but cannot
  be read is unknown on that machine, and so is one whose content cannot be
  told (a link to a directory). Such a machine could hold anything, so the
  others are compared as before only when the largest group stays the
  largest whatever the unknown machines hold: it has more machines than the
  next group and the unknown ones together. Otherwise every machine in the
  comparison is unknown too, "cannot compare with <machine>: <reason>",
  never clean, and a machine without the file gets its finding with no copy
  offered. Three machines with one unreadable then still compare; two do
  not. The source of `file.copy` is a machine
  in the reference group: the main machine when it is in the group, otherwise
  the first in the config's machine list. A path that belongs to a stow
  package on a machine is the stow check's there, whatever state it is in, so
  its state is never reported twice. The stow check does not compare content,
  though. Where the path leads to the package's own entry there, as the stow
  check reads it (a stow link, or inside a folded directory), its content
  counts in the comparison, so a stale copy on a machine whose stow dir lacks
  the file is not compared with nothing. Such a machine outside the reference
  gets a finding like any other, which names the machines on both sides and
  has no fix, since a copy would write into the dotfiles. The reference is
  still the largest group, so plain copies that agree can outnumber the
  stowed file: the finding then lands on the stowed machine, and which side
  is right is the user's call. With no largest group, the one finding across
  machines covers stowed machines too, even when every machine with the file
  is stowed, and has no fix. A plain file or another link in stow's way
  does not count, so stray copies cannot outvote the right file. Whether the
  path is a link or a plain file is compared only among machines stow does
  not own. `file.copy` over a file with other content is offered only where
  that file is a plain file: through a link it would change a file
  elsewhere, and in place of one it would change the path's kind, so a link
  with other content is reported with no fix. With `same = false` there is
  no reference, so a missing file has no copy to offer either. A stow package
  holds the path only where the stow check judges it: a package in `packages`,
  and a file stow's ignore lists keep. On a machine an `only` rule leaves the
  package off, it holds the path only when the path leads to its own entry
  there, which the stow check reports; anything else at the path, or nothing
  there, is judged as on any other machine, so a machine without the file
  gets a finding unless the rule's `machines` leaves it out. A file on a
  machine outside `machines`
  is not reported: listing machines says where a file is expected, not where
  it is forbidden. A machine whose facts do not read is unknown, and since
  nothing is known of its file, the machines it would be compared with are
  unknown too, "cannot compare with <machine>: its facts do not read",
  never clean, as in the repo check. A machine without the file still gets
  its finding, since that needs no comparison, but with no copy offered:
  which machines hold the right file is not known then.
- **Why the location check looks in three places.** "A plugin is still
  running from an old location" can mean a command link in `~/.local/bin`
  pointing into an old checkout, a plugin directory linked to an old dev path,
  or a process started from an old copy and never restarted. The author's
  machines link some commands into the installed plugin (`fleetwatch`) and
  others into dev checkouts (`fleetdrop`, `git-whoami`), so any of the three
  can happen. The check catches all of them rather than guessing which one
  happened.
- **Tool locations, in detail.** Locations are paths with links followed,
  written `~/...` inside `$HOME`. The command is the first match in
  `~/.local/bin`, then the `PATH`: a non-interactive ssh shell often lacks
  `~/.local/bin`, and a login shell usually puts it first. A tool rule runs
  only on its `machines` (default all): a machine without the tool is a
  finding only where the rule expects it. With `path`, the directory must
  be there itself, not a link to somewhere else: one that resolves anywhere
  other than its own place is a finding on that machine, even when no
  other machine has the tool, which is how a link to an old dev path stands
  out. A deliberate dev link gets a "leave it" rule. The command and every
  process must resolve inside the directory `path` resolves to on that
  machine. Where the directory resolves is also compared across machines;
  without `path`, the command and processes are compared across machines,
  processes only among the machines running one. A machine whose facts do
  not read makes each comparison it would be in unknown on the others,
  as for config files. The version is the version
  file's first line, compared across the machines that have the directory.
  A machine whose version file cannot be read, or whose directory is not
  one, is unknown, and counts in the comparisons it would be in as an
  unreadable config file does.
  A command not found, a link to nothing, a missing directory or version
  file, and a process whose file has since been removed or replaced are
  findings; a process running nowhere is not. A process matches when it is
  the user's own and its executable or its `argv[0]` has the file name
  `process`, or when its executable is an interpreter (`sh`, `bash`, `dash`,
  `zsh`, `python`, `perl`, `ruby`, `node`) and the script it runs has that
  name. An editor or viewer with the tool's file open is not the tool
  running. A process whose file cannot be placed is unknown. Findings are
  one per machine and subject, `command:<name>`, `path:<name>`,
  `version:<name>` and `process:<name>` (`tool:desktop:path:fleetwatch`),
  none with a fix. `command` and `process` are file names, and
  `version_file` is a path inside `path`.
- **Dangling commands, in detail.** A tool rule catches a command link that
  leads nowhere only for the tool it names, and `init` proposes rules only
  for the links there when it runs, so a link added later and left pointing
  at nothing (its target deleted, or on a `/tmp` wiped by a reboot) went
  unseen. This check needs no config and runs on every checked machine. It
  looks at the entries directly in `~/.local/bin`, the directory the tool
  check looks in first, and at nothing else on the `PATH`: the `PATH` of
  Fleet doctor's ssh call is not the user's login shell's. Each machine is
  judged on its own, with no comparison, like stale stow links: every
  machine having one does not make it right. A link leads to nothing when
  following it ends at a missing target or goes round in a loop; a link
  whose target cannot be looked at (a directory on the way that cannot be
  searched) is unknown on that machine, never clean. A target behind
  something that is not a directory leads to nothing too. A plain file, a
  directory, a link that resolves, a missing `~/.local/bin`, and anything
  in its subdirectories read clean. One finding per link, subject
  `~/.local/bin/<name>` (`bin:desktop:~/.local/bin/python3`), naming what it
  points at, which is its fingerprint. A name may hold any character but
  `/`: the subject writes a backslash `\\` and a control character `\xNN`,
  so it stays on one line and two names never share it, and the fix reads
  the name back from it. A link that cannot be followed makes the machine
  unknown and gets no finding, while the links there that lead to nothing
  still report. A link is reported once: one whose name is the `command` of
  a tool rule that runs on that machine is the tool check's, and, with
  `[stow]`, one the stow check reports as its stale link is the stow
  check's. That is left out only where the stow check's scan surely covers
  `~/.local/bin` (the stow dir there, `scan_depth` 2 or more, and
  `~/.local/bin` a directory of its own on the filesystem of `~/.local`),
  so a link is at worst reported twice, never missed. Where `~/.local/bin`
  resolves into the stow dir, its links are in the dotfiles, and the
  finding has no fix. So is a link whose first step into the stow dir finds
  something there, such as a stow link to a package's own file that is
  itself a link to nothing: removing it would unstow that file, and with
  `stow.link` approved too the two fixes would undo each other every run.
  A stow dir there that cannot be searched, as in the stow check, makes
  this check unknown on that machine too, since which links are the
  dotfiles' cannot be told.
  `bin.remove-dangling-link` removes the path only while it is still a link
  directly in `~/.local/bin` that leads to nothing and is not the dotfiles'
  as above; a link already gone is nothing to do. Its diff says in words
  which link goes and what it points at.
  Whether a link that still works points somewhere that will not last, such
  as `/tmp`, is not judged (see Rejected).
- **The hosts file on every machine.** There is no check of its own: the
  machines are the hosts file (see The machine list), so there is no second
  list to compare it with. To see that every machine has the same one, a
  `[[file]]` rule for `~/.config/fleet/hosts` compares it, or the stow
  check does, when it is stowed from the dotfiles.
- **Diffs at fix time.** The hourly call collects hashes, not contents. A diff
  shown before a destructive fix is fetched when the user asks for it, with
  one read-only call per machine holding its lock, by `fleetdoctor diff` or
  by `fleetdoctor fix` before it asks. What it shows: for something in the
  way of a stow link, a unified diff from the plain file to the package's own
  file (anything else in the way, or several packages, in words: a link's
  target, a directory's first 200 entries); for `file.copy`, from the file
  there, or nothing, to the source's; for `git.push` and `git.pull-ff`, the
  commits they would move as the machine last fetched its upstream; for a
  user fix, its snippet and subject, since what a snippet changes cannot be
  known. `fleetdoctor fix` also shows it before asking about a `file.copy`
  to a machine without the file, which destroys nothing but puts another
  machine's file there, so what is copied is seen first (see Permission
  modes). A file over 1 MiB or not UTF-8 text is described by its size and
  hash. What was read must still be what the check found (the same hash, the
  same HEAD), or the diff is refused with "check again first". Contents are
  shown with control characters other than tab written `\xNN`, and format
  characters (Unicode category Cf, such as bidi overrides) `\u{NNNN}`.

### User-written checks

A user check is a bash snippet in the config that runs on the checked machine.
It has one of two forms.

**Compare form:** it prints one value, and Fleet doctor compares the value
across machines like a built-in check.

```toml
[[check]]
name = "neovim version"
run = "pacman -Q neovim | cut -d' ' -f2"
compare = true
```

The whole output is the value, and the check's name is the subject:
`user.neovim version:desktop:neovim version`. Empty output, a non-zero exit
or a timeout is unknown.

Either form may set `machines = [...]` to run only on those machines. By
default a user check runs on every machine in the list. A `run` snippet over
64 KiB is refused when the config loads; a longer script belongs in a file on
each machine, which the snippet runs.

**Report form:** it judges on the machine itself and prints either `ok` or one
line per finding, `finding<TAB><subject><TAB><message>`. Printing nothing is
unknown, not clean (rule 1), which is why a clean result must say `ok`.
Any other output, a blank line included, makes the check unknown on that
machine, with none of its findings: output that does not read right says
nothing for sure. Lines sharing a subject are one finding, and a subject with
a control character is unknown, since the fix gets it as written.

Either form may carry a fix, offered on each finding on one machine:

```toml
[[check]]
name = "no leftover build dirs"
run = '''
found=0
for d in ~/Projects/*/build-tmp; do
  [ -d "$d" ] && { printf 'finding\t%s\tleftover build dir\n' "$d"; found=1; }
done
[ "$found" = 1 ] || echo ok   # exits 0 either way: non-zero is unknown
'''
fix = 'rm -rf -- "$FD_SUBJECT"'
fix_class = "destructive"   # normal | destructive | needs_key
```

The fix runs on the same machine with the finding's subject in `$FD_SUBJECT`,
exported, exactly as the check printed it. A `fix` snippet travels in the
same call as the re-check, so it has the same 64 KiB limit as `run`, refused
when the config loads.
A user check's id, the check part of its findings' ids, and its fix kind
are all `user.<name>`. `fix_class` is required with `fix`, so a fix is never
classed by default.

## Findings

- **Identity.** A finding's id is `<check>:<machine>:<subject>`, for example
  `stow:desktop:starship` or `file:xps:~/.config/fleetdrop/hosts`. A finding
  across machines uses `*` as the machine. The id is stable across runs, and
  is what approvals, "leave it" rules and `shown.json` refer to. Its check
  part is the kind of check (`stow`, `file`, `repo`) and holds no `:`.
  `first_seen` is when the id was first reported in an unbroken line of runs.
- **Fingerprint.** A hash of the facts that make up the finding (the link
  states, the content hashes, the commit counts). It is what lets a "leave it,
  as it stands" rule notice that the difference has changed. Where a file's
  content is part of the difference, its hash is in the facts: a plain file
  in the way of a stow link, and a repo's uncommitted changes (a hash of
  `git diff HEAD`, binary files included). Untracked files count by name
  only, and a directory in the way by kind only. A hash that cannot be
  taken makes the check unknown on that machine, never clean: the repo, or
  the stow check when a plain file in the way cannot be read.
- **States** in results: `open`, `left` (covered by a "leave it" rule, hidden
  by default), `fixed` (the fix ran and the re-check came back clean), `failed`
  (the fix ran and the re-check still shows it, or the fix could not run).
  `fixed` and `failed` last until the next run judges that machine again. A
  failed finding is still drift and always shown; a fixed one is shown only
  with `--all`.
- **Machine states:** `clean`, `drift` (open findings, or findings whose fix
  failed), `unknown` (at least one
  check unknown and no open findings), `unreachable` (with the time of the last
  successful check and the ssh error).
- **A run for some machines** (`fleetdoctor check desktop`, the retry of
  unreachable machines) updates only those. They are compared with the other
  machines' facts from the last call that reached each. An unreachable
  machine keeps its findings and the time of its last successful check. A
  machine whose lock another run held past the deadline keeps them too, and
  reads unknown for this run.
- **Run state:** if the last full run is older than `stale_after` (default
  2 hours), every viewer shows "Fleet doctor hasn't run since <time>" in place
  of the last report. A viewer keeps no copy of the results: while it cannot
  reach the main machine it says so, exit 2, and once the main machine
  answers again its stale results show the notice until a full run.

## Fixes

### Classes

- **normal:** may be approved for auto mode.
- **destructive:** deletes or overwrites files, or rewrites git history.
  Always asks, in either mode, and shows what will be lost first (the diff, or
  the commits); the default answer is No. With no terminal to ask on, it
  refuses and nothing runs: it never assumes yes. Approvals for a destructive
  kind are ignored with a warning.
  Removing a symlink is not destructive: no data goes with it. Removing a
  regular file or directory, or overwriting one, is.
- **needs key:** needs the user's ssh key, such as pushing dotfiles. Fleet
  doctor's calls never forward the agent, and nobody is there to approve a
  key prompt during an unattended run, so these always wait for the user,
  even in auto mode with unattended fixes on. When the user is there, Fleet
  doctor opens a terminal on the viewer running `ssh -t <machine> '<command>'`
  through the user's own ssh config, so the key prompt (Bitwarden, for the
  author) appears in front of them. It then re-checks that machine. Fleet
  doctor never handles the key itself. If a needs-key fix is attempted through
  Fleet doctor's own calls anyway, it reports "failed", never done.

  In detail: `-t` is the only option Fleet doctor adds, and `--` ends them,
  so neither its own options nor `ssh_options` reach this call. On the
  machine the user is on, the main machine, the command runs there without
  ssh. From a terminal it runs in that terminal; otherwise in a new window,
  with `xdg-terminal-exec`, else `$TERMINAL -e`, which waits for Enter before
  closing and passes back the exit code; with neither, `fleetdoctor fix`
  refuses before anything runs. The far side's login shell reads the command
  before bash does and may not be bash (fish reads backslashes in single
  quotes its own way), so the script, its variables shell-quoted as a
  collector's, travels base64 to a fixed `bash -c` that every shell reads
  alike. Each needs-key fix is its own `ssh -t`, since its exit code counts:
  it is `fixed` only when the command exited 0 and the re-check, in Fleet
  doctor's own call, no longer finds it. The machine's lock is held from
  before the command runs until that re-check is done. A window that closes
  before the command ends is `failed`. Some terminals' launchers return
  while the window is still open (gnome-terminal, `kitty --single-instance`),
  so Fleet doctor waits for the exit code the window passes back, not for
  the launcher: up to 10 minutes, still holding the lock, and then reads
  `failed`, "no exit code from the window", leaving what the window uses in
  place; a later needs-key fix removes it a day on. The window writes its
  exit codes to a temp file and renames it into place, so a half-written
  one is never read. A launcher that exits 0 gets 5 seconds for its window
  to start. A window that does not start in that time, or that is closed
  while the command runs, is `failed` without the wait, "the terminal
  window closed before it finished". The window runs the command only while
  Fleet doctor still waits for it: the window claims its start, and Fleet
  doctor, giving up on a window that has not started, claims it first, so
  of the two only one succeeds, and a window that starts late runs nothing
  and says so. Ctrl-C while Fleet doctor waits does
  nothing, as while a command runs in its own terminal: closing the window
  ends the wait. `fleetdoctor` lists a needs-key fix
  of an open or failed finding as "waiting for you".

  From a viewer, the key is on the viewer, so the main machine hands the
  fix back instead of running it. After asking, and after the other fixes,
  `fix` prints one hand-back line, marked with a nonce the viewer made for
  that call (so far-side text in the output cannot fake one), holding each
  needs-key fix's script. The viewer runs each as above, `ssh -t` through
  its own ssh config, reaching each machine at its target in the viewer's
  own hosts file (the main machine by its `main` label), then
  makes a second call asking the main machine to re-check, which records
  `fixed` or `failed` and logs it. The main machine keeps the findings it
  handed back, so that answer can only be about them, and only once. A
  push's fetch into the main machine's clone runs through the viewer's ssh
  too, right after the push, and writes its error to a file on the main
  machine for the reason. The command runs between two calls, so the lock
  is held for the re-check only. A fix for the viewer's own machine, the
  hosts file's line for it (target `local`, or its hostname), runs on the
  viewer without ssh, as one for the main machine does there; without such
  a line, every fix goes through ssh, the viewer's own machine included. A
  fix for a machine missing from the viewer's hosts file does not run, and
  says why. With no terminal on the viewer to run it in, `fix` refuses
  before anything runs, as above.

### Permission modes

- **manual** (default): every fix asks at the time it would run.
- **auto:** after a run the user started, fixes of an approved kind on an
  approved machine are applied without asking.
- **unattended** (separate setting, default off): when on, the hourly run also
  applies auto-approved fixes. When off, the hourly run only reports. It goes
  only with `mode = "auto"`: in manual mode every fix asks, so a config with
  `unattended = true` and manual mode is refused rather than doing nothing.

**Approval is per fix kind**, such as "re-link broken stow links", and each
approval lists the machines it covers. Approving from a finding ("fix this,
and always fix this kind here") covers only that finding's machine by default;
the user widens it in the config. Approval per instance was rejected: the user
would end up approving nearly every finding once.

In detail:

- Only open findings are fixed without asking. A left one is on purpose, and
  an approval of its kind does not undo that. A failed one is not tried
  again until a run judges its machine again; that run makes it open, so
  auto mode tries it once more. A fix that keeps failing is tried, and
  logged, once per run: hourly, with unattended on.
- After a run, auto mode fixes only on the machines that run reached: a
  machine unreachable or busy keeps its findings as they were. Each outcome
  is printed (`fixed <id>` or `failed <id>: <reason>`) before the results,
  on stderr with `--json` so stdout stays the JSON. The fixes are a call of
  their own per machine after the check's, as `fleetdoctor fix` makes. Fixes
  too large to send are a warning, and the results show them still open.
- An approval that covers a destructive or needs-key fix is ignored as if it
  were not there, with a warning on stderr naming the finding, each time
  approved fixes are applied. When the finding offers a normal fix that an
  approval covers after it, that one runs.
- A `file.copy` runs without asking only when its source is the main
  machine. The main machine holds the config, whose code already runs on
  every machine, so its files are trusted as the config is. A copy from any
  other machine would let that machine write onto the others, a shell rc
  file or a line that starts a program included, with nobody looking, so an
  approval of `file.copy` is ignored for it, with a warning, as for a
  destructive fix; `fleetdoctor fix` naming it still asks, showing the
  content first (see Diffs at fix time).
- `fix --approve` writes an `[[approve]]` table (the same append rules as
  "leave it") for each kind said yes to, on its finding's machine, once the
  answers are in and before any fix runs, so a config that cannot take it
  stops the command with nothing run. It writes nothing for a kind already
  approved there, and nothing for a fix that is not normal, saying why: such
  an approval would be ignored. For a `file.copy` from a machine other than
  the main one it writes the approval, or finds it there already, and says
  that it covers only copies from the main machine, so not the one just
  said yes to.
- `check --scheduled` always checks every machine, and takes no machine
  names.

### Carrying out a fix

- The main machine builds the fix from a fixed template for that kind. Paths
  and names reported by the far side are checked first (normalised, inside
  `$HOME`, matching what the config says the check covers) and passed to the
  script as shell-quoted variables, never pasted into it.
- All fixes for one machine in one go travel in one ssh call, the same rule as
  checks. After the fixes, the same call re-runs the affected checks'
  collectors. A finding is `fixed` only when its fix exited 0 and that
  re-check came back complete and no longer produces it, otherwise `failed`,
  with the reason. "Done" is never reported on the strength of an exit code
  alone (rule 1). The call holds the machine's lock, as a run's does.
- Each fix is framed and timed like a collector, and travels as one argument
  to `bash -c`, so each has a size limit: a `fix` snippet is held to 64 KiB
  when the config loads, and `file.copy` carries at most 64 KiB. A call whose
  fixes would still not fit (a long snippet with a long subject) is refused
  with a message before any call is made, never cut short.
- `fleetdoctor fix` asks about every finding named first, and then carries
  out those it was told yes to, so each machine's fixes go in one call. Only
  `y` or `yes` is yes. Ctrl-C at any of its questions is No to every
  finding, those already told yes too: nothing runs. Every finding named must be current, not already
  fixed, and have a fix it supports, or nothing runs.
- `file.copy` to a machine without the file reads it from the source in a
  call of its own, which changes nothing, and copies it only when it still
  hashes to what the check found. It never overwrites: the bytes go to a temp
  file beside the path and a hard link puts them in place, which fails if
  anything is there by then. Missing parent directories are made, inside
  `$HOME` only, and only once the bytes are known to hash to what the check
  found; a copy that does not go ahead after that removes the ones it made,
  so it leaves the home as it was. The copy gets the source's read and write bits, less what
  a new file there would not have (0666 less the umask), so it is never more
  readable than the source and never executable.
- **A destructive fix destroys only what was shown.** The read behind its
  diff reports what each path it would destroy holds: a file's sha256, a
  link's target, a directory's listing (the kind, size, modification time
  and path of everything in it). The fix gets that and checks it again
  right before it destroys anything; when it differs, the fix changes
  nothing and fails, "changed since it was shown". The engine refuses a
  destructive fix whose diff was not shown.
- `stow.replace` and `stow.adopt` move what is in the way aside first, into
  a new directory beside it, check it there, and then run `stow` to link the
  packages. When stow fails, it goes back and nothing changed. `stow.replace`
  then deletes what was moved aside. `stow.adopt` puts the plain file over
  the package's own file, which must also still be what was shown, and
  reports the change it made in the dotfiles as a diff. It adopts that one
  file itself rather than running `stow --adopt`, which would take every
  plain file in the package's way. A `~/.stowrc` stops both, as below.
- Every stow fix runs `stow --no-folding`: a directory the package needs is
  made as a real directory with links in it, never one link into the stow
  dir, and `stow.unlink` does not fold what its links leave behind. A folded
  directory would put whatever programs later write there into the dotfiles,
  which no approval of a re-link covers. There is no setting for it. A
  directory `stow.unlink` empties stays, empty. A directory the user folded
  by hand still counts as stowed (see Built-in checks), and a fix leaves it
  as it is.
- stow refuses a package file that is an absolute link, and the whole package
  with it, unless a directory already folded by hand holds the file. So a
  package with such a file not yet linked is offered no `stow.link`,
  `stow.replace` or `stow.adopt`, and its finding names the file. A file
  stow's ignore lists skip does not count.
- `file.copy` over a file renames the copy over it, so it is replaced whole
  or not at all, and only while it is a plain file. It keeps its own
  permission bits, less any read or write bit the source lacks.
- `stow.link` and `stow.unlink` run `stow` itself; a conflict makes stow
  change nothing and the fix fails with it. stow adds the options in a
  `~/.stowrc` to its own, and one such as `--adopt` would make it do more
  than was approved, so with a `~/.stowrc` on the machine they fail before
  stow runs (see the backlog's "Reading `.stowrc`"). `stow.remove-stale-link` removes
  the path only while it is still a link, in `$HOME` once links are followed,
  pointing into the stow dir at nothing, and only when that nothing was
  seen: a directory on the way it cannot search makes it fail and change
  nothing; a link already gone is nothing to do. `bin.remove-dangling-link` likewise removes the path only while it is
  still a link directly in `~/.local/bin` that leads to nothing, and leaves
  a link that resolves again, or a plain file in its place, as it is.
- `git.push` and `git.pull-ff` run only while the repo is still on the
  branch and at the HEAD the check found; otherwise they change nothing and
  fail, "check again first". `git.push` pushes HEAD to the branch's
  upstream branch, so it sends only the commits found; `git.pull-ff` pulls
  with `--no-rebase --ff-only`. Neither rewrites history. A `git.pull-ff`
  that needs no key (see Built-in checks) runs in Fleet doctor's own call,
  where nothing may prompt: no terminal prompt, and ssh in batch mode with
  no agent, as the check's fetch. After a `git.push` that exited 0 on a
  machine other than the main one, the main machine's clone fetches its
  upstream's remote, in front of the user like the push and holding the main
  machine's lock, before the re-check, so the clone holds the commits just
  pushed. Without it the machines' lists of recent commits place them (see
  Built-in checks), but not a HEAD that came in by a merge's second parent,
  and there a push that worked would read `failed`. It
  runs without ssh, in the push's terminal or in the window the push opened,
  so the main machine's lock is taken before the push. It only fetches: no
  tags, no `FETCH_HEAD`, no maintenance, and the branch, work tree and index
  stay as they are. With no clone at the repo's path, or a branch that
  follows no remote, there is no fetch and the re-check decides. A fetch
  that fails leaves the push `failed`, with the first line of git's error in
  the reason.
- **Choosing among fixes.** A finding may offer more than one fix, such as
  `stow.adopt` beside `stow.replace`. When Fleet doctor asks about such a
  finding, it offers each fix, numbered, and the answer picks one by its
  number or kind; anything else, `y` included, is No. `--use <kind>` picks
  one without the choice, and is still asked about; it is refused before
  anything runs unless every finding named offers that kind. A fix applied
  without asking (auto mode, `fix --approved`, the unattended hourly run) is
  the first offered fix that an approval covers, which is what `approved` in
  the JSON shows.
- Every attempt is written to the log.
- No fix restarts, signals or touches a running process (rule 3).

## "Leave it"

Some differences are on purpose. "Leave it" on a finding writes a rule into the
config, so everything known about intent is in one readable file:

```toml
[[leave]]
finding = "file:desktop:~/.config/hypr/monitors.conf"
scope = "as-is"           # or "always"
fingerprint = "sha256:..." # only with as-is
note = "desktop has its own monitor layout"
added = 2026-10-15
```

- `as-is` (default) covers the difference only as it stands. If the
  fingerprint changes, the finding is reported again.
- `always` covers the difference whatever it becomes.
- A finding covered by a rule is `left`. Rules are applied when results are
  shown as well as when they are recorded, so a rule takes effect as soon as
  it is written, and a rule removed by hand makes its finding open again. A
  machine whose findings are all left reads clean.
- `fleetdoctor` hides left findings and ends with a line counting them;
  `--all` shows them, marked "(left)". `--json` always has them, with
  `state` "left".
- `fleetdoctor leave` takes the id of a finding in the current results;
  any other id is an error and writes nothing. A finding already covered by
  a rule at least as broad (an `always` rule, or an `as-is` one when
  `--always` is not given) writes nothing either.
- Fleet doctor appends new tables to the end of the config and never rewrites
  what the user wrote, so comments and order survive: the file before is an
  exact prefix of the file after. A blank line goes before the table, and
  `note` only when one is given. The config is locked while it is read,
  written and loaded again, with `flock` on the file itself (opened again if
  an editor saved over it meanwhile). A config that does not load before is
  not written; one that does not load after, or does not end with the rule,
  has what was appended cut off again. The user can move a
  "leave it" rule into a broader rule (for example `only.starship = ["xps"]`)
  by hand.

## Config

TOML at `~/.config/fleet/doctor/config.toml` on the main machine, read with
Python's `tomllib`. Because the config holds code that runs on every machine,
Fleet doctor refuses to run if the file is writable by anyone but its owner.

```toml
mode = "manual"            # manual | auto
unattended = false         # hourly run applies auto-approved fixes (mode = "auto" only)
notify = "auto"            # auto | badge | notification | both
stale_after = "2h"
ssh_options = ""
skip = ["pi"]              # machines in ~/.config/fleet/hosts not checked

[stow]
dir = "~/dotfiles"
packages = "all"           # or a list
only.starship = ["xps"]    # stowed on these machines and no others
scan_depth = 4

[[repo]]
path = "~/dotfiles"
reference = "upstream"     # upstream | <machine>
fetch = false
local_work = true          # false: no uncommitted or unpushed findings

[[file]]
path = "~/.config/fleetdrop/hosts"   # same content everywhere by default

[[file]]
path = "~/.config/hypr/monitors.conf"
machines = ["desktop"]     # expected only here
same = false               # not compared

[[tool]]
name = "fleetwatch"
command = "fleetwatch"     # in ~/.local/bin, else the PATH; links followed
path = "~/.config/omarchy/plugins/io.github.frestina.fleetwatch"   # where it should resolve to
version_file = "VERSION"
process = "fleetwatch"     # match running processes
machines = ["xps"]         # expected only here (default all)

[[tool]]
name = "fleetdrop"
command = "fleetdrop"     # no path: compared across machines only

[[approve]]
fix = "stow.link"
machines = ["xps"]

# [[check]] and [[leave]] tables as above
```

The config combines three kinds of rule: what every machine shares (the
default for anything listed), what holds on one machine only (`only`,
`machines`, `same = false`), and which reference a check compares against
(`reference`). Where no rule says, machines are compared with each other.

The config is edited on the main machine, over ssh when the user is elsewhere.
`fleetdoctor edit` opens it in `$VISUAL`, else `$EDITOR`, passing through to
the main machine from a viewer. A call from a viewer runs where neither is
usually set, since a shell's own setup sets them for interactive shells
only, so with neither set it takes the first of `nvim`, `vim`, `nano` and
`vi` on the `PATH`. With none of those, it says to set `EDITOR` on that
machine, exit 2, and opens nothing.

### Defaults

Every choice left to the config has a default, because the defaults are the
product for anyone who never opens the config:

- the hourly run only reports and applies nothing (`unattended = false`)
- an approval covers only the machine it was given on
- "leave it" re-reports when the difference changes (`scope = "as-is"`)
- findings show as desktop notifications on viewers with the notification
  timer (`notify = "auto"`; see Notifications)
- mode is manual

### The machine list

The machines are the lines of `~/.config/fleet/hosts`, the list every Fleet
tool shares, in the format of the Fleet repo's
[HOSTS.md](https://github.com/Frestina/fleet/blob/main/HOSTS.md):
`<label> <ssh target> [<hostname>]`. The label names the machine everywhere
in Fleet doctor (rules, finding ids, `check <machine>`); the target is what
ssh is given, so the user's ssh config still decides users, ports and keys.
The line whose target is `local`, or whose hostname is this machine's
(`uname -n`, in full or up to the first dot), is this machine, checked
without ssh: the main machine on the main machine, the viewer's own on a
viewer.

- `skip = [...]` in the main machine's config leaves machines out by label,
  for one in the list Fleet doctor should not check (a Pi server). Rules
  may name only machines that are checked.
- Fleet doctor keeps no list of its own: `[machines]`, or a viewer's
  `machine =`, is an error that says so.
- A label must be one Fleet doctor can use in finding ids (letters, digits,
  `.`, `_`, `-`). A line with no target, a target starting with `-`, a
  label listed twice, or two lines that are this machine, is an error that
  names the line.
- Because the file says where every check and fix goes, it is refused as
  the config is when anyone but its owner can write it.
- Fleet doctor writes it only when there is none, at the end of `init`, and
  never after.

Fleet doctor once kept its own list, picked in `init` from `~/.ssh/config`;
one shared file replaced it, so a machine is listed once for every Fleet
tool.

### First run

On a machine with no config, `fleetdoctor init` looks around and proposes a
starting config for the user to read and accept. Proposing changes nothing.

1. It reads the machines from the hosts file, and asks for no list. With no
   hosts file, the machines are this machine alone, and the hosts file is
   written with it when the config is.
2. It finds the dotfiles directory: where existing links in `$HOME` point,
   then `~/dotfiles` and `~/.dotfiles`. It lists its stow packages and its git
   repo.
3. It proposes tool rules for the Omarchy plugins in
   `~/.config/omarchy/plugins/` and for every link in `~/.local/bin`, with the
   location each resolves to on this machine.
4. With the user's permission it runs one check against the picked machines,
   and turns every difference it sees into a question: shared (so the others
   get a finding) or only on these machines (an `only` rule)? That is how
   "starship only on xps" ends up in the config on day one.
5. It shows the proposed config, writes it only when accepted, and offers the
   hourly timer, lingering and, on viewers, the notification timer, each
   separately.

On the main machine, in detail:

- **The machines** are named, this machine marked, and `init` asks which
  to leave out (`skip`), by label, Enter for none, before anything is
  checked, so a machine left out is never called. When none of them is
  this machine, `init` says so: this machine is then not checked. A hosts file that does not read stops
  `init`, exit 2. With none, `init` says it is written with this machine,
  by its short host name, when the config is: one file, as HOSTS.md says
  every Fleet tool writes it.
- **The dotfiles directory** is where most links found at the top of
  `$HOME`, `~/.config` and `~/.local/bin` lead: a link at `~/<rel>` that
  resolves to `<dir>/<package>/<rel>` is stow's, in `<dir>`. The user
  confirms it or types another, or none. It becomes `[stow]` with
  `packages = "all"`, and `[[repo]]` when it is the top of a git repo. The
  `[[repo]]` rule is written with `local_work = true` and a comment saying
  that `false` leaves uncommitted and unpushed work to fleetlog, so the
  setting is found where it is used.
- **Tool rules**: one per plugin directory, with `path` and, when it holds
  a `VERSION` file, `version_file`; one per link in `~/.local/bin` with
  `command`. A link that resolves into a plugin is that plugin's command,
  and names its rule. Each says, as a comment, where it resolves here.
- **ssh options** are asked once, before the check: options for the calls
  to the checked machines, Enter for none, refused as the config refuses
  them, and used by the check. After the check, unless the options set
  `IdentityAgent`, `init` calls each machine that answered once more with
  `-o IdentityAgent=none` added, a call that runs nothing but `true`, for
  the reason a viewer's `init` does (see Without the agent): the timers
  run under the user manager, whose agent may be locked, ask before each
  use of a key, or be missing. When every one answers, `init` offers to
  keep the option (`[Y/n]`). When some do not, it names them, says their
  calls need the agent and the timers have it only if the user manager
  does, keeps no option, and goes on. That call never stops `init`, and
  without the check it is not made.
- **The check** is the proposed config's checks in one call per machine,
  collectors only: it takes no lock, records no results and applies no
  fix, so nothing is written anywhere before the config is accepted. It
  asks about each stow package stowed (fully or partly) on some machines
  and not stowed, or not in the stow dir, on others, and about each tool
  found on some machines and missing on others; "only" writes
  `only.<package>` or the tool's `machines`. "Shared" promises a finding
  only where the check will give one: with `packages = "all"` each machine
  is judged on its own stow dir, so a machine whose stow dir lacks the
  package is named apart ("not in crate's ~/dotfiles") and gets a finding
  only once its stow dir holds the package and it is not stowed. A machine
  where it cannot tell (unreachable, unknown, or the stow judge past its
  time limit) is named as not known, with why as the results would show
  it, and one with no stow dir in a note; neither counts either way. When
  fewer than two machines are known for the stow check (the stow judge
  past its limit makes it unknown on all of them), a note says the stow
  packages were not asked about and why on each, and `init` goes on. Other drift
  is not asked about; init says how much the first `fleetdoctor check`
  will report.
- **Answers**: Enter takes the default shown (`[Y/n]`, `[y/N]`, `[S/o]`).
  No more input is No to a yes-or-no question, even where Enter is yes, and
  takes the default of any other, so a closed stdin writes nothing. Ctrl-C
  at any question before the config is written ends `init` with nothing
  written, exit 0; at the timers, it is No (see [Questions](#questions)).
  The check, writing and the timers default to no; "shared" is the default
  answer to a difference, as it is the config's.
- **Writing**: the config is a new file, mode 600, written only when it
  loads, never over anything already at its path, not even a link to
  nothing. A new hosts file is written just before it, the same way,
  and only then. A config already there stops `init` before it asks anything;
  `fleetdoctor edit` changes it.
- **The timers** are offered once the config is written, as `fleetdoctor
  timers install`, which then offers lingering itself.

`init` asks first whether this is the main machine or a viewer (`[M/v]`,
the main machine by default). On a viewer it asks which machine in the
hosts file is the main one and checks that it answers. If it does not,
`init` shows the ssh error and lets the user give `ssh_options` and try
again; options that worked are kept in the viewer's config.

On a viewer, in detail:

- **Answering** is checked with the viewer's own call: `fleetdoctor
  --version` at the default `main_command`, with the viewer's options, as every command
  from the viewer. ssh exiting 255, or no answer in 60 seconds (an agent
  waiting for approval), is not answering: the error is shown and the user
  types options to try, each replacing the last and refused as the config
  refuses them, or Enter to stop, exit 2. Anything else that is not
  `fleetdoctor <version>` means Fleet doctor is not installed there: `init`
  says so and stops, exit 2. Either way nothing is written.
- **Without the agent**: once the main machine answers, and unless the
  options already set `IdentityAgent`, `init` asks it again with
  `-o IdentityAgent=none` added. The first call ran in the user's
  terminal, with their agent there and unlocked, while the notification
  timer runs under the user manager, which may have the same agent: a
  locked one would make each call wait, and one that asks before each use
  of a key would ask every 10 minutes. When the second call answers too,
  `init` offers to keep the option (`[Y/n]`). When it does not, the calls
  need the agent: `init` says the timer will use it if the user manager
  has one, keeps no option, and goes on. This call never stops `init`.
- **The main machine** is picked by number from the hosts file's lines,
  leaving out this machine's. With no hosts file, or none but this
  machine's, `init` stops, exit 2, and says to copy the main machine's
  hosts file there first; it writes no hosts file on a viewer, which
  would hold no main machine.
- **This machine** is the hosts file's line for it, and `init` says so
  when there is one: a fix that needs the key runs there without ssh.
- **Writing** is as on the main machine: the config is shown, written only
  when accepted (default no), as a new file, mode 600. It holds `main`,
  plus `ssh_options` when given or kept.
- **The notification timer** is then offered, defaulting to yes:
  notifications are the only way news reaches a viewer by itself.
- This machine never takes the main machine's fixes: one for the main
  machine goes there through ssh, whatever line of the hosts file is this
  machine.

Prompts are plain terminal prompts, so `init` works on machines without
Omarchy or `gum`.

## Interfaces

### Command

| Command | Does |
| --- | --- |
| `fleetdoctor [--all]` | Show the latest results: machines, open findings, unknowns. `--all` also shows findings left on purpose. |
| `fleetdoctor check [machine...]` | Run now, for all or some machines. |
| `fleetdoctor fix <finding-id>... [--use KIND] [--approve]` | Fix those findings, asking as the mode and class require. `--use` picks which of a finding's fixes runs (see Carrying out a fix). `--approve` also records an approval for the fix kind used, on that machine. Exits 0 when every fix it ran is fixed (or it ran none), 1 when one failed, 2 on an error. |
| `fleetdoctor fix --approved` | Apply every open finding covered by an approval, without asking (see Permission modes). Exits as `fix` does. |
| `fleetdoctor leave <finding-id> [--always] [--note TEXT]` | Write a "leave it" rule. |
| `fleetdoctor diff <finding-id>` | Fetch and show what a fix would change. |
| `fleetdoctor news [--mark-shown [KEY...]] [--notify]` | Findings, unknowns and the stale notice not yet shown on this machine, each with a `key` in `--json`, which also carries the config's `notify`. `--mark-shown` records them as shown: those keys only when given, else everything it lists; it lists what it marked, and a key that is not news now is not marked, with a warning. `--notify`, on a viewer only, does what the notification timer does (see Notifications). Exits 0, or 2 on an error; `--notify` as below. |
| `fleetdoctor edit` | Open the config in `$VISUAL` or `$EDITOR`, else the first of `nvim`, `vim`, `nano` and `vi` found (see Config). |
| `fleetdoctor init` | First run, as above. |
| `fleetdoctor timers [install\|remove\|status] [--notify]` | Manage the systemd user timers: the hourly run and the 5-minute retry on the main machine, the notification timer on a viewer (`--notify`, which runs on the viewer itself and needs no lingering; `install --notify` needs a viewer's config). `init` offers this; it can also be run later. `status` is the default, and exits 0 when both timers run and lingering is on, 1 when not, 2 when systemd cannot tell. `install` needs the main machine's config to load; `remove` and `status` need none, so a broken config never keeps the timers in place. |
| `fleetdoctor uninstall` | Remove Fleet doctor from this machine, after asking (see Removing it). On a viewer it acts on the viewer, never on the main machine. |
| `fleetdoctor check --scheduled` / `--unreachable` | What the timers run: the hourly run (applies approved fixes only when `unattended` is on), and the retry of unreachable machines only, which never applies a fix. |
| `--json` | Machine-readable output for any of the above that prints results. Given with any other command, before it or after, it is refused, exit 2, so a script never takes text for JSON. |

On a viewer every command but `init`, `uninstall`, `news --notify` and
`timers --notify` is passed to the main machine over ssh with the same fixed
options as checks, plus the viewer's own `ssh_options`. So `timers` without
`--notify` on a viewer manages the main machine's timers. Commands that ask
(`fix` naming findings, which asks about each, and `edit`) use `ssh -t`
when the viewer has a terminal, so the
question appears in the user's terminal; without one they use `-T`, and a
destructive fix refuses there as it would on the main machine. A `-t` call
adds `-o LogLevel=ERROR`, so ssh's "Connection to <main> closed." does not
follow every answer; its errors still show. The path to
`fleetdoctor` on the main machine is a config setting, `main_command`
(default `~/.local/bin/fleetdoctor`), since `~/.local/bin` is often not on
the `PATH` of a non-interactive ssh shell. It runs there under `nice -n 10`
(rule 3). The command line travels base64 to a fixed `bash -c`, as a
needs-key fix's does, so no login shell there reads its quotes. Output and
exit code come back unchanged. When ssh exits 255 (it cannot reach the
main machine, or lost it), the viewer says so with ssh's error and exits 2;
any other exit code but 0, 1 and 2 means `fleetdoctor` did not run there,
also exit 2. The fix log names the viewer the user asked from.

Exit codes, the same on the main machine and on a viewer:

- **0:** every machine is clean and the results are not stale.
- **1:** drift, unknown, unreachable or stale. The output is complete, and
  `--json` is valid JSON: needing attention is a result, not a failure.
- **2:** an error, such as an unreadable config or results file, or a viewer
  that cannot reach the main machine. Nothing is printed on stdout, and
  whoever called the command must show it as an error, never as clean.

### Questions

Every question Fleet doctor asks (`fix`, `init`, `uninstall`, and the
lingering offer of `timers install`) is asked the same way (rule 2). Only `y`
or `yes` is yes to a `[y/N]` or `[Y/n]` question, and Enter takes the default
shown. The end of input is No, even where Enter is yes. Ctrl-C at a question
is No too, and the command asks nothing more: it says what it did not
change (`nothing fixed`, `Nothing written.`, `Not installed`, `nothing
removed`, `lingering not changed`) and exits as it does for No, with no
traceback.

Ctrl-C anywhere else, while a command works (`init`'s check, `fix`
fetching a diff or running its fixes, `uninstall` removing), stops it with
one line saying it was stopped and what it had done by then, exit 2, with
no traceback: it is not a result. Each call out then ends as at its
deadline. A fix that was running is logged `failed: stopped`, one not
started yet does not start (`failed: stopped before it ran`), and a fix
that ran is `fixed` only when its re-check came back before the Ctrl-C:
the results and the log are written as for a call cut off at its
deadline. A `check` stopped writes no results, as a run stopped by its
time limit. `uninstall` stopped part way says what it removed and what is
still there, and carries on when run again. The terminal, or a viewer's
ssh call, closing (SIGHUP) counts as Ctrl-C. The one exception is a
needs-key fix while its command runs, in
this terminal or a window (see Classes): Ctrl-C there goes to the command,
or does nothing while Fleet doctor waits for a window, so the machine's
lock is never let go while the command may still change it.

### Removing it

`install.sh` adds only the link `~/.local/bin/fleetdoctor`; everything else
in Where things live was added by a command the user ran. `fleetdoctor
uninstall` removes it again, on the machine it runs on, as Fleet's
conventions ask of every tool:

- It lists what Fleet doctor added there: the timers `timers install`
  wrote (the hourly run and the retry on the main machine, the notification
  timer on a viewer), found by their first line as `timers remove` finds
  them; `fleet/doctor` in the config and state folders; the hosts file,
  only when no other Fleet tool's folder is left in `~/.config/fleet/`; and
  `~/.local/bin/fleetdoctor` when it links to this checkout's
  `bin/fleetdoctor`. What is not there is not listed.
- It asks once, `[y/N]`, and only `y` or `yes` removes anything; Ctrl-C
  there is No (see [Questions](#questions)). With no
  terminal to ask on, it refuses, exit 2, and removes nothing; there is no
  flag that answers for the user (rule 2).
- The timers go first, stopped and disabled, so no run starts after; when
  they cannot be, nothing else is removed (exit 1), and running it again
  carries on. It then waits for any run, retry or fix in progress, by
  taking the locks they take, so none writes results again after the state
  folder is gone. It takes them all at once, and none while another is
  held, so nothing in progress waits on it, and holds them while the
  folders and the hosts file go. Only the lock files there are taken, so
  none is made in a folder that stays. The link goes last. A `fleet` folder
  left empty by what it removed goes too.
- A folder or file that is a link, into the dotfiles say, loses only the
  link, never what it points at. One reached through a link, such as a
  `~/.config/fleet` stowed whole from the dotfiles, stays, since it lives in
  that other tree, and the list says where. A unit without the first line
  `timers install` writes, a link to another checkout, and anything else it
  did not write stay, and the list says so.
- It leaves lingering as it is, as `timers remove` does, and says how to
  turn it off if nothing else needs it. It leaves the checkout, for the user
  to delete. On the main machine it says that viewers still name it in
  their configs, and that each removes itself with its own `uninstall`.
- It needs no config, so a config that does not load never keeps Fleet
  doctor in place. It exits 0 when it removed what it listed or the answer
  was No, 1 when something listed could not be removed, naming it, and 2 on
  an error.

### JSON

`--json` output is a contract with whatever displays it (the notification
timer, the bar widget, or a script), so it carries a version and
only grows in backwards-compatible ways within one version:

```json
{
  "schema": 1,
  "generated_at": "2026-10-15T13:00:00Z",
  "stale": false,
  "last_full_run": "2026-10-15T13:00:00Z",
  "machines": [
    {"name": "desktop", "state": "drift", "last_checked": "2026-10-15T13:00:04Z", "error": null}
  ],
  "findings": [
    {
      "id": "stow:desktop:starship",
      "check": "stow",
      "machine": "desktop",
      "machines": ["desktop"],
      "subject": "starship",
      "summary": "starship is stowed here but only xps should have it",
      "state": "open",
      "first_seen": "2026-10-15T12:00:03Z",
      "fingerprint": "sha256:...",
      "fix": {"kind": "stow.unlink", "class": "normal", "approved": false, "description": "remove starship's links"},
      "alternatives": []
    }
  ],
  "unknowns": [
    {"check": "repo:~/dotfiles", "machine": "xps", "reason": "git not installed"}
  ]
}
```

- `last_full_run` is when the last run of every machine started, or null
  when there has been none. It is what "Fleet doctor hasn't run since <time>"
  shows when `stale` is true.
- Every machine in the config is listed. One with no result yet reads
  `unknown`, with `error` "not checked yet".
- `machines` lists the machines a finding concerns: its own machine, or,
  for a finding across machines (`machine` `*`), every machine in the
  groups its summary lists, in that order. A display that groups by
  machine places a finding with it, never by reading the summary.
- `approved` is true when an approval covers the fix's kind on the finding's
  machine and the fix is normal, for the first such fix only: the one a fix
  applied without asking would run (see Carrying out a fix). Destructive and
  needs-key fixes are never approved (see Classes), nor is a `file.copy`
  from a machine other than the main one (see Permission modes).
- `alternatives` lists other fixes for the same finding, shaped like `fix`,
  such as `stow.adopt` beside `stow.replace`. `fix` is the one proposed
  first. It is empty when there is no other fix.

## Fleet tools

Fleet doctor is one of the Fleet tools, which share one list of machines
(see The machine list) and one folder layout, and each works without the
others. Two of them touch what Fleet doctor looks at:

- **Fleetwatch** shows machine health and no git state. It shows nothing of
  Fleet doctor's either: drift is not machine health.
- **fleetlog** shows where work was left in every repo on every machine:
  commits not pushed, uncommitted changes, stashes, and how far behind.
  It reports and judges nothing as drift, and changes no repo.
- **Fleet doctor** judges drift in the setup, against its config. Its repo
  check is about the setup repos (see Which repos), so whether a project
  repo is behind is never judged by two tools. For the dotfiles the two
  overlap on facts: fleetlog lists unpushed or uncommitted work there, as
  Fleet doctor's findings do unless `local_work = false` leaves that to
  fleetlog (see Where work was left). Behind is in both, as fleetlog's fact
  and Fleet doctor's finding with a fix. They read the same facts, so they
  can differ only in when they last looked.

Fleet doctor stays a tool of its own, used through `fleetdoctor` and
notifications. Merging it into fleetlog is under Rejected.

### The bar widget

On Omarchy, a viewer can also show the results in the bar, with a widget
that lives in its own repo, `fleetdoctor-omarchy`, as cronward's does. It
is the one thing besides `fleetdoctor` and the notifications that displays
Fleet doctor's results, and it is a display only:

- It reads `fleetdoctor --json` and nothing else: not the results files,
  not the far side. On a viewer that call reaches the main machine as any
  viewer call does. It decides nothing, so what the JSON does not say, it
  does not show.
- It never shows clean without knowing (rule 1). The icon reads clean only
  when the JSON does: no open finding, no unknown, every machine checked
  and reached, and `stale` false. Unknowns, an unreachable machine, stale
  results, and a call that fails or whose answer does not read each show as
  a state of their own, never as clean.
- It fixes nothing itself (rule 2). A fix opens a terminal running
  `fleetdoctor fix <id>`, where the questions, the needs-key windows and
  Ctrl-C work as they do at the command line.
- It marks nothing shown. Notifications, and what counts as news, stay the
  timer's (see Notifications).
- By itself it asks the main machine at most every 10 minutes, and again
  when its popup opens, but never within 30 seconds of its last ask and
  never while one runs, so opening the popup over and over cannot spend
  the limit. Each ask is a new ssh connection under `ufw limit`, which the
  notification timer shares, and results change once an hour.
- It shows text from checked machines as text (see Security).
- It needs nothing of Fleet doctor beyond its JSON. What it needs that the
  JSON lacks is a Fleet doctor ticket, added within `schema` 1's rules.

Fleet doctor works the same with the widget installed or not, and this
repo holds no part of it.

## Notifications

Findings reach the user through a desktop notification once per new
finding on each viewer, as `notify` says. Fleet doctor shows no badge of
its own: the bar widget (see The bar widget) shows the results, and a
script that wants news reads `fleetdoctor news --json`.

- The machine the user is sitting at asks the main machine for news. The main
  machine never pushes into another machine's desktop session: it cannot know
  where the user is, notifications would pile up on machines nobody is at,
  and raising one in another machine's session over ssh is fragile and close
  to breaking rule 3.
- A viewer that should show notifications runs a small user timer (every
  10 minutes). It is opt-in, offered by `init`, and only for machines the
  user sits at. Each time, it asks the main machine for the
  news without marking it (`fleetdoctor news --json`), raises the
  notifications with `notify-send`, and only once they went out marks
  exactly those items shown (`fleetdoctor news --mark-shown <key>...`), so
  news is never marked shown on a desktop where nothing appeared: a locked
  or logged-out session, or no notification daemon. A second call, made
  only when there is news.
- The timer takes `notify` from the main machine's answer. `auto`,
  `notification` and `both` are notifications on every viewer with the
  timer. `badge` raises no notification and marks nothing, so no news
  reaches a viewer by itself; it leaves the results to the bar widget and
  the news to a script reading `news --json`.
- When the timer cannot reach the main machine, it says so in one
  notification, "Fleet doctor: cannot reach <main>", once per outage. While
  the main machine is off nothing is checked anywhere, which the user must
  hear about (rule 1). The same holds when the main machine answers without
  news: an error there (a config that does not load, a `shown.json` that
  does not read, no `fleetdoctor` at `main_command`), no answer in time, or
  an answer that does not read. A broken config stops the hourly run too,
  and a timer that only exits 2 into the journal reads as "no news". It
  says so once, "Fleet doctor: no news from <main>", with the error. The
  viewer keeps a note of what it has said (`no-news-said`): the other of
  the two is said once too, and the note goes when news reads again.
- When the viewer itself is offline, the timer says nothing and tries again
  at its next run: a timer that passed in sleep runs at once on a resume,
  before the network is back, and the main machine is not what went away.
  Offline is ssh failing with "Network is unreachable" or "Temporary failure
  in name resolution". The note stays as it was, and `fleetdoctor` itself
  still says it cannot reach the main machine, exit 2.
- A resume can also leave the network up but the route to the main machine
  not yet there, as over Tailscale, and ssh then fails as it does when the
  main machine is off ("Connection timed out"), so ssh's words cannot tell
  the two apart. "Cannot reach" is therefore said only once the main
  machine has not answered through 5 minutes of the viewer being awake,
  with no sleep or reboot in between. The first run that cannot reach it
  notes when the outage began and says nothing yet; a later run that still
  cannot reach it, 5 minutes on, says so. A sleep or a reboot since that
  first run makes the next failing run the first again. Where the
  viewer's clocks cannot be read, it says so at once, as before the wait:
  held back for as long as they cannot be read, the notice could be held
  back for good (rule 1). A run that gets news ends the outage. An offline run, or one where the main
  machine answers without news, leaves the start as it was. A
  main machine that is off is then heard about at the second run after it
  went, about 10 minutes on; a lid open no longer raises the notice while
  the network comes back. Every notice that goes out leaves a `notified:`
  line in the journal, as news does, and a run that holds one back says
  so there.
- The main machine records what has been shown in `shown.json`, for each
  viewer by its host name, keyed by finding id and fingerprint, so a finding
  goes out once on each viewer, and a finding that changes is news again.
  Each viewer hears it because a notification lasts seconds and the user may
  be at either: shown once overall, it went to whichever viewer asked first,
  and a machine nobody sat at took it for good. A viewer that was off gets
  what is still current when it next asks. To hear news on fewer machines,
  leave the timer off them; there is no setting for it.
- New unknowns and the stale notice are news too: going quiet is a result
  the user must hear about (rule 1).
- In detail, each item has a key, which is what `shown.json` records: an
  open or failed finding is `finding <fingerprint> <id>`; an unknown is
  `unknown <machine> <check>`, whatever its reason says this time; the stale
  notice is `stale <last_full_run>` (or `stale never`), so it is news once
  each time the results go stale. "not checked yet" is not news: no run has
  had its say, and when none comes the stale notice is. Left and fixed
  findings are not news. Each time news is read, keys of things no longer
  current leave every viewer's record in `shown.json`, so a finding or an
  unknown that goes away and comes back is news again on each, once a read
  saw it gone. A checked machine that is unreachable is not news itself: it
  keeps its findings, and nothing reads clean.
- The timer runs `fleetdoctor news --notify` at 3 minutes past and every 10
  minutes after, so the hourly run's news goes out within minutes. It
  raises one notification per item, or one for all of them when there are
  more than three, with markup in the text escaped, since the far side's
  text reaches it. It exits 0 when everything went out, 1 when the main
  machine could not be reached or something did not go out
  (`SuccessExitStatus=1`, as the main machine's timers), and 2 when the
  main machine gave no news, as above, raising none of it. `news --notify`
  and `timers install --notify` are refused on the main machine.

## Stack and repository

- **Language:** Python 3.11 or newer, standard library only, on the main machine
  and viewers (`tomllib` needs 3.11). An older one is an error, exit 2 with
  one line on stderr, never exit 1, which would read as drift; on the main
  machine that means the `python3` of a non-interactive ssh shell too, which
  is what a viewer's commands run under. Plain bash on checked machines. This is
  the familiar choice and also the right one: the pattern was built for this
  job in Fleetwatch. Its cost is that bash checks fail silently easily, which
  is why the check contract above makes "unknown" the framework's job.
- **Repository:** its own repo under the Frestina GitHub account, MIT, with an
  `install.sh` that links `fleetdoctor` into `~/.local/bin`, as fleetdrop does.
- **Tests:** judges are tested with recorded collector output. Collectors are
  tested by running them locally (`bash -s`) against throwaway `$HOME`
  fixtures built in a temp directory: stow trees, git repos with remotes,
  dangling links. No test needs ssh or a second machine. `./tests/run`
  fails when a test is skipped or shellcheck is missing, unless it is run
  with `--allow-skips`, so "all passed" means every test ran. Bash kept in
  Python strings (`key.py`'s, the tests' fake systemd scripts) gets the same
  `bash -n` and shellcheck from a test, which finds every place in
  `fleetdoctor/` that runs bash and fails until each is listed with the bash
  it runs. A test of how much memory a call takes runs it in a Python of
  its own, whose high-water mark no earlier test has raised. CI runs it
  on every push, on Python 3.11, the oldest supported, and on the newest,
  with shellcheck and every login shell the tests read installed.
- **Fixtures and examples** use fictional machine names, users and
  documentation addresses (192.0.2.0/24), never real ones.

## Security

- Far-side output is untrusted input: it only ever supplies facts. Machine
  identity, ssh targets and fix templates come from the main machine.
- Paths from the far side are validated before they reach a fix and are passed
  quoted, never interpolated into a script.
- The config contains code that runs on every machine, so it must be owned by
  the user and not writable by group or others.
- Nothing runs as root, and no fix uses sudo.
- Text from checked machines is shown as plain text: notifications escape
  markup, and anything that displays the JSON must render it as text. In
  the terminal, control characters are escaped wherever such text is
  printed, error messages included, and so are Unicode's bidi and other
  format characters, which can reorder or hide what is shown. Far-side
  error text (a collector's or read's stderr, ssh's error line) is escaped
  once where it comes in, so the results and the JSON hold it escaped too.
- A checked machine's file reaches another machine only when the user saw
  it, or when it comes from the main machine (see Permission modes).
- A checked machine's stow ignore lists are regular expressions Fleet
  doctor runs. Each check's judge has a time limit of 30 seconds in a run,
  a fix's re-check, `diff` and `init`; one that passes it is stopped, and
  every machine it would have judged is unknown for that check, "judging
  took over 30s", never clean. So an ignore list built to take hours to
  match costs that one check, and the others still report. The run's own
  time limit (see When it runs) stays behind it. A judge's child keeps
  none of the run's open files but the pipe its answer goes back on, so
  the run's locks go with the run, and it ends itself a few seconds after
  its limit: a run killed while a child judges does not hold up the runs
  after it, and leaves nothing working on for long.

## Acceptance scenarios

Each of these must hold, and each should have a test.

1. The dotfiles repo on desktop is two commits behind xps: reported on
   desktop, naming xps as ahead. The pull waits for the user.
2. A stow package was removed from the dotfiles and desktop still has its
   links: each stale link is reported, and `stow.remove-stale-link` removes
   them.
3. A tool comes from the wrong place, in each of three ways: its command link
   in `~/.local/bin` points into an old checkout on one machine; its plugin
   directory is linked to an old dev path; a process of it is running from an
   old copy. Each is reported with both paths and no fix.
4. The fleetdrop hosts file is missing on one machine and a plain copy on
   another: the first is reported as not stowed, the second as a plain file
   where a link should be, whose fix is destructive and shows the diff first.
5. starship stowed only on xps, with `only.starship = ["xps"]` or a "leave it"
   rule: not reported. With an `as-is` rule, a change to starship's links on
   that machine is reported again.
6. A check that times out, exits non-zero or prints nothing reads unknown and
   the machine never reads clean.
7. A machine that is off reads "unreachable, last checked <time>". When it
   comes back, it is checked within 5 minutes.
8. With the main machine off, every viewer says it cannot reach the main
   machine, naming it, as an error and never as clean. When it answers again
   after three hours off, every viewer shows "Fleet doctor hasn't run since
   <time>" until its next full run.
9. With default settings, the hourly run changes nothing on any machine.
10. In auto mode with unattended fixes on, a destructive fix still asks, and a
    needs-key fix still waits.
11. A live ssh session into desktop with a forwarded agent still works after an
    hourly run: the agent socket was not repointed.
12. Approving a fix from xps runs it from the main machine, re-checks, and
    shows `fixed` only if the re-check is clean.

## Rejected

- **Becoming a config manager** (chezmoi, Ansible, Nix home-manager). They own
  the desired state and build machines from it. Fleet doctor would compete
  with mature tools and lose; it watches whatever setup the user already has.
- **Each machine checking itself.** No ssh limits, but every machine would need
  the config, and keeping that file identical everywhere is the drift the tool
  exists to catch.
- **Event triggers** (re-check when a file the config cares about changes).
  Seeing an event on another machine needs a watcher on every machine, a
  partial copy of the config on each, and a connection back to a main machine
  that may be asleep. Hourly runs plus check-on-return catch the same drift
  within an hour.
- **Changing the user's ssh config or firewall** to get around connection
  limits.
- **Approval per instance.** The user would end up approving nearly every
  finding once.
- **A separate mute list for "leave it".** Intent would live in two places.
- **Rewriting the config to record "leave it" as a domain rule.** The standard
  library cannot write TOML back with the user's comments intact; appending a
  table keeps the user's text untouched.
- **Two tools judging git ahead/behind.** Two verdicts on the same fact break
  trust in both. Fleetwatch once showed each machine's counts beside Fleet
  doctor's verdict; it now shows no git state, and project repos are
  fleetlog's (see Fleet tools).
- **The main machine notifying every machine.** See Notifications.
- **Reading `~/.ssh/config` directly as the machine list.** See The machine
  list.
- **Fetching git remotes on every check by default.** A fetch can need the
  user's key, which an unattended run does not have.
- **Fixing plugin versions or restarting processes.** Updating is installing,
  which is outside the line, and restarting breaks rule 3.
- **Depending on `gum` for prompts.** Fleet doctor is for machines without
  Omarchy too.
- **Looking for dangling links in every `PATH` directory in `$HOME`.** The
  `PATH` of a non-interactive ssh call is not the login shell's, so which
  directories counted would depend on how the check was called.
  `~/.local/bin` is where commands are linked; another directory can be
  added when someone's layout needs it.
- **Reporting links that still work but point into `/tmp`.** Where a link
  may point is the user's policy, not a fact of drift. Once its target is
  gone, the dangling-commands check reports it at the next run.
- **Merging into fleetlog** (`fleetlog drift`, `fleetlog fix`, findings in
  its panel). It would triple fleetlog, end its rule that it never changes
  a repo, and needs a panel design, and two weeks of use did not ask for
  it: the drift Fleet doctor found first came from its own checks, while
  the repo findings that repeated fleetlog became a setting (see Where work
  was left). It can be looked at again if that changes.
- **Dropping the uncommitted and unpushed findings outright.** A user
  without fleetlog would lose them, and Fleet doctor works without the other
  tools. A setting that defaults to on changes nothing until it is turned
  off.
