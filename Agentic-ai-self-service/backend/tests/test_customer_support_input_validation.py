"""Malformed tools fail at the shared live/exported execution boundary."""

import json
import math
import urllib.error
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from app.services import codegen_templates
from app.services.codegen_templates import customer_support_impl as support
from app.services.codegen_templates import dynamic_tools_impl as web
from app.services.runtime_invocation import invocation_failure_metadata


def test_builtin_gateway_schemas_fit_the_actual_sdk_target_contract():
    import boto3
    from app.services.gateway_deployer import GATEWAY_TOOL_SCHEMAS
    from botocore.validate import validate_parameters

    # No AWS request is made. This validates the exact vendor SDK shape used
    # by the deployment, which supports fewer fields than general JSON Schema.
    client = boto3.client(
        "bedrock-agentcore-control",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",  # pragma: allowlist secret
    )
    validate_parameters(
        {
            "gatewayIdentifier": "test-gateway",
            "name": "Tools",
            "targetConfiguration": {
                "mcp": {
                    "lambda": {
                        "lambdaArn": "arn:aws:lambda:us-east-1:123456789012:function:Tools",
                        "toolSchema": {"inlinePayload": list(GATEWAY_TOOL_SCHEMAS.values())},
                    }
                }
            },
            "credentialProviderConfigurations": [{"credentialProviderType": "GATEWAY_IAM_ROLE"}],
        },
        client.meta.service_model.operation_model("CreateGatewayTarget").input_shape,
    )


@pytest.mark.parametrize(
    "http_status, detail, expected_status",
    [
        (429, "private-provider-body", 429),
        (True, "private-provider-body", None),
        (700, "private-provider-body", None),
        (None, "The read-only dependency returned HTTP 429", 429),
    ],
)
def test_tool_oracle_failure_retains_only_controlled_classification(monkeypatch, http_status, detail, expected_status):
    from tests.integration import test_template_deployments as matrix

    records = []
    api = SimpleNamespace(capture_failure_metadata=records.append)
    monkeypatch.setattr(
        matrix,
        "_invoke_http",
        lambda *args, **kwargs: json.dumps(
            {
                "error": "tool_unavailable",
                "httpStatus": http_status,
                "detail": detail,
                "arguments": {"query": "private-input"},
            }
        ),
    )
    with pytest.raises(AssertionError):
        matrix._invoke_http_template(api, case=matrix.TEMPLATE_CASES[0], status={"runtime_id": "it_test"})
    assert len(records) == 1
    assert records[0]["toolError"] == "tool_unavailable"
    assert records[0].get("httpStatus") == expected_status
    serialized = json.dumps(records)
    assert "private-provider-body" not in serialized
    assert "private-input" not in serialized
    assert "arguments" not in serialized


def _handler(source):
    namespace = {}
    exec(compile(source, "<support_tools>", "exec"), namespace)
    return namespace["lambda_handler"]


@pytest.mark.parametrize(
    "source",
    [
        codegen_templates.dynamic_tools_lambda_source(),
        codegen_templates.customer_support_tools_lambda_source(),
    ],
)
@pytest.mark.parametrize("limit", [None, True, False, "10", 10.0, [], {}, -1, 0, 101])
def test_list_orders_invalid_limit_is_structured_and_never_echoed(source, limit):
    context = SimpleNamespace(
        client_context=SimpleNamespace(custom={"bedrockAgentCoreToolName": "Tools___list_orders"})
    )
    result = _handler(source)({"customer_id": "CUST-001", "limit": limit}, context)
    assert result["statusCode"] == 200
    assert json.loads(result["body"]) == {
        "error": "invalid_tool_input",
        "field": "limit",
        "detail": "limit must be an integer from 1 to 100",
    }


@pytest.mark.parametrize("event", [None, [], {"customer_id": {}}, {"customer_id": " "}, {"customer_id": "x" * 65}])
def test_customer_identifier_is_validated_before_dictionary_lookup(event):
    with pytest.raises(support.ToolInputError):
        support._do_list_orders(event)


@pytest.mark.parametrize("limit", [1, 10, 100])
def test_list_orders_keeps_default_and_bounded_legitimate_behavior(limit):
    body = json.loads(support._do_list_orders({"customer_id": "CUST-001", "limit": limit}))
    assert body["customer_id"] == "CUST-001"
    assert len(body["orders"]) == min(limit, 3)
    assert [item["order_date"] for item in body["orders"]] == sorted(
        [item["order_date"] for item in body["orders"]], reverse=True
    )


@pytest.mark.parametrize("amount", [None, True, "10", [], {}, 0, -1, math.inf, -math.inf, math.nan])
def test_refund_rejects_malformed_or_nonfinite_amounts_before_processing(amount):
    with pytest.raises(support.ToolInputError):
        support._do_process_refund({"order_id": "ORD-12345", "reason": "synthetic check", "amount": amount})


def test_refund_legitimate_request_is_processed_once_and_over_total_is_refused():
    assert json.loads(support._do_process_refund({"order_id": "ORD-12345", "reason": "synthetic check", "amount": 10}))[
        "success"
    ]
    assert "error" in json.loads(
        support._do_process_refund({"order_id": "ORD-12345", "reason": "synthetic check", "amount": 80})
    )


@pytest.mark.parametrize("status, attempts", [(400, 1), (401, 1), (403, 1), (404, 1), (503, 3)])
def test_read_only_http_retries_only_transient_responses(monkeypatch, status, attempts):
    failure = urllib.error.HTTPError("https://example.com", status, "private-provider-body", {}, None)
    opener = Mock(side_effect=failure)
    monkeypatch.setattr(web._HTTP_OPENER, "open", opener)
    monkeypatch.setattr(web.time, "sleep", lambda _seconds: None)
    with pytest.raises(web.ToolUnavailable) as caught:
        web._http_get("https://example.com")
    assert opener.call_count == attempts
    assert caught.value.__cause__ is failure
    assert "private-provider-body" not in str(caught.value)


def test_invocation_diagnostics_keep_codes_and_correlation_without_payload_or_secrets():
    from botocore.exceptions import ClientError

    failure = ClientError(
        {
            "Error": {"Code": "RuntimeClientError", "Message": "customer-private-payload secret-token"},
            "ResponseMetadata": {"RequestId": "1cefa302-8922-4082-ac78-9bbc98018383", "HTTPStatusCode": 500},
        },
        "InvokeAgentRuntime",
    )
    metadata = invocation_failure_metadata(
        failure, runtime_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/test_runtime", started_at=0
    )
    assert metadata["errorCode"] == "RuntimeClientError"
    assert metadata["httpStatus"] == 500 and metadata["requestId"] == "1cefa302-8922-4082-ac78-9bbc98018383"
    assert metadata["attempt"] == 1 and metadata["dispatchRetry"] is False
    assert "private" not in json.dumps(metadata) and "secret" not in json.dumps(metadata)


@pytest.mark.parametrize("code", [[], {}, None, 3])
def test_malformed_provider_error_code_cannot_break_failure_classification(code):
    failure = RuntimeError("private payload")
    failure.response = {"Error": {"Code": code}, "ResponseMetadata": {}}
    metadata = invocation_failure_metadata(
        failure, runtime_arn="arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/test_runtime", started_at=0
    )
    assert metadata["errorCode"] == "UnexpectedInvocationError"


@pytest.mark.parametrize("retry_after, attempts, sleeps", [("60", 1, []), ("1", 3, [1, 1]), ("invalid", 1, [])])
def test_read_only_retry_after_respects_total_deadline(monkeypatch, retry_after, attempts, sleeps):
    failure = urllib.error.HTTPError("https://example.com", 429, "private", {"Retry-After": retry_after}, None)
    opener = Mock(side_effect=failure)
    waits = []
    monkeypatch.setattr(web._HTTP_OPENER, "open", opener)
    monkeypatch.setattr(web.time, "sleep", waits.append)
    with pytest.raises(web.ToolUnavailable):
        web._http_get("https://example.com", timeout=10)
    assert opener.call_count == attempts and waits == sleeps


@pytest.mark.parametrize("seconds, permitted", [(3, True), (60, False)])
def test_http_date_retry_after_is_bounded_by_the_same_deadline(seconds, permitted):
    import email.utils
    import time
    from datetime import datetime, timedelta, timezone

    when = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    error = urllib.error.HTTPError(
        "https://example.com", 503, "private", {"Retry-After": email.utils.format_datetime(when, usegmt=True)}, None
    )
    delay = web._read_retry_delay(error, 0, time.monotonic() + 10)
    assert (delay is not None) is permitted
    if permitted:
        assert 0 <= delay <= seconds


@pytest.mark.parametrize("status, attempts", [(503, 3), (403, 1)])
def test_pinned_read_only_requests_keep_status_policy_and_close_every_connection(monkeypatch, status, attempts):
    response = Mock(status=status)
    response.getheader.return_value = None
    connection = Mock()
    connection.getresponse.return_value = response
    constructor = Mock(return_value=connection)
    monkeypatch.setattr(web, "_PinnedHTTPSConnection", constructor)
    monkeypatch.setattr(web.time, "sleep", lambda _seconds: None)
    with pytest.raises(web.ToolUnavailable):
        web._http_get("https://example.com", address_records=[("pinned-public-address",)])
    assert constructor.call_count == attempts
    assert connection.close.call_count == attempts
    response.read.assert_not_called()


def test_pinned_public_address_transport_failure_can_try_the_next_validated_address(monkeypatch):
    import errno

    first, second = ("validated-public-v6",), ("validated-public-v4",)
    getter = Mock(side_effect=[OSError(errno.ENETUNREACH, "private transport details"), b"public response"])
    monkeypatch.setattr(web, "_pinned_get", getter)
    monkeypatch.setattr(web.time, "sleep", lambda _seconds: None)
    assert web._http_get("https://example.com", address_records=[first, second]) == b"public response"
    assert [call.args[1] for call in getter.call_args_list] == [first, second]


def test_pinned_tls_certificate_failure_is_never_retried(monkeypatch):
    import ssl

    getter = Mock(side_effect=ssl.SSLCertVerificationError("private certificate details"))
    monkeypatch.setattr(web, "_pinned_get", getter)
    with pytest.raises(web.ToolUnavailable):
        web._http_get("https://example.com", address_records=[("validated-public-address",)])
    assert getter.call_count == 1


def test_async_failure_metadata_is_captured_before_row_cleanup_and_excludes_body():
    from tests.integration import test_template_deployments as matrix

    order = []
    captured = []

    class Response:
        status_code = 202

        def json(self):
            return {"testId": "test-id"}

    class Poll(Response):
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "status": "completed",
                "success": False,
                "error": "private-secret-payload",
                "response": "private answer",
            }

    class Session:
        base_url = "https://example.test"

        def post(self, *args, **kwargs):
            return Response()

        def get(self, *args, **kwargs):
            return Poll()

        def capture_failure_metadata(self, value):
            order.append("capture")
            captured.append(value)

        def delete(self, *args, **kwargs):
            order.append("delete")
            response = Response()
            response.status_code = 200
            return response

    with pytest.raises(AssertionError, match="invocation failed"):
        matrix._invoke_http(
            Session(),
            case=matrix.TEMPLATE_CASES[0],
            status={"runtime_id": "fixture", "runtime_endpoint": "endpoint"},
            prompt="private input",
            session_id="session",
            label="synthetic check",
        )
    assert order == ["capture", "delete"]
    assert "private" not in json.dumps(captured) and "secret" not in json.dumps(captured)
