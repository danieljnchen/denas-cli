# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""The CLI against denas-interface's operations.yaml (see contract/README.md).

Each subcommand is exercised twice: with only its required arguments, and
with every optional argument too. Both must produce params that pass the
operation's schema, and between them the full forms must reach every
property each schema has. A command that sends more than one operation is
driven through all of its legs, with canned responses, so each leg is
checked the same way. Together with the coverage checks, a new operation, a
new schema property, or a new subcommand fails here until the CLI and this
table account for it.
"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

import fastjsonschema
import pytest
import yaml

from denas_cli import cli

CONTRACT = yaml.safe_load((Path(__file__).parent / "contract" / "operations.yaml").read_text())
OPERATIONS = {entry["method"]: entry for entry in CONTRACT["operations"]}

LEDGER = ["--ledger", "home"]
WHO = ["--creator", "alice"]
TXN = "0199f3a1-0000-7000-8000-000000000000"
RULE = "0199f3a2-0000-7000-8000-000000000000"
ACCOUNT_ID = "0199f3a3-0000-7000-8000-000000000000"
PAGING = ["--limit", "10", "--cursor", "c1"]
LINES = ["--line", "Expenses:Groceries=8000", "--line", "Liabilities:Visa=8000"]
BALANCED = ["--line", "Expenses:Groceries=8000", "--balance", "Liabilities:Visa"]
TXN_FIELDS = ["--payee", "Costco", "--memo", "M", "--tag", "food"]

# subcommand: (required-only argv, argv with every optional too). A part
# starting with -- names a variant of the subcommand that is covered as a
# case of its own.
CASES = {
    ("ledger", "create"): (
        ["home", "--name", "N", "--description", "D", "--currency", "USD",
         "--decimals", "2", "--creator", "alice"],
        ["home", "--name", "N", "--description", "D", "--currency", "USD",
         "--decimals", "2", "--creator", "alice"]),
    ("ledger", "get"): (["home"], ["home"]),
    ("ledger", "list"): ([], PAGING),
    ("ledger", "update"): (
        ["home", "--name", "N"],
        ["home", "--name", "N", "--description", "D", "--if-version", "2"]),
    ("account", "create"): (
        [*LEDGER, *WHO, "Expenses:Groceries"],
        [*LEDGER, *WHO, "Expenses:Groceries", "--description", "D"]),
    ("account", "get"): ([*LEDGER, "Assets"], [*LEDGER, "Assets"]),
    ("account", "list"): (LEDGER, [*LEDGER, "Assets", "--status", "OPEN"]),
    ("account", "update"): (
        [*LEDGER, *WHO, "Assets:Checking", "--name", "Chase"],
        [*LEDGER, *WHO, "Assets:Checking", "--name", "Chase", "--description", "D",
         "--if-version", "2"]),
    ("account", "move"): (
        [*LEDGER, *WHO, "Expenses:Costco", "--parent", "Expenses:Groceries"],
        [*LEDGER, *WHO, "Expenses:Costco", "--parent", "Expenses:Groceries",
         "--if-version", "2"]),
    ("account", "close"): ([*LEDGER, "Assets:Old"], [*LEDGER, "Assets:Old",
                                                     "--if-version", "2"]),
    ("account", "reopen"): ([*LEDGER, "Assets:Old"], [*LEDGER, "Assets:Old",
                                                      "--if-version", "2"]),
    ("account", "delete"): ([*LEDGER, "Assets:Old"], [*LEDGER, "Assets:Old",
                                                      "--if-version", "2"]),
    ("txn", "add"): (
        [*LEDGER, *WHO, *LINES],
        [*LEDGER, *WHO, "--date", "2026-12-03", *BALANCED, "--cleared", "Liabilities:Visa",
         *TXN_FIELDS, "--needs-review"]),
    ("txn", "get"): ([*LEDGER, TXN], [*LEDGER, TXN, "--history"]),
    ("txn", "list"): (LEDGER, [*LEDGER, "--from", "2026-12-01", "--to", "2026-12-31",
                               "--desc", *PAGING]),
    ("txn", "list", "--needs-review"): (
        [*LEDGER, "--needs-review"],
        [*LEDGER, "--needs-review", "--from", "2026-12-01", "--to", "2026-12-31",
         "--desc", *PAGING]),
    ("txn", "update"): (
        [*LEDGER, *WHO, TXN, "--memo", "M"],
        [*LEDGER, *WHO, TXN, "--date", "2026-12-04", *BALANCED, "--cleared",
         "Liabilities:Visa", *TXN_FIELDS, "--no-needs-review", "--if-version", "2"]),
    ("txn", "clear"): ([*LEDGER, *WHO, TXN], [*LEDGER, *WHO, TXN, "--account", "Liabilities:Visa",
                                        "--undo", "--if-version", "2"]),
    ("txn", "delete"): ([*LEDGER, *WHO, TXN], [*LEDGER, *WHO, TXN, "--if-version", "2"]),
    # A schedule ends with --end or --count, never both: one case for each.
    ("rule", "create", "--end"): (
        [*LEDGER, *WHO, "--name", "R", "--rrule", "FREQ=MONTHLY", "--start", "2026-12-15",
         *LINES],
        [*LEDGER, *WHO, "--name", "R", "--rrule", "FREQ=MONTHLY", "--start", "2026-12-15",
         "--end", "2027-12-31", *BALANCED, *TXN_FIELDS]),
    ("rule", "create", "--count"): (
        [*LEDGER, *WHO, "--name", "R", "--rrule", "FREQ=MONTHLY", "--start", "2026-12-15",
         *LINES],
        [*LEDGER, *WHO, "--name", "R", "--rrule", "FREQ=MONTHLY", "--start", "2026-12-15",
         "--count", "12", *BALANCED, *TXN_FIELDS]),
    ("rule", "get"): ([*LEDGER, RULE], [*LEDGER, RULE]),
    ("rule", "list"): (LEDGER, [*LEDGER, "--status", "FAILED", *PAGING]),
    ("rule", "update"): ([*LEDGER, RULE, "--name", "N"],
                         [*LEDGER, RULE, "--name", "N", "--if-version", "2"]),
    ("rule", "retry"): ([*LEDGER, *WHO, RULE], [*LEDGER, *WHO, RULE, "--if-version", "2"]),
    ("rule", "end"): ([*LEDGER, RULE], [*LEDGER, RULE, "--if-version", "2"]),
    ("dump",): (LEDGER, [*LEDGER, "--since", "2026-12-01T00:00:00.000+00:00", *PAGING]),
}

# Params with no flag of their own, reached through denas invoke, which
# passes params through unchanged: listing DELETED Accounts is what a dump is
# for, and Plaid isn't in the first release. Covered the same way, so such a
# param still has to be named here and still has to pass its schema.
RAW_CASES = {
    "list_accounts": (
        {"ledger_id": "home"},
        {"ledger_id": "home", "account": "Assets", "status": "DELETED",
         "include_deleted": True}),
    "create_transaction": (
        {"ledger_id": "home", "txn_date": "2026-12-03", "creator": "alice",
         "lines": [{"account": "Expenses:Groceries", "amount": 8000},
                   {"account_id": ACCOUNT_ID, "amount": 8000}]},
        {"ledger_id": "home", "txn_date": "2026-12-03", "creator": "alice",
         "lines": [{"account": "Expenses:Groceries", "amount": 8000,
                    "cleared": True}, {"account_id": ACCOUNT_ID, "amount": 8000}],
         "source": "PLAID", "payee": "P", "memo": "M", "tags": ["t"],
         "needs_review": True}),
}

# Takes any operation by design, so it has no schema of its own to meet.
RAW_COMMANDS = {("invoke",)}

# What the multi-step commands read out of their earlier legs' responses.
RESPONSES = {
    "get_account": {"account_id": ACCOUNT_ID, "account_type": "LIABILITY",
                    "path": "Liabilities:Visa"},
    "get_transaction": {"txn_id": TXN, "version": 3, "lines": [
        {"account_id": ACCOUNT_ID, "amount": 8000, "cleared": False},
        {"account_id": "0199f3a3-0000-7000-8000-000000000001", "amount": 8000,
         "cleared": False}]},
    "rename_account": {"account_id": ACCOUNT_ID, "version": 3},
    "update_account": {"account_id": ACCOUNT_ID, "version": 4},
    "create_rule": {"rule": {"rule_id": RULE}, "txn_ids": [], "error": None,
                    "more_due": False, "contended": False},
    "retry_rule": {"rule": {"rule_id": RULE}, "txn_ids": [], "error": None,
                   "more_due": False, "contended": False},
}


def leaf_commands(parser, path=()):
    """Every runnable subcommand path, e.g. ("txn", "add")."""
    subparsers = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if not subparsers:
        return {path}
    return {leaf for name, child in subparsers[0].choices.items()
            for leaf in leaf_commands(child, (*path, name))}


def canned(request):
    """A response that lets a command get to its next leg, shaped as the
    contract says that operation's response is."""
    entry = OPERATIONS[request.operation]
    if entry.get("paginated") or entry.get("listing"):
        return {"ok": True, "data": {"items": [], "cursor": None}}
    if names := entry.get("returns"):
        return {"ok": True, "data": dict.fromkeys(names)}
    return {"ok": True, "data": RESPONSES.get(request.operation)}


def command_of(case):
    return [part for part in case if not part.startswith("--")]


def legs(case, argv):
    """Every operation the command sends, driven with canned responses."""
    _, plan = cli.parse(["--env", "dev", *command_of(case), *argv])
    sent = []

    def perform(step):
        sent.append(step)
        return canned(step)

    envelope = cli.drive(plan, perform)
    assert envelope["ok"], envelope
    return sent


def raw_legs(operation, params):
    return legs(("invoke",), [operation, "--params", json.dumps(params)])


def all_requests():
    for case, forms in CASES.items():
        for form, argv in zip(("required", "full"), forms):
            for request in legs(case, argv):
                yield case, form, request
    for operation, forms in RAW_CASES.items():
        for form, params in zip(("required", "full"), forms):
            for request in raw_legs(operation, params):
                yield ("invoke", operation), form, request


def test_every_subcommand_has_a_case():
    covered = {tuple(command_of(case)) for case in CASES}
    assert leaf_commands(cli.build_parser()) == covered | RAW_COMMANDS


def test_every_operation_is_reachable():
    assert {request.operation for _, _, request in all_requests()} == set(OPERATIONS)


def test_nothing_operator_only_is_in_the_contract():
    # Deleting a Ledger is never offered through denas-interface.
    assert "delete_ledger" not in OPERATIONS


@pytest.mark.parametrize("request_", [
    pytest.param(request, id=f"{' '.join(case)} ({form}: {request.operation})")
    for case, form, request in all_requests()
])
def test_params_pass_the_schema(request_):
    validate = fastjsonschema.compile(OPERATIONS[request_.operation]["schema"])
    validate(request_.params)


def test_full_forms_reach_every_property():
    reached = defaultdict(set)
    for _, form, request in all_requests():
        if form == "full":
            reached[request.operation] |= set(request.params)
    for operation, entry in OPERATIONS.items():
        assert reached[operation] == set(entry["schema"]["properties"]), operation


@pytest.mark.parametrize("case", list(CASES), ids=" ".join)
def test_all_pages_only_for_paginated_operations(case):
    required = CASES[case][0]

    def paginated(requests):
        return [r for r in requests if OPERATIONS[r.operation].get("paginated", False)]

    if paginated(legs(case, required)):
        assert all(r.all_pages for r in paginated(legs(case, [*required, "--all"])))
    else:
        with pytest.raises(cli.UsageError):
            cli.parse(["--env", "dev", *command_of(case), *required, "--all"])

