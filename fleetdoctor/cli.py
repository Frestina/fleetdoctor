"""Command line entry point.

Exit codes: 0 clean, 1 drift, unknown, unreachable or stale, 2 error.
"""

import argparse
import datetime
import os
import shlex
import subprocess
import sys

from fleetdoctor import __version__, checks, config, findings, fix, results, run, show
from fleetdoctor.show import EXIT_ERROR


class _Error(Exception):
    """Ends the command with this message and exit code 2."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fleetdoctor",
        description="Find drift between Linux machines and offer fixes you approve. "
        "With no command, show the latest results.",
        epilog="Exit codes: 0 clean, 1 drift, unknown, unreachable or stale, 2 error.",
    )
    parser.add_argument(
        "--version", action="version", version=f"fleetdoctor {__version__}"
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--all", action="store_true",
                        help="show findings left on purpose too")
    commands = parser.add_subparsers(dest="command", metavar="command")

    check = commands.add_parser("check", help="run the checks now, then show the results")
    check.add_argument("machines", nargs="*", metavar="machine",
                       help="check only these machines (default: all)")
    check.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                       help="machine-readable output")
    check.add_argument("--all", action="store_true", default=argparse.SUPPRESS,
                       help="show findings left on purpose too")

    fix = commands.add_parser(
        "fix", help="fix findings, asking before each",
        description="Fix findings, asking before each; the default answer is No. "
        "Exit codes: 0 every fix said yes to is fixed, 1 one failed, 2 error.")
    fix.add_argument("findings", nargs="+", metavar="finding-id")

    leave = commands.add_parser(
        "leave", help="mark a finding as on purpose, with a rule in the config")
    leave.add_argument("finding", metavar="finding-id")
    leave.add_argument("--always", action="store_true",
                       help="leave it whatever it becomes (default: only as it stands)")
    leave.add_argument("--note", default="", metavar="TEXT", help="why, for the config")

    commands.add_parser("edit", help="open the config in $EDITOR")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "edit":
            return _edit()
        if args.command == "leave":
            return _leave(args)
        if args.command == "fix":
            return _fix(args)
        return _show(args)
    except (_Error, config.ConfigError, results.ResultsError, fix.FixError) as e:
        print(f"fleetdoctor: {e}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001: a bug must never read as exit 1, drift
        print(f"fleetdoctor: internal error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR


def _main_config() -> config.Config:
    cfg = config.load()
    if cfg.is_viewer:
        raise _Error(
            f"{cfg.path} is a viewer's config (main = {cfg.main}); passing commands "
            "to the main machine is not supported yet"
        )
    return cfg


def _show(args) -> int:
    cfg = _main_config()
    wanted = checks.for_config(cfg)
    if args.command == "check":
        unknown = [n for n in args.machines if n not in cfg.machine_names]
        if unknown:
            raise _Error(f"not in [machines]: {', '.join(unknown)}")
        stored = run.run(cfg.machines, wanted, args.machines or None,
                         ssh_options=cfg.ssh_options, leaves=cfg.leaves)
    else:
        stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    rep = show.report(cfg, stored, wanted, now)
    sys.stdout.write(show.to_json(rep) if args.json else show.to_text(rep, args.all))
    return rep.exit_code


def _leave(args) -> int:
    """Write a "leave it" rule for a current finding, as it stands or always."""
    cfg = _main_config()
    stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    rep = show.report(cfg, stored, checks.for_config(cfg), now)
    finding = next((f for f in rep.findings if f.id == args.finding), None)
    if finding is None:
        raise _Error(f"{show.plain(args.finding)!r} is not a current finding; "
                     "fleetdoctor --all lists them")
    scope = "always" if args.always else "as-is"
    there = findings.covering(finding, cfg.leaves)
    if there is not None and (there.scope == "always" or scope == "as-is"):
        since = f", added {there.added}" if there.added else ""
        print(f"{show.plain(finding.id)} is already left by a rule ({there.scope}{since}); "
              "nothing written")
        return 0
    rule = config.Leave(
        finding=finding.id,
        scope=scope,
        fingerprint=finding.fingerprint if scope == "as-is" else None,
        note=args.note,
        added=datetime.date.today(),
    )
    config.add_leave(rule, cfg.path)
    how = "whatever it becomes" if args.always else "until it changes"
    print(f"left {show.plain(finding.id)} {how}; the rule is at the end of {cfg.path}")
    return 0


def _fix(args) -> int:
    """Ask about each finding's fix, then carry out those said yes to.

    Every finding named must be a current one with a normal fix, or nothing
    runs. The answers all come first, so each machine's fixes go in one call.
    """
    cfg = _main_config()
    stored = results.load(results.state_dir() / results.FILE)
    wanted = checks.for_config(cfg)
    now = datetime.datetime.now(datetime.timezone.utc)
    current = {f.id: f for f in show.report(cfg, stored, wanted, now).findings}
    chosen = []
    for fid in dict.fromkeys(args.findings):
        finding = current.get(fid)
        if finding is None:
            raise _Error(f"{show.plain(fid)!r} is not a current finding; "
                         "fleetdoctor --all lists them")
        if finding.state == "fixed":
            raise _Error(f"{show.plain(fid)} is fixed already; fleetdoctor check "
                         "looks again")
        if finding.fix is None:
            raise _Error(f"{show.plain(fid)} has no fix")
        if finding.fix.fix_class != "normal":
            raise _Error(f"{show.plain(fid)}: its fix, {finding.fix.kind}, is "
                         f"{finding.fix.fix_class.replace('_', ' ')}, which is not "
                         "yet supported")
        chosen.append((finding, finding.fix))

    said_yes = [(f, x) for f, x in chosen if _ask(f, x)]
    if not said_yes:
        print("nothing fixed")
        return 0
    outcomes = fix.apply(cfg, wanted, said_yes)
    for o in outcomes:
        if o.fixed:
            print(f"fixed {show.plain(o.finding.id)}")
        else:
            print(f"failed {show.plain(o.finding.id)}: {show.plain(o.reason or '')}")
    return 0 if all(o.fixed for o in outcomes) else show.EXIT_ATTENTION


def _ask(finding: findings.Finding, fx: findings.Fix) -> bool:
    """Whether the user says yes to this fix. Anything but y or yes is No."""
    print(f"{show.plain(finding.id)}\n  {show.plain(finding.summary)}")
    print(f"fix: {show.plain(fx.description)} ({fx.kind})? [y/N] ", end="", flush=True)
    answer = sys.stdin.readline()
    if not answer.endswith("\n"):
        print()  # no line was typed, so end the prompt's
    return answer.strip().lower() in ("y", "yes")


def _edit() -> int:
    """Open the config in $EDITOR, then say whether it still loads."""
    path = config.config_path()
    editor = shlex.split(os.environ.get("EDITOR") or "vi")
    if not editor:
        raise _Error("EDITOR is set but empty")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        done = subprocess.run([*editor, str(path)])
    except OSError as e:
        raise _Error(f"cannot run {editor[0]}: {e.strerror}") from None
    if done.returncode != 0:
        raise _Error(f"{editor[0]} exited with {done.returncode}")
    config.load(path)
    return 0
