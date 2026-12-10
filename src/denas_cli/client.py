# SPDX-FileCopyrightText: 2026 Daniel Chen
#
# SPDX-License-Identifier: MIT

"""Invokes denas-interface.

Every outcome of an invoke is an envelope, {"ok": true, "data": ...} or
{"ok": false, "error": {"type", "message"}}, so the CLI has one shape to
print. Failures that never reach denas-interface's own validation are
reported under the CLI-side types below rather than raised.
"""

import json

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConfigParseError,
    CredentialRetrievalError,
    InvalidRegionError,
    NoCredentialsError,
    NoRegionError,
    ParamValidationError,
    PartialCredentialsError,
    ProfileNotFound,
    SSOError,
)

# The AWS setup (credentials, region, permissions, function name) was wrong,
# so the request never reached the function and nothing was applied.
SETUP_ERROR = "SetupError"
# The call never got a usable answer from Lambda: network, timeouts,
# throttling, a Lambda service fault, or a response that isn't an envelope.
# A write that fails this way may or may not have been applied.
INVOKE_ERROR = "InvokeError"
# The function ran but raised instead of returning an envelope;
# denas-interface treats that as a server-side bug.
FUNCTION_ERROR = "FunctionError"

# botocore errors raised while building or signing the request, before
# anything is sent: no or partial credentials, credentials that couldn't be
# fetched (credential_process, an expired SSO session), no or a malformed
# region, an unreadable config file, or parameters botocore itself rejects.
SETUP_EXCEPTIONS = (
    NoCredentialsError,
    PartialCredentialsError,
    CredentialRetrievalError,
    SSOError,
    ProfileNotFound,
    ConfigParseError,
    NoRegionError,
    InvalidRegionError,
    ParamValidationError,
)
# Lambda error codes that refuse the request before the function runs: an
# IAM denial, no such function, a malformed function name or ARN, and
# credentials AWS didn't accept. Writes get a single attempt, so for them
# these mean nothing was sent at all.
SETUP_ERROR_CODES = frozenset({
    "AccessDeniedException",
    "ResourceNotFoundException",
    "ValidationException",
    "UnrecognizedClientException",
    "InvalidSignatureException",
    "ExpiredTokenException",
})

# Reading for well over denas-interface's timeout means Lambda reports a
# timed-out function as a FunctionError before this client gives up on it.
READ_TIMEOUT_SECONDS = 65
CONNECT_TIMEOUT_SECONDS = 10

# botocore retries read timeouts as transient, but a write that timed out on
# the read may already have been applied, and retrying it could, say, record
# a Transaction twice. Writes get one attempt and the caller decides; reads
# can retry freely.
READ_RETRIES = {"mode": "standard"}
WRITE_RETRIES = {"mode": "standard", "total_max_attempts": 1}

# denas-base names every read get_*, list_* or dump_*, and nothing else
# starts that way.
READ_PREFIXES = ("get_", "list_", "dump_")


def error(error_type, message):
    """An error envelope."""
    return {"ok": False, "error": {"type": error_type, "message": message}}


def is_read(operation):
    return operation.startswith(READ_PREFIXES)


def is_envelope(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("ok"), bool):
        return False
    if payload["ok"]:
        return "data" in payload
    err = payload.get("error")
    return (isinstance(err, dict) and isinstance(err.get("type"), str)
            and isinstance(err.get("message"), str))


class Invoker:
    """Calls one denas-interface function, synchronously, through Lambda
    Invoke."""

    def __init__(self, function_name, *, profile=None, region=None):
        """Raises ProfileNotFound for an unknown profile, before any call."""
        self.function_name = function_name
        self._session = boto3.Session(profile_name=profile, region_name=region)
        self._clients = {}

    def _client(self, *, read):
        if read not in self._clients:
            self._clients[read] = self._session.client("lambda", config=Config(
                read_timeout=READ_TIMEOUT_SECONDS,
                connect_timeout=CONNECT_TIMEOUT_SECONDS,
                retries=READ_RETRIES if read else WRITE_RETRIES,
            ))
        return self._clients[read]

    def invoke(self, operation, params):
        request = json.dumps({"operation": operation, "params": params})
        try:
            response = self._client(read=is_read(operation)).invoke(
                FunctionName=self.function_name,
                InvocationType="RequestResponse",
                Payload=request.encode(),
            )
            raw = response["Payload"].read()
        except SETUP_EXCEPTIONS as exc:
            return error(SETUP_ERROR, str(exc))
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in SETUP_ERROR_CODES:
                return error(SETUP_ERROR, str(exc))
            return error(INVOKE_ERROR, str(exc))
        except BotoCoreError as exc:
            return error(INVOKE_ERROR, str(exc))

        try:
            payload = json.loads(raw)
        except ValueError:
            payload = None

        if "FunctionError" in response:
            # Lambda's error payload is {"errorType", "errorMessage", ...}.
            if isinstance(payload, dict) and "errorMessage" in payload:
                message = (f"{payload.get('errorType', 'Error')}: "
                           f"{payload['errorMessage']}")
            else:
                message = f"Function failed ({response['FunctionError']})"
            return error(FUNCTION_ERROR, message)

        if not is_envelope(payload):
            return error(INVOKE_ERROR,
                         "Response is not a denas-interface envelope")
        return payload
