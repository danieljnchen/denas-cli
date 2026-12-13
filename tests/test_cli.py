# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""Envelope output, exit codes, configuration, and the raw invoke command."""

import io
import json
from importlib.metadata import version

import pytest

from denas_cli import cli


def usage_error(result):
    code, out, invoker = result
    assert code == cli.EXIT_USAGE
    assert out["ok"] is False
    assert out["error"]["type"] == cli.USAGE_ERROR
    assert invoker.calls == []
    return out["error"]["message"]


@pytest.mark.parametrize(("error_type", "expected"), [
    ("DDBMissingError", cli.EXIT_REJECTED),
    ("DDBArgsError", cli.EXIT_REJECTED),
    ("DDBExistsError", cli.EXIT_REJECTED),
    ("DDBVersionConflictError", cli.EXIT_REJECTED),
    ("DDBAccountStatusError", cli.EXIT_REJECTED),
    ("DDBAccountNotEmptyError", cli.EXIT_REJECTED),
    ("DDBRuleStatusError", cli.EXIT_REJECTED),
    ("InvalidParams", cli.EXIT_REJECTED),
    ("UnknownOperation", cli.EXIT_REJECTED),
    ("DDBInternalError", cli.EXIT_FAULT),
    ("DDBCorruptedError", cli.EXIT_FAULT),
    ("InvokeError", cli.EXIT_FAULT),
    ("FunctionError", cli.EXIT_FAULT),
    ("SetupError", cli.EXIT_USAGE),
    ("DDBTransactionConflictError", cli.EXIT_TRANSIENT),
])
def test_failure_exit_codes(run, error_type, expected):
    envelope = {"ok": False, "error": {"type": error_type, "message": "m"}}
    code, out, _ = run(["--env", "dev", "invoke", "get_ledger"], [envelope])

    assert code == expected
    assert out == envelope


def test_success_prints_envelope(run):
    envelope = {"ok": True, "data": {"ledger_id": "home"}}
    code, out, _ = run(["--env", "dev", "invoke", "get_ledger"], [envelope])

    assert code == cli.EXIT_OK
    assert out == envelope


def test_output_is_minified_unless_pretty(run):
    envelope = {"ok": True, "data": {"a": 1, "b": [1, 2]}}

    _, out, _ = run(["--env", "dev", "invoke", "get_ledger"], [envelope], raw=True)
    assert out == '{"ok":true,"data":{"a":1,"b":[1,2]}}\n'

    _, out, _ = run(["--env", "dev", "invoke", "get_ledger", "--pretty"], [envelope], raw=True)
    assert out == json.dumps(envelope, indent=2) + "\n"
    assert out.startswith('{\n  "ok": true,\n')


def test_usage_error_output_is_minified(capsys):
    code = cli.main(["--env", "dev", "invoke", "get_ledger", "--nope"])

    assert code == cli.EXIT_USAGE
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert out.startswith('{"ok":false,"error":{"type":"UsageError","message":')


# Configuration

@pytest.mark.parametrize(("argv", "environ", "expected"), [
    (["--env", "dev"], {}, "dev-denas-interface"),
    (["--function-name", "fn"], {}, "fn"),
    (["--env", "dev", "--function-name", "fn"], {}, "fn"),
    ([], {"DENAS_ENV": "prod"}, "prod-denas-interface"),
    ([], {"DENAS_FUNCTION_NAME": "fn"}, "fn"),
    ([], {"DENAS_ENV": "prod", "DENAS_FUNCTION_NAME": "fn"}, "fn"),
    # A flag beats either variable.
    (["--env", "dev"], {"DENAS_FUNCTION_NAME": "fn"}, "dev-denas-interface"),
])
def test_function_name_resolution(run, monkeypatch, argv, environ, expected):
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    _, _, invoker = run([*argv, "invoke", "get_ledger"])

    assert invoker.config["function_name"] == expected


def test_unknown_profile_is_usage_error(capsys, monkeypatch, tmp_path):
    empty = tmp_path / "empty"
    empty.touch()
    monkeypatch.setenv("AWS_CONFIG_FILE", str(empty))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(empty))

    code = cli.main(["--env", "dev", "--profile", "nope", "ledger", "get", "home"])

    assert code == cli.EXIT_USAGE
    out = json.loads(capsys.readouterr().out)
    assert out["error"]["type"] == cli.USAGE_ERROR
    assert "nope" in out["error"]["message"]


def test_no_function_configured_is_usage_error(run):
    assert "DENAS_ENV" in usage_error(run(["invoke", "get_ledger"]))


def test_common_options_before_or_after_the_command(run):
    for argv in (["--env", "dev", "--profile", "p", "--region", "r", "invoke", "get_ledger"],
                 ["invoke", "get_ledger", "--env", "dev", "--profile", "p", "--region", "r"]):
        _, _, invoker = run(argv)
        assert invoker.config == {"function_name": "dev-denas-interface",
                                  "profile": "p", "region": "r"}


def test_pretty_after_a_nested_command(run):
    _, out, _ = run(["--env", "dev", "ledger", "get", "home", "--pretty"],
                    [{"ok": True, "data": {"a": 1}}], raw=True)
    assert out.startswith("{\n")


def test_missing_command_is_usage_error(run):
    usage_error(run(["--env", "dev"]))


def test_missing_subcommand_is_usage_error(run):
    usage_error(run(["--env", "dev", "txn"]))


def test_unknown_flag_is_usage_error(run):
    usage_error(run(["--env", "dev", "invoke", "get_ledger", "--nope"]))


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"denas {version('denas-cli')}"


# denas invoke

def test_invoke_defaults_to_empty_params(run):
    _, _, invoker = run(["--env", "dev", "invoke", "list_ledgers"])
    assert invoker.calls == [("list_ledgers", {})]


def test_invoke_params(run):
    _, _, invoker = run(["--env", "dev", "invoke", "get_ledger",
                         "--params", '{"ledger_id": "home"}'])
    assert invoker.calls == [("get_ledger", {"ledger_id": "home"})]


def test_invoke_params_file(run, tmp_path):
    path = tmp_path / "params.json"
    path.write_text('{"ledger_id": "home"}')
    _, _, invoker = run(["--env", "dev", "invoke", "get_ledger", "--params-file", str(path)])
    assert invoker.calls == [("get_ledger", {"ledger_id": "home"})]


def test_invoke_params_from_stdin(run, stdin):
    stdin('{"ledger_id": "home"}')
    _, _, invoker = run(["--env", "dev", "invoke", "get_ledger", "--params-file", "-"])
    assert invoker.calls == [("get_ledger", {"ledger_id": "home"})]


def test_invoke_passes_unknown_operations_through(run):
    # denas-interface owns the allow-list; the CLI doesn't second-guess it.
    _, _, invoker = run(["--env", "dev", "invoke", "brand_new_op"])
    assert invoker.calls == [("brand_new_op", {})]


@pytest.mark.parametrize("params", ["{", "[1]", '"s"', "null"])
def test_invoke_rejects_params_that_are_not_an_object(run, params):
    usage_error(run(["--env", "dev", "invoke", "get_ledger", "--params", params]))


def test_invoke_missing_params_file(run, tmp_path):
    message = usage_error(run(["--env", "dev", "invoke", "get_ledger",
                               "--params-file", str(tmp_path / "missing.json")]))
    assert "missing.json" in message


def test_invoke_params_file_that_is_not_utf8(run, tmp_path):
    path = tmp_path / "params.json"
    path.write_bytes(b"\xff\xfe\x00bad")
    message = usage_error(run(["--env", "dev", "invoke", "get_ledger",
                               "--params-file", str(path)]))
    assert "params.json" in message


def test_invoke_params_from_stdin_that_is_not_utf8(run, monkeypatch):
    raw = io.BytesIO(b"\xff\xfe\x00bad")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(raw, encoding="utf-8"))
    usage_error(run(["--env", "dev", "invoke", "get_ledger", "--params-file", "-"]))


def test_invoke_params_and_params_file_are_exclusive(run):
    usage_error(run(["--env", "dev", "invoke", "get_ledger",
                     "--params", "{}", "--params-file", "-"]))


# Pages

def test_all_follows_cursors(run):
    pages = [{"ok": True, "data": {"items": [1, 2], "cursor": "c1"}},
             {"ok": True, "data": {"items": [3], "cursor": None}}]
    code, out, invoker = run(["--env", "dev", "ledger", "list", "--all"], pages)

    assert code == cli.EXIT_OK
    assert out == {"ok": True, "data": {"items": [1, 2, 3], "cursor": None}}
    assert invoker.calls == [("list_ledgers", {}), ("list_ledgers", {"cursor": "c1"})]


def test_all_stops_at_a_failed_page(run):
    failure = {"ok": False, "error": {"type": "DDBInternalError", "message": "m"}}
    pages = [{"ok": True, "data": {"items": [1], "cursor": "c1"}}, failure]
    code, out, _ = run(["--env", "dev", "ledger", "list", "--all"], pages)

    assert code == cli.EXIT_FAULT
    assert out == failure


def test_all_reports_a_response_that_is_not_a_page(run):
    code, out, _ = run(["--env", "dev", "ledger", "list", "--all"],
                       [{"ok": True, "data": [1]}])
    assert code == cli.EXIT_FAULT
    assert out["error"]["type"] == "InvokeError"
