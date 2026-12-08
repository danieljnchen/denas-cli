# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""How each subcommand's arguments become operations and their params."""

import datetime

import pytest

from denas_cli import cli

TXN = "0199f3a1-0000-7000-8000-000000000000"
RULE = "0199f3a2-0000-7000-8000-000000000000"
CHECKING = "0199f3a3-0000-7000-8000-000000000001"
VISA = "0199f3a3-0000-7000-8000-000000000002"
GROCERIES = "0199f3a3-0000-7000-8000-000000000003"
OPENING = "0199f3a3-0000-7000-8000-000000000004"
LIABILITIES = "0199f3a3-0000-7000-8000-000000000005"


def ok(data=None):
    return {"ok": True, "data": data}


def failed(error_type, message="m"):
    return {"ok": False, "error": {"type": error_type, "message": message}}


def page(items, cursor=None):
    return ok({"items": items, "cursor": cursor})


def account(account_id, account_type, path="X:Y", **fields):
    return ok({"account_id": account_id, "account_type": account_type,
               "path": path, **fields})


@pytest.fixture(autouse=True)
def ledger_and_creator(monkeypatch):
    monkeypatch.setenv("DENAS_LEDGER", "home")
    monkeypatch.setenv("DENAS_CREATOR", "alice")


@pytest.fixture
def call(run):
    """Run a subcommand against dev and return the one (operation, params) sent."""
    def call(*argv):
        code, out, invoker = run(["--env", "dev", *argv])
        assert code == cli.EXIT_OK, out
        [sent] = invoker.calls
        return sent
    return call


@pytest.fixture
def calls(run):
    """Run a multi-step subcommand; (exit code, output, every call sent)."""
    def calls(argv, responses):
        code, out, invoker = run(["--env", "dev", *argv], responses)
        return code, out, invoker.calls
    return calls


@pytest.fixture
def usage_error(run):
    def usage_error(*argv):
        code, out, invoker = run(["--env", "dev", *argv])
        assert code == cli.EXIT_USAGE, out
        assert out["error"]["type"] == cli.USAGE_ERROR
        assert invoker.calls == []
        return out["error"]["message"]
    return usage_error


# Ledger and creator defaults

def test_ledger_flag_beats_the_environment(call):
    assert call("account", "get", "Assets", "--ledger", "biz") == (
        "get_account", {"ledger_id": "biz", "account": "Assets"})


def test_no_ledger_is_usage_error(usage_error, monkeypatch):
    monkeypatch.delenv("DENAS_LEDGER")
    assert "DENAS_LEDGER" in usage_error("account", "get", "Assets")


def test_creator_flag_beats_the_environment(call):
    _, params = call("txn", "delete", TXN, "--creator", "bot")
    assert params["creator"] == "bot"


def test_no_creator_is_usage_error(usage_error, monkeypatch):
    monkeypatch.delenv("DENAS_CREATOR")
    assert "DENAS_CREATOR" in usage_error("txn", "delete", TXN)


# denas ledger

def test_ledger_create(call):
    assert call("ledger", "create", "home", "--name", "Home", "--description",
                "Household books", "--currency", "USD", "--decimals", "2") == (
        "create_ledger", {"ledger_id": "home", "name": "Home",
                          "description": "Household books", "currency": "USD",
                          "decimals": 2, "creator": "alice"})


def test_ledger_create_description_from_a_file(call, tmp_path):
    path = tmp_path / "d.txt"
    path.write_text("Long\ntext")
    _, params = call("ledger", "create", "home", "--name", "Home", "--description-file",
                     str(path), "--currency", "USD", "--decimals", "2")
    assert params["description"] == "Long\ntext"


def test_ledger_create_needs_a_description(usage_error):
    usage_error("ledger", "create", "home", "--name", "Home", "--currency", "USD",
                "--decimals", "2")


def test_ledger_get_and_list(call):
    assert call("ledger", "get", "home") == ("get_ledger", {"ledger_id": "home"})
    assert call("ledger", "list") == ("list_ledgers", {})
    assert call("ledger", "list", "--limit", "10", "--cursor", "c1") == (
        "list_ledgers", {"limit": 10, "cursor": "c1"})


def test_ledger_update(call):
    assert call("ledger", "update", "home", "--name", "N", "--if-version", "3") == (
        "update_ledger", {"ledger_id": "home", "name": "N", "version": 3})
    assert call("ledger", "update", "home", "--description", "") == (
        "update_ledger", {"ledger_id": "home", "description": ""})


def test_ledger_update_needs_a_field(usage_error):
    assert "Nothing to update" in usage_error("ledger", "update", "home")


# denas account

def test_account_create(call):
    assert call("account", "create", "Expenses:Groceries:Costco") == (
        "create_account", {"ledger_id": "home", "parent": "Expenses:Groceries",
                           "name": "Costco", "creator": "alice"})
    _, params = call("account", "create", "Equity:Opening Balances",
                     "--description", "Start")
    assert (params["parent"], params["name"], params["description"]) == (
        "Equity", "Opening Balances", "Start")


@pytest.mark.parametrize("path", ["Assets", "Assets:", ":Checking"])
def test_account_create_needs_a_parent(usage_error, path):
    assert "top-level" in usage_error("account", "create", path)


def test_account_get(call):
    assert call("account", "get", "Expenses:Groceries") == (
        "get_account", {"ledger_id": "home", "account": "Expenses:Groceries"})


TREE = [
    {"path": "Assets", "status": "OPEN"},
    {"path": "Assets:Checking", "status": "OPEN"},
    {"path": "Assets:Checking:Joint", "status": "CLOSED"},
    {"path": "Assets:CheckingOld", "status": "CLOSED"},
    {"path": "Expenses", "status": "OPEN"},
]


def test_account_list_is_one_page(calls):
    code, out, sent = calls(["account", "list"], [page(TREE)])
    assert code == cli.EXIT_OK
    assert out == ok({"items": TREE, "cursor": None})
    assert sent == [("list_accounts", {"ledger_id": "home"})]


def test_account_list_by_status(calls):
    _, out, _ = calls(["account", "list", "--status", "CLOSED"], [page(TREE)])
    assert [item["path"] for item in out["data"]["items"]] == [
        "Assets:Checking:Joint", "Assets:CheckingOld"]


def test_account_list_subtree(calls):
    # By id, so the path to filter on comes from the Account; a sibling whose
    # name merely starts the same is not beneath it.
    _, out, sent = calls(["account", "list", CHECKING],
                         [account(CHECKING, "ASSET", "Assets:Checking"), page(TREE)])
    assert [item["path"] for item in out["data"]["items"]] == [
        "Assets:Checking", "Assets:Checking:Joint"]
    assert sent == [("get_account", {"ledger_id": "home", "account": CHECKING}),
                    ("list_accounts", {"ledger_id": "home"})]


def test_account_list_subtree_that_does_not_exist(calls):
    code, out, sent = calls(["account", "list", "Assets:Nope"],
                            [failed("DDBMissingError")])
    assert code == cli.EXIT_REJECTED
    assert out["error"]["type"] == "DDBMissingError"
    assert len(sent) == 1


def test_account_list_takes_no_paging(usage_error):
    usage_error("account", "list", "--all")


def test_account_update_description(call):
    assert call("account", "update", "Assets:Checking", "--description", "Main") == (
        "update_account", {"ledger_id": "home", "account": "Assets:Checking",
                           "description": "Main"})


def test_account_update_empty_description_clears_it(call):
    _, params = call("account", "update", "Assets:Checking", "--description", "")
    assert params["description"] is None


def test_account_update_name(call):
    assert call("account", "update", "Assets:Checking", "--name", "Chase",
                "--if-version", "4") == (
        "rename_account", {"ledger_id": "home", "account": "Assets:Checking",
                           "name": "Chase", "creator": "alice", "version": 4})


def test_account_update_both_renames_first(calls):
    code, out, sent = calls(
        ["account", "update", "Assets:Checking", "--name", "Chase",
         "--description", "Main"],
        [ok({"version": 2}), ok({"version": 3, "description": "Main"})])
    assert code == cli.EXIT_OK
    assert out == ok({"version": 3, "description": "Main"})
    assert [op for op, _ in sent] == ["rename_account", "update_account"]
    assert "version" not in sent[1][1]


def test_account_update_both_fences_the_second_write_on_the_first(calls):
    _, _, sent = calls(
        ["account", "update", "Assets:Checking", "--name", "Chase",
         "--description", "Main", "--if-version", "4"],
        [ok({"version": 5}), ok({"version": 6})])
    assert [params["version"] for _, params in sent] == [4, 5]


def test_account_update_stops_if_the_rename_fails(calls):
    code, _, sent = calls(
        ["account", "update", "Assets:Checking", "--name", "Visa",
         "--description", "Main"], [failed("DDBExistsError")])
    assert code == cli.EXIT_REJECTED
    assert len(sent) == 1


def test_account_update_needs_a_field(usage_error):
    assert "Nothing to update" in usage_error("account", "update", "Assets:Checking")


def test_account_move(call):
    assert call("account", "move", "Expenses:Costco", "--parent",
                "Expenses:Groceries") == (
        "move_account", {"ledger_id": "home", "account": "Expenses:Costco",
                         "new_parent": "Expenses:Groceries", "creator": "alice"})


@pytest.mark.parametrize("verb", ["close", "reopen", "delete"])
def test_account_lifecycle(call, verb):
    assert call("account", verb, "Assets:Old", "--if-version", "2") == (
        f"{verb}_account", {"ledger_id": "home", "account": "Assets:Old",
                            "version": 2})


# denas txn add

def test_txn_add(call):
    assert call("txn", "add", "--date", "2026-12-03", "--payee", "Costco",
                "--line", "Expenses:Groceries=8000", "--line", "Liabilities:Visa=8000",
                "--memo", "Weekly shop", "--tag", "food", "--tag", "costco",
                "--needs-review") == (
        "create_transaction", {
            "ledger_id": "home", "txn_date": "2026-12-03", "creator": "alice",
            "payee": "Costco", "memo": "Weekly shop", "needs_review": True,
            "tags": ["food", "costco"],
            "lines": [{"account": "Expenses:Groceries", "amount": 8000},
                      {"account": "Liabilities:Visa", "amount": 8000}]})


def test_txn_add_defaults_to_today(call):
    _, params = call("txn", "add", "--line", "A:B=1", "--line", "C:D=1")
    assert params["txn_date"] == datetime.datetime.now().astimezone().date().isoformat()
    assert "needs_review" not in params


def test_txn_add_splits_a_line_at_the_last_equals(call):
    _, params = call("txn", "add", "--line", "Expenses:a=b=-5", "--line", "Assets:X=+5")
    assert params["lines"] == [{"account": "Expenses:a=b", "amount": -5},
                               {"account": "Assets:X", "amount": 5}]


@pytest.mark.parametrize("line", ["Expenses:Food", "=5", "Expenses:Food=80.00",
                                  "Expenses:Food=", "Expenses:Food=1e3"])
def test_txn_add_rejects_a_malformed_line(usage_error, line):
    usage_error("txn", "add", "--line", line, "--line", "Assets:X=1")


def test_txn_add_needs_lines(usage_error):
    assert "No lines" in usage_error("txn", "add")


def test_txn_add_review_flags_are_exclusive(usage_error):
    usage_error("txn", "add", "--line", "A:B=1", "--needs-review", "--no-needs-review")


def test_txn_add_lines_file(call, tmp_path):
    path = tmp_path / "lines.json"
    path.write_text('[{"account": "Assets:Checking", "amount": -5, "cleared": true},'
                    ' {"account": "Expenses:Fees", "amount": 5}]')
    _, params = call("txn", "add", "--lines-file", str(path))
    assert params["lines"] == [
        {"account": "Assets:Checking", "amount": -5, "cleared": True},
        {"account": "Expenses:Fees", "amount": 5}]


def test_txn_add_lines_from_stdin(call, stdin):
    stdin('[{"account": "A:B", "amount": 1}]')
    _, params = call("txn", "add", "--lines-file", "-")
    assert params["lines"] == [{"account": "A:B", "amount": 1}]


@pytest.mark.parametrize("content", ["{", '{"account": "A"}'])
def test_txn_add_rejects_a_lines_file_that_is_not_a_list(usage_error, tmp_path, content):
    path = tmp_path / "lines.json"
    path.write_text(content)
    usage_error("txn", "add", "--lines-file", str(path))


@pytest.mark.parametrize("extra", [["--line", "A:B=1"], ["--balance", "A:B"],
                                   ["--cleared", "A:B"]])
def test_txn_add_lines_file_stands_alone(usage_error, tmp_path, extra):
    path = tmp_path / "lines.json"
    path.write_text("[]")
    usage_error("txn", "add", "--lines-file", str(path), *extra)


def test_txn_add_balance_needs_lines(usage_error):
    assert "--balance" in usage_error("txn", "add", "--balance", "Liabilities:Visa")


def test_txn_add_balance(calls):
    code, _, sent = calls(
        ["txn", "add", "--date", "2026-12-03", "--line", "Expenses:Groceries=8000",
         "--balance", "Liabilities:Visa"],
        [account(GROCERIES, "EXPENSE"), account(VISA, "LIABILITY"), ok()])
    assert code == cli.EXIT_OK
    assert sent[:2] == [
        ("get_account", {"ledger_id": "home", "account": "Expenses:Groceries"}),
        ("get_account", {"ledger_id": "home", "account": "Liabilities:Visa"})]
    operation, params = sent[2]
    assert operation == "create_transaction"
    # A card purchase is positive on both the expense and the card, and the
    # lines name the Accounts by the ids that were read.
    assert params["lines"] == [{"account": GROCERIES, "amount": 8000},
                               {"account": VISA, "amount": 8000}]


@pytest.mark.parametrize(("lines", "types", "balance_type", "expected"), [
    # Opening balance: assets up, equity up.
    (["Assets:Checking=250000"], ["ASSET"], "EQUITY", 250000),
    # Paying the card from checking: both go down.
    (["Liabilities:Visa=-50000"], ["LIABILITY"], "ASSET", -50000),
    # A paycheck split between checking and taxes.
    (["Assets:Checking=7000", "Expenses:Tax=3000"], ["ASSET", "EXPENSE"],
     "INCOME", 10000),
    # A transfer between two asset Accounts.
    (["Assets:Savings=100"], ["ASSET"], "ASSET", -100),
    # A refund lands as negative expense.
    (["Assets:Checking=100"], ["ASSET"], "EXPENSE", -100),
])
def test_txn_add_balance_follows_the_equation(calls, lines, types, balance_type,
                                              expected):
    ids = [f"0199f3a3-0000-7000-8000-00000000010{i}" for i in range(len(lines))]
    responses = [account(i, t) for i, t in zip(ids, types)]
    responses += [account(OPENING, balance_type), ok()]
    argv = ["txn", "add"]
    for line in lines:
        argv += ["--line", line]
    _, _, sent = calls([*argv, "--balance", "Other:Account"], responses)
    assert sent[-1][1]["lines"][-1] == {"account": OPENING, "amount": expected}


def test_txn_add_balance_with_nothing_to_balance(calls):
    code, out, sent = calls(
        ["txn", "add", "--line", "Expenses:A=5", "--line", "Liabilities:B=5",
         "--balance", "Liabilities:Visa"],
        [account(GROCERIES, "EXPENSE"), account(LIABILITIES, "LIABILITY"),
         account(VISA, "LIABILITY")])
    assert code == cli.EXIT_USAGE
    assert out["error"]["type"] == cli.USAGE_ERROR
    assert "already balance" in out["error"]["message"]
    assert [op for op, _ in sent] == ["get_account"] * 3


def test_txn_add_reads_each_account_once(calls):
    _, _, sent = calls(
        ["txn", "add", "--line", "Expenses:A=5", "--line", "Expenses:A=5",
         "--balance", "Liabilities:Visa", "--cleared", "Liabilities:Visa"],
        [account(GROCERIES, "EXPENSE"), account(VISA, "LIABILITY"), ok()])
    assert [op for op, _ in sent] == ["get_account", "get_account", "create_transaction"]


def test_txn_add_balance_stops_on_a_missing_account(calls):
    code, out, sent = calls(
        ["txn", "add", "--line", "Expenses:Nope=5", "--balance", "Liabilities:Visa"],
        [failed("DDBMissingError")])
    assert code == cli.EXIT_REJECTED
    assert out["error"]["type"] == "DDBMissingError"
    assert len(sent) == 1


def test_txn_add_balance_reports_an_account_without_a_type(calls):
    code, out, _ = calls(
        ["txn", "add", "--line", "Expenses:A=5", "--balance", "Liabilities:Visa"],
        [ok({"account_id": GROCERIES})])
    assert code == cli.EXIT_FAULT
    assert out["error"]["type"] == "InvokeError"


def test_txn_add_cleared(calls):
    # Named by path on the line and by id in --cleared: matched by Account.
    _, _, sent = calls(
        ["txn", "add", "--line", "Expenses:Groceries=8000", "--line",
         "Liabilities:Visa=8000", "--cleared", VISA],
        [account(GROCERIES, "EXPENSE"), account(VISA, "LIABILITY"),
         account(VISA, "LIABILITY"), ok()])
    assert sent[-1][1]["lines"] == [
        {"account": GROCERIES, "amount": 8000},
        {"account": VISA, "amount": 8000, "cleared": True}]


def test_txn_add_cleared_the_balance_line(calls):
    _, _, sent = calls(
        ["txn", "add", "--line", "Expenses:Groceries=8000", "--balance",
         "Liabilities:Visa", "--cleared", "liabilities:visa"],
        [account(GROCERIES, "EXPENSE"), account(VISA, "LIABILITY"),
         account(VISA, "LIABILITY"), ok()])
    assert sent[-1][1]["lines"][-1] == {"account": VISA, "amount": 8000,
                                        "cleared": True}


def test_txn_add_cleared_account_without_a_line(calls):
    code, out, sent = calls(
        ["txn", "add", "--line", "Expenses:Groceries=8000", "--line",
         "Liabilities:Visa=8000", "--cleared", "Assets:Checking"],
        [account(GROCERIES, "EXPENSE"), account(VISA, "LIABILITY"),
         account(CHECKING, "ASSET")])
    assert code == cli.EXIT_USAGE
    assert "Assets:Checking" in out["error"]["message"]
    assert all(op == "get_account" for op, _ in sent)


# denas txn get / list

def test_txn_get_drops_the_compressed_history(calls):
    _, out, sent = calls(["txn", "get", TXN],
                         [ok({"txn_id": TXN, "history": "H4sIAAAA"})])
    assert out == ok({"txn_id": TXN})
    assert sent == [("get_transaction", {"ledger_id": "home", "txn_id": TXN})]


def test_txn_get_history(calls):
    history = [{"at": "t", "creator": "alice", "version": 1, "transaction": {}}]
    _, out, sent = calls(["txn", "get", TXN, "--history"],
                         [ok({"txn_id": TXN, "history": "H4sIAAAA"}), page(history)])
    assert out == ok({"txn_id": TXN, "history": history})
    assert [op for op, _ in sent] == ["get_transaction", "get_transaction_history"]


def test_txn_list(call):
    assert call("txn", "list") == ("list_transactions", {"ledger_id": "home"})
    assert call("txn", "list", "--from", "2026-12-01", "--to", "2026-12-31",
                "--desc", "--limit", "10", "--cursor", "c1") == (
        "list_transactions", {"ledger_id": "home", "start_date": "2026-12-01",
                              "end_date": "2026-12-31", "newest_first": True,
                              "limit": 10, "cursor": "c1"})


def test_txn_list_review_queue(call):
    assert call("txn", "list", "--needs-review", "--from", "2026-12-01") == (
        "list_review_queue", {"ledger_id": "home", "start_date": "2026-12-01"})


# denas txn update

def test_txn_update_sends_only_what_is_given(call):
    assert call("txn", "update", TXN, "--memo", "Fixed", "--if-version", "3") == (
        "edit_transaction", {"ledger_id": "home", "txn_id": TXN, "creator": "alice",
                             "memo": "Fixed", "version": 3})


def test_txn_update_everything(call):
    assert call("txn", "update", TXN, "--date", "2026-12-04", "--line", "A:B=1",
                "--line", "C:D=1", "--payee", "", "--memo", "", "--tag", "x",
                "--no-needs-review") == (
        "edit_transaction", {"ledger_id": "home", "txn_id": TXN, "creator": "alice",
                             "txn_date": "2026-12-04", "payee": None, "memo": None,
                             "needs_review": False, "tags": ["x"],
                             "lines": [{"account": "A:B", "amount": 1},
                                       {"account": "C:D", "amount": 1}]})


def test_txn_update_no_tags(call):
    _, params = call("txn", "update", TXN, "--no-tags")
    assert params["tags"] == []


def test_txn_update_tag_and_no_tags_are_exclusive(usage_error):
    usage_error("txn", "update", TXN, "--tag", "x", "--no-tags")


def test_txn_update_needs_a_change(usage_error):
    assert "Nothing to update" in usage_error("txn", "update", TXN, "--if-version", "2")


def test_txn_update_cleared_needs_lines(usage_error):
    assert "--line" in usage_error("txn", "update", TXN, "--cleared", "Liabilities:Visa")


def test_txn_update_moves_a_purchase_to_the_right_card(calls):
    _, _, sent = calls(
        ["txn", "update", TXN, "--line", "Expenses:Groceries=4500", "--balance",
         "Liabilities:Visa", "--no-needs-review"],
        [account(GROCERIES, "EXPENSE"), account(VISA, "LIABILITY"), ok()])
    operation, params = sent[-1]
    assert operation == "edit_transaction"
    assert params["needs_review"] is False
    assert params["lines"] == [{"account": GROCERIES, "amount": 4500},
                               {"account": VISA, "amount": 4500}]


# denas txn clear

def txn(version=3, cleared=False):
    return ok({"txn_id": TXN, "version": version, "lines": [
        {"account_id": GROCERIES, "amount": 8000, "cleared": cleared},
        {"account_id": VISA, "amount": 8000, "cleared": cleared}]})


def test_txn_clear_every_line(calls):
    code, out, sent = calls(["txn", "clear", TXN], [txn(), ok({"version": 4})])
    assert code == cli.EXIT_OK
    assert out == ok({"version": 4})
    assert sent == [
        ("get_transaction", {"ledger_id": "home", "txn_id": TXN}),
        ("edit_transaction", {"ledger_id": "home", "txn_id": TXN, "creator": "alice",
                              "version": 3, "lines": [
                                  {"account": GROCERIES, "amount": 8000, "cleared": True},
                                  {"account": VISA, "amount": 8000, "cleared": True}]})]


def test_txn_clear_one_account(calls):
    _, _, sent = calls(["txn", "clear", TXN, "--account", "Liabilities:Visa"],
                       [account(VISA, "LIABILITY"), txn(), ok()])
    assert [op for op, _ in sent] == ["get_account", "get_transaction",
                                      "edit_transaction"]
    assert [line["cleared"] for line in sent[-1][1]["lines"]] == [False, True]


def test_txn_clear_undo(calls):
    _, _, sent = calls(["txn", "clear", TXN, "--account", "Expenses:Groceries",
                        "--undo"],
                       [account(GROCERIES, "EXPENSE"), txn(cleared=True), ok()])
    assert [line["cleared"] for line in sent[-1][1]["lines"]] == [False, True]


def test_txn_clear_account_without_a_line(calls):
    code, out, sent = calls(["txn", "clear", TXN, "--account", "Assets:Checking"],
                            [account(CHECKING, "ASSET"), txn()])
    assert code == cli.EXIT_REJECTED
    assert out["error"]["type"] == cli.NO_MATCHING_LINE
    assert [op for op, _ in sent] == ["get_account", "get_transaction"]


def test_txn_clear_retries_from_a_fresh_read_when_it_loses_a_race(calls):
    code, _, sent = calls(["txn", "clear", TXN],
                          [txn(3), failed("DDBVersionConflictError"), txn(4), ok()])
    assert code == cli.EXIT_OK
    assert [op for op, _ in sent] == ["get_transaction", "edit_transaction"] * 2
    assert [params["version"] for op, params in sent if op == "edit_transaction"] == [3, 4]


def test_txn_clear_gives_up_after_a_few_races(calls):
    conflict = failed("DDBVersionConflictError")
    code, out, sent = calls(["txn", "clear", TXN],
                            [txn(), conflict] * cli.CLEAR_ATTEMPTS)
    assert code == cli.EXIT_REJECTED
    assert out == conflict
    assert len(sent) == 2 * cli.CLEAR_ATTEMPTS


def test_txn_clear_with_if_version_does_not_retry(calls):
    code, _, sent = calls(["txn", "clear", TXN, "--if-version", "2"],
                          [txn(3), failed("DDBVersionConflictError")])
    assert code == cli.EXIT_REJECTED
    assert sent[-1][1]["version"] == 2
    assert len(sent) == 2


def test_txn_clear_reports_a_transaction_without_lines(calls):
    code, out, _ = calls(["txn", "clear", TXN], [ok({"txn_id": TXN})])
    assert code == cli.EXIT_FAULT
    assert out["error"]["type"] == "InvokeError"


def test_txn_delete(call):
    assert call("txn", "delete", TXN, "--if-version", "2") == (
        "delete_transaction", {"ledger_id": "home", "txn_id": TXN,
                               "creator": "alice", "version": 2})


# denas rule

def test_rule_create(calls):
    code, out, sent = calls(
        ["rule", "create", "--name", "Visa payment", "--rrule",
         "FREQ=MONTHLY;BYMONTHDAY=15", "--start", "2026-12-15",
         "--line", "Liabilities:Visa=-50000", "--balance", "Assets:Checking",
         "--payee", "Visa", "--memo", "Autopay", "--tag", "card"],
        [account(VISA, "LIABILITY"), account(CHECKING, "ASSET"),
         ok({"rule": {"rule_id": RULE}, "txn_ids": ["a", "b"], "error": None,
             "more_due": False, "contended": False})])
    assert code == cli.EXIT_OK
    assert out["data"]["num_created"] == 2
    assert out["data"]["rule"] == {"rule_id": RULE}
    assert sent[-1] == ("create_rule", {
        "ledger_id": "home", "name": "Visa payment",
        "rrule": "FREQ=MONTHLY;BYMONTHDAY=15", "start_date": "2026-12-15",
        "creator": "alice", "payee": "Visa", "memo": "Autopay", "tags": ["card"],
        "lines": [{"account": VISA, "amount": -50000},
                  {"account": CHECKING, "amount": -50000}]})


@pytest.mark.parametrize(("rrule", "expected"), [
    ("FREQ=WEEKLY;INTERVAL=2;BYDAY=FR;COUNT=12",
     {"rrule": "FREQ=WEEKLY;INTERVAL=2;BYDAY=FR", "count": 12}),
    ("FREQ=MONTHLY;UNTIL=20271231;BYMONTHDAY=1",
     {"rrule": "FREQ=MONTHLY;BYMONTHDAY=1", "end_date": "2027-12-31"}),
    ("FREQ=DAILY;until=20271231T235959Z",
     {"rrule": "FREQ=DAILY", "end_date": "2027-12-31"}),
    ("FREQ=DAILY;UNTIL=2027-12-31", {"rrule": "FREQ=DAILY", "end_date": "2027-12-31"}),
])
def test_rule_create_moves_the_end_out_of_the_rrule(call, rrule, expected):
    _, params = call("rule", "create", "--name", "R", "--rrule", rrule, "--start",
                     "2026-12-01", "--line", "A:B=1", "--line", "C:D=1")
    assert {key: params[key] for key in expected} == expected
    assert not {"count", "end_date"} - set(expected) & set(params)


@pytest.mark.parametrize("rrule", ["FREQ=DAILY;COUNT=2;UNTIL=20271231",
                                   "FREQ=DAILY;COUNT=0", "FREQ=DAILY;COUNT=x",
                                   "FREQ=DAILY;UNTIL=soon"])
def test_rule_create_rejects_a_malformed_end(usage_error, rrule):
    usage_error("rule", "create", "--name", "R", "--rrule", rrule, "--start",
                "2026-12-01", "--line", "A:B=1", "--line", "C:D=1")


def test_rule_create_takes_no_cleared_or_review_flag(usage_error):
    base = ["rule", "create", "--name", "R", "--rrule", "FREQ=DAILY", "--start",
            "2026-12-01", "--line", "A:B=1", "--line", "C:D=1"]
    usage_error(*base, "--cleared", "A:B")
    usage_error(*base, "--needs-review")


def test_rule_create_failure_passes_through(calls):
    code, out, _ = calls(
        ["rule", "create", "--name", "R", "--rrule", "FREQ=DAILY", "--start",
         "2026-12-01", "--line", "A:B=1", "--line", "C:D=1"],
        [failed("DDBArgsError")])
    assert code == cli.EXIT_REJECTED
    assert out == failed("DDBArgsError")


def test_rule_get_and_update_and_end(call):
    assert call("rule", "get", RULE) == ("get_rule", {"ledger_id": "home",
                                                      "rule_id": RULE})
    assert call("rule", "update", RULE, "--name", "N", "--if-version", "2") == (
        "rename_rule", {"ledger_id": "home", "rule_id": RULE, "name": "N",
                        "version": 2})
    assert call("rule", "end", RULE) == ("end_rule", {"ledger_id": "home",
                                                      "rule_id": RULE})


def test_rule_retry(calls):
    _, out, sent = calls(["rule", "retry", RULE],
                         [ok({"rule": {}, "txn_ids": ["a"], "error": "closed"})])
    assert out["data"]["num_created"] == 1
    assert out["data"]["error"] == "closed"
    assert sent == [("retry_rule", {"ledger_id": "home", "rule_id": RULE,
                                    "creator": "alice"})]


def test_rule_list(call):
    assert call("rule", "list", "--limit", "5") == (
        "list_rules", {"ledger_id": "home", "limit": 5})


RULES = [{"rule_id": "1", "status": "ACTIVE"}, {"rule_id": "2", "status": "FAILED"},
         {"rule_id": "3", "status": "ENDED"}]


def test_rule_list_by_status_keeps_the_cursor(calls):
    _, out, _ = calls(["rule", "list", "--status", "FAILED"], [page(RULES, "c1")])
    assert out == ok({"items": [RULES[1]], "cursor": "c1"})


def test_rule_list_by_status_across_every_page(calls):
    _, out, sent = calls(["rule", "list", "--status", "ACTIVE", "--all"],
                         [page(RULES[:2], "c1"), page(RULES[2:] + RULES[:1])])
    assert out == ok({"items": [RULES[0], RULES[0]], "cursor": None})
    assert len(sent) == 2


# denas dump

def test_dump(call):
    assert call("dump") == ("dump_ledger", {"ledger_id": "home"})
    assert call("dump", "--since", "2026-12-01T00:00:00.000+00:00", "--limit", "100",
                "--cursor", "c1") == (
        "dump_ledger", {"ledger_id": "home", "since": "2026-12-01T00:00:00.000+00:00",
                        "limit": 100, "cursor": "c1"})


def test_dump_all_keeps_paging_through_empty_pages(calls):
    _, out, sent = calls(["dump", "--all"], [page([], "c1"), page([{"a": 1}])])
    assert out == ok({"items": [{"a": 1}], "cursor": None})
    assert len(sent) == 2
