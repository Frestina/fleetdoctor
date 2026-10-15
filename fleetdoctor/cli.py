"""Command line entry point. Subcommands are added by later tickets."""

import argparse

from fleetdoctor import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fleetdoctor",
        description="Find drift between Linux machines and offer fixes you approve.",
    )
    parser.add_argument(
        "--version", action="version", version=f"fleetdoctor {__version__}"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
