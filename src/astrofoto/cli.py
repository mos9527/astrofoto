"""Command registry. Import numerical dependencies only when a command needs them."""

import argparse
from collections.abc import Sequence

from . import __version__
from .stack import command as stack


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="astrofoto", description="天文摄影处理工具", allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(title="命令", dest="command", required=True)
    stack.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    args.handler(args)
