# Working in this repo

Fleet doctor finds drift between Linux machines and offers fixes the user
approves. [SPEC.md](SPEC.md) is the source of truth: read the sections a ticket
links before changing anything, and change the spec in the same commit when a
decision changes.

## Picking up work

1. Open [tickets/README.md](tickets/README.md). Status lives only in its table.
2. Take the lowest-numbered ticket marked `todo` whose dependencies are all
   `done`, unless the user names one.
3. Set it to `in progress` in the table, read the ticket and the spec sections
   it links, and do only what its scope says.
4. A ticket is done when every box under "Done when" is ticked and `./tests/run`
   passes. Tick the boxes in the ticket file and set the table to `done`.
5. Commit with the ticket number first: `006: stow links check`.

Something the ticket did not foresee goes to [tickets/BACKLOG.md](tickets/BACKLOG.md)
or becomes a new ticket, not into the current one.

## Rules that are never traded away

From the spec's [What must never happen](SPEC.md#what-must-never-happen):

1. Never report "clean" without knowing. Errors, timeouts, cut-off output and
   empty output are "unknown".
2. Never change anything the user did not approve.
3. Never disturb what the user is running: no agent forwarding, no process
   restarts or signals, `nice` on the far side.

## Conventions

- Python 3.11+, standard library only. Plain bash on checked machines.
- `bin/fleetdoctor` decides; anything that displays (Fleetwatch) only shows its
  `--json`.
- Far-side output is untrusted facts. Never paste it into a shell command;
  validate paths and pass them as quoted variables.
- One ssh call per machine per run, fixes included.
- Tests need no ssh and no second machine: use the fake `ssh` shim and
  throwaway `$HOME` fixtures from ticket 003.
- Code, fixtures, examples and user docs use fictional machine names, users
  and documentation addresses (192.0.2.0/24). The spec's xps, desktop and
  old-laptop are the motivating case, not test data. Never commit real
  addresses, usernames or home paths.
- Docs: sentence case headings, straight quotes, no em dashes, no emoji.
