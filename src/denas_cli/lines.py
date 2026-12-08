# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""Reading a Transaction's lines from the command line. Pure functions:
nothing here sends anything.

Only the syntax is checked here. The accounting -- the amount --balance
stands for, which lines --cleared marks, whether the lines balance -- is
denas-base's.
"""

import json
import re

_AMOUNT = re.compile(r"[+-]?[0-9]+")


class LinesError(ValueError):
    """The lines asked for can't be built. Reported as a usage error."""


def parse_line(text):
    """ACCOUNT=AMOUNT, split at the last "=", as {"account", "amount"}.

    The last "=", because an Account name may contain one and an amount
    never does.
    """
    account, sep, amount = text.rpartition("=")
    if not sep or not account:
        raise LinesError(f"--line {text!r}: expected ACCOUNT=AMOUNT")
    if not _AMOUNT.fullmatch(amount.strip()):
        raise LinesError(f"--line {text!r}: AMOUNT must be a whole number of "
                         "the Ledger's smallest unit, e.g. 8000 for 80.00")
    return {"account": account, "amount": int(amount)}


def parse_lines_file(text):
    """The JSON list of lines a --lines-file holds."""
    try:
        lines = json.loads(text)
    except ValueError as exc:
        raise LinesError(f"--lines-file is not valid JSON: {exc}") from exc
    if not isinstance(lines, list):
        raise LinesError("--lines-file must hold a JSON list of lines")
    return lines
