"""Command line entry point.

Exit codes: 0 clean, 1 drift, unknown, unreachable or stale, 2 error.
"""

import argparse
import datetime
import os
import shlex
import subprocess
import sys

from fleetdoctor import __version__, checks, config, results, run, show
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
    commands = parser.add_subparsers(dest="command", metavar="command")

    check = commands.add_parser("check", help="run the checks now, then show the results")
    check.add_argument("machines", nargs="*", metavar="machine",
                       help="check only these machines (default: all)")
    check.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                       help="machine-readable output")

    commands.add_parser("edit", help="open the config in $EDITOR")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "edit":
            return _edit()
        return _show(args)
    except (_Error, config.ConfigError, results.ResultsError) as e:
        print(f"fleetdoctor: {e}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as e:  # noqa: BLE001: a bug must never read as exit 1, drift
        print(f"fleetdoctor: internal error: {type(e).__name__}: {e}", file=sys.stderr)
        return EXIT_ERROR


def _show(args) -> int:
    cfg = config.load()
    if cfg.is_viewer:
        raise _Error(
            f"{cfg.path} is a viewer's config (main = {cfg.main}); passing commands "
            "to the main machine is not supported yet"
        )
    wanted = checks.for_config(cfg)
    if args.command == "check":
        unknown = [n for n in args.machines if n not in cfg.machine_names]
        if unknown:
            raise _Error(f"not in [machines]: {', '.join(unknown)}")
        stored = run.run(cfg.machines, wanted, args.machines or None,
                         ssh_options=cfg.ssh_options)
    else:
        stored = results.load(results.state_dir() / results.FILE)
    now = datetime.datetime.now(datetime.timezone.utc)
    rep = show.report(cfg, stored, wanted, now)
    sys.stdout.write(show.to_json(rep) if args.json else show.to_text(rep))
    return rep.exit_code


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
