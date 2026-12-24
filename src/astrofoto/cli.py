"""Command registry. Import numerical dependencies only when a command needs them."""

import argparse
from collections.abc import Sequence

from . import __version__
from .moonstack import command as moonstack


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="astrofoto", description="Tools for astrophotography", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(title="commands", dest="command", required=True)
    moonstack.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.handler(args)
