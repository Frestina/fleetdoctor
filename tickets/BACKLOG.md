# Backlog

Things deliberately not in the tickets yet. Each line says why it waits. To
take one on, turn it into a numbered ticket and add it to the table in
[README.md](README.md).

Paths already ruled out are not here; they are under
[Rejected](../SPEC.md#rejected) in the spec, with the reasons.

## Later

- **The ssh agent under the timers.** A systemd user service sees the
  user manager's environment, not the login session's. Either way can go
  wrong. Without `SSH_AUTH_SOCK` there, a key that needs an agent makes
  every timer run read each machine as unreachable ("Permission denied"):
  safe under rule 1, but useless. Since 019 the notification timer on a
  viewer has the same problem with its call to the main machine, and there
  it shows: one "cannot reach <main>" that is not true, then no news at
  all. With `SSH_AUTH_SOCK` there, which a file in
  `~/.config/environment.d/` sets for the user manager (the author's
  dotfiles do, for Bitwarden's agent), the timers use the agent: one that
  asks before each use of a key asks every 10 minutes, and a locked one
  makes each call wait, unless `ssh_options` keep the agent out. 035 has a
  viewer's `init` offer that option when the main machine answers without
  the agent, and corrects the README; the main machine's `init` is the
  line on `ssh_options` below. Found in 017; the second case seen on a new
  viewer after 034.
- **`-o` spellings of the options that stop the remote command.** 003
  refuses `-N`, `-n`, `-f`, `-G`, `-V`, `-W`, `-s`, `-O` and `-Q`, but
  `-o SessionType=none`, `-o StdinNull=yes`, `-o ForkAfterAuthentication=yes`
  and `-o RemoteCommand=...` in `ssh_options` do the same. Every check would
  then read unknown, "cut off": safe under rule 1, but it points the user
  the wrong way. A few lines next to the ForwardAgent check in
  `config._ssh_options`.
- **Reading `.stowrc`.** The stow check assumes stow's defaults with `$HOME`
  as the target: it does not read `--dotfiles` (`dot-` names), `--ignore` or
  another `--target` from a `.stowrc`. Worth doing when someone's layout
  needs it; until then such a layout reads as drift, never as clean.
- **A stow package linked to `$HOME` or a directory above it.** Where a
  package link points counts as part of the stow dir, so such a package
  makes all of `$HOME` stow's: stale links go unreported and a plain file in
  the way reads as another package's file. A package linked to a broad
  directory such as `~/Projects` makes any broken link into it a stale stow
  link. The guard: a package link resolving to `$HOME` or above makes the
  machine unknown. No real layout does this, so it waits.
- **A link to a stow link reads as stowed.** The check follows links, so
  `~/a -> ~/b -> <stow dir>/pkg/a` leads to the package's entry and counts,
  though stow would not call `~/a` its own and `stow.unlink` leaves it. Asking
  for stow's own link alone would cost a call per linked file, where a
  plain entry now costs none. No real layout does this, so it waits. Found
  in 026.
- **Two more link shapes the stow check reads loosely.** A package's link to
  another package's file (`q/.x -> ../p/.x`) makes a path stowed from `p`
  read as linked for both, as it did before 026. A hand-made link with a
  trailing slash to a package entry that is a link
  (`~/d -> <stow dir>/pkg/d/`) skips that entry in `fd_chain` and reads as a
  link in the way: drift, never clean. stow writes neither. Found in 026.
- **Three link shapes where `stow.link` still fails.** The spec's rule goes by
  whether an absolute link is linked yet, and stow is stricter. It refuses a
  package whose absolute link has its own hand-made link in `$HOME`, not a
  fold, and the check reads that file as linked. It refuses a package going
  into another package's fold that holds an absolute link, since unfolding
  has to link it. It also refuses a package whose hand-made fold is itself
  an absolute link ("existing target is not owned by stow"), and the check
  reads that fold as stowed. Each time the fix fails with stow's reason and
  changes nothing. stow writes none of these. Found in 027.
- **Which machines share an upstream.** The repo check compares machines
  whose branches follow the same upstream branch by name (`refs/heads/main`),
  not by remote URL, so an ssh clone and an https clone of one repo are
  still compared. A clone following a fork's branch of the same name could
  read as behind the original's. Ancestry in the main machine's copy or a
  machine's list of recent commits is still required, so unrelated repos
  never compare. Revisit if it misleads.
- **Unreadable facts in the file and tool checks.** A machine whose facts do
  not read drops out of the comparison, so the others are compared only
  among themselves and can read clean. 030 closes this for the repo check,
  where requiring `recent` made it reachable. The file and tool judges have
  the same gap, and only a far side printing malformed facts, or a future
  change to their facts, reaches it. Found in 030.
- **A pull towards a reference machine's unpushed commits.** With
  `reference = "<machine>"`, the others are compared with that machine's
  HEAD, unpushed commits included, and offered `git.pull-ff`, which cannot
  bring them: the pull fetches nothing new and reads `failed`. With
  `local_work = true` the reference's own "unpushed" finding says why; with
  `false` it reads clean and nothing does. Offering the pull only for what
  the reference has pushed would do. `init` proposes `"upstream"`, so it
  waits for someone to use a reference machine. Found in 033.
- **A behind count that changes when the clone catches up.** A list counts a
  merge as one, the main machine's clone counts every commit it brings. The
  same drift then gets a new fingerprint once the clone fetches: an as-is
  rule re-reports it, and it is news once more. Only with merges, so it
  waits. Found in 030.
- **Backups before destructive fixes.** Copy a file to
  `~/.local/state/fleet/doctor/backup/` on its machine before deleting or
  overwriting it. Not in the spec. Since 014, `stow.replace` already moves
  what it deletes aside before stow links, so keeping it would be a rename
  in place of the `rm -rf`; `file.copy` over a file would need a copy.
- **A directory in stow's way is guarded by its listing, not its
  contents.** What `stow.replace` checks before deleting a directory is
  the kind, size, modification time and path of everything in it, so an
  edit that keeps a file's size and time goes unnoticed. Hashing every
  file would close it at the cost of reading the whole directory twice.
  Found in 014.
- **What a pull would bring from another machine.** The diff of
  `git.pull-ff` lists the commits in the machine's last fetch of its
  upstream. Behind another machine with nothing new in that fetch, it says
  the pull fetches first, without listing the commits; the main machine's
  clone could list them. Worth it with 015. Found in 014.
- **Several needs-key fixes on one machine in one `ssh -t`.** Each is its
  own connection, since its exit code counts towards `fixed`, so six of them
  within 30 seconds would meet `ufw limit`. Each also waits for the user's
  key, so it is unlikely; one call would need the exit codes to come back
  past the terminal. Found in 015.
- **"Connection to <main> closed." after a viewer's `ssh -t` call.** ssh
  prints it at the end of every session with a terminal (`fix`, `edit`
  from a viewer). Harmless; `-o LogLevel=ERROR` on that call would hide it,
  at the cost of differing from the check call's options. Found in 018.
- **`file.copy` of files over 64 KiB.** The bytes travel base64 in the
  fix's `bash -c` argument, so 013 refuses a larger file with a message.
  Sending them on the call's stdin, outside the framed fix, would lift the
  limit, and would keep the bytes out of the far side's process list,
  where other users on that machine can read a `bash -c` argument for as
  long as the fix runs. Config files are rarely that large, and the
  author's machines are single-user. Found in 013.
- **`--json` for `fleetdoctor fix`.** It prints one line per outcome; the
  results, `--json` included, show `fixed` and `failed` afterwards. Worth it
  if a script wants the outcomes themselves; until then 045 refuses
  `--json` with it. Found in 013.
- **Notifications on the main machine itself.** The notification timer and
  `news --notify` run only on a viewer, as 019's scope says. A user who sits
  at the main machine, too, gets no notifications there. Running the news
  in the same process would do; worth it when someone's main machine is a
  desktop they use. Found in 019.
- **Two viewers with one host name.** `shown.json` tells viewers apart by the
  name in `--from-viewer`, which is `socket.gethostname()`. Two viewers with
  the same host name share one record, so an item goes out on whichever asks
  first and never on the other, with nothing saying so. The hosts file's
  label would tell them apart, but only for a viewer listed there. Found in
  031.
- **An unreachable checked machine as news.** 019 makes unknowns and the
  stale notice news, but not a checked machine that stops answering. A
  laptop that sleeps would then raise one at every wake, often about the
  machine the user is at, before the retry checks it again. Revisit if
  drift on a machine that is off goes unnoticed. Found in 019.
- **Severities on findings.** Out of scope for the first version; all drift is
  reported equally.
- **macOS and other non-Linux machines.** Out of scope for the first version.
- **A web UI.** Out of scope for the first version.
- **Fixes for tool versions.** Out of the spec's line: updating is
  installing.
- **"Leave it" rules whose finding is gone.** A rule stays in the config
  after its finding is fixed or its machine removed, and nothing says so.
  Harmless (a finding that comes back is left again, which an `as-is` rule
  only does when it is exactly the same), but the config fills with dead
  rules. A line under `fleetdoctor --all` listing rules that cover nothing
  would do. Found in 012.
- **Clean filters run while checking.** `git status`, and since 012 the
  `git diff-index` that hashes uncommitted changes, run a repo's configured
  `filter.<driver>.clean` (git-lfs, git-crypt) on files whose stat changed.
  They write nothing to the repo's index, but they are the user's programs
  running on every hourly call. `-c filter.<driver>.clean=` per driver could
  turn them off; it would also change what the hash covers. A repo with
  `local_work = false` (033) has no use for the hash or the file names, so
  its collector could skip them. Found in 012.
- **init on the main machine and `ssh_options`, and `skip`.** It never
  asks for `ssh_options`, so its one-off check calls every machine without
  them: a machine reached only with extra options (`-o IdentityAgent=none`)
  reads unreachable and is not asked about, and an agent that waits for
  approval stalls each call (a locked password manager, about 45 seconds a
  call in 023's live run). It also checks every machine in the hosts file
  before `skip` can leave any out. A question for each, before the check,
  as the viewer's init already asks for options. 023 declined the check and
  added both by hand. Found in 020 and 023.
- **init on a viewer asks no `main_command`.** It checks the main machine
  at the default `~/.local/bin/fleetdoctor`, so a main machine with Fleet
  doctor elsewhere reads as not installed, and the user writes the viewer's
  config by hand. Asking for the path when nothing answers there would do.
  Found in 021.
- **init proposes no `process`.** Tool rules from init match no running
  process, so a plugin still running from an old place is not caught until
  the user adds `process` by hand. Which name a plugin runs as is not
  something init can tell from its directory. Found in 020.
- **"said so already" when it was not said.** When the notification timer
  cannot reach the main machine and `notify-send` fails, `notify.run`
  prints "cannot reach <main>, said so already" to the journal, though
  nothing went out and no note was written. What it does is right (it says
  it next time); only the message misleads. `_say_once` returns False for
  both cases. Found in 023's rehearsal.
- **A dangling link whose name is not UTF-8.** collect.py reads a call's
  output as UTF-8 with replacement, so such a name is reported with U+FFFD
  in it, and `bin.remove-dangling-link` then looks for the name with
  U+FFFD: usually not there, so it changes nothing and reads `failed`, and
  the link can only be removed by hand. A dangling link really named so
  would share the finding's id, and the fix would remove that one, which
  is dangling too. The stow check's stale links have the same limit.
  Found in 032.
- **A run between its locks, as uninstall takes them.** `uninstall` waits
  for the locks a run, retry or fix takes, but a run holds no lock between
  its machines' calls and its write of the results, nor a fix while it
  writes its log after. One caught in that moment writes after the state
  folder is gone, and every writer makes the folder again. A lock held for
  a whole run or fix, shared, which `uninstall` takes exclusively, would
  close it. Found in 034.
- **A notification timer run during uninstall on a viewer.** `news
  --notify` takes no lock, so one already running when `uninstall` stops
  the timer can write `no-news-said` again after the state folder is gone.
  Found in 034.
- **Stow collector failures that say nothing.** Where a `readlink` fails
  in `checks/stow/collect.sh`, the collector exits 1 without a word, since
  GNU `readlink` is silent without `-v`. The machine reads unknown, which
  is safe under rule 1, but the reason is only "exit 1", so neither the user
  nor a test can tell which path failed. A line on stderr at each `|| exit
  1` would say. Found in 036, where it hid the cause.
- **Before publishing.** Both repos are private, so the README's clone URL,
  its Fleet link and the HOSTS.md link (also in every hosts file `init`
  writes) are 404 for anyone else. 047 describes the hosts format in the
  README, so only making the repos public is left, which is the user's
  call. Found in the audit of 2026-11-13.
- **A late window's stray error line.** When a needs-key window starts
  after Fleet doctor stopped waiting and its directory is gone, bash prints
  "No such file or directory" above "Fleet doctor stopped waiting for this
  window; nothing was run.": in `_WINDOW`, `2>/dev/null` comes after the
  redirection that fails. Putting it first hides the line. Found in 043.
- **Ctrl-C on a viewer during a `-T` call.** A command that asks nothing
  (`check`, `fix --approved`, `fleetdoctor` itself) goes to the main
  machine with `ssh -T`, so Ctrl-C on the viewer ends only the viewer's
  ssh (exit 2, "the call to the main machine ... was stopped (SIGINT)").
  With no pty there, sshd sends the command nothing, and it runs to its
  end: its results and fix log are still written, but nobody reads its
  "stopped". Only `ssh -t` calls (fix naming findings, edit, from a
  terminal) pass the Ctrl-C on, or a SIGHUP when the call closes. Found in
  044; waits until someone wants a `check` from a viewer cut short there.
- **An approval of `file.copy` already there, for a copy from elsewhere.**
  `fix --approve` on a copy whose source is not the main machine, where
  `file.copy` is approved on that machine already, says "file.copy is
  approved on <m> already; nothing written", and not that the approval
  does not cover this copy. Only the line for a new approval says so since
  045. Found in 045.
- **Room left in a `file.copy` call.** Every far-side script carries all of
  `sh/helpers.sh`, and the worst `file.copy` fix (64 KiB to copy, as
  base64) was 99449 of the 100000 bytes `collect.prepared` allows before
  046. Since 046 the helpers go without their comments, which leaves about
  2.3 KB; the next helpers of any size use it up, and the file-copy tests
  are then the first to say so. Then: send each script only the helpers it
  calls, or raise the cap toward Linux's 128 KiB per argument. Found in 046.
- **One machine's slow ignore list costs the stow check everywhere.** The
  stow judge judges every machine in one call, so when one machine's
  ignore list passes the 30s limit, stow is unknown on every machine, not
  that one only. Safe under rule 1, and the other checks still report.
  Stow judges each machine on its own stow dir, so judging it per machine
  would keep the cost to that machine; so would the file check, which
  reads the same ignore lists. Found in 048.
- **A long judging holds the results lock past another run's wait.** A run
  judges with the results lock held, and since 048 that is at most 30s for
  each batch of as many checks as there are CPUs: a minute or more where
  ignore lists make the stow and many file checks slow. A run waiting for
  the lock waits only the 60s call deadline, then stops with nothing
  written ("another run is still writing the results"). Safe; worth
  judging outside the lock if it is ever seen. Found in 048.
- **init says nothing about a judge that could not tell.** Where the stow
  judge in `init` is unknown (since 048, also past its time limit), the
  stow packages are not asked about and no note says why. Found in 048.
- **A judging child outliving its run.** A judge's forked child (048)
  inherits every descriptor the run has open, the results lock and any
  machine lock among them. If the run itself is killed while a child judges
  a slow ignore list (`kill -9`, or SIGTERM, whose default skips the
  cleanup that kills the children), the child holds those locks for as
  long as the regex takes, and every later run waits 60 seconds and stops,
  exit 2: safe, but checking stops. systemd's time limit kills the whole
  unit, children included, so only a run started by hand meets it. Closing
  every descriptor but its pipe at the top of the child would let the
  locks go with the run. Found in 048's review.
- **Fake scripts written inside test bodies are not shellchecked.** 049's
  test checks each bash module constant in the tests (the fake systemctl,
  loginctl, notify-send and tool scripts), but the fake ssh, terminals and
  tools that tests write inline, as f-strings with paths filled in (in
  `test_key.py`, `test_viewer.py`, `test_init.py` and others), get no
  shellcheck. They are a few lines each and only stand in for tools, so
  the risk is small. Found in 049.
- **Two more small copies in the Python.** `show._CONTROL` is the same
  pattern as `checks.CONTROL`, and `repo/__init__.py` and `repo/judge.py`
  each define the same `_COUNT`. Neither was in the audit, so 050 left
  them; each is a one-line move. Also `fix._calls` keeps its own lock plus
  collect, since a needs-key machine's lock may be held already there, and
  `repo.fix` keeps its "not a git fix" guard, which `_ACTIONS[fix.kind]`
  right after it leans on. Found in 050.
