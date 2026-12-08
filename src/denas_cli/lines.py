# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""Turning a command line into a Transaction's lines. Pure functions:
nothing here sends anything.

The accounting rules themselves are denas-base's to enforce. What lives here
is only what the CLI must work out before it can send a request at all: the
amount `--balance` stands for, and which lines `--cleared` marks.
"""

import json
import re
from typing import NamedTuple

# denas-base's AccountType, and the side of the accounting equation each is
# on: amounts on ASSET and EXPENSE Accounts minus those on LIABILITY, EQUITY
# and INCOME Accounts sum to zero.
EQUATION_SIGNS = {
    "ASSET": 1,
    "EXPENSE": 1,
    "LIABILITY": -1,
    "EQUITY": -1,
    "INCOME": -1,
}

_AMOUNT = re.compile(r"[+-]?[0-9]+")


class LinesError(ValueError):
    """The lines asked for can't be built. Reported as a usage error."""


class LineSpec(NamedTuple):
    """The lines a command was given, before any Account is looked up.

    lines are {"account", "amount"} dicts from --line, or whatever
    --lines-file held, passed through for denas-interface to validate.
    """

    lines: list
    balance: str | None = None
    cleared: tuple = ()

    @property
    def needs_accounts(self):
        """Whether building the lines needs the Accounts they name."""
        return self.balance is not None or bool(self.cleared)

    def refs(self):
        """Every Account reference given, once each, in order."""
        refs = [line["account"] for line in self.lines]
        if self.balance is not None:
            refs.append(self.balance)
        refs.extend(self.cleared)
        return list(dict.fromkeys(refs))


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


def build_lines(spec, accounts):
    """The lines to send, with --balance and --cleared applied.

    Args:
        spec (LineSpec): what the command line gave
        accounts (dict): each of spec.refs() -> the Account it names, as
            get_account returned it

    Returns:
        list[dict]: lines naming each Account by id, so the Accounts the
            amounts were worked out for are the ones written to

    Raises:
        LinesError: if --balance has nothing to balance, or a --cleared
            Account has no line
    """
    lines = [{"account": accounts[line["account"]]["account_id"],
              "amount": line["amount"]} for line in spec.lines]

    if spec.balance is not None:
        target = accounts[spec.balance]
        signed = sum(EQUATION_SIGNS[accounts[line["account"]]["account_type"]]
                     * line["amount"] for line in spec.lines)
        # sign * amount + signed == 0, and sign is +1 or -1.
        amount = -signed * EQUATION_SIGNS[target["account_type"]]
        if amount == 0:
            raise LinesError("The lines already balance; leave out --balance")
        lines.append({"account": target["account_id"], "amount": amount})

    cleared_ids = set()
    for ref in spec.cleared:
        account_id = accounts[ref]["account_id"]
        if not any(line["account"] == account_id for line in lines):
            raise LinesError(f"--cleared {ref}: no line is on that Account")
        cleared_ids.add(account_id)
    for line in lines:
        if line["account"] in cleared_ids:
            line["cleared"] = True

    return lines


def is_account(data):
    """Whether a get_account response has what build_lines reads."""
    return (isinstance(data, dict) and isinstance(data.get("account_id"), str)
            and data.get("account_type") in EQUATION_SIGNS)

