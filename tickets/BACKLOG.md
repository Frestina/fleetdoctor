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

- **The time of the last full run in `--json`.** Schema 1 has `stale` but
  not when the last full run was, so Fleetwatch cannot say "hasn't run since
  <time>" (scenario 8) from the JSON alone. A `last_full_run` field would be
  a backwards-compatible addition to schema 1. Needs a spec decision before
  022.
- **`-o` spellings of the options that stop the remote command.** 003
  refuses `-N`, `-n`, `-f`, `-G`, `-V`, `-W`, `-s`, `-O` and `-Q`, but
  `-o SessionType=none`, `-o StdinNull=yes`, `-o ForkAfterAuthentication=yes`
  and `-o RemoteCommand=...` in `ssh_options` do the same. Every check would
  then read unknown, "cut off": safe under rule 1, but it points the user
  the wrong way. A few lines next to the ForwardAgent check in
  `config._ssh_options`.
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
