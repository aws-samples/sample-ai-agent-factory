# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Unit tests for the RESPONSE interceptor Lambda.

Imports the handler directly from lambdas/response-interceptor/index.py by adding
that directory to sys.path. The path is resolved relative to this test file so the
tests pass regardless of the current working directory.

Note: Tests validate PII redaction patterns. For production with regulated data,
HIPAA controls are required for PHI, PCI-DSS for payment data, and GDPR for EU
user data. See AWS compliance documentation.
"""
import importlib.util
import copy
import json
import os
import sys
import pytest

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_LAMBDA_DIR = os.path.join(_REPO_ROOT, "lambdas", "response-interceptor")
if _LAMBDA_DIR not in sys.path:
    sys.path.insert(0, _LAMBDA_DIR)

# Load index.py under a unique module name. Both interceptor lambdas ship a module
# called `index`, so a plain `from index import handler` would collide in sys.modules
# when both unit-test files run in the same pytest session.
_spec = importlib.util.spec_from_file_location(
    "response_interceptor_index", os.path.join(_LAMBDA_DIR, "index.py")
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
handler = _module.handler


def test_guardrail_later_failure_withholds_all_items_atomically(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    decisions = iter([
        {"action": "NONE", "outputText": "PRIVATE_FIRSTPRIVATE_LAST", "reasons": []},
        {"action": "ANONYMIZED", "outputText": "MASKED", "reasons": []},
        {"action": "ERROR", "outputText": None, "reasons": ["RuntimeError"]},
    ])
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: next(decisions))
    event = make_event(response_text="PRIVATE_FIRST")
    original = event["mcp"]["gatewayResponse"]["body"]
    original["result"]["content"].append({"type": "text", "text": "PRIVATE_LAST"})
    body = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    assert "result" not in body
    assert body["id"] == original["id"]
    assert "PRIVATE" not in str(body)
    assert original["result"]["content"][0]["text"] == "PRIVATE_FIRST"


@pytest.mark.parametrize("content", [
    [{"type": "image", "data": "PRIVATE"}],
    [{"type": "text", "text": 12}], None,
    [{"type": "text", "text": "x" * 11000}],
    [{"type": "text", "text": "safe", "other": "PRIVATE"}],
])
def test_guardrail_rejects_unscannable_content(monkeypatch, content):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Unbounded scan"))
    event = make_event()
    event["mcp"]["gatewayResponse"]["body"]["result"]["content"] = content
    assert "error" in handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]


def test_guardrail_preserves_mapped_anonymization_and_clean_item(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    decisions = iter([
        {"action": "NONE", "outputText": "PRIVATEclean", "reasons": []},
        {"action": "ANONYMIZED", "outputText": "MASKED", "reasons": []},
        {"action": "NONE", "outputText": "clean", "reasons": []},
    ])
    monkeypatch.setattr(_module.guardrail, "apply", lambda *args, **kwargs: next(decisions))
    event = make_event(response_text="PRIVATE")
    event["mcp"]["gatewayResponse"]["body"]["result"]["content"].append(
        {"type": "text", "text": "clean"})
    body = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    assert [item["text"] for item in body["result"]["content"]] == ["MASKED", "clean"]


def test_guardrail_checks_across_item_boundaries(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []
    def screen(text, **kwargs):
        scans.append(text)
        return {"action": "ANONYMIZED", "outputText": "[MASKED]", "reasons": []}
    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = make_event(response_text="alice@")
    event["mcp"]["gatewayResponse"]["body"]["result"]["content"].append(
        {"type": "text", "text": "example.com"})
    body = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    assert scans == ["alice@example.com"]
    assert "result" not in body


@pytest.mark.parametrize("change", [
    {"result": {"secret": "PRIVATE"}},
    {"result": "PRIVATE"},
    {"result": {"content": [], "isError": "PRIVATE"}},
    {"result": {"content": []}, "extra": "PRIVATE"},
    {"error": {"code": -1, "message": "PRIVATE", "data": "PRIVATE"}},
])
def test_guardrail_rejects_alternative_unscreened_representations(monkeypatch, change):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    event = make_event()
    event["mcp"]["gatewayResponse"]["body"] = {"jsonrpc": "2.0", "id": 1, **change}
    body = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    assert "result" not in body and "PRIVATE" not in str(body)


def make_event(tool_name="DatabaseAPI___execute_query", response_text="Hello world"):
    """Construct a valid RESPONSE interceptor input event (interceptorInputVersion 1.0)."""
    return {
        "interceptorInputVersion": "1.0",
        "mcp": {
            "rawGatewayRequest": {"body": "{}"},
            "gatewayRequest": {
                "path": "/mcp",
                "httpMethod": "POST",
                "headers": {},
                "body": {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": {}},
                },
            },
            "gatewayResponse": {
                "statusCode": 200,
                "headers": {"Mcp-Session-Id": "test-session"},
                "body": {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {"content": [{"type": "text", "text": response_text}]},
                },
            },
        },
    }


def test_redacts_email():
    """Emails in the response should be redacted."""
    event = make_event(response_text="Contact alice@example.com for details")
    result = handler(event, None)

    body = result["mcp"]["transformedGatewayResponse"]["body"]
    text = body["result"]["content"][0]["text"]
    assert "alice@example.com" not in text
    assert "[REDACTED_EMAIL]" in text


def test_redacts_ssn():
    """SSNs in the response should be redacted."""
    event = make_event(response_text="SSN: 123-45-6789")
    result = handler(event, None)

    body = result["mcp"]["transformedGatewayResponse"]["body"]
    text = body["result"]["content"][0]["text"]
    assert "123-45-6789" not in text
    assert "[REDACTED_SSN]" in text


def test_redacts_credit_card():
    """Credit card numbers should be redacted."""
    event = make_event(response_text="Card: 4111-1111-1111-1111")
    result = handler(event, None)

    body = result["mcp"]["transformedGatewayResponse"]["body"]
    text = body["result"]["content"][0]["text"]
    assert "4111-1111-1111-1111" not in text
    assert "[REDACTED_CREDIT_CARD]" in text


def test_truncates_large_response():
    """Responses over the size limit should be truncated."""
    large_text = "x" * 60_000
    event = make_event(response_text=large_text)
    result = handler(event, None)

    body = result["mcp"]["transformedGatewayResponse"]["body"]
    text = body["result"]["content"][0]["text"]
    assert len(text) <= 55_000  # 50K + truncation message
    assert "[TRUNCATED" in text


def test_passthrough_clean_response():
    """A clean response without PII should pass through unchanged."""
    event = make_event(response_text="The weather is sunny, 72F")
    result = handler(event, None)

    assert result["interceptorOutputVersion"] == "1.0"
    body = result["mcp"]["transformedGatewayResponse"]["body"]
    assert body["result"]["content"][0]["text"] == "The weather is sunny, 72F"


if __name__ == "__main__":
    test_redacts_email()
    test_redacts_ssn()
    test_redacts_credit_card()
    test_truncates_large_response()
    test_passthrough_clean_response()
    print("All response interceptor tests passed!")


def _initialized_ack_event():
    return {"interceptorInputVersion": "1.0",
            "mcp": {"gatewayRequest": {
                "httpMethod": "POST", "path": "/mcp",
                "body": {"jsonrpc": "2.0", "method": "notifications/initialized"}},
                "gatewayResponse": {"statusCode": 202,
                                    "headers": {"X-Native": "retained"},
                                    "nativeTransportMetadata": {"ignored": "PRIVATE"}}}}


def test_initialized_ack_has_no_body_and_no_unscreened_metadata(monkeypatch):
    import copy
    ack_module = _module
    monkeypatch.setattr(ack_module.guardrail, "enabled", lambda: True)
    event = _initialized_ack_event()
    original = copy.deepcopy(event)
    response = ack_module.handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert response == {"statusCode": 202, "headers": {"X-Native": "retained"}}
    assert "body" not in response and "PRIVATE" not in str(response)
    assert event == original


@pytest.mark.parametrize("encoded,params", [(False, False), (False, True),
                                           (True, False), (True, True)])
def test_initialized_ack_accepts_native_dictionary_or_json_notification(encoded, params, monkeypatch):
    import json
    ack_module = _module
    monkeypatch.setattr(ack_module.guardrail, "enabled", lambda: True)
    event = _initialized_ack_event()
    if params:
        event["mcp"]["gatewayRequest"]["body"]["params"] = {}
    if encoded:
        event["mcp"]["gatewayRequest"]["body"] = json.dumps(event["mcp"]["gatewayRequest"]["body"])
    assert ack_module.handler(event, None)["mcp"]["transformedGatewayResponse"] == {
        "statusCode": 202, "headers": {"X-Native": "retained"}}


def test_initialized_ack_accepts_explicit_native_non_streaming_metadata(monkeypatch):
    ack_module = _module
    monkeypatch.setattr(ack_module.guardrail, "enabled", lambda: True)
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["isStreamingResponse"] = False
    assert ack_module.handler(event, None)["mcp"]["transformedGatewayResponse"] == {
        "statusCode": 202, "headers": {"X-Native": "retained"}}


@pytest.mark.parametrize("status", [200, 201, 204, 403, 500, True, 202.0, "202", None])
def test_initialized_ack_rejects_other_statuses_and_status_types(status):
    ack_module = _module
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["statusCode"] = status
    assert ack_module._notification_ack(event) is None


@pytest.mark.parametrize("body", [None, "", {}, [], {"result": {"secret": "PRIVATE"}}])
def test_initialized_ack_never_accepts_a_present_response_body(body, monkeypatch):
    ack_module = _module
    monkeypatch.setattr(ack_module.guardrail, "enabled", lambda: True)
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["body"] = body
    assert ack_module._notification_ack(event) is None
    output = ack_module.handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert "error" in output["body"] and "PRIVATE" not in str(output["body"])


@pytest.mark.parametrize("method", ["tools/call", "tools/list", "initialize",
                                  "ping", "notifications/cancelled", "PRIVATE"])
def test_initialized_ack_never_accepts_other_methods(method, monkeypatch):
    ack_module = _module
    monkeypatch.setattr(ack_module.guardrail, "enabled", lambda: True)
    event = _initialized_ack_event()
    event["mcp"]["gatewayRequest"]["body"]["method"] = method
    assert ack_module._notification_ack(event) is None
    output = ack_module.handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert "error" in output["body"]


@pytest.mark.parametrize("identifier", [None, 0, "PRIVATE"])
def test_initialized_ack_requires_id_to_be_absent(identifier):
    ack_module = _module
    event = _initialized_ack_event()
    event["mcp"]["gatewayRequest"]["body"]["id"] = identifier
    assert ack_module._notification_ack(event) is None


@pytest.mark.parametrize("params", [None, False, 0, "", [], ["PRIVATE"]])
def test_initialized_ack_rejects_malformed_params(params):
    ack_module = _module
    event = _initialized_ack_event()
    event["mcp"]["gatewayRequest"]["body"]["params"] = params
    assert ack_module._notification_ack(event) is None


@pytest.mark.parametrize("field,value", [
    ("result", {}), ("error", {}), ("content", []), ("structuredContent", {}),
    ("chunks", []), ("events", []), ("rawBody", ""), ("payload", {}),
    ("stream", True), ("streaming", True), ("streaming", 0),
    ("isStreamingResponse", True), ("isStreamingResponse", 0),
    ("isStreamingResponse", "False"), ("isStreamingResponse", None)])
def test_initialized_ack_rejects_alternate_payload_and_streaming(field, value):
    ack_module = _module
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"][field] = value
    assert ack_module._notification_ack(event) is None


def test_initialized_ack_requires_trusted_version_point_method_path_and_envelope():
    import copy
    ack_module = _module
    base = _initialized_ack_event()
    for field, value in (("interceptorInputVersion", "2.0"),
                         ("interceptionPoint", "REQUEST")):
        event = copy.deepcopy(base)
        event[field] = value
        assert ack_module._notification_ack(event) is None
    for field, value in (("httpMethod", "GET"), ("path", "/other")):
        event = copy.deepcopy(base)
        event["mcp"]["gatewayRequest"][field] = value
        assert ack_module._notification_ack(event) is None
    for body in (None, [], "PRIVATE", {"jsonrpc": "1.0", "method": "notifications/initialized"},
                 {"jsonrpc": "2.0", "method": "notifications/initialized", "extra": "PRIVATE"},
                 {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {"x": "x" * 10001}}):
        event = copy.deepcopy(base)
        event["mcp"]["gatewayRequest"]["body"] = body
        assert ack_module._notification_ack(event) is None


def test_initialized_ack_keeps_present_text_on_managed_screening_path(monkeypatch):
    ack_module = _module
    monkeypatch.setattr(ack_module.guardrail, "enabled", lambda: True)
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["body"] = {
        "jsonrpc": "2.0", "result": {"content": [{"type": "text", "text": "PRIVATE"}]}}
    monkeypatch.setattr(ack_module.guardrail, "apply",
                        lambda *args, **kwargs: {"action": "ERROR", "outputText": None, "reasons": ["Unavailable"]})
    output = ack_module.handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert "error" in output["body"] and "PRIVATE" not in str(output["body"])


@pytest.mark.parametrize("managed", [False, True])
def test_serialized_request_body_keeps_screening_and_redaction(monkeypatch, managed):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: managed)
    scans = []
    context = object()

    def screen(text, source, context=None):
        scans.append((text, source, context))
        return {"action": "NONE", "outputText": text, "reasons": []}

    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = make_event(response_text="Contact alice@example.com")
    event["mcp"]["gatewayRequest"]["body"] = json.dumps(event["mcp"]["gatewayRequest"]["body"])
    original = copy.deepcopy(event)

    output = handler(event, context)["mcp"]["transformedGatewayResponse"]

    assert output["statusCode"] == 200
    assert output["body"]["result"]["content"][0]["text"] == "Contact [REDACTED_EMAIL]"
    assert scans == ([("Contact alice@example.com", "OUTPUT", context)] if managed else [])
    assert event == original


def test_serialized_request_body_preserves_initialize_method_for_validation(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Protocol metadata was screened as tool content"))
    event = make_event()
    event["mcp"]["gatewayRequest"]["body"] = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {},
    })
    event["mcp"]["gatewayResponse"]["body"]["result"] = {
        "protocolVersion": "2025-11-25", "capabilities": {},
        "serverInfo": {"name": "synthetic-server", "version": "1"},
    }
    original = copy.deepcopy(event)

    output = handler(event, None)["mcp"]["transformedGatewayResponse"]

    assert output["body"] == original["mcp"]["gatewayResponse"]["body"]
    assert event == original


@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("request_body", [
    "{PRIVATE", "", '"PRIVATE"', "[]", "null", "0", "false",
    None, [], 0, False, {"params": None}, '{"params":[]}',
])
def test_malformed_request_body_withholds_response(monkeypatch, managed, request_body):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: managed)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Malformed request reached managed screening"))
    event = make_event(response_text="PRIVATE_RESPONSE")
    event["mcp"]["gatewayRequest"]["body"] = request_body
    original = copy.deepcopy(event)

    output = handler(event, None)["mcp"]["transformedGatewayResponse"]

    assert output == {"statusCode": 200, "body": {
        "jsonrpc": "2.0", "id": 1,
        "error": {"code": -32603, "message": "Response withheld by guardrail screening."},
    }}
    assert "PRIVATE" not in str(output)
    assert event == original


@pytest.mark.parametrize("encoded", [False, True])
@pytest.mark.parametrize("code,message", [
    (-32600, "Request exceeds maximum row limit."),
    (-32600, "Request blocked: dangerous SQL pattern detected in tool 'DatabaseAPI___execute_query' (argument 'query')."),
    (-32000, "No policy applies to the request (denied by default)."),
])
def test_screened_jsonrpc_refusal_preserves_code_message_and_id(monkeypatch, encoded, code, message):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []
    context = object()

    def screen(text, source, context=None):
        scans.append((text, source, context))
        return {"action": "NONE", "outputText": text, "reasons": []}

    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = make_event()
    event["mcp"]["gatewayResponse"]["body"] = {
        "jsonrpc": "2.0", "id": 1, "error": {"code": code, "message": message},
    }
    if encoded:
        event["mcp"]["gatewayRequest"]["body"] = json.dumps(event["mcp"]["gatewayRequest"]["body"])
    original = copy.deepcopy(event)

    output = handler(event, context)["mcp"]["transformedGatewayResponse"]

    assert output == {"statusCode": 200, "body": original["mcp"]["gatewayResponse"]["body"]}
    assert scans == [(message, "OUTPUT", context)]
    assert event == original


def test_screened_jsonrpc_error_receives_local_pii_redaction(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []

    def screen(text, **kwargs):
        scans.append(text)
        return {"action": "NONE", "outputText": text, "reasons": []}

    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = make_event()
    event["mcp"]["gatewayResponse"]["body"] = {
        "jsonrpc": "2.0", "id": 1,
        "error": {"code": -32000, "message": "Contact alice@example.com; SSN 123-45-6789"},
    }
    original = copy.deepcopy(event)

    body = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]

    assert body == {"jsonrpc": "2.0", "id": 1, "error": {
        "code": -32000, "message": "Contact [REDACTED_EMAIL]; SSN [REDACTED_SSN]",
    }}
    assert scans == ["Contact alice@example.com; SSN 123-45-6789"]
    assert event == original


@pytest.mark.parametrize("action", ["ERROR", "BLOCKED", "ANONYMIZED"])
def test_jsonrpc_error_screening_failure_or_intervention_withholds_message(monkeypatch, action):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []

    def screen(text, **kwargs):
        scans.append(text)
        return {"action": action, "outputText": "MASKED" if action == "ANONYMIZED" else None,
                "reasons": ["SyntheticFailureOrIntervention"]}

    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = make_event()
    event["mcp"]["gatewayResponse"]["body"] = {
        "jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "PRIVATE"},
    }
    original = copy.deepcopy(event)

    body = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]

    assert body == {"jsonrpc": "2.0", "id": 1, "error": {
        "code": -32603, "message": "Response withheld by guardrail screening.",
    }}
    assert scans == ["PRIVATE"]
    assert "PRIVATE" not in str(body) and "MASKED" not in str(body)
    assert event == original


@pytest.mark.parametrize("managed", [False, True])
@pytest.mark.parametrize("body", [
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "PRIVATE", "data": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "PRIVATE"}, "extra": "PRIVATE"},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "PRIVATE"}, "result": {}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": True, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": 1.0, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": 2 ** 31, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -(2 ** 31) - 1, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": {"private": "PRIVATE"}}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "\ud800PRIVATE"}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "PRIVATE" * 2000}},
    {"jsonrpc": "2.0", "id": 1, "error": {"code": -1}},
    {"jsonrpc": "2.0", "id": 1, "error": None},
    {"jsonrpc": "2.0", "id": True, "error": {"code": -1, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": "x" * 129, "error": {"code": -1, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "id": [], "error": {"code": -1, "message": "PRIVATE"}},
    {"jsonrpc": "1.0", "id": 1, "error": {"code": -1, "message": "PRIVATE"}},
    {"id": 1, "error": {"code": -1, "message": "PRIVATE"}},
    {"jsonrpc": "2.0", "error": {"code": -1, "message": "PRIVATE"}},
])
def test_malformed_jsonrpc_errors_are_withheld_before_screening(monkeypatch, managed, body):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: managed)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Malformed error reached managed screening"))
    event = make_event()
    event["mcp"]["gatewayResponse"]["body"] = body
    original = copy.deepcopy(event)

    output = handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]

    assert output["error"] == {"code": -32603, "message": "Response withheld by guardrail screening."}
    assert "PRIVATE" not in str(output)
    assert event == original
