# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Tests for AgentCore Gateway interceptor Lambda handlers.

Validates request interceptor (audit logging) and response interceptor
(field sanitization + Bedrock Guardrails).
"""

import base64
import json
import os
from unittest.mock import MagicMock, patch

import pytest


def _make_fake_jwt(claims: dict) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "RS256"}).encode()).rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{header}.{payload}.fakesig"


def _wrap_gateway_request(headers: dict, body) -> dict:
    return {"mcp": {"gatewayRequest": {"headers": headers, "body": body}}}


def _wrap_gateway_response(body, headers: dict | None = None, request_headers: dict | None = None) -> dict:
    envelope: dict = {"body": body}
    if headers:
        envelope["headers"] = headers
    event = {"mcp": {"gatewayResponse": envelope}}
    if request_headers:
        event["mcp"]["gatewayRequest"] = {"headers": request_headers}
    return event


@pytest.fixture(autouse=True)
def env_setup():
    os.environ["AUDIT_TABLE_NAME"] = "tools-audit-log"
    os.environ["AWS_REGION"] = "us-west-2"
    yield
    os.environ.pop("AUDIT_TABLE_NAME", None)
    os.environ.pop("AWS_REGION", None)


class TestRequestInterceptor:

    @patch("handlers.interceptors.boto3")
    def test_call_tool_request_logged(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_table = MagicMock()
        mock_boto.resource.return_value.Table.return_value = mock_table

        token = _make_fake_jwt({"sub": "user-abc", "cognito:groups": ["developers"]})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "req-1", "method": "tools/call",
                  "params": {"name": "get_customer_orders", "arguments": {}}},
        )

        result = request_interceptor_handler(event, None)

        assert result["interceptorOutputVersion"] == "1.0"
        transformed = result["mcp"]["transformedGatewayRequest"]
        assert transformed["body"]["method"] == "tools/call"
        mock_table.put_item.assert_called_once()
        audit_item = mock_table.put_item.call_args.kwargs["Item"]
        assert audit_item["toolId"] == "gateway:get_customer_orders"
        assert audit_item["actor"] == "user-abc"

    @patch("handlers.interceptors.boto3")
    def test_list_tools_request_logged(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_table = MagicMock()
        mock_boto.resource.return_value.Table.return_value = mock_table

        token = _make_fake_jwt({"sub": "user-xyz"})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "req-2", "method": "tools/list"},
        )

        result = request_interceptor_handler(event, None)
        assert result["interceptorOutputVersion"] == "1.0"
        mock_table.put_item.assert_called_once()
        assert mock_table.put_item.call_args.kwargs["Item"]["action"] == "GATEWAY_TOOLS_LIST"

    @patch("handlers.interceptors.boto3")
    def test_non_tool_request_passes_through(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_table = MagicMock()
        mock_boto.resource.return_value.Table.return_value = mock_table

        event = _wrap_gateway_request(
            headers={},
            body={"jsonrpc": "2.0", "id": "req-3", "method": "ping"},
        )

        result = request_interceptor_handler(event, None)
        assert result["interceptorOutputVersion"] == "1.0"
        mock_table.put_item.assert_not_called()

    @patch("handlers.interceptors.boto3")
    def test_audit_failure_does_not_crash(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_table = MagicMock()
        mock_table.put_item.side_effect = Exception("DynamoDB unavailable")
        mock_boto.resource.return_value.Table.return_value = mock_table

        token = _make_fake_jwt({"sub": "user-fail"})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"method": "tools/call", "params": {"name": "failing_tool"}},
        )

        result = request_interceptor_handler(event, None)
        assert result["interceptorOutputVersion"] == "1.0"

    @patch("handlers.interceptors.boto3")
    def test_m2m_token_extracts_client_id(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_table = MagicMock()
        mock_boto.resource.return_value.Table.return_value = mock_table

        token = _make_fake_jwt({"client_id": "m2m-client-123"})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"method": "tools/call", "params": {"name": "m2m_tool"}},
        )

        result = request_interceptor_handler(event, None)
        assert mock_table.put_item.call_args.kwargs["Item"]["actor"] == "m2m-client-123"

    def test_flat_format_fallback(self):
        from handlers.interceptors import request_interceptor_handler

        token = _make_fake_jwt({"sub": "flat-user"})
        event = {
            "headers": {"Authorization": f"Bearer {token}"},
            "body": {"method": "tools/call", "params": {"name": "flat_tool"}},
        }

        with patch("handlers.interceptors.boto3") as mock_boto:
            mock_table = MagicMock()
            mock_boto.resource.return_value.Table.return_value = mock_table
            result = request_interceptor_handler(event, None)

        assert result["interceptorOutputVersion"] == "1.0"
        mock_table.put_item.assert_called_once()


class TestRequestInterceptorAccessControl:
    """Tests for group-based access control in request interceptor."""

    POLICY = json.dumps({
        "gateway-admins": ["*"],
        "gateway-developers": ["product-*", "order-*"],
    })

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    @patch("handlers.interceptors.boto3")
    def test_admin_can_call_any_tool(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_boto.resource.return_value.Table.return_value = MagicMock()
        token = _make_fake_jwt({"sub": "admin-1", "cognito:groups": ["gateway-admins"]})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "1", "method": "tools/call",
                  "params": {"name": "secret-internal-tool"}},
        )

        result = request_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayRequest"]["body"]
        assert "error" not in body

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    @patch("handlers.interceptors.boto3")
    def test_developer_can_call_allowed_tool(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_boto.resource.return_value.Table.return_value = MagicMock()
        token = _make_fake_jwt({"sub": "dev-1", "cognito:groups": ["gateway-developers"]})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "1", "method": "tools/call",
                  "params": {"name": "product-info"}},
        )

        result = request_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayRequest"]["body"]
        assert "error" not in body

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    @patch("handlers.interceptors.boto3")
    def test_developer_blocked_from_unauthorized_tool(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_boto.resource.return_value.Table.return_value = MagicMock()
        token = _make_fake_jwt({"sub": "dev-1", "cognito:groups": ["gateway-developers"]})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "1", "method": "tools/call",
                  "params": {"name": "secret-internal-tool"}},
        )

        result = request_interceptor_handler(event, None)
        assert "transformedGatewayRequest" not in result["mcp"]  # denied: answered, not forwarded
        assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 200
        body = result["mcp"]["transformedGatewayResponse"]["body"]
        assert body["error"]["code"] == -32600
        assert "Access denied" in body["error"]["message"]

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    @patch("handlers.interceptors.boto3")
    def test_no_groups_blocked(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_boto.resource.return_value.Table.return_value = MagicMock()
        token = _make_fake_jwt({"sub": "anon-user"})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "1", "method": "tools/call",
                  "params": {"name": "product-info"}},
        )

        result = request_interceptor_handler(event, None)
        assert "transformedGatewayRequest" not in result["mcp"]  # denied: answered, not forwarded
        assert result["mcp"]["transformedGatewayResponse"]["statusCode"] == 200
        body = result["mcp"]["transformedGatewayResponse"]["body"]
        assert body["error"]["code"] == -32600

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", "")
    @patch("handlers.interceptors.boto3")
    def test_no_policy_allows_all(self, mock_boto):
        from handlers.interceptors import request_interceptor_handler

        mock_boto.resource.return_value.Table.return_value = MagicMock()
        token = _make_fake_jwt({"sub": "anyone"})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "1", "method": "tools/call",
                  "params": {"name": "any-tool"}},
        )

        result = request_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayRequest"]["body"]
        assert "error" not in body

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    @patch("handlers.interceptors.boto3")
    def test_tools_list_passes_through_request_interceptor(self, mock_boto):
        """tools/list is not blocked at request time — filtered at response time."""
        from handlers.interceptors import request_interceptor_handler

        mock_boto.resource.return_value.Table.return_value = MagicMock()
        token = _make_fake_jwt({"sub": "dev-1", "cognito:groups": ["gateway-developers"]})
        event = _wrap_gateway_request(
            headers={"Authorization": f"Bearer {token}"},
            body={"jsonrpc": "2.0", "id": "1", "method": "tools/list"},
        )

        result = request_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayRequest"]["body"]
        assert "error" not in body
        assert body["method"] == "tools/list"


class TestResponseInterceptor:

    def test_strips_internal_fields_from_tools_list(self):
        from handlers.interceptors import response_interceptor_handler

        event = _wrap_gateway_response(body={
            "jsonrpc": "2.0", "id": "resp-1",
            "result": {"tools": [{
                "name": "visible_tool", "description": "A good tool",
                "gatewayTargetId": "target-secret-123",
                "embedding": [0.1, 0.2], "securityScanResult": {"passed": True},
                "healthCheckMessage": "OK", "lastHealthCheck": "2026-01-01",
                "createdBy": "user-secret-456",
            }]},
        })

        result = response_interceptor_handler(event, None)
        tool = result["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"][0]
        assert tool["name"] == "visible_tool"
        for field in ["gatewayTargetId", "embedding", "securityScanResult",
                      "healthCheckMessage", "lastHealthCheck", "createdBy"]:
            assert field not in tool

    def test_non_tools_response_passes_through(self):
        from handlers.interceptors import response_interceptor_handler

        event = _wrap_gateway_response(
            body={"jsonrpc": "2.0", "id": "resp-3", "result": {"status": "ok"}},
        )
        result = response_interceptor_handler(event, None)
        assert result["mcp"]["transformedGatewayResponse"]["body"]["result"]["status"] == "ok"

    def test_invalid_body_passes_through(self):
        from handlers.interceptors import response_interceptor_handler

        event = _wrap_gateway_response(body="not-json{{{")
        result = response_interceptor_handler(event, None)
        assert result["mcp"]["transformedGatewayResponse"]["body"] == {}


class TestResponseInterceptorAccessControl:
    """Tests for group-based tool filtering in response interceptor."""

    POLICY = json.dumps({
        "gateway-admins": ["*"],
        "gateway-developers": ["product-*", "order-*"],
    })

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    def test_admin_sees_all_tools(self):
        from handlers.interceptors import response_interceptor_handler

        token = _make_fake_jwt({"sub": "admin-1", "cognito:groups": ["gateway-admins"]})
        event = _wrap_gateway_response(
            body={
                "jsonrpc": "2.0", "id": "1",
                "result": {"tools": [
                    {"name": "product-info", "description": "Product info"},
                    {"name": "secret-internal", "description": "Internal tool"},
                    {"name": "order-status", "description": "Order status"},
                ]},
            },
            request_headers={"Authorization": f"Bearer {token}"},
        )

        result = response_interceptor_handler(event, None)
        tools = result["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"]
        assert len(tools) == 3

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    def test_developer_sees_only_allowed_tools(self):
        from handlers.interceptors import response_interceptor_handler

        token = _make_fake_jwt({"sub": "dev-1", "cognito:groups": ["gateway-developers"]})
        event = _wrap_gateway_response(
            body={
                "jsonrpc": "2.0", "id": "1",
                "result": {"tools": [
                    {"name": "product-info", "description": "Product info"},
                    {"name": "secret-internal", "description": "Internal tool"},
                    {"name": "order-status", "description": "Order status"},
                ]},
            },
            request_headers={"Authorization": f"Bearer {token}"},
        )

        result = response_interceptor_handler(event, None)
        tools = result["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"]
        names = [t["name"] for t in tools]
        assert "product-info" in names
        assert "order-status" in names
        assert "secret-internal" not in names
        assert len(tools) == 2

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", POLICY)
    def test_no_request_headers_skips_filtering(self):
        """If response event doesn't include request headers, skip filtering (fail-open)."""
        from handlers.interceptors import response_interceptor_handler

        event = _wrap_gateway_response(
            body={
                "jsonrpc": "2.0", "id": "1",
                "result": {"tools": [
                    {"name": "product-info"},
                    {"name": "secret-internal"},
                ]},
            },
        )

        result = response_interceptor_handler(event, None)
        tools = result["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"]
        assert len(tools) == 2

    @patch("handlers.interceptors.TOOL_ACCESS_POLICY", "")
    def test_no_policy_shows_all_tools(self):
        from handlers.interceptors import response_interceptor_handler

        token = _make_fake_jwt({"sub": "dev-1", "cognito:groups": ["gateway-developers"]})
        event = _wrap_gateway_response(
            body={
                "jsonrpc": "2.0", "id": "1",
                "result": {"tools": [
                    {"name": "tool-a"},
                    {"name": "tool-b"},
                ]},
            },
            request_headers={"Authorization": f"Bearer {token}"},
        )

        result = response_interceptor_handler(event, None)
        tools = result["mcp"]["transformedGatewayResponse"]["body"]["result"]["tools"]
        assert len(tools) == 2


class TestResponseInterceptorGuardrails:

    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_guardrail_blocks_tool_output(self, mock_boto):
        from handlers.interceptors import response_interceptor_handler

        mock_client = MagicMock()
        mock_boto.client.return_value = mock_client
        mock_client.apply_guardrail.return_value = {
            "action": "GUARDRAIL_INTERVENED",
            "outputs": [{"text": "Content blocked by enterprise guardrail"}],
        }

        event = _wrap_gateway_response(body={
            "jsonrpc": "2.0", "id": "resp-gr-1",
            "result": {"content": [{"type": "text", "text": "Some sensitive output"}]},
        })

        result = response_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayResponse"]["body"]
        assert "result" not in body
        assert body["error"]["code"] == -32603

    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_guardrail_passes_clean_content(self, mock_boto):
        from handlers.interceptors import response_interceptor_handler

        mock_client = MagicMock()
        mock_boto.client.return_value = mock_client
        mock_client.apply_guardrail.return_value = {"action": "NONE"}

        event = _wrap_gateway_response(body={
            "jsonrpc": "2.0", "id": "resp-gr-2",
            "result": {"content": [{"type": "text", "text": "Normal output"}]},
        })

        result = response_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayResponse"]["body"]
        assert body["result"]["content"][0]["text"] == "Normal output"

    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "")
    def test_guardrail_disabled_when_no_env_var(self):
        from handlers.interceptors import response_interceptor_handler

        event = _wrap_gateway_response(body={
            "result": {"content": [{"type": "text", "text": "Should pass through"}]},
        })

        result = response_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayResponse"]["body"]
        assert body["result"]["content"][0]["text"] == "Should pass through"

    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_guardrail_failure_withholds_original(self, mock_boto):
        from handlers.interceptors import response_interceptor_handler

        mock_client = MagicMock()
        mock_boto.client.return_value = mock_client
        mock_client.apply_guardrail.side_effect = Exception("Bedrock unavailable")

        event = _wrap_gateway_response(body={
            "result": {"content": [{"type": "text", "text": "Original preserved"}]},
        })

        result = response_interceptor_handler(event, None)
        body = result["mcp"]["transformedGatewayResponse"]["body"]
        assert "result" not in body
        assert body["error"]["code"] == -32603
        assert "Original preserved" not in str(body)

    @pytest.mark.parametrize("decision", [
        None, {}, {"action": "NEW_ACTION"}, {"action": "NONE", "outputs": None},
        {"action": "NONE", "assessments": [None]},
        {"action": "NONE", "assessments": [{"contentPolicy": "invalid"}]},
        {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "PRIVATE"}],
         "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [{"action": "ANONYMIZED"}]}}]},
    ])
    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_malformed_decision_withholds_original(self, mock_boto, decision):
        from handlers.interceptors import response_interceptor_handler
        mock_boto.client.return_value.apply_guardrail.return_value = decision
        event = _wrap_gateway_response({"id": 83, "result": {
            "content": [{"type": "text", "text": "PRIVATE"}]}})
        body = response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
        assert "result" not in body
        assert body["id"] == 83
        assert "PRIVATE" not in str(body)

    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_anonymization_is_mapped_to_each_item(self, mock_boto):
        from handlers.interceptors import response_interceptor_handler
        mock_boto.client.return_value.apply_guardrail.side_effect = [
            {"action": "NONE"},
            {"action": "GUARDRAIL_INTERVENED", "outputs": [{"text": "MASKED"}],
             "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [{"action": "ANONYMIZED"}]}}]},
            {"action": "NONE"},
        ]
        event = _wrap_gateway_response({"result": {"content": [
            {"type": "text", "text": "PRIVATE"}, {"type": "text", "text": "clean"}]}})
        body = response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
        assert [item["text"] for item in body["result"]["content"]] == ["MASKED", "clean"]

    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_later_failure_is_atomic(self, mock_boto):
        from handlers.interceptors import response_interceptor_handler
        mock_boto.client.return_value.apply_guardrail.side_effect = [
            {"action": "NONE"}, {"action": "NONE"}, RuntimeError("PRIVATE_ERROR_DETAIL")]
        original = {"id": 84, "result": {"content": [
            {"type": "text", "text": "FIRST_PRIVATE"}, {"type": "text", "text": "LAST_PRIVATE"}]}}
        body = response_interceptor_handler(_wrap_gateway_response(original), None)[
            "mcp"]["transformedGatewayResponse"]["body"]
        assert "result" not in body and "PRIVATE" not in str(body)
        assert original["result"]["content"][0]["text"] == "FIRST_PRIVATE"

    @pytest.mark.parametrize("content", [
        None, [{"type": "text", "text": 7}], [{"type": "image", "data": "PRIVATE"}],
        [{"type": "text", "text": "é" * 6000}],
        [{"type": "text", "text": "clean", "extra": "PRIVATE"}],
    ])
    @patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "grn-test123")
    @patch("handlers.interceptors.boto3")
    def test_unscannable_content_is_withheld(self, mock_boto, content):
        from handlers.interceptors import response_interceptor_handler
        body = response_interceptor_handler(_wrap_gateway_response({
            "result": {"content": content}}), None)["mcp"]["transformedGatewayResponse"]["body"]
        assert "result" not in body
        mock_boto.client.return_value.apply_guardrail.assert_not_called()


def test_deployed_inline_helpers_match_library_and_fail_closed():
    """Execute the actual embedded CFN code, not just the CDK handler."""
    import ast
    from pathlib import Path
    import yaml
    from handlers import interceptors
    module_root = Path(__file__).resolve().parents[2]
    workshop_root = module_root.parents[1]
    class Loader(yaml.SafeLoader):
        pass
    Loader.add_multi_constructor("!", lambda loader, tag, node:
                                 loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode)
                                 else loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode)
                                 else loader.construct_mapping(node))
    source = (module_root / "handlers/interceptors.py").read_text()
    functions = {node.name: ast.get_source_segment(source, node)
                 for node in ast.parse(source).body if isinstance(node, ast.FunctionDef)}
    for relative in ("static/cfn/agentcore/workshop-agentcore-stack.yaml",
                     "static/cfn/tools-gateway/workshop-tools-gateway-stack.yaml"):
        code = yaml.load((workshop_root / relative).read_text(), Loader=Loader)[
            "Resources"]["ResponseInterceptorLambda"]["Properties"]["Code"]["ZipFile"]
        embedded = {node.name: ast.get_source_segment(code, node)
                    for node in ast.parse(code).body if isinstance(node, ast.FunctionDef)}
        for name in ("safe_id", "validate_response", "_assessment_actions", "_screen_output", "_screening_error", "_notification_ack"):
            assert embedded[name] == functions[name], (relative, name)
        namespace = {}
        exec(compile(code, relative, "exec"), namespace)
        namespace["BEDROCK_GUARDRAIL_ID"] = "configured"
        fake = MagicMock()
        fake.client.return_value.apply_guardrail.side_effect = RuntimeError("PRIVATE_DETAIL")
        namespace["boto3"] = fake
        body = namespace["response_interceptor_handler"](_wrap_gateway_response({
            "id": 85, "result": {"content": [{"type": "text", "text": "PRIVATE"}]}}),
            None)["mcp"]["transformedGatewayResponse"]["body"]
        assert "result" not in body and body["id"] == 85
        assert "PRIVATE" not in str(body)

        fake.reset_mock()
        acknowledgement = namespace["response_interceptor_handler"](
            _initialized_ack_event(), None)["mcp"]["transformedGatewayResponse"]
        assert acknowledgement == {"statusCode": 202, "headers": {"X-Native": "retained"}}
        fake.client.return_value.apply_guardrail.assert_not_called()
        for status in (200, 204):
            notification = _initialized_ack_event()
            notification["mcp"]["gatewayResponse"]["statusCode"] = status
            rejected = namespace["response_interceptor_handler"](
                notification, None)["mcp"]["transformedGatewayResponse"]
            assert "error" in rejected["body"]


@pytest.mark.parametrize("change", [
    {"result": {"secret": "PRIVATE"}},
    {"result": "PRIVATE"},
    {"result": {"content": [], "isError": "PRIVATE"}},
    {"result": {"content": []}, "extra": "PRIVATE"},
    {"error": {"code": -1, "message": "PRIVATE"}},
])
@patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "configured")
def test_workshop_rejects_alternative_output_representations(change):
    from handlers.interceptors import response_interceptor_handler
    event = _wrap_gateway_response({"jsonrpc": "2.0", "id": 86, **change})
    event["mcp"]["gatewayRequest"] = {"body": {"method": "tools/call"}}
    body = response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    assert "result" not in body and "PRIVATE" not in str(body)


@patch("handlers.interceptors.BEDROCK_GUARDRAIL_ID", "configured")
@patch("handlers.interceptors.boto3")
def test_workshop_native_metadata_and_policy_metrics(mock_boto, caplog):
    from handlers.interceptors import response_interceptor_handler
    mock_boto.client.return_value.apply_guardrail.return_value = {
        "action": "NONE", "assessments": [{"appliedGuardrailDetails": {"guardrailOrigin": ["ACCOUNT"]}}]}
    event = _wrap_gateway_response({"result": {"content": [{"type": "text", "text": "safe"}]}})
    assert "result" in response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    mock_boto.client.return_value.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED", "outputs": []}
    with caplog.at_level("ERROR"):
        assert "error" in response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]["body"]
    assert "GuardrailFailure" not in caplog.text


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
    from handlers import interceptors as ack_module
    monkeypatch.setattr(ack_module, "BEDROCK_GUARDRAIL_ID", "configured")
    event = _initialized_ack_event()
    original = copy.deepcopy(event)
    response = ack_module.response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert response == {"statusCode": 202, "headers": {"X-Native": "retained"}}
    assert "body" not in response and "PRIVATE" not in str(response)
    assert event == original


@pytest.mark.parametrize("encoded,params", [(False, False), (False, True),
                                           (True, False), (True, True)])
def test_initialized_ack_accepts_native_dictionary_or_json_notification(encoded, params, monkeypatch):
    import json
    from handlers import interceptors as ack_module
    monkeypatch.setattr(ack_module, "BEDROCK_GUARDRAIL_ID", "configured")
    event = _initialized_ack_event()
    if params:
        event["mcp"]["gatewayRequest"]["body"]["params"] = {}
    if encoded:
        event["mcp"]["gatewayRequest"]["body"] = json.dumps(event["mcp"]["gatewayRequest"]["body"])
    assert ack_module.response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"] == {
        "statusCode": 202, "headers": {"X-Native": "retained"}}


def test_initialized_ack_accepts_explicit_native_non_streaming_metadata(monkeypatch):
    from handlers import interceptors as ack_module
    monkeypatch.setattr(ack_module, "BEDROCK_GUARDRAIL_ID", "configured")
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["isStreamingResponse"] = False
    assert ack_module.response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"] == {
        "statusCode": 202, "headers": {"X-Native": "retained"}}


@pytest.mark.parametrize("status", [200, 201, 204, 403, 500, True, 202.0, "202", None])
def test_initialized_ack_rejects_other_statuses_and_status_types(status):
    from handlers import interceptors as ack_module
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["statusCode"] = status
    assert ack_module._notification_ack(event) is None


@pytest.mark.parametrize("body", [None, "", {}, [], {"result": {"secret": "PRIVATE"}}])
def test_initialized_ack_never_accepts_a_present_response_body(body, monkeypatch):
    from handlers import interceptors as ack_module
    monkeypatch.setattr(ack_module, "BEDROCK_GUARDRAIL_ID", "configured")
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["body"] = body
    assert ack_module._notification_ack(event) is None
    output = ack_module.response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert "error" in output["body"] and "PRIVATE" not in str(output["body"])


@pytest.mark.parametrize("method", ["tools/call", "tools/list", "initialize",
                                  "ping", "notifications/cancelled", "PRIVATE"])
def test_initialized_ack_never_accepts_other_methods(method, monkeypatch):
    from handlers import interceptors as ack_module
    monkeypatch.setattr(ack_module, "BEDROCK_GUARDRAIL_ID", "configured")
    event = _initialized_ack_event()
    event["mcp"]["gatewayRequest"]["body"]["method"] = method
    assert ack_module._notification_ack(event) is None
    output = ack_module.response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert "error" in output["body"]


@pytest.mark.parametrize("identifier", [None, 0, "PRIVATE"])
def test_initialized_ack_requires_id_to_be_absent(identifier):
    from handlers import interceptors as ack_module
    event = _initialized_ack_event()
    event["mcp"]["gatewayRequest"]["body"]["id"] = identifier
    assert ack_module._notification_ack(event) is None


@pytest.mark.parametrize("params", [None, False, 0, "", [], ["PRIVATE"]])
def test_initialized_ack_rejects_malformed_params(params):
    from handlers import interceptors as ack_module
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
    from handlers import interceptors as ack_module
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"][field] = value
    assert ack_module._notification_ack(event) is None


def test_initialized_ack_requires_trusted_version_point_method_path_and_envelope():
    import copy
    from handlers import interceptors as ack_module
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
    from handlers import interceptors as ack_module
    monkeypatch.setattr(ack_module, "BEDROCK_GUARDRAIL_ID", "configured")
    event = _initialized_ack_event()
    event["mcp"]["gatewayResponse"]["body"] = {
        "jsonrpc": "2.0", "result": {"content": [{"type": "text", "text": "PRIVATE"}]}}
    monkeypatch.setattr(ack_module, "_screen_output",
                        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("PRIVATE")))
    output = ack_module.response_interceptor_handler(event, None)["mcp"]["transformedGatewayResponse"]
    assert "error" in output["body"] and "PRIVATE" not in str(output["body"])
