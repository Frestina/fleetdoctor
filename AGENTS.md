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
6. Hand it to the reviewer, as below, and wait for its verdict.

Something the ticket did not foresee goes to [tickets/BACKLOG.md](tickets/BACKLOG.md)
or becomes a new ticket, not into the current one.

## Handing a ticket to the reviewer

A reviewer session (started with `/reviewer`) reviews every ticket. You and
it work the ticket back and forth until it is ready, without the user
relaying messages.

1. Find it: `.claude/reviewer-session` holds its session name. Check that
   name is listed by `ListAgents`. If the file is missing or the session is
   not listed, tell the user to start one with `/reviewer`, then stop.
2. Send it one message with `SendMessage`. First line: `<ticket> done:
   <commit>`. Then what you built, decisions the ticket did not settle and
   where the spec now records them, test results (and any step skipped),
   and anything you put in the backlog.
3. Wait for its answer. It is one of:
   - **Ready.** The ticket is finished. Stop; do not start another ticket.
   - **Findings.** Fix them and commit as `<ticket>: review follow-ups`.
     The reviewer's edits to the ticket and spec are uncommitted in the
     tree: commit them with yours, unchanged. Tick the new boxes, set the
     table to `done`, and message the reviewer again as in step 2.
   - **Waiting for the user.** A finding needs the user's decision. Wait for
     the reviewer's next message.
4. If you disagree with a finding, say why in your message instead of
   changing the code. The reviewer decides, or asks the user.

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
