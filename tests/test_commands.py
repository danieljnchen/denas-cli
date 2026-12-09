# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""How each subcommand's arguments become operations and their params."""

import datetime

import pytest

from denas_cli import cli

TXN = "0199f3a1-0000-7000-8000-000000000000"
RULE = "0199f3a2-0000-7000-8000-000000000000"


def ok(data=None):
    return {"ok": True, "data": data}


def failed(error_type, message="m"):
    return {"ok": False, "error": {"type": error_type, "message": message}}


def page(items, cursor=None):
    return ok({"items": items, "cursor": cursor})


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
    """Run a subcommand with queued responses; (exit code, output, every
    call sent), e.g. one per page with --all."""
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


def test_memo_file_that_is_not_utf8(usage_error, tmp_path):
    path = tmp_path / "memo.txt"
    path.write_bytes(b"\xff\xfe\x00bad")
    message = usage_error("txn", "update", TXN, "--memo-file", str(path))
    assert "memo.txt" in message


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


def test_account_list(call):
    assert call("account", "list") == ("list_accounts", {"ledger_id": "home"})


def test_account_list_subtree_and_status(call):
    assert call("account", "list", "Assets:Checking", "--status", "CLOSED") == (
        "list_accounts", {"ledger_id": "home", "account": "Assets:Checking",
                          "status": "CLOSED"})


def test_account_list_takes_no_paging(usage_error):
    usage_error("account", "list", "--all")


def test_account_update_description(call):
    assert call("account", "update", "Assets:Checking", "--description", "Main") == (
        "update_account", {"ledger_id": "home", "account": "Assets:Checking",
                           "description": "Main", "creator": "alice"})


def test_account_update_empty_description_clears_it(call):
    _, params = call("account", "update", "Assets:Checking", "--description", "")
    assert params["description"] is None


def test_account_update_name_and_description_in_one_write(call):
    assert call("account", "update", "Assets:Checking", "--name", "Chase",
                "--description", "Main", "--if-version", "4") == (
        "update_account", {"ledger_id": "home", "account": "Assets:Checking",
                           "name": "Chase", "description": "Main",
                           "creator": "alice", "version": 4})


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


def test_txn_add_balance(call):
    # The balancing line has no amount: denas-base fills it in.
    _, params = call("txn", "add", "--line", "Expenses:Groceries=8000",
                     "--balance", "Liabilities:Visa")
    assert params["lines"] == [{"account": "Expenses:Groceries", "amount": 8000},
                               {"account": "Liabilities:Visa"}]
    assert "cleared_accounts" not in params


def test_txn_add_cleared(call):
    _, params = call("txn", "add", "--line", "Expenses:Groceries=8000",
                     "--balance", "Liabilities:Visa", "--cleared", "Liabilities:Visa",
                     "--cleared", "Expenses:Groceries")
    assert params["cleared_accounts"] == ["Liabilities:Visa", "Expenses:Groceries"]


def test_txn_add_cleared_needs_lines(usage_error, tmp_path):
    path = tmp_path / "lines.json"
    path.write_text("[]")
    assert "--line" in usage_error("txn", "add", "--lines-file", str(path),
                                   "--cleared", "A:B")


def test_txn_get(call):
    assert call("txn", "get", TXN) == ("get_transaction", {"ledger_id": "home",
                                                           "txn_id": TXN})


def test_txn_get_history(call):
    assert call("txn", "get", TXN, "--history") == (
        "get_transaction", {"ledger_id": "home", "txn_id": TXN, "history": True})


def test_txn_get_prints_the_transaction_as_returned(run):
    txn = {"txn_id": TXN, "lines": [{"account_id": "x", "path": "Assets:X",
                                      "amount": 1, "cleared": False}]}
    code, out, _ = run(["--env", "dev", "txn", "get", TXN],
                       [{"ok": True, "data": txn}])
    assert code == cli.EXIT_OK
    assert out == ok(txn)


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


def test_txn_update_moves_a_purchase_to_the_right_card(call):
    _, params = call("txn", "update", TXN, "--line", "Expenses:Groceries=4500",
                     "--balance", "Liabilities:Visa", "--cleared", "Liabilities:Visa",
                     "--no-needs-review")
    assert params == {"ledger_id": "home", "txn_id": TXN, "creator": "alice",
                      "needs_review": False,
                      "lines": [{"account": "Expenses:Groceries", "amount": 4500},
                                {"account": "Liabilities:Visa"}],
                      "cleared_accounts": ["Liabilities:Visa"]}


# denas txn clear

def test_txn_clear_every_line(call):
    assert call("txn", "clear", TXN) == (
        "clear_transaction", {"ledger_id": "home", "txn_id": TXN, "creator": "alice"})


def test_txn_clear_one_account_undo(call):
    assert call("txn", "clear", TXN, "--account", "Liabilities:Visa", "--undo",
                "--if-version", "3") == (
        "clear_transaction", {"ledger_id": "home", "txn_id": TXN, "creator": "alice",
                              "account": "Liabilities:Visa", "cleared": False,
                              "version": 3})


def test_txn_delete(call):
    assert call("txn", "delete", TXN, "--if-version", "2") == (
        "delete_transaction", {"ledger_id": "home", "txn_id": TXN,
                               "creator": "alice", "version": 2})


# denas rule

RESULT = {"rule": {"rule_id": RULE}, "txn_ids": ["a", "b"], "error": None,
          "more_due": False, "contended": False}


def test_rule_create(run):
    code, out, invoker = run(
        ["--env", "dev", "rule", "create", "--name", "Visa payment", "--rrule",
         "FREQ=MONTHLY;BYMONTHDAY=15", "--start", "2026-12-15",
         "--line", "Liabilities:Visa=-50000", "--balance", "Assets:Checking",
         "--payee", "Visa", "--memo", "Autopay", "--tag", "card"], [ok(RESULT)])
    assert code == cli.EXIT_OK
    # Printed as returned.
    assert out == ok(RESULT)
    assert invoker.calls == [("create_rule", {
        "ledger_id": "home", "name": "Visa payment",
        "rrule": "FREQ=MONTHLY;BYMONTHDAY=15", "start_date": "2026-12-15",
        "creator": "alice", "payee": "Visa", "memo": "Autopay", "tags": ["card"],
        "lines": [{"account": "Liabilities:Visa", "amount": -50000},
                  {"account": "Assets:Checking"}]})]


RULE_ARGS = ["rule", "create", "--name", "R", "--start", "2026-12-01",
             "--line", "A:B=1", "--line", "C:D=1"]


@pytest.mark.parametrize(("extra", "expected"), [
    (["--end", "2027-12-31"], {"end_date": "2027-12-31"}),
    (["--count", "12"], {"count": 12}),
    ([], {}),
])
def test_rule_create_end(call, extra, expected):
    _, params = call(*RULE_ARGS, "--rrule", "FREQ=WEEKLY;BYDAY=FR", *extra)
    assert {key: params[key] for key in ("end_date", "count") if key in params} == expected


def test_rule_create_end_and_count_are_exclusive(usage_error):
    usage_error(*RULE_ARGS, "--rrule", "FREQ=DAILY", "--end", "2027-12-31",
                "--count", "2")


def test_rule_create_sends_the_rrule_as_given(call):
    # UNTIL, COUNT and DTSTART in the RRULE are denas-base's to refuse.
    _, params = call(*RULE_ARGS, "--rrule", "FREQ=DAILY;COUNT=2")
    assert params["rrule"] == "FREQ=DAILY;COUNT=2"
    assert "count" not in params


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
    result = {"rule": {}, "txn_ids": ["a"], "error": "closed", "more_due": False}
    _, out, sent = calls(["rule", "retry", RULE], [ok(result)])
    assert out == ok(result)
    assert sent == [("retry_rule", {"ledger_id": "home", "rule_id": RULE,
                                    "creator": "alice"})]


def test_rule_list(call):
    assert call("rule", "list", "--limit", "5") == (
        "list_rules", {"ledger_id": "home", "limit": 5})


def test_rule_list_by_status(call):
    assert call("rule", "list", "--status", "FAILED", "--cursor", "c1") == (
        "list_rules", {"ledger_id": "home", "status": "FAILED", "cursor": "c1"})


def test_rule_list_by_status_across_every_page(calls):
    # A filtered page can be empty and still have a cursor.
    _, out, sent = calls(["rule", "list", "--status", "ACTIVE", "--all"],
                         [page([], "c1"), page([{"rule_id": "1"}])])
    assert out == ok({"items": [{"rule_id": "1"}], "cursor": None})
    assert [params.get("cursor") for _, params in sent] == [None, "c1"]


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
