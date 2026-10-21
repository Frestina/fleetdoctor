# Backlog

Things deliberately not in the tickets yet. Each line says why it waits. To
take one on, turn it into a numbered ticket and add it to the table in
[README.md](README.md).

Paths already ruled out are not here; they are under
[Rejected](../SPEC.md#rejected) in the spec, with the reasons.

## Open question

- **How the drift badge looks in Fleetwatch's bar** next to the health count.
  Blocks 022. To be settled in the omarchy-fleetwatch repo when 022 starts.

## Later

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
- **Content in the fingerprint of a plain file in the way of a stow link.**
  The stow check's facts for it are the path, its kind and the packages, not
  its sha256, so an `as-is` "leave it" on a plain copy does not notice the
  copy's content changing, and 008 leaves paths stow owns to the stow check.
  Collecting the hash is cheap; decide with 012.
- **Content in the fingerprint of uncommitted changes.** The repo check's
  facts for them are file names and status letters, so an `as-is` "leave
  it" on a dirty repo does not notice a changed file changing again. A hash
  of `git diff HEAD` is cheap; decide with 012, with the stow one above.
- **Which machines share an upstream.** The repo check compares machines
  whose branches follow the same upstream branch by name (`refs/heads/main`),
  not by remote URL, so an ssh clone and an https clone of one repo are
  still compared. A clone following a fork's branch of the same name could
  read as behind the original's. Ancestry in the main machine's copy is
  still required, so unrelated repos never compare. Revisit if it misleads.
- **A flaky stow test.**
  `test_stow.StowedTest.test_paths_asked_one_by_one_give_the_same_answers`
  failed once in five full `./tests/run` runs during 009's follow-ups,
  finding nothing where it expects four findings, and passes on its own.
  It sends every `readlink` through a bash wrapper, so a per-check timeout
  under load is the likely cause; not verified. Look at the machines'
  unknown reasons when it fails next.
- **Backups before destructive fixes.** Copy a file to
  `~/.local/state/fleetdoctor/backup/` on its machine before deleting or
  overwriting it. Not in the spec; worth deciding once destructive fixes
  exist (014).
- **An uninstall command**, like `fleetwatch --uninstall`. 023 documents
  removal by hand for now.
- **Reading results through Fleetwatch's existing ssh call** to the main
  machine, saving the viewer one connection per refresh. Only worth it if
  connections become a problem.
- **Severities on findings.** Out of scope for the first version; all drift is
  reported equally.
- **macOS and other non-Linux machines.** Out of scope for the first version.
- **A web UI.** Out of scope for the first version.
- **Fixes for tool versions.** Out of the spec's line: updating is
  installing.
- **A Fleetwatch hosts line with no ssh target.** Fleetwatch refuses the
  whole file over it, but 010 reads it as a line matched by its label, so the
  file can read clean while Fleetwatch shows nothing. A finding of its own
  ("Fleetwatch cannot read this file") would say it plainly.
- **Two Fleetwatch hosts lines for one machine.** 010 reports a machine
  missing or a line extra, not one watched twice. Harmless beyond a doubled
  row in Fleetwatch, so it waits for someone to hit it.
