# Fleet doctor

Finds drift between your Linux machines (stow links, dotfiles commits, config
files, where your tools are installed) and offers a small fix for each thing it
finds, which you approve or leave.

It checks every machine in `~/.config/fleet/hosts`, the list of machines every
[Fleet](https://github.com/Frestina/fleet) tool shares, with one read-only ssh
call per machine. One machine, the main one, holds the config and the results;
the machines you sit at are viewers that ask it. Nothing changes on any machine
until you approve it.

## Getting started

On the main machine, an always-on one:

```
./install.sh              # links bin/fleetdoctor into ~/.local/bin
fleetdoctor init          # proposes a config, writes it only when you accept
fleetdoctor check         # checks every machine now
fleetdoctor               # the latest results
fleetdoctor fix <id>      # fixes one finding, asking first
fleetdoctor leave <id>    # leaves it as it is, on purpose
```

`init` reads your machines from the hosts file, and writes one with this
machine in it when there is none: add the others there, one a line as
`<label> <ssh target> [<hostname>]`
([HOSTS.md](https://github.com/Frestina/fleet/blob/main/HOSTS.md)).
`skip = ["<label>"]` in the config leaves a machine in the list unchecked.

On a viewer, with the same hosts file: `./install.sh`, then `fleetdoctor init`,
which asks which machine is the main one. Every command then runs there.

## Files

- `~/.config/fleet/hosts`: your machines, shared with the other Fleet tools.
- `~/.config/fleet/doctor/config.toml`: the config, mode 600. On a viewer it
  holds only `main = "<label>"`.
- `~/.local/state/fleet/doctor/`: the results, what was shown, and the log of
  every fix tried.

## More

- [SPEC.md](SPEC.md): what Fleet doctor is and every decision behind it. The
  source of truth, with the full config reference and every command.
- [tickets/](tickets/README.md): the work, in order, with status. The full
  README and the live acceptance run are ticket 023.
- [tickets/BACKLOG.md](tickets/BACKLOG.md): things deliberately left for later.
- [AGENTS.md](AGENTS.md): how to work in this repo, for people and coding
  agents.
