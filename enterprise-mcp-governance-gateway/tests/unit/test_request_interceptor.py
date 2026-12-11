# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0

"""Unit tests for the REQUEST interceptor Lambda.

Imports the handler directly from lambdas/request-interceptor/index.py by adding
that directory to sys.path. The path is resolved relative to this test file so the
tests pass regardless of the current working directory.
"""
import copy
import importlib.util
import json
import math
import os
import sys
import pytest

_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
_LAMBDA_DIR = os.path.join(_REPO_ROOT, "lambdas", "request-interceptor")
if _LAMBDA_DIR not in sys.path:
    sys.path.insert(0, _LAMBDA_DIR)

# Load index.py under a unique module name. Both interceptor lambdas ship a module
# called `index`, so a plain `from index import handler` would collide in sys.modules
# when both unit-test files run in the same pytest session.
_spec = importlib.util.spec_from_file_location(
    "request_interceptor_index", os.path.join(_LAMBDA_DIR, "index.py")
)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
handler = _module.handler


@pytest.mark.parametrize("decision", ["ERROR", "ANONYMIZED", "BLOCKED"])
def test_guardrail_refuses_original_nested_arguments(monkeypatch, decision):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []
    def screen(text, source, context=None):
        scans.append((text, source))
        return {"action": decision, "outputText": "MASKED", "reasons": ["Static"]}
    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = {"mcp": {"gatewayRequest": {"body": {
        "jsonrpc": "2.0", "id": 77, "method": "tools/call",
        "params": {"name": "safe_tool", "arguments": {"nested": [{"secret": "PRIVATE_SENTINEL"}]}}
    }}}}
    result = handler(event, None)
    assert "transformedGatewayRequest" not in result["mcp"]
    assert result["mcp"]["transformedGatewayResponse"]["body"]["id"] == 77
    assert "PRIVATE_SENTINEL" not in str(result)
    assert "PRIVATE_SENTINEL" in scans[0][0]
    assert scans[0][1] == "INPUT"


def test_guardrail_allows_valid_nested_arguments(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    monkeypatch.setattr(_module.guardrail, "apply", lambda text, source, context=None:
                        {"action": "NONE", "outputText": text, "reasons": []})
    body = {"id": 78, "method": "tools/call", "params": {
        "name": "safe_tool", "arguments": {"nested": [False, 3, {"text": "safe"}]}}}
    assert handler({"mcp": {"gatewayRequest": {"body": body}}}, None)[
        "mcp"]["transformedGatewayRequest"]["body"] == body


def test_guardrail_rejects_oversize_without_partial_scan(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Partial scan"))
    body = {"id": 79, "method": "tools/call", "params": {
        "name": "safe_tool", "arguments": {"safe": "x" * 11000}}}
    result = handler({"mcp": {"gatewayRequest": {"body": body}}}, None)
    assert "error" in result["mcp"]["transformedGatewayResponse"]["body"]


@pytest.mark.parametrize("arguments", [[], 0, False, "", None])
def test_falsy_invalid_arguments_are_refused_before_forwarding(arguments):
    body = {"id": 80, "method": "tools/call", "params": {
        "name": "safe_tool", "arguments": arguments}}
    result = handler({"mcp": {"gatewayRequest": {"body": body}}}, None)
    assert "transformedGatewayRequest" not in result["mcp"]
    assert result["mcp"]["transformedGatewayResponse"]["body"]["id"] == 80


@pytest.mark.parametrize("event", [
    {"mcp": []}, {"mcp": {"gatewayRequest": []}},
    {"mcp": {"gatewayRequest": {"body": []}}},
    {"mcp": {"gatewayRequest": {"body": {"params": []}}}},
])
def test_malformed_envelope_returns_controlled_error(event):
    assert "error" in handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]


def make_event(method="tools/call", tool_name="DocsAPI___get_page", arguments=None, headers=None):
    """Construct a valid REQUEST interceptor input event (interceptorInputVersion 1.0)."""
    return {
        "interceptorInputVersion": "1.0",
        "mcp": {
            "rawGatewayRequest": {"body": "{}"},
            "gatewayRequest": {
                "path": "/mcp",
                "httpMethod": "POST",
                "headers": headers
                or {
                    # Unsigned demo JWT; payload decodes to {"sub": "test@example.com"}
                    "Authorization": "Bearer eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9."
                    "eyJzdWIiOiAidGVzdEBleGFtcGxlLmNvbSJ9.abc"
                },
                "body": {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": method,
                    "params": {"name": tool_name, "arguments": arguments or {}},
                },
            },
        },
    }


def test_passthrough_normal_request():
    """Normal request should pass through unchanged."""
    event = make_event(tool_name="DocsAPI___get_page", arguments={"pageId": "arch-overview"})
    result = handler(event, None)

    assert result["interceptorOutputVersion"] == "1.0"
    assert "transformedGatewayRequest" in result["mcp"]
    assert "transformedGatewayResponse" not in result["mcp"]


def test_blocks_dangerous_sql():
    """SQL with DROP TABLE should be blocked with a JSON-RPC error."""
    event = make_event(
        tool_name="DatabaseAPI___execute_query",
        arguments={"query": "DROP TABLE users"},
    )
    result = handler(event, None)

    assert result["interceptorOutputVersion"] == "1.0"
    assert "transformedGatewayResponse" in result["mcp"]
    response = result["mcp"]["transformedGatewayResponse"]
    assert response["body"]["error"]["code"] == -32600
    assert "dangerous SQL" in response["body"]["error"]["message"]


def test_blocks_sensitive_tool_outside_hours():
    """Sensitive tools are blocked outside 09:00-17:00 UTC; allowed during."""
    from datetime import datetime, timezone

    current_hour = datetime.now(timezone.utc).hour
    event = make_event(
        tool_name="DatabaseAPI___query_audit_logs",
        arguments={"startDate": "2026-01-01"},
    )
    result = handler(event, None)

    if current_hour < 9 or current_hour >= 17:
        assert "transformedGatewayResponse" in result["mcp"]
        msg = result["mcp"]["transformedGatewayResponse"]["body"]["error"]["message"]
        assert "business hours" in msg
    else:
        assert "transformedGatewayRequest" in result["mcp"]


def test_allows_safe_sql():
    """Safe SELECT query should pass through."""
    event = make_event(
        tool_name="DatabaseAPI___execute_query",
        arguments={"query": "SELECT * FROM users WHERE id = 1"},
    )
    result = handler(event, None)

    assert "transformedGatewayRequest" in result["mcp"]
    assert "transformedGatewayResponse" not in result["mcp"]


@pytest.mark.parametrize("max_rows", [0, 1000, 999.5, -1, -(2**53 - 1), 0.0, -0.0])
def test_numeric_compatibility_preserves_accepted_numeric_values(monkeypatch, max_rows):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(tool_name="DatabaseAPI___execute_query",
                       arguments={"query": "SELECT 1", "maxRows": max_rows})
    result = handler(event, None)
    assert "transformedGatewayResponse" not in result["mcp"]
    arguments = result["mcp"]["transformedGatewayRequest"]["body"]["params"]["arguments"]
    assert type(arguments["maxRows"]) is float
    assert arguments["maxRows"] == max_rows
    assert arguments["query"] == "SELECT 1"
    if type(max_rows) is float and max_rows == 0:
        assert math.copysign(1, arguments["maxRows"]) == math.copysign(1, max_rows)


@pytest.mark.parametrize("max_rows", [
    1001, 1000.0001, 2**53 + 1, True, False, "0", None, [], {},
    pytest.param(float("nan"), id="nan"),
    pytest.param(float("inf"), id="positive-infinity"),
    pytest.param(float("-inf"), id="negative-infinity"),
])
def test_numeric_compatibility_refuses_invalid_or_excessive_values(monkeypatch, max_rows):
    # The local refusal must not depend on managed screening being enabled.
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(tool_name="DatabaseAPI___execute_query",
                       arguments={"query": "SELECT 1", "maxRows": max_rows})
    result = handler(event, None)
    assert "transformedGatewayRequest" not in result["mcp"]
    response = result["mcp"]["transformedGatewayResponse"]["body"]
    assert response["id"] == 1
    assert response["error"]["code"] == -32600
    assert response["error"]["message"] in {
        "Invalid maxRows value.", "Request exceeds maximum row limit."}


@pytest.mark.parametrize("max_rows", [-2**53, -(2**53 + 1), -(10**100)])
def test_numeric_compatibility_never_rounds_unsafe_negative_integers(monkeypatch, max_rows):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(tool_name="DatabaseAPI___execute_query",
                       arguments={"query": "SELECT 1", "maxRows": max_rows})
    result = handler(event, None)
    arguments = result["mcp"]["transformedGatewayRequest"]["body"]["params"]["arguments"]
    assert type(arguments["maxRows"]) is int
    assert arguments["maxRows"] == max_rows


@pytest.mark.parametrize("method,tool", [
    ("tools/call", "DocsAPI___get_page"),
    ("tools/call", "DatabaseAPI___execute_query_suffix"),
    ("tools/call", "execute_query"),
    ("tools/list", "DatabaseAPI___execute_query"),
    ("initialize", "DatabaseAPI___execute_query"),
])
def test_numeric_compatibility_is_scoped_to_exact_tool_invocation(monkeypatch, method, tool):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(method=method, tool_name=tool, arguments={"maxRows": True})
    original = copy.deepcopy(event)
    result = handler(event, None)
    forwarded = result["mcp"]["transformedGatewayRequest"]["body"]
    assert forwarded == original["mcp"]["gatewayRequest"]["body"]
    assert forwarded["params"]["arguments"]["maxRows"] is True
    assert event == original


@pytest.mark.parametrize("arguments", [
    {"query": "SELECT 1"},
    {"query": "SELECT 1", "maxrows": 0},
    {"query": "SELECT 1", "nested": {"maxRows": 0}},
])
def test_numeric_compatibility_does_not_create_or_rewrite_other_fields(monkeypatch, arguments):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(tool_name="DatabaseAPI___execute_query", arguments=copy.deepcopy(arguments))
    original = copy.deepcopy(event)
    result = handler(event, None)
    forwarded = result["mcp"]["transformedGatewayRequest"]["body"]["params"]["arguments"]
    assert forwarded == arguments
    assert "maxRows" not in forwarded
    assert event == original
    if "nested" in forwarded:
        assert type(forwarded["nested"]["maxRows"]) is int


def test_numeric_compatibility_preserves_original_dictionary_envelope(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(tool_name="DatabaseAPI___execute_query", arguments={
        "query": "SELECT 1", "maxRows": 0, "nested": [{"keep": False}]})
    body = event["mcp"]["gatewayRequest"]["body"]
    body["id"] = "numeric-regression"
    body["extension"] = {"unchanged": "body-field"}
    body["params"]["extension"] = ["params-field"]
    original = copy.deepcopy(event)
    result = handler(event, None)
    forwarded = result["mcp"]["transformedGatewayRequest"]["body"]
    assert event == original
    assert type(body["params"]["arguments"]["maxRows"]) is int
    assert type(forwarded["params"]["arguments"]["maxRows"]) is float
    assert forwarded["id"] == "numeric-regression"
    assert forwarded["extension"] == original["mcp"]["gatewayRequest"]["body"]["extension"]
    assert forwarded["params"]["extension"] == ["params-field"]
    assert forwarded["params"]["arguments"]["query"] == "SELECT 1"
    assert forwarded["params"]["arguments"]["nested"] == [{"keep": False}]
    assert forwarded["jsonrpc"] == "2.0"


def test_numeric_compatibility_preserves_original_string_body(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: False)
    event = make_event(tool_name="DatabaseAPI___execute_query",
                       arguments={"query": "SELECT 1", "maxRows": 0, "keep": [1, False]})
    encoded = json.dumps(event["mcp"]["gatewayRequest"]["body"], indent=2)
    event["mcp"]["gatewayRequest"]["body"] = encoded
    original = copy.deepcopy(event)
    result = handler(event, None)
    forwarded = result["mcp"]["transformedGatewayRequest"]["body"]
    assert event == original
    assert event["mcp"]["gatewayRequest"]["body"] == encoded
    assert type(forwarded["params"]["arguments"]["maxRows"]) is float
    assert forwarded["params"]["arguments"]["keep"] == [1, False]
    assert forwarded["params"]["arguments"]["query"] == "SELECT 1"
    assert forwarded["jsonrpc"] == "2.0" and forwarded["id"] == 1


def test_numeric_compatibility_screens_complete_normalized_arguments(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []
    context = object()
    def screen(text, source, context=None):
        scans.append((text, source, context))
        return {"action": "NONE", "outputText": text, "reasons": []}
    monkeypatch.setattr(_module.guardrail, "apply", screen)
    arguments = {"query": "SELECT 1", "maxRows": 0,
                 "nested": [{"tail": "COMPLETE_NESTED_SENTINEL"}, False, 7]}
    event = make_event(tool_name="DatabaseAPI___execute_query", arguments=arguments)
    result = handler(event, context)
    assert len(scans) == 1
    scanned = json.loads(scans[0][0])
    assert type(scanned["maxRows"]) is float and scanned["maxRows"] == 0
    assert scanned["nested"] == arguments["nested"]
    assert scanned["query"] == "SELECT 1" and set(scanned) == set(arguments)
    assert scans[0][1] == "INPUT" and scans[0][2] is context
    forwarded = result["mcp"]["transformedGatewayRequest"]["body"]["params"]["arguments"]
    assert forwarded == scanned
    assert type(forwarded["maxRows"]) is float
    assert type(arguments["maxRows"]) is int


@pytest.mark.parametrize("decision", ["ERROR", "ANONYMIZED", "BLOCKED"])
def test_numeric_compatibility_keeps_managed_interventions_closed(monkeypatch, decision):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    scans = []
    def screen(text, source, context=None):
        scans.append((text, source))
        return {"action": decision, "outputText": "MASKED", "reasons": ["Static"]}
    monkeypatch.setattr(_module.guardrail, "apply", screen)
    event = make_event(tool_name="DatabaseAPI___execute_query", arguments={
        "query": "SELECT 1", "maxRows": 0, "nested": [{"tail": "PRIVATE_SENTINEL"}]})
    result = handler(event, None)
    assert "transformedGatewayRequest" not in result["mcp"]
    assert result["mcp"]["transformedGatewayResponse"]["body"]["error"]["code"] == -32600
    assert len(scans) == 1 and scans[0][1] == "INPUT"
    assert type(json.loads(scans[0][0])["maxRows"]) is float
    assert "PRIVATE_SENTINEL" in scans[0][0]
    assert "PRIVATE_SENTINEL" not in str(result)


def test_numeric_compatibility_enforces_byte_cap_after_conversion(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    arguments = {"query": "SELECT 1", "maxRows": 0}
    original_bytes = len(json.dumps(arguments, separators=(",", ":")).encode("utf-8"))
    # Original integer JSON fits; forwarding 0.0 would add two bytes and exceed this cap.
    monkeypatch.setattr(_module.guardrail, "MAX_SCAN_BYTES", original_bytes + 1)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Oversize normalized input was screened"))
    result = handler(make_event(tool_name="DatabaseAPI___execute_query", arguments=arguments), None)
    assert "transformedGatewayRequest" not in result["mcp"]
    assert result["mcp"]["transformedGatewayResponse"]["body"]["error"]["code"] == -32600
    assert type(arguments["maxRows"]) is int


@pytest.mark.parametrize("limit", ["depth", "nodes"])
def test_numeric_compatibility_keeps_complete_scan_structural_limits(monkeypatch, limit):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("Unsafe structural input was screened"))
    tail = None
    if limit == "depth":
        for _ in range(18):
            tail = [tail]
    else:
        tail = [None] * 2048
    result = handler(make_event(tool_name="DatabaseAPI___execute_query", arguments={
        "query": "SELECT 1", "maxRows": 0, "tail": tail}), None)
    assert "transformedGatewayRequest" not in result["mcp"]
    assert result["mcp"]["transformedGatewayResponse"]["body"]["error"]["code"] == -32600


def test_numeric_compatibility_preserves_prior_sql_refusal(monkeypatch):
    monkeypatch.setattr(_module.guardrail, "enabled", lambda: True)
    monkeypatch.setattr(_module.guardrail, "apply",
                        lambda *args, **kwargs: pytest.fail("SQL refusal reached managed scan"))
    result = handler(make_event(tool_name="DatabaseAPI___execute_query", arguments={
        "query": "DROP TABLE users", "maxRows": 1001}), None)
    assert "transformedGatewayRequest" not in result["mcp"]
    error = result["mcp"]["transformedGatewayResponse"]["body"]["error"]
    assert error["code"] == -32600 and "dangerous SQL" in error["message"]


if __name__ == "__main__":
    test_passthrough_normal_request()
    test_blocks_dangerous_sql()
    test_blocks_sensitive_tool_outside_hours()
    test_allows_safe_sql()
    print("All request interceptor tests passed!")
