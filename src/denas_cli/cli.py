# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""The denas command line.

Output contract, so agents can drive it without scraping text:
* stdout is always exactly one JSON document, the denas-interface envelope:
  {"ok": true, "data": ...} or {"ok": false, "error": {"type", "message"}}.
  Failures on the CLI side use the same shape. (--help and --version are the
  exceptions, and print text.)
* The exit code says which kind of failure it was; see exit_code().

Parameters are passed through for denas-interface to validate, so its
schemas and denas-base stay the only statement of what a valid request is.

Most commands send one operation, named after the denas-base method it
runs. Some send several and still print one document at the end:
* --balance and --cleared read the Accounts their lines name first, since
  the balancing amount depends on each Account's type and a cleared line is
  matched by Account, whether it was named by path or id;
* `account list ACCOUNT` reads the Account, then the tree, and keeps its
  subtree;
* `account update` with both --name and --description renames, then sets
  the description;
* `txn get --history` reads the Transaction, then its history;
* `txn clear` reads the Transaction and writes its lines back with their
  cleared flags changed, fenced on the version it read.
Only reads come before a write, so a command that fails part-way has
written nothing, except `account update` failing on its second write.
"""

import argparse
import datetime
import json
import os
import sys
from importlib.metadata import version
from typing import NamedTuple

from botocore.exceptions import ProfileNotFound

from denas_cli.client import FUNCTION_ERROR, INVOKE_ERROR, Invoker, error
from denas_cli.lines import (
    LinesError,
    LineSpec,
    build_lines,
    is_account,
    parse_line,
    parse_lines_file,
    split_rrule,
)

EXIT_OK = 0
# denas-interface refused the request (bad params, missing item, stale
# version, a rule of the books). Fix the request; retrying it unchanged
# won't help.
EXIT_REJECTED = 1
# The command line itself was wrong; nothing was written.
EXIT_USAGE = 2
# No trustworthy answer: transport failure or a server-side fault. A write
# that fails this way may or may not have been applied.
EXIT_FAULT = 3
# Transient contention that denas-interface already retried. Nothing was
# applied, so the same request may be sent again unchanged.
EXIT_TRANSIENT = 4

USAGE_ERROR = "UsageError"
# `txn clear --account` named an Account the Transaction has no line on.
# Reported as a refusal: the command was well formed, and the answer is about
# the Transaction.
NO_MATCHING_LINE = "NoMatchingLine"
# Error types that mean the server, not the request, is at fault.
# DDBCorruptedError subclasses DDBInternalError but is reported by name.
FAULT_ERRORS = frozenset({
    INVOKE_ERROR,
    FUNCTION_ERROR,
    "DDBInternalError",
    "DDBCorruptedError",
})
# Error types that denas-base documents as safe to retry unchanged.
TRANSIENT_ERRORS = frozenset({
    "DDBTransactionConflictError",
})
VERSION_CONFLICT = "DDBVersionConflictError"

FUNCTION_SUFFIX = "-denas-interface"

# denas-base's AccountStatus and RuleStatus, for --help; denas-interface
# still validates. A DELETED Account is never listed, only dumped.
ACCOUNT_STATUSES = ("OPEN", "CLOSED")
RULE_STATUSES = ("ACTIVE", "FAILED", "ENDED")

# How many times `txn clear` re-reads and rewrites when another write lands
# between its read and its write. Only without --if-version: with it, the
# caller asked to be told.
CLEAR_ATTEMPTS = 5


class UsageError(Exception):
    pass


class Halt(Exception):
    """Ends a multi-step command early with this envelope."""

    def __init__(self, envelope):
        super().__init__(envelope["error"]["message"])
        self.envelope = envelope


class Request(NamedTuple):
    """One denas-interface operation to send."""

    operation: str
    params: dict
    # Follow cursors and return every page's items as one page.
    all_pages: bool = False


class ArgumentParser(argparse.ArgumentParser):
    """Reports parse errors as a UsageError, so they print as an envelope."""

    def error(self, message):
        self.print_usage(sys.stderr)
        raise UsageError(message)


def read_text(path):
    """Read a file argument, with "-" meaning stdin."""
    if path == "-":
        # Decoded as UTF-8 like a file, whatever the locale's encoding.
        return sys.stdin.buffer.read().decode("utf-8")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as exc:
        raise UsageError(f"Cannot read {path}: {exc.strerror}") from exc


def common_options():
    # Every option defaults to SUPPRESS so it can go before or after the
    # subcommand: a leaf parser that doesn't see it leaves the root's value
    # alone instead of overwriting it with a default.
    parser = ArgumentParser(add_help=False)
    group = parser.add_argument_group("connection and output")
    group.add_argument("--env", default=argparse.SUPPRESS,
                       help=f"DENAS environment; invokes <env>{FUNCTION_SUFFIX} "
                            "(default: $DENAS_ENV)")
    group.add_argument("--function-name", default=argparse.SUPPRESS,
                       help="denas-interface function name or ARN; overrides "
                            "--env (default: $DENAS_FUNCTION_NAME)")
    group.add_argument("--profile", default=argparse.SUPPRESS,
                       help="AWS profile (default: the standard AWS credential chain)")
    group.add_argument("--region", default=argparse.SUPPRESS,
                       help="AWS region (default: the standard AWS config chain)")
    group.add_argument("--pretty", action="store_true", default=argparse.SUPPRESS,
                       help="indent the JSON output")
    return parser


# Multi-step commands
#
# A command that sends more than one operation is a generator: it yields a
# Request, gets that Request's envelope back, and returns the envelope to
# print. fetch() is one such step that stops the command on a failure.

def fetch(request):
    """Send one Request; its data, or stop the command with its failure."""
    envelope = yield request
    if not envelope["ok"]:
        raise Halt(envelope)
    return envelope["data"]


def ok(data):
    return {"ok": True, "data": data}


def malformed(operation, what):
    """A response shaped other than the contract says: a mismatch between
    the CLI and denas-interface, reported as a fault rather than worked
    around."""
    return Halt(error(INVOKE_ERROR, f"{operation} did not return {what}"))


# denas invoke

def add_invoke(subparsers, common):
    parser = subparsers.add_parser(
        "invoke", parents=[common],
        help="send any denas-interface operation as raw JSON",
        description="Send an operation and its params unchanged. Use this for "
                    "operations without a subcommand of their own. Operations "
                    "are named after denas-base's methods, e.g. get_account.")
    parser.add_argument("operation", help="operation name, e.g. get_account")
    params = parser.add_mutually_exclusive_group()
    params.add_argument("--params", help="params as a JSON object (default: {})")
    params.add_argument("--params-file", metavar="PATH",
                        help='read the params JSON object from PATH ("-" for stdin)')
    parser.set_defaults(build=build_invoke)


def build_invoke(args):
    raw = args.params
    if args.params_file is not None:
        raw = read_text(args.params_file)
    if raw is None:
        return Request(args.operation, {})
    try:
        params = json.loads(raw)
    except ValueError as exc:
        raise UsageError(f"params are not valid JSON: {exc}") from exc
    if not isinstance(params, dict):
        raise UsageError("params must be a JSON object")
    return Request(args.operation, params)


# Shared arguments

def add_long_text(parser, name, *, required=True, help=None):
    """--NAME or --NAME-file, at most one, and exactly one if required."""
    group = parser.add_mutually_exclusive_group(required=required)
    group.add_argument(f"--{name}", help=help or f"{name} text")
    group.add_argument(f"--{name}-file", metavar="PATH",
                       help=f'read the {name} from PATH ("-" for stdin); '
                            "avoids shell quoting for long or multi-line text")


def long_text(args, name):
    if (path := getattr(args, f"{name}_file")) is not None:
        return read_text(path)
    return getattr(args, name)


def add_version(parser):
    # Not --version, which reads as the program's version.
    parser.add_argument("--if-version", type=int, metavar="N",
                        help="only write if it is still at this version (from "
                             "your last read); fails with "
                             "DDBVersionConflictError otherwise")


def versioned(args, params):
    if args.if_version is not None:
        params["version"] = args.if_version
    return params


def add_creator(parser):
    parser.add_argument("--creator", metavar="WHO",
                        help="who or what to record as the creator, e.g. your "
                             "name or an agent's; a label DENAS records but "
                             "never checks (default: $DENAS_CREATOR)")


def default_creator(args):
    """The creator to record. DENAS stores the label and never verifies it.

    Required: a write with no creator is not one DENAS accepts, and guessing
    one from the AWS identity would read as an authenticated claim, which it
    isn't.
    """
    if creator := args.creator or os.environ.get("DENAS_CREATOR"):
        return creator
    raise UsageError("No creator: pass --creator or set DENAS_CREATOR")


def add_ledger(parser):
    parser.add_argument("--ledger", help="the Ledger (default: $DENAS_LEDGER)")


def default_ledger(args):
    if ledger := args.ledger or os.environ.get("DENAS_LEDGER"):
        return ledger
    raise UsageError("No ledger: pass --ledger or set DENAS_LEDGER")


def add_paging(parser):
    parser.add_argument("--limit", type=int, help="page size, 1-100 (default: 50)")
    parser.add_argument("--cursor", help="resume from the cursor a previous page returned")
    parser.add_argument("--all", action="store_true",
                        help="follow cursors and return every item as one page")


def paged(args, operation, params):
    if args.limit is not None:
        params["limit"] = args.limit
    if args.cursor is not None:
        params["cursor"] = args.cursor
    return Request(operation, params, all_pages=args.all)


def add_lines(parser, *, required, cleared):
    """LINES: --line ACCOUNT=AMOUNT... [--balance ACCOUNT], or --lines-file."""
    group = parser.add_argument_group(
        "lines", "One or more --line, optionally with --balance, or else "
                 "--lines-file. Amounts are whole numbers of the Ledger's "
                 "smallest unit, in each Account's natural sign.")
    group.add_argument("--line", action="append", metavar="ACCOUNT=AMOUNT",
                       help="a line, split at the last =; repeat for each line")
    group.add_argument("--balance", metavar="ACCOUNT",
                       help="add a last line on ACCOUNT for whatever amount "
                            "makes the lines balance")
    help_file = ('read the lines from PATH ("-" for stdin) as JSON: '
                 '[{"account": "...", "amount": 8000')
    help_file += (', "cleared": false}, ...]' if cleared else '}, ...]')
    group.add_argument("--lines-file", metavar="PATH", help=help_file)
    if cleared:
        group.add_argument("--cleared", action="append", default=[],
                           metavar="ACCOUNT",
                           help="write the lines on ACCOUNT as cleared, e.g. "
                                "when the bank already shows them; repeat as "
                                "needed. Lines are uncleared otherwise.")
    parser.set_defaults(lines_required=required)


def line_spec(args):
    """The LineSpec a command was given, or None if it was given no lines."""
    cleared = tuple(getattr(args, "cleared", ()))
    if args.lines_file is not None:
        if args.line or args.balance is not None:
            raise UsageError("Pass --line (and --balance) or --lines-file, not both")
        if cleared:
            raise UsageError("--cleared goes with --line; with --lines-file, "
                             'set "cleared" on each line in the file')
        try:
            return LineSpec(parse_lines_file(read_text(args.lines_file)))
        except LinesError as exc:
            raise UsageError(str(exc)) from exc
    if not args.line:
        if args.balance is not None:
            raise UsageError("--balance balances the --line lines; pass at least one")
        if cleared:
            raise UsageError("--cleared marks lines; pass them with --line")
        if args.lines_required:
            raise UsageError("No lines: pass --line ACCOUNT=AMOUNT or --lines-file")
        return None
    try:
        lines = [parse_line(text) for text in args.line]
    except LinesError as exc:
        raise UsageError(str(exc)) from exc
    return LineSpec(lines, args.balance, cleared)


def resolve_lines(ledger_id, spec):
    """The lines to send. Reads the Accounts they name when --balance or
    --cleared needs them; otherwise sends nothing."""
    if not spec.needs_accounts:
        return spec.lines
    accounts = {}
    for ref in spec.refs():
        account = yield from fetch(Request("get_account", {
            "ledger_id": ledger_id, "account": ref}))
        if not is_account(account):
            raise malformed("get_account", "an Account")
        accounts[ref] = account
    try:
        return build_lines(spec, accounts)
    except LinesError as exc:
        raise Halt(error(USAGE_ERROR, str(exc))) from exc


def add_txn_fields(parser, *, tags_help):
    parser.add_argument("--payee", help="who was paid or paid you")
    add_long_text(parser, "memo", required=False)
    parser.add_argument("--tag", action="append", metavar="TAG", help=tags_help)


def add_review_flag(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--needs-review", dest="needs_review", action="store_true",
                       default=None, help="put it in the review queue")
    group.add_argument("--no-needs-review", dest="needs_review",
                       action="store_false",
                       help="take it out of the review queue")


# denas ledger

def add_ledger_commands(subparsers, common):
    ledger = subparsers.add_parser("ledger", help="create, read and update Ledgers")
    verbs = ledger.add_subparsers(title="commands", metavar="COMMAND", required=True)

    parser = verbs.add_parser(
        "create", parents=[common], help="create a Ledger",
        description="Create a Ledger with its five top-level Accounts: "
                    "Assets, Liabilities, Equity, Income and Expenses. Its "
                    "currency and decimals can't be changed later. Fails "
                    "with DDBExistsError if the id is taken.")
    parser.add_argument("ledger_id", metavar="LEDGER_ID",
                        help="1-64 characters from [A-Za-z0-9_-], e.g. home")
    parser.add_argument("--name", required=True)
    add_long_text(parser, "description", help="description; may be empty")
    parser.add_argument("--currency", required=True, metavar="CODE",
                        help="a label such as USD")
    parser.add_argument("--decimals", required=True, type=int, metavar="N",
                        help="decimals to display amounts with, e.g. 2: then "
                             "8000 is 80.00")
    add_creator(parser)
    parser.set_defaults(build=lambda args: Request("create_ledger", {
        "ledger_id": args.ledger_id, "name": args.name,
        "description": long_text(args, "description"),
        "currency": args.currency, "decimals": args.decimals,
        "creator": default_creator(args)}))

    parser = verbs.add_parser("get", parents=[common], help="get a Ledger")
    parser.add_argument("ledger_id", metavar="LEDGER_ID")
    parser.set_defaults(build=lambda args: Request("get_ledger", {
        "ledger_id": args.ledger_id}))

    parser = verbs.add_parser("list", parents=[common], help="list Ledgers, by id")
    add_paging(parser)
    parser.set_defaults(build=lambda args: paged(args, "list_ledgers", {}))

    parser = verbs.add_parser(
        "update", parents=[common], help="update a Ledger",
        description="Change a Ledger's name, description, or both; whatever "
                    "is left out is unchanged. Its currency and decimals "
                    "can't be changed.")
    parser.add_argument("ledger_id", metavar="LEDGER_ID")
    parser.add_argument("--name")
    add_long_text(parser, "description", required=False)
    add_version(parser)
    parser.set_defaults(build=build_ledger_update)


def build_ledger_update(args):
    fields = {"name": args.name, "description": long_text(args, "description")}
    fields = {key: value for key, value in fields.items() if value is not None}
    if not fields:
        raise UsageError("Nothing to update: pass --name, --description or "
                         "--description-file")
    return Request("update_ledger", versioned(args, {
        "ledger_id": args.ledger_id, **fields}))


# denas account

ACCOUNT_HELP = ("the Account: its path, like Expenses:Groceries (any case), "
                "or its id")


def add_account_ref(parser, dest="account"):
    parser.add_argument(dest, metavar="ACCOUNT", help=ACCOUNT_HELP)


def account_params(args):
    return {"ledger_id": default_ledger(args), "account": args.account}


def add_account_commands(subparsers, common):
    account = subparsers.add_parser(
        "account", help="create, read, update, move, close and delete Accounts")
    verbs = account.add_subparsers(title="commands", metavar="COMMAND", required=True)

    parser = verbs.add_parser(
        "create", parents=[common], help="create an Account",
        description="Create an Account from its full path, e.g. "
                    "Expenses:Groceries:Costco. Its parent must already exist "
                    "and be OPEN, and its type comes from the top-level "
                    "Account. Names are unique among siblings, ignoring case, "
                    "and can't contain : or #.")
    add_ledger(parser)
    parser.add_argument("path", metavar="PATH",
                        help="the new Account's path, under an existing parent")
    add_long_text(parser, "description", required=False)
    add_creator(parser)
    parser.set_defaults(build=build_account_create)

    parser = verbs.add_parser(
        "get", parents=[common], help="get an Account",
        description="Get an Account with its path, its own balance, and its "
                    "total: its balance plus everything beneath it.")
    add_ledger(parser)
    add_account_ref(parser)
    parser.set_defaults(build=lambda args: Request("get_account", account_params(args)))

    parser = verbs.add_parser(
        "list", parents=[common], help="list the Account tree",
        description="List every OPEN and CLOSED Account in the Ledger, or in "
                    "ACCOUNT and beneath it, in path order, each with its "
                    "balance and total, in one page. A DELETED Account "
                    "appears only in a dump.")
    add_ledger(parser)
    parser.add_argument("account", metavar="ACCOUNT", nargs="?",
                        help="list only this Account and its descendants")
    parser.add_argument("--status", choices=ACCOUNT_STATUSES,
                        help="only Accounts with this status")
    parser.set_defaults(build=build_account_list)

    parser = verbs.add_parser(
        "update", parents=[common], help="rename an Account or set its description",
        description="Rename an Account in place, change its description, or "
                    "both. Its id is unchanged, so its Transactions and Rules "
                    "follow it; only its path, and its descendants' paths, "
                    "change. An empty --description \"\" clears it. Top-level "
                    "Accounts can't be renamed. Given both, the rename is "
                    "written first; if the description then fails, the "
                    "rename stays.")
    add_ledger(parser)
    add_account_ref(parser)
    parser.add_argument("--name", help="the new name, unique among its siblings")
    add_long_text(parser, "description", required=False)
    add_version(parser)
    add_creator(parser)
    parser.set_defaults(build=build_account_update)

    parser = verbs.add_parser(
        "move", parents=[common], help="give an Account a new parent",
        description="Move an Account, and everything beneath it, under a new "
                    "parent of the same type. The parent must be OPEN, and "
                    "can't be the Account or one of its descendants. Its id "
                    "is unchanged. Top-level Accounts can't be moved.")
    add_ledger(parser)
    add_account_ref(parser)
    parser.add_argument("--parent", required=True, metavar="ACCOUNT",
                        help="the new parent, by path or id")
    add_version(parser)
    add_creator(parser)
    parser.set_defaults(build=lambda args: Request("move_account", versioned(args, {
        **account_params(args), "new_parent": args.parent,
        "creator": default_creator(args)})))

    parser = verbs.add_parser(
        "close", parents=[common], help="close an Account",
        description="Close an Account: nothing new can be recorded on it. An "
                    "Assets or Liabilities Account needs a zero balance "
                    "first; Income, Expenses and Equity Accounts can close "
                    "with any balance. It can't be closed while it has an "
                    "OPEN child. Top-level Accounts can't be closed.")
    add_ledger(parser)
    add_account_ref(parser)
    add_version(parser)
    parser.set_defaults(build=lambda args: Request("close_account", versioned(
        args, account_params(args))))

    parser = verbs.add_parser(
        "reopen", parents=[common], help="reopen a CLOSED Account",
        description="Reopen a CLOSED Account. Its parent must be OPEN.")
    add_ledger(parser)
    add_account_ref(parser)
    add_version(parser)
    parser.set_defaults(build=lambda args: Request("reopen_account", versioned(
        args, account_params(args))))

    parser = verbs.add_parser(
        "delete", parents=[common], help="delete an empty Account",
        description="Delete an Account that has no lines and no children, "
                    "freeing its name. Otherwise close it. Top-level Accounts "
                    "can't be deleted.")
    add_ledger(parser)
    add_account_ref(parser)
    add_version(parser)
    parser.set_defaults(build=lambda args: Request("delete_account", versioned(
        args, account_params(args))))


def build_account_create(args):
    parent, _, name = args.path.rpartition(":")
    if not parent or not name:
        raise UsageError(f"{args.path!r} is not a path under an existing "
                         "Account, like Expenses:Groceries; the top-level "
                         "Accounts come with the Ledger")
    params = {"ledger_id": default_ledger(args), "parent": parent, "name": name,
              "creator": default_creator(args)}
    if (description := long_text(args, "description")) is not None:
        params["description"] = description
    return Request("create_account", params)


def build_account_list(args):
    params = {"ledger_id": default_ledger(args)}
    return account_list(params, args.account, args.status)


def account_list(params, root, status):
    """The tree, or one subtree of it, as one page."""
    prefix = None
    if root is not None:
        account = yield from fetch(Request("get_account", {**params, "account": root}))
        if not isinstance(account, dict) or not isinstance(account.get("path"), str):
            raise malformed("get_account", "an Account with its path")
        prefix = account["path"]
    data = yield from fetch(Request("list_accounts", params))
    if not is_page(data):
        raise malformed("list_accounts", "a page of items")
    items = [item for item in data["items"]
             if (status is None or item.get("status") == status)
             and (prefix is None or in_subtree(item.get("path"), prefix))]
    return ok({"items": items, "cursor": None})


def in_subtree(path, prefix):
    return isinstance(path, str) and (path == prefix or path.startswith(prefix + ":"))


def build_account_update(args):
    description = long_text(args, "description")
    if args.name is None and description is None:
        raise UsageError("Nothing to update: pass --name, --description or "
                         "--description-file")
    params = account_params(args)
    steps = []
    if args.name is not None:
        steps.append(Request("rename_account", {
            **params, "name": args.name, "creator": default_creator(args)}))
    if description is not None:
        # An empty description clears it, as an empty --payee does.
        steps.append(Request("update_account", {
            **params, "description": description or None}))
    return account_update(steps, args.if_version)


def account_update(steps, if_version):
    """Each write in turn. With --if-version, the second is fenced on the
    version the first wrote, so nothing else can land between them."""
    data = None
    for index, request in enumerate(steps):
        if index and if_version is not None:
            if not isinstance(data, dict) or not isinstance(data.get("version"), int):
                raise malformed(steps[index - 1].operation,
                                "an Account with its version")
            if_version = data["version"]
        if if_version is not None:
            request.params["version"] = if_version
        data = yield from fetch(request)
    return ok(data)


# denas txn

def txn_params(args):
    return {"ledger_id": default_ledger(args), "txn_id": args.txn_id}


def add_txn_ref(parser):
    parser.add_argument("txn_id", metavar="TXN_ID", help="the Transaction's id")


def add_txn_commands(subparsers, common):
    txn = subparsers.add_parser(
        "txn", help="record, read, edit, clear and delete Transactions")
    verbs = txn.add_subparsers(title="commands", metavar="COMMAND", required=True)

    parser = verbs.add_parser(
        "add", parents=[common], help="record a Transaction",
        description="Record a Transaction. It must name at least two "
                    "different Accounts, all OPEN, with no zero amounts, and "
                    "balance: amounts on Assets and Expenses Accounts minus "
                    "those on Liabilities, Equity and Income Accounts sum to "
                    "zero. --balance works out the last line for you. It "
                    "needs review if it has a line on a top-level Account, "
                    "unless you say otherwise. At most 49 lines.")
    add_ledger(parser)
    parser.add_argument("--date", metavar="DATE",
                        help="YYYY-MM-DD (default: today, in your local time zone)")
    add_lines(parser, required=True, cleared=True)
    add_txn_fields(parser, tags_help="a tag; repeat for each, at most 20")
    add_review_flag(parser)
    add_creator(parser)
    parser.set_defaults(build=build_txn_add)

    parser = verbs.add_parser(
        "get", parents=[common], help="get a Transaction",
        description="Get a Transaction, ACTIVE or DELETED. --history adds "
                    "every write to it: who made it, and the whole "
                    "Transaction after it.")
    add_ledger(parser)
    add_txn_ref(parser)
    parser.add_argument("--history", action="store_true",
                        help="include its history, oldest first")
    parser.set_defaults(build=build_txn_get)

    parser = verbs.add_parser(
        "list", parents=[common], help="list Transactions by date",
        description="List the Ledger's Transactions by date, oldest first. "
                    "--from and --to are inclusive. --needs-review lists the "
                    "review queue instead. Deleted Transactions are not "
                    "listed.")
    add_ledger(parser)
    parser.add_argument("--from", dest="from_date", metavar="DATE",
                        help="earliest date, YYYY-MM-DD")
    parser.add_argument("--to", dest="to_date", metavar="DATE",
                        help="latest date, YYYY-MM-DD")
    parser.add_argument("--needs-review", action="store_true",
                        help="only Transactions that need review")
    parser.add_argument("--desc", action="store_true", help="newest first")
    add_paging(parser)
    parser.set_defaults(build=build_txn_list)

    parser = verbs.add_parser(
        "update", parents=[common], help="edit a Transaction",
        description="Change only what you pass. Lines given replace all its "
                    "lines, and are checked like a new Transaction's. --tag "
                    "replaces all its tags and --no-tags removes them; an "
                    "empty --payee \"\" or --memo \"\" clears it. The "
                    "needs-review flag stays as it was unless you pass one. "
                    "Lines on a CLOSED Account must keep their Account and "
                    "amount. A DELETED Transaction can't be edited.")
    add_ledger(parser)
    add_txn_ref(parser)
    parser.add_argument("--date", metavar="DATE", help="YYYY-MM-DD")
    add_lines(parser, required=False, cleared=True)
    parser.add_argument("--payee", help="who was paid or paid you")
    add_long_text(parser, "memo", required=False)
    tags = parser.add_mutually_exclusive_group()
    tags.add_argument("--tag", action="append", metavar="TAG",
                      help="a tag; repeat for each. Replaces all its tags.")
    tags.add_argument("--no-tags", action="store_true", help="remove all its tags")
    add_review_flag(parser)
    add_version(parser)
    add_creator(parser)
    parser.set_defaults(build=build_txn_update)

    parser = verbs.add_parser(
        "clear", parents=[common], help="mark lines cleared (reconciled)",
        description="Mark a Transaction's lines on ACCOUNT as cleared, "
                    "meaning the bank agrees with them, or all its lines "
                    "without --account. --undo marks them uncleared. Works "
                    "on lines on a CLOSED Account too.")
    add_ledger(parser)
    add_txn_ref(parser)
    parser.add_argument("--account", metavar="ACCOUNT",
                        help="only the lines on this Account, by path or id")
    parser.add_argument("--undo", action="store_true", help="mark them uncleared")
    add_version(parser)
    add_creator(parser)
    parser.set_defaults(build=build_txn_clear)

    parser = verbs.add_parser(
        "delete", parents=[common], help="delete a Transaction",
        description="Delete a Transaction, reversing it out of the balances. "
                    "It stays readable with txn get, and in dumps, as "
                    "DELETED. A Transaction with a line on a CLOSED Account "
                    "can't be deleted until the Account is reopened.")
    add_ledger(parser)
    add_txn_ref(parser)
    add_version(parser)
    add_creator(parser)
    parser.set_defaults(build=lambda args: Request("delete_transaction", versioned(
        args, {**txn_params(args), "creator": default_creator(args)})))


def txn_fields(args):
    """--payee, --memo and the review flag, as given. An empty payee or memo
    is sent as null, which is how denas-base clears one."""
    fields = {}
    if args.payee is not None:
        fields["payee"] = args.payee or None
    if (memo := long_text(args, "memo")) is not None:
        fields["memo"] = memo or None
    # A Rule's occurrences take no review flag of their own.
    if getattr(args, "needs_review", None) is not None:
        fields["needs_review"] = args.needs_review
    return fields


def local_today():
    """Today where the caller is: a Transaction's date has no time zone, so
    the one that matters is the caller's."""
    return datetime.datetime.now().astimezone().date().isoformat()


def build_txn_add(args):
    ledger_id = default_ledger(args)
    params = {"ledger_id": ledger_id,
              "txn_date": args.date or local_today(),
              "creator": default_creator(args), **txn_fields(args)}
    if args.tag:
        params["tags"] = args.tag
    return write_with_lines("create_transaction", params, line_spec(args))


def write_with_lines(operation, params, spec):
    lines = yield from resolve_lines(params["ledger_id"], spec)
    return (yield Request(operation, {**params, "lines": lines}))


def build_txn_get(args):
    return txn_get(txn_params(args), args.history)


def txn_get(params, history):
    """The Transaction, with its history decoded or without it at all.

    A Transaction as stored carries its history compressed, which is no use
    to a reader; get_transaction_history is what decodes it.
    """
    txn = yield from fetch(Request("get_transaction", params))
    if not isinstance(txn, dict):
        raise malformed("get_transaction", "a Transaction")
    txn = {key: value for key, value in txn.items() if key != "history"}
    if history:
        data = yield from fetch(Request("get_transaction_history", params))
        if not is_page(data):
            raise malformed("get_transaction_history", "a page of items")
        txn["history"] = data["items"]
    return ok(txn)


def build_txn_list(args):
    params = {"ledger_id": default_ledger(args)}
    if args.from_date is not None:
        params["start_date"] = args.from_date
    if args.to_date is not None:
        params["end_date"] = args.to_date
    if args.desc:
        params["newest_first"] = True
    operation = "list_review_queue" if args.needs_review else "list_transactions"
    return paged(args, operation, params)


def build_txn_update(args):
    params = {**txn_params(args), "creator": default_creator(args), **txn_fields(args)}
    if args.date is not None:
        params["txn_date"] = args.date
    if args.tag:
        params["tags"] = args.tag
    elif args.no_tags:
        params["tags"] = []
    versioned(args, params)
    spec = line_spec(args)
    if spec is None:
        if set(params) <= {"ledger_id", "txn_id", "creator", "version"}:
            raise UsageError("Nothing to update: pass --date, lines, --payee, "
                             "--memo, --tag, --no-tags or a review flag")
        return Request("edit_transaction", params)
    return write_with_lines("edit_transaction", params, spec)


def build_txn_clear(args):
    return txn_clear(txn_params(args), account=args.account, cleared=not args.undo,
                     creator=default_creator(args), if_version=args.if_version)


def txn_clear(params, *, account, cleared, creator, if_version):
    """Read the Transaction, set the cleared flags, write its lines back.

    The write is fenced on the version read, so lines changed by someone
    else in between are never overwritten. Without --if-version, a write
    that loses that race applied nothing and is simply tried again from a
    fresh read.
    """
    account_id = None
    if account is not None:
        found = yield from fetch(Request("get_account", {
            "ledger_id": params["ledger_id"], "account": account}))
        if not is_account(found):
            raise malformed("get_account", "an Account")
        account_id = found["account_id"]

    attempts = 1 if if_version is not None else CLEAR_ATTEMPTS
    for _ in range(attempts):
        txn = yield from fetch(Request("get_transaction", params))
        if not is_transaction(txn):
            raise malformed("get_transaction", "a Transaction with its lines")
        if account_id is not None and all(
                line["account_id"] != account_id for line in txn["lines"]):
            return error(NO_MATCHING_LINE, f"Transaction {params['txn_id']} has "
                                           f"no line on {account}")
        lines = [{"account": line["account_id"], "amount": line["amount"],
                  "cleared": (cleared if account_id in (None, line["account_id"])
                              else line.get("cleared", False))}
                 for line in txn["lines"]]
        envelope = yield Request("edit_transaction", {
            **params, "creator": creator, "lines": lines,
            "version": if_version if if_version is not None else txn["version"]})
        if envelope["ok"] or envelope["error"]["type"] != VERSION_CONFLICT:
            return envelope
    return envelope


def is_transaction(data):
    return (isinstance(data, dict) and isinstance(data.get("version"), int)
            and isinstance(data.get("lines"), list)
            and all(isinstance(line, dict) and "account_id" in line
                    and "amount" in line for line in data["lines"]))


# denas rule

def rule_params(args):
    return {"ledger_id": default_ledger(args), "rule_id": args.rule_id}


def add_rule_ref(parser):
    parser.add_argument("rule_id", metavar="RULE_ID", help="the Rule's id")


def add_rule_commands(subparsers, common):
    rule = subparsers.add_parser(
        "rule", help="create, read, rename, retry and end Recurring Rules")
    verbs = rule.add_subparsers(title="commands", metavar="COMMAND", required=True)

    parser = verbs.add_parser(
        "create", parents=[common], help="create a Recurring Rule",
        description="Create a Rule that records the same Transaction on a "
                    "schedule, dated each occurrence, with these lines, "
                    "uncleared. The lines are checked like a new "
                    "Transaction's. Occurrences already due are created "
                    "straight away, at most 100 (reported in num_created); "
                    "the daily run creates the rest. Its schedule and lines "
                    "can't be changed: end it and create a new one.")
    add_ledger(parser)
    parser.add_argument("--name", required=True)
    parser.add_argument("--rrule", required=True, metavar="RRULE",
                        help="an RFC 5545 RRULE, e.g. FREQ=MONTHLY;BYMONTHDAY=15. "
                             "End it with UNTIL or COUNT, or leave it open.")
    parser.add_argument("--start", required=True, metavar="DATE",
                        help="the first possible occurrence, YYYY-MM-DD")
    add_lines(parser, required=True, cleared=False)
    add_txn_fields(parser, tags_help="a tag for each occurrence; repeat for each")
    add_creator(parser)
    parser.set_defaults(build=build_rule_create)

    parser = verbs.add_parser("get", parents=[common], help="get a Rule")
    add_ledger(parser)
    add_rule_ref(parser)
    parser.set_defaults(build=lambda args: Request("get_rule", rule_params(args)))

    parser = verbs.add_parser(
        "list", parents=[common], help="list Rules, oldest first",
        description="List the Ledger's Rules, in the order they were "
                    "created. A FAILED Rule has stopped; nothing else tells "
                    "you, so check --status FAILED. With --status, a page "
                    "may hold fewer items than --limit, or none, and still "
                    "have a cursor.")
    add_ledger(parser)
    parser.add_argument("--status", choices=RULE_STATUSES,
                        help="only Rules with this status")
    add_paging(parser)
    parser.set_defaults(build=build_rule_list)

    parser = verbs.add_parser(
        "update", parents=[common], help="rename a Rule",
        description="Rename a Rule, in any status. Its name is the only "
                    "thing that can change.")
    add_ledger(parser)
    add_rule_ref(parser)
    parser.add_argument("--name", required=True)
    add_version(parser)
    parser.set_defaults(build=lambda args: Request("rename_rule", versioned(args, {
        **rule_params(args), "name": args.name})))

    parser = verbs.add_parser(
        "retry", parents=[common], help="retry a FAILED Rule",
        description="Make a FAILED Rule ACTIVE again and create every "
                    "occurrence it missed, at most 100 now (reported in "
                    "num_created); the daily run creates the rest. If one "
                    "still can't be created, it fails again and says why.")
    add_ledger(parser)
    add_rule_ref(parser)
    add_version(parser)
    add_creator(parser)
    parser.set_defaults(build=lambda args: catch_up(Request("retry_rule", versioned(
        args, {**rule_params(args), "creator": default_creator(args)}))))

    parser = verbs.add_parser(
        "end", parents=[common], help="end a Rule",
        description="End an ACTIVE or FAILED Rule; it will never create "
                    "another Transaction. Ending a FAILED Rule gives up the "
                    "occurrences it missed. ENDED is final. The "
                    "Transactions it created are unchanged.")
    add_ledger(parser)
    add_rule_ref(parser)
    add_version(parser)
    parser.set_defaults(build=lambda args: Request("end_rule", versioned(
        args, rule_params(args))))


def build_rule_create(args):
    try:
        rrule, end_date, count = split_rrule(args.rrule)
    except LinesError as exc:
        raise UsageError(str(exc)) from exc
    params = {"ledger_id": default_ledger(args), "name": args.name,
              "rrule": rrule, "start_date": args.start,
              "creator": default_creator(args),
              **{k: v for k, v in txn_fields(args).items() if v is not None}}
    if end_date is not None:
        params["end_date"] = end_date
    if count is not None:
        params["count"] = count
    if args.tag:
        params["tags"] = args.tag
    spec = line_spec(args)
    return rule_create(params, spec)


def rule_create(params, spec):
    lines = yield from resolve_lines(params["ledger_id"], spec)
    return (yield from catch_up(Request("create_rule", {**params, "lines": lines})))


def catch_up(request):
    """Send a create or retry, and say how many occurrences it created."""
    envelope = yield request
    data = envelope.get("data")
    if envelope["ok"] and isinstance(data, dict) and isinstance(data.get("txn_ids"), list):
        envelope = ok({**data, "num_created": len(data["txn_ids"])})
    return envelope


def build_rule_list(args):
    request = paged(args, "list_rules", {"ledger_id": default_ledger(args)})
    if args.status is None:
        return request
    return rule_list(request, args.status)


def rule_list(request, status):
    data = yield from fetch(request)
    if not is_page(data):
        raise malformed("list_rules", "a page of items")
    return ok({"items": [item for item in data["items"]
                         if isinstance(item, dict) and item.get("status") == status],
               "cursor": data["cursor"]})


# denas dump

def add_dump(subparsers, common):
    parser = subparsers.add_parser(
        "dump", parents=[common], help="everything in a Ledger, or changed since",
        description="Return everything in the Ledger, or with --since "
                    "everything changed since then, including DELETED "
                    "Accounts and Transactions. A page may be empty and "
                    "still have a cursor; keep going until the cursor is "
                    "null, or use --all. To keep a copy up to date, start "
                    "each dump a little before the newest updated_at you "
                    "have, and keep the newest copy of each item by "
                    "updated_at.")
    add_ledger(parser)
    parser.add_argument("--since", metavar="TIMESTAMP",
                        help="UTC, in the same form as updated_at")
    add_paging(parser)
    parser.set_defaults(build=build_dump)


def build_dump(args):
    params = {"ledger_id": default_ledger(args)}
    if args.since is not None:
        params["since"] = args.since
    return paged(args, "dump_ledger", params)


def build_parser():
    common = common_options()
    parser = ArgumentParser(
        prog="denas", parents=[common],
        description="Agent-friendly CLI for DENAS, a double-entry ledger. "
                    "Prints one JSON envelope on stdout; exit status 0 ok, 1 "
                    "rejected by DENAS, 2 usage error, 3 transport or server "
                    "fault (a write may or may not have been applied), 4 "
                    "transient conflict (retry unchanged).")
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {version('denas-cli')}")
    subparsers = parser.add_subparsers(title="commands", metavar="COMMAND",
                                       required=True)
    add_ledger_commands(subparsers, common)
    add_account_commands(subparsers, common)
    add_txn_commands(subparsers, common)
    add_rule_commands(subparsers, common)
    add_dump(subparsers, common)
    add_invoke(subparsers, common)
    return parser


def resolve_function_name(args):
    """Flags win over environment variables; a function name wins over an env."""
    if name := getattr(args, "function_name", None):
        return name
    if env := getattr(args, "env", None):
        return env + FUNCTION_SUFFIX
    if name := os.environ.get("DENAS_FUNCTION_NAME"):
        return name
    if env := os.environ.get("DENAS_ENV"):
        return env + FUNCTION_SUFFIX
    raise UsageError("No function to invoke: pass --env or --function-name, "
                     "or set DENAS_ENV or DENAS_FUNCTION_NAME")


def parse(argv):
    """Parse argv into (args, plan) without touching AWS or the network.

    A plan is one Request, or a generator of the steps a multi-step command
    takes; see drive(). Anything wrong with the command line, including a
    file that can't be read, is a UsageError raised here, before anything
    has been sent.
    """
    args = build_parser().parse_args(argv)
    return args, args.build(args)


def exit_code(envelope):
    if envelope["ok"]:
        return EXIT_OK
    error_type = envelope["error"]["type"]
    if error_type == USAGE_ERROR:
        return EXIT_USAGE
    if error_type in FAULT_ERRORS:
        return EXIT_FAULT
    if error_type in TRANSIENT_ERRORS:
        return EXIT_TRANSIENT
    return EXIT_REJECTED


def collect_pages(invoker, request):
    """Follow cursors to the end; one envelope holding every page's items.

    Stops at the first failed page and returns that failure, since a partial
    list would read as a complete one.
    """
    params = request.params
    items = []
    while True:
        envelope = invoker.invoke(request.operation, params)
        if not envelope["ok"]:
            return envelope
        if not is_page(envelope["data"]):
            return error(INVOKE_ERROR, "Response is not a page of items")
        items.extend(envelope["data"]["items"])
        if envelope["data"]["cursor"] is None:
            return ok({"items": items, "cursor": None})
        params = {**params, "cursor": envelope["data"]["cursor"]}


def is_page(data):
    return (isinstance(data, dict) and isinstance(data.get("items"), list)
            and isinstance(data.get("cursor"), (str, type(None))))


def drive(plan, perform_step):
    """Carry out what parse() produced and return the envelope to print.

    A multi-step command is a generator: it yields a Request and gets that
    Request's envelope back, and the envelope it returns, or the one it
    halts with, is the one to print. Keeping the steps as data, and the
    sending of them in perform_step, is what lets the tests watch every
    operation such a command sends without reaching AWS.
    """
    if isinstance(plan, Request):
        return perform_step(plan)
    envelope = None
    while True:
        try:
            step = plan.send(envelope)
        except StopIteration as done:
            return done.value
        except Halt as halt:
            return halt.envelope
        envelope = perform_step(step)


def perform(invoker, step):
    if step.all_pages:
        return collect_pages(invoker, step)
    return invoker.invoke(step.operation, step.params)


def emit(envelope, *, pretty=False):
    print(json.dumps(envelope, indent=2 if pretty else None))


def main(argv=None, *, make_invoker=Invoker):
    try:
        args, plan = parse(argv)
        invoker = make_invoker(resolve_function_name(args),
                               profile=getattr(args, "profile", None),
                               region=getattr(args, "region", None))
    except (UsageError, ProfileNotFound) as exc:
        emit(error(USAGE_ERROR, str(exc)))
        return EXIT_USAGE

    envelope = drive(plan, lambda step: perform(invoker, step))
    emit(envelope, pretty=getattr(args, "pretty", False))
    return exit_code(envelope)
