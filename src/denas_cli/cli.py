# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""Entry point for the ``denas`` command.

Only ``--version`` exists so far. The command set is designed in denas-docs
before it is implemented here.
"""

import argparse
from importlib.metadata import version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="denas",
        description="Command line for DENAS, a double-entry accounting system.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {version('denas-cli')}"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    build_parser().parse_args(argv)
    return 0
