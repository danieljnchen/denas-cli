# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

import io
import json
from pathlib import Path

import pytest
import yaml
from botocore.exceptions import (
    ConfigParseError,
    ConnectTimeoutError,
    CredentialRetrievalError,
    EndpointConnectionError,
    InvalidRegionError,
    NoCredentialsError,
    NoRegionError,
    ParamValidationError,
    PartialCredentialsError,
    ProfileNotFound,
    ReadTimeoutError,
    UnauthorizedSSOTokenError,
)
from botocore.response import StreamingBody
from botocore.stub import Stubber

from denas_cli.client import (
    FUNCTION_ERROR,
    INVOKE_ERROR,
    SETUP_ERROR,
    Invoker,
    is_read,
)

FUNCTION = "dev-denas-interface"


def payload(obj):
    raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    return StreamingBody(io.BytesIO(raw), len(raw))


@pytest.fixture
def invoker():
    return Invoker(FUNCTION)


def stub(invoker, *, read):
    stubber = Stubber(invoker._client(read=read))
    stubber.activate()
    return stubber


def expect(stubber, operation, params, response):
    stubber.add_response("invoke", {"StatusCode": 200, **response}, {
        "FunctionName": FUNCTION,
        "InvocationType": "RequestResponse",
        "Payload": json.dumps({"operation": operation, "params": params}).encode(),
    })


def test_success_envelope_passes_through(invoker):
    stubber = stub(invoker, read=True)
    envelope = {"ok": True, "data": {"ledger_id": "home"}}
    expect(stubber, "get_ledger", {"ledger_id": "home"}, {"Payload": payload(envelope)})

    assert invoker.invoke("get_ledger", {"ledger_id": "home"}) == envelope
    stubber.assert_no_pending_responses()


def test_failure_envelope_passes_through(invoker):
    stubber = stub(invoker, read=False)
    envelope = {"ok": False, "error": {"type": "DDBExistsError", "message": "exists"}}
    expect(stubber, "create_ledger", {}, {"Payload": payload(envelope)})

    assert invoker.invoke("create_ledger", {}) == envelope


def test_function_error_reports_lambda_error(invoker):
    stubber = stub(invoker, read=True)
    expect(stubber, "get_ledger", {}, {
        "FunctionError": "Unhandled",
        "Payload": payload({"errorType": "KeyError", "errorMessage": "'x'"}),
    })

    assert invoker.invoke("get_ledger", {}) == {
        "ok": False, "error": {"type": FUNCTION_ERROR, "message": "KeyError: 'x'"}}


def test_function_error_with_unreadable_payload(invoker):
    stubber = stub(invoker, read=True)
    expect(stubber, "get_ledger", {}, {"FunctionError": "Unhandled",
                                       "Payload": payload(b"not json")})

    result = invoker.invoke("get_ledger", {})
    assert result["error"] == {"type": FUNCTION_ERROR,
                               "message": "Function failed (Unhandled)"}


@pytest.mark.parametrize("body", [
    b"not json",
    {"statusCode": 200},
    {"ok": True},
    {"ok": False, "error": "nope"},
    {"ok": "true", "data": None},
])
def test_non_envelope_response_is_invoke_error(invoker, body):
    stubber = stub(invoker, read=True)
    expect(stubber, "get_ledger", {}, {"Payload": payload(body)})

    assert invoker.invoke("get_ledger", {})["error"]["type"] == INVOKE_ERROR


@pytest.mark.parametrize("code", [
    "AccessDeniedException",
    "ResourceNotFoundException",
    "ValidationException",
    "UnrecognizedClientException",
    "InvalidSignatureException",
    "ExpiredTokenException",
])
def test_client_error_before_the_function_runs_is_setup_error(invoker, code):
    stubber = stub(invoker, read=False)
    stubber.add_client_error("invoke", service_error_code=code,
                             service_message="Refused before invoke")

    result = invoker.invoke("create_transaction", {})
    assert result["ok"] is False
    assert result["error"]["type"] == SETUP_ERROR
    assert "Refused before invoke" in result["error"]["message"]


@pytest.mark.parametrize("code", [
    "TooManyRequestsException",
    "ServiceException",
    "ResourceConflictException",
    "KMSAccessDeniedException",
])
def test_other_client_error_is_invoke_error(invoker, code):
    stubber = stub(invoker, read=False)
    stubber.add_client_error("invoke", service_error_code=code,
                             service_message="Lambda failed")

    result = invoker.invoke("create_transaction", {})
    assert result["error"]["type"] == INVOKE_ERROR
    assert "Lambda failed" in result["error"]["message"]


@pytest.mark.parametrize("exc", [
    NoCredentialsError(),
    PartialCredentialsError(provider="env", cred_var="AWS_SECRET_ACCESS_KEY"),
    CredentialRetrievalError(provider="custom-process", error_msg="exit 1"),
    UnauthorizedSSOTokenError(),
    ProfileNotFound(profile="gone"),
    ConfigParseError(path="~/.aws/config"),
    NoRegionError(),
    InvalidRegionError(region_name="not a region"),
    ParamValidationError(report="FunctionName too long"),
])
def test_setup_exception_is_setup_error(invoker, monkeypatch, exc):
    def fail(**kwargs):
        raise exc
    monkeypatch.setattr(invoker._client(read=False), "invoke", fail)

    result = invoker.invoke("create_transaction", {})
    assert result["error"] == {"type": SETUP_ERROR, "message": str(exc)}


def test_missing_region_when_building_the_client_is_setup_error(monkeypatch):
    for var in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", "/nonexistent")
    invoker = Invoker(FUNCTION)

    result = invoker.invoke("get_ledger", {})
    assert result["error"]["type"] == SETUP_ERROR
    assert "region" in result["error"]["message"]


@pytest.mark.parametrize("exc", [
    EndpointConnectionError(endpoint_url="https://lambda"),
    ConnectTimeoutError(endpoint_url="https://lambda"),
    ReadTimeoutError(endpoint_url="https://lambda"),
])
def test_transport_error_is_invoke_error(invoker, monkeypatch, exc):
    def fail(**kwargs):
        raise exc
    monkeypatch.setattr(invoker._client(read=False), "invoke", fail)

    assert invoker.invoke("create_transaction", {})["error"]["type"] == INVOKE_ERROR


def test_writes_are_not_retried(invoker):
    # A write that timed out on the read may already have been applied.
    assert invoker._client(read=False).meta.config.retries["total_max_attempts"] == 1
    assert "total_max_attempts" not in invoker._client(read=True).meta.config.retries


def test_reads_and_writes_use_their_own_clients(invoker):
    read_stubber = stub(invoker, read=True)
    write_stubber = stub(invoker, read=False)
    expect(read_stubber, "get_transaction", {}, {"Payload": payload({"ok": True, "data": None})})
    expect(write_stubber, "delete_transaction", {},
           {"Payload": payload({"ok": True, "data": None})})

    invoker.invoke("get_transaction", {})
    invoker.invoke("delete_transaction", {})
    read_stubber.assert_no_pending_responses()
    write_stubber.assert_no_pending_responses()


READS = {"get_ledger", "list_ledgers", "dump_ledger", "get_account",
         "list_accounts", "get_transaction", "list_transactions", "list_review_queue", "get_rule", "list_rules"}


def test_every_operation_lands_on_the_right_retry_policy():
    # Listed by hand rather than derived, so an operation added to the
    # contract has to be placed here on purpose: retrying a write because
    # its response timed out could record a Transaction twice.
    contract = Path(__file__).parent / "contract" / "operations.yaml"
    operations = {entry["method"]
                  for entry in yaml.safe_load(contract.read_text())["operations"]}
    assert READS <= operations
    for operation in operations:
        assert is_read(operation) is (operation in READS), operation
