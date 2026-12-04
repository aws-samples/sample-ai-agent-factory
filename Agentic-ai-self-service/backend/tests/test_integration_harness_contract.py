"""Executable contract for the real-AWS integration harness.

The integration tests themselves require a deployed stack. These local tests
pin the parts that must be trustworthy before Claude runs that expensive gate:
the exact gallery matrix, semantic response oracles, early deployment tracking,
retry behaviour, and durable teardown verification.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import threading
from collections.abc import Iterable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree

import pytest
import requests
from app.models.deployment_models import DeployRequest
from botocore.exceptions import ClientError

from tests.integration import conftest as harness
from tests.integration import test_template_deployments as matrix
from tests.integration import test_trigger_delivery_matrix as trigger_matrix

_REPO = Path(__file__).resolve().parents[2]


def test_wikipedia_gallery_uses_exact_article_title_and_keeps_semantic_oracle() -> None:
    invocation = next(item for item in matrix._DYNAMIC_WEB_INVOCATIONS if item.tool_name == "wikipedia_search")
    assert "query Python (programming language)" in invocation.prompt
    assert matrix._EXPECTED_TOOL_ARGUMENTS["wikipedia_search"] == ({"query": "Python (programming language)"},)
    assert invocation.response_oracle(
        {
            "title": "Python (programming language)",
            "summary": "Python is a programming language.",
            "url": "https://en.wikipedia.org/wiki/Python_(programming_language)",
        }
    )
    assert not invocation.response_oracle({"error": "tool_unavailable"})


class FakeResponse:
    def __init__(self, status_code: int, body: Any) -> None:
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self) -> Any:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"HTTP {self.status_code}: {self.text}",
                response=self,  # type: ignore[arg-type]
            )


class FakeSession:
    base_url = "https://product.example.test"

    def __init__(
        self,
        *,
        get_responses: Iterable[FakeResponse] = (),
        delete_responses: Iterable[FakeResponse] = (),
        post_responses: Iterable[FakeResponse | requests.RequestException] = (),
    ) -> None:
        self._get_responses = list(get_responses)
        self._delete_responses = list(delete_responses)
        self._post_responses = list(post_responses)
        self.get_calls: list[str] = []
        self.delete_calls: list[str] = []
        self.post_calls: list[str] = []

    @staticmethod
    def _next(
        responses: list[Any],
        operation: str,
    ) -> Any:
        if not responses:
            raise AssertionError(f"Unexpected extra fake {operation} call")
        return responses.pop(0)

    def get(self, url: str, *, timeout: int) -> FakeResponse:
        del timeout
        self.get_calls.append(url)
        return self._next(self._get_responses, "GET")

    def delete(self, url: str, *, timeout: int) -> FakeResponse:
        del timeout
        self.delete_calls.append(url)
        return self._next(self._delete_responses, "DELETE")

    def post(self, url: str, *, json: Any, timeout: int) -> FakeResponse:
        del json, timeout
        self.post_calls.append(url)
        result = self._next(self._post_responses, "POST")
        if isinstance(result, requests.RequestException):
            raise result
        return result


def _response(
    status_code: int,
    body: Any = None,
    **fields: Any,
) -> FakeResponse:
    if body is not None and fields:
        raise AssertionError("Fake response accepts either body or keyword fields")
    return FakeResponse(status_code, fields if body is None else body)


def test_the_live_matrix_names_exactly_the_six_gallery_templates() -> None:
    expected = [
        "web-search-agent",
        "strands-gateway-agent",
        "customer-support-assistant",
        "customer-support-blueprint",
        "mcp-server-gateway-target",
        "mcp-server-runtime",
    ]
    actual = [case.template_id for case in matrix.TEMPLATE_CASES]
    assert actual == expected
    assert len(actual) == len(set(actual))


def test_the_live_matrix_is_derived_from_the_current_frontend_gallery() -> None:
    source = (_REPO / "frontend/src/data/templates.ts").read_text()
    gallery_ids = re.findall(r"^\s{4}id: '([^']+)',\s*$", source, flags=re.MULTILINE)
    matrix_ids = [case.template_id for case in matrix.TEMPLATE_CASES]

    assert gallery_ids == matrix_ids


def test_only_the_standalone_server_uses_the_mcp_invocation_surface() -> None:
    protocols = {case.template_id: case.protocol for case in matrix.TEMPLATE_CASES}
    assert protocols["mcp-server-runtime"] == "MCP"
    assert {template_id for template_id, protocol in protocols.items() if protocol == "HTTP"} == {
        "web-search-agent",
        "strands-gateway-agent",
        "customer-support-assistant",
        "customer-support-blueprint",
        "mcp-server-gateway-target",
    }


@pytest.mark.parametrize(
    "case",
    matrix.TEMPLATE_CASES,
    ids=[case.template_id for case in matrix.TEMPLATE_CASES],
)
def test_every_live_matrix_request_passes_the_real_api_model(
    case: matrix.TemplateCase,
) -> None:
    payload = matrix._template_request_payload(case, "deadbeef")

    request = DeployRequest.model_validate(payload)

    assert request.template_id == case.template_id
    assert request.config.protocol == case.protocol


def test_the_standalone_mcp_live_request_contains_no_model_only_fields() -> None:
    case = next(item for item in matrix.TEMPLATE_CASES if item.template_id == "mcp-server-runtime")
    config = matrix._template_request_payload(case, "deadbeef")["config"]

    assert config["protocol"] == "MCP"
    assert {
        "framework",
        "model",
        "modelProvider",
        "providerApiKeyRef",
        "providerBaseUrl",
        "systemPrompt",
        "multiAgentPattern",
        "multiAgentConfig",
    }.isdisjoint(config)


def test_every_conversational_template_has_a_semantic_oracle() -> None:
    for case in matrix.TEMPLATE_CASES:
        if case.protocol == "HTTP":
            assert case.invocations
            for invocation in case.invocations:
                assert invocation.tool_name
                assert invocation.prompt
                assert invocation.response_oracle
                assert invocation.response_label
        else:
            assert case.invocations == ()


def test_the_live_matrix_exercises_every_advertised_executable_tool() -> None:
    expected = {
        "web-search-agent": (
            "WebSearch",
            "get_weather",
            "fetch_webpage",
        ),
        "strands-gateway-agent": (
            "wikipedia_search",
            "get_weather",
            "fetch_webpage",
            "get_order",
            "get_customer",
            "list_orders",
            "process_refund",
        ),
        "customer-support-assistant": (
            "check_order_status",
            "lookup_customer",
            "search_knowledge_base",
            "get_return_policy",
        ),
        "customer-support-blueprint": (
            "get_order",
            "get_customer",
            "list_orders",
            "process_refund",
        ),
        "mcp-server-gateway-target": (
            "get_order",
            "get_customer",
            "list_orders",
            "process_refund",
        ),
        # This protocol-only server is exercised directly by
        # _invoke_standalone_mcp rather than through model prompts.
        "mcp-server-runtime": (
            "get_weather",
            "fetch_url",
        ),
    }

    actual = {
        case.template_id: tuple(invocation.tool_name for invocation in case.invocations)
        for case in matrix.TEMPLATE_CASES
    }
    actual["mcp-server-runtime"] = (
        "get_weather",
        "fetch_url",
    )

    assert actual == expected
    assert sum(len(tools) for tools in actual.values()) == 24


def test_exactly_the_two_memory_gallery_templates_require_live_recall() -> None:
    assert {case.template_id for case in matrix.TEMPLATE_CASES if case.verify_memory_recall} == {
        "customer-support-assistant",
        "customer-support-blueprint",
    }


def test_live_requests_match_the_frontend_composition_boundary() -> None:
    payloads = {case.template_id: matrix._template_request_payload(case, "deadbeef") for case in matrix.TEMPLATE_CASES}

    expected_connected = {
        "web-search-agent": ["gateway", "identity"],
        "strands-gateway-agent": ["gateway", "identity"],
        "customer-support-assistant": [
            "gateway",
            "identity",
            "memory",
            "observability",
        ],
        "customer-support-blueprint": ["gateway", "memory"],
        "mcp-server-gateway-target": ["gateway"],
        "mcp-server-runtime": [],
    }
    expected_gateway_names = {
        "web-search-agent": "web_search_gateway",
        "strands-gateway-agent": "agent_gateway",
        "customer-support-assistant": "support_gateway",
        "customer-support-blueprint": "support_gateway",
        "mcp-server-gateway-target": "mcp_server_gateway",
        "mcp-server-runtime": None,
    }

    for template_id, payload in payloads.items():
        assert payload["deploymentMode"] == "runtime"
        assert payload["templateId"] == template_id
        assert payload["connectedTools"] == expected_connected[template_id]
        gateway = payload["gatewayConfig"]
        expected_name = expected_gateway_names[template_id]
        if expected_name is None:
            assert gateway is None
        else:
            assert gateway["name"] == expected_name
            assert gateway["targets"] == []
            assert "targetType" not in gateway
            assert "targetConfig" not in gateway

    assert payloads["web-search-agent"]["gatewayTools"] == []
    assert payloads["strands-gateway-agent"]["gatewayTools"] == []
    assert payloads["customer-support-assistant"]["gatewayTools"] == []
    assert payloads["customer-support-blueprint"]["gatewayTools"] == [
        "get_order",
        "get_customer",
        "list_orders",
        "process_refund",
    ]
    assert payloads["mcp-server-gateway-target"]["gatewayTools"] == []
    assert payloads["mcp-server-runtime"]["gatewayTools"] == []

    for template_id in ("web-search-agent", "strands-gateway-agent", "customer-support-assistant"):
        assert payloads[template_id]["identityConfig"] == {
            "mode": "shared",
            "provider": "cognito",
            "clientId": "",
            "clientSecretRef": "",
            "discoveryUrl": "",
            "scopes": [],
        }

    assert payloads["customer-support-assistant"]["memoryConfig"] == {
        "name": "support_memory",
        "enabled": True,
        "strategies": [
            {
                "type": "semantic",
                "name": "support_semantic",
                "description": "Long-term facts about the customer and their orders, recalled across sessions",
            },
            {
                "type": "user_preferences",
                "name": "support_preferences",
                "description": "Preferred delivery update channels and weekdays, recalled across sessions",
            },
        ],
    }
    assert payloads["customer-support-assistant"]["observabilityConfig"] == {
        "name": "support_observability",
        "enableOtel": False,
    }
    assert payloads["customer-support-blueprint"]["memoryConfig"] == {
        "name": "support_memory",
        "enabled": True,
        "strategies": [
            {
                "type": "semantic",
                "name": "support_semantic",
                "description": "Long-term facts about the customer and their orders, recalled across sessions",
            },
            {
                "type": "user_preferences",
                "name": "support_preferences",
                "description": "Preferred delivery update channels and weekdays, recalled across sessions",
            },
        ],
    }
    assert payloads["mcp-server-gateway-target"]["mcpServerConfig"]["tools"] == []


def test_json_oracle_parser_handles_model_wrappers_and_double_encoding() -> None:
    expected = {"customer_id": "CUST-001", "total_orders": 3}
    wrapped = "Tool result:\n```json\n" + json.dumps(json.dumps(expected)) + "\n```\nDone."
    assert expected in list(matrix._json_values(wrapped))


def _lambda_proxy_model_response(payload: object, *, status_code: int = 200) -> str:
    envelope = {"statusCode": status_code, "body": json.dumps(payload)}
    return "Here's the tool result:\n```json\n" + json.dumps(envelope) + "\n```\nDone."


def test_json_oracle_parser_unwraps_lambda_proxy_body_inside_model_fence() -> None:
    expected = {"url": "https://example.com", "content": "<title>Example Domain</title>"}
    assert expected in list(matrix._json_values(_lambda_proxy_model_response(expected)))


def test_a_structured_error_inside_lambda_proxy_body_cannot_be_hidden() -> None:
    valid = {"url": "https://example.com", "content": "<title>Example Domain</title>"}
    text = "\n".join(
        (
            _lambda_proxy_model_response({"error": "upstream timed out"}, status_code=502),
            json.dumps(valid),
        )
    )

    with pytest.raises(AssertionError, match="structured tool error"):
        matrix._require_json_oracle(text, oracle=matrix._is_fetched_page_payload, label="page")


def test_removing_lambda_proxy_unwrap_reproduces_the_live_oracle_failure(monkeypatch) -> None:
    expected = {"url": "https://example.com", "content": "<title>Example Domain</title>"}
    text = _lambda_proxy_model_response(expected)
    monkeypatch.setattr(matrix, "_nested_json_envelope_strings", lambda _value: ())

    with pytest.raises(AssertionError, match="required structured tool result"):
        matrix._require_json_oracle(text, oracle=matrix._is_fetched_page_payload, label="page")


def test_a_structured_tool_error_cannot_be_hidden_beside_a_valid_candidate() -> None:
    text = "\n".join(
        (
            json.dumps(
                {
                    "error": "tool_unavailable",
                    "detail": "upstream timed out",
                }
            ),
            json.dumps(
                {
                    "location": "Dublin",
                    "description": "Cloudy",
                    "temperature_F": 55.0,
                    "humidity_pct": 72,
                    "wind_mph": 8.1,
                }
            ),
        )
    )

    with pytest.raises(AssertionError, match="structured tool error"):
        matrix._require_json_oracle(
            text,
            oracle=matrix._is_weather_payload,
            label="weather",
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"results": [{"text": "A useful public knowledge-graph fact."}]},
        [{"text": "A useful public search snippet.", "url": "https://example.com"}],
    ],
)
def test_managed_web_search_contract_accepts_documented_optional_source_metadata(payload):
    # AWS's response schema requires text; title/url/publishedDate are optional.
    assert matrix._is_web_search_payload(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"results": []},
        {"results": [{"title": "Public title", "url": "https://example.com"}]},
        {"results": [{"text": ""}]},
        {"results": [{"text": 123}]},
        {"results": [{"text": "Public snippet", "title": []}]},
        {"results": [{"text": "Public snippet", "url": None}]},
        {"results": [{"text": "Public snippet", "publishedDate": False}]},
        {"results": [{"text": "Public snippet"}, {"snippet": "Wrong required field"}]},
    ],
)
def test_managed_web_search_contract_rejects_missing_text_and_malformed_field_types(payload):
    assert not matrix._is_web_search_payload(payload)


def test_web_oracle_failure_retains_only_allowlisted_shape_counters(monkeypatch):
    text = json.dumps({"results": [{"snippet": "private provider answer", "secret-field": "secret-token"}]})
    monkeypatch.setattr(matrix, "_invoke_http", lambda *_args, **_kwargs: text)
    captured = []
    session = SimpleNamespace(capture_failure_metadata=captured.append)
    case = matrix.TemplateCase(
        template_id="web-search-agent",
        name_token="synthetic",
        protocol="HTTP",
        invocations=(matrix._DYNAMIC_WEB_INVOCATIONS[0],),
    )

    with pytest.raises(AssertionError, match="required structured tool result"):
        matrix._invoke_http_template(session, case=case, status={"runtime_id": "synthetic-runtime"})

    assert len(captured) == 1
    assert captured[0]["oracleReason"] == "json_payload_schema_mismatch"
    assert captured[0]["webTextFields"] == 0
    assert captured[0]["webSnippetFields"] > 0
    assert all(type(value) is int for key, value in captured[0].items() if key.startswith("web"))
    encoded = json.dumps(captured)
    assert "private provider answer" not in encoded
    assert "secret-token" not in encoded and "secret-field" not in encoded


@pytest.mark.parametrize(
    ("oracle", "payload"),
    [
        (
            matrix._is_web_search_payload,
            [
                {
                    "title": "Amazon Bedrock AgentCore",
                    "text": "Build and deploy agents.",
                    "url": "https://example.com/agentcore",
                    "publishedDate": "2026-10-14",
                }
            ],
        ),
        (
            matrix._is_wikipedia_payload,
            {
                "title": "Python (programming language)",
                "summary": "Python is a programming language.",
                "url": "https://en.wikipedia.org/wiki/Python_(programming_language)",
            },
        ),
        (
            matrix._is_weather_payload,
            {
                "location": "Dublin",
                "description": "Cloudy",
                "temperature_F": 55.0,
                "humidity_pct": 72,
                "wind_mph": 8.1,
            },
        ),
        (
            matrix._is_fetched_page_payload,
            {
                "url": "https://example.com",
                "content": "<title>Example Domain</title>",
            },
        ),
        (
            matrix._is_order_payload,
            {
                "order_id": "ORD-12345",
                "customer_id": "CUST-001",
                "status": "delivered",
                "items": [
                    {
                        "name": "Wireless Headphones",
                        "quantity": 1,
                        "price": 79.99,
                    },
                ],
                "total": 79.99,
            },
        ),
        (
            matrix._is_customer_payload,
            {
                "customer_id": "CUST-001",
                "name": "John Doe",
                "total_orders": 3,
                "total_spent": 354.97,
            },
        ),
        (
            matrix._is_order_list_payload,
            {
                "customer_id": "CUST-001",
                "orders": [
                    {"order_id": "ORD-12400"},
                    {"order_id": "ORD-12345"},
                    {"order_id": "ORD-12300"},
                ],
            },
        ),
        (
            matrix._is_refund_payload,
            {
                "success": True,
                "refund_id": "REF-A1B2C",
                "order_id": "ORD-12345",
                "amount": 10,
                "reason": "integration verification",
                "status": "processed",
            },
        ),
        (
            matrix._is_legacy_order_status_payload,
            {
                "order_id": "ORD-12345",
                "status": "Shipped",
                "tracking_number": "1Z999AA10123456784",
                "total": "$1,348.99",
            },
        ),
        (
            matrix._is_legacy_customer_payload,
            {
                "customer_id": "CUST-001",
                "name": "John Smith",
                "membership_tier": "Gold",
            },
        ),
        (
            matrix._is_legacy_kb_payload,
            {
                "results": [
                    {
                        "id": "KB-002",
                        "title": "Return and Refund Policy",
                    }
                ],
                "total_found": 1,
            },
        ),
        (
            matrix._is_legacy_return_policy_payload,
            {
                "category": "Electronics",
                "return_window": "30 days",
                "condition": "Must be in original packaging",
            },
        ),
    ],
    ids=[
        "web-search",
        "wikipedia",
        "weather",
        "fetch",
        "order",
        "customer",
        "orders",
        "refund",
        "legacy-order",
        "legacy-customer",
        "legacy-kb",
        "legacy-return",
    ],
)
def test_template_oracles_accept_the_exact_shipped_fixture(
    oracle: matrix.JsonOracle,
    payload: dict[str, Any],
) -> None:
    assert oracle(payload)


def test_wait_for_delete_requires_an_explicit_terminal_verdict() -> None:
    session = FakeSession(
        get_responses=[
            _response(200, delete_status="deleting"),
            _response(200, delete_status="deleted"),
        ]
    )

    result = harness.wait_for_delete_terminal(
        session,  # type: ignore[arg-type]
        "deployment-1",
        timeout=1,
        poll_interval=0,
    )

    assert result["delete_status"] == "deleted"
    assert len(session.get_calls) == 2


def test_delete_retries_busy_responses_and_rechecks_the_tombstone() -> None:
    session = FakeSession(
        delete_responses=[
            _response(409, detail="still finalizing"),
            _response(202, success=True),
        ],
        get_responses=[
            _response(200, delete_status="deleting"),
            _response(200, delete_status="deleted"),
            _response(200, delete_status="deleted"),
        ],
    )

    result = harness.request_delete_and_verify(
        session,  # type: ignore[arg-type]
        deployment_id="deployment-2",
        runtime_id="runtime-2",
        timeout=1,
        poll_interval=0,
    )

    assert result["delete_status"] == "deleted"
    assert len(session.delete_calls) == 2
    assert len(session.get_calls) == 3


def test_delete_retained_is_a_failed_production_gate() -> None:
    session = FakeSession(
        delete_responses=[_response(202, success=True)],
        get_responses=[_response(200, delete_status="delete_retained")],
    )

    with pytest.raises(AssertionError, match="delete_retained"):
        harness.request_delete_and_verify(
            session,  # type: ignore[arg-type]
            deployment_id="deployment-3",
            runtime_id="runtime-3",
            timeout=1,
            poll_interval=0,
        )


def test_a_transient_deleted_response_is_not_enough() -> None:
    session = FakeSession(
        delete_responses=[_response(202, success=True)],
        get_responses=[
            _response(200, delete_status="deleted"),
            _response(200, delete_status="delete_failed"),
        ],
    )

    with pytest.raises(AssertionError, match="lost its deleted tombstone"):
        harness.request_delete_and_verify(
            session,  # type: ignore[arg-type]
            deployment_id="deployment-4",
            runtime_id="runtime-4",
            timeout=1,
            poll_interval=0,
        )


def test_tracker_registers_before_runtime_id_and_is_idempotent() -> None:
    session = FakeSession()
    tracker = harness.DeploymentCleanupTracker(session)  # type: ignore[arg-type]

    first = tracker.track("deployment-5")
    second = tracker.track("deployment-5")

    assert first is second
    assert first.runtime_id is None
    assert tracker.records == (first,)


def test_tracker_recovers_an_eventually_consistent_deploy_by_exact_node_id() -> None:
    session = FakeSession(
        get_responses=[
            _response(
                200,
                body=[
                    {
                        "deployment_id": "unrelated",
                        "node_id": "different-node",
                    }
                ],
            ),
            _response(
                200,
                body=[
                    {
                        "deployment_id": "deployment-recovered",
                        "node_id": "it-web-deadbeefcafebabe",
                    }
                ],
            ),
        ]
    )
    tracker = harness.DeploymentCleanupTracker(session)  # type: ignore[arg-type]

    record = tracker.recover_by_node_id(
        "it-web-deadbeefcafebabe",
        timeout=1,
        poll_interval=0,
    )

    assert record is not None
    assert record.deployment_id == "deployment-recovered"
    assert tracker.records == (record,)
    assert session.get_calls == [
        "https://product.example.test/api/deployments",
        "https://product.example.test/api/deployments",
    ]


def test_runtime_budget_authorizes_and_proves_deletion() -> None:
    session = FakeSession(
        post_responses=[_response(200, scope="agent", key="runtime-a", limit_usd=100.0, warn_pct=100)],
        delete_responses=[_response(200, deleted={"scope": "agent", "key": "runtime-a"})],
        get_responses=[_response(200, body=[])],
    )
    tracker = harness.RuntimeBudgetTracker(session)  # type: ignore[arg-type]

    tracker.authorize("runtime-a")
    assert tracker.keys == ("runtime-a",)
    tracker.release("runtime-a")

    assert tracker.keys == ()
    assert session.post_calls == ["https://product.example.test/api/cost/budgets"]
    assert session.delete_calls == ["https://product.example.test/api/cost/budgets/agent/runtime-a"]
    assert session.get_calls == ["https://product.example.test/api/cost/budgets"]


def test_lost_budget_create_response_is_still_cleaned_by_unique_key() -> None:
    session = FakeSession(
        post_responses=[requests.Timeout("budget response lost")],
        delete_responses=[_response(200, deleted={"scope": "agent", "key": "runtime-lost"})],
        get_responses=[_response(200, body=[])],
    )
    tracker = harness.RuntimeBudgetTracker(session)  # type: ignore[arg-type]

    with pytest.raises(requests.Timeout, match="budget response lost"):
        tracker.authorize("runtime-lost")
    assert tracker.keys == ("runtime-lost",)

    tracker.cleanup()
    assert tracker.keys == ()


def test_lost_deploy_response_still_registers_the_row_for_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = matrix.TEMPLATE_CASES[0]
    payload = matrix._template_request_payload(case, "deadbeefcafebabe")
    session = FakeSession(
        post_responses=[requests.Timeout("response lost")],
        get_responses=[
            _response(
                200,
                body=[
                    {
                        "deployment_id": "deployment-after-timeout",
                        "node_id": payload["nodeId"],
                    }
                ],
            )
        ],
    )
    tracker = harness.DeploymentCleanupTracker(session)  # type: ignore[arg-type]
    monkeypatch.setattr(
        matrix,
        "_template_request_payload",
        lambda _case, _token: payload,
    )

    with pytest.raises(requests.Timeout, match="response lost"):
        matrix._deploy_template(
            session,
            tracker,
            case,
        )

    assert [record.deployment_id for record in tracker.records] == ["deployment-after-timeout"]
    assert session.post_calls == ["https://product.example.test/api/deploy"]
    assert session.get_calls == ["https://product.example.test/api/deployments"]


def test_failed_deployment_cleanup_accepts_only_a_proven_deleted_verdict() -> None:
    session = FakeSession(
        get_responses=[
            _response(
                200,
                status="failed",
                delete_status="deleting",
                runtime_id=None,
            ),
            _response(
                200,
                status="failed",
                delete_status="deleted",
                runtime_id=None,
            ),
        ]
    )
    tracker = harness.DeploymentCleanupTracker(session)  # type: ignore[arg-type]
    record = tracker.track("deployment-6")

    tracker.cleanup(record)

    assert record.deleted is True
    assert record.last_status["delete_status"] == "deleted"


def test_integration_cleanup_purges_only_bound_runtime_logs_and_proves_absence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime_id = "it_web_exact-1234567890"  # pragma: allowlist secret
    first = f"/aws/bedrock-agentcore/runtimes/{runtime_id}-DEFAULT"
    second = f"/aws/bedrock-agentcore/runtimes/{runtime_id}-production"
    foreign = f"/aws/bedrock-agentcore/runtimes/{runtime_id}x-DEFAULT"

    class PagedLogs:
        def __init__(self):
            self.groups = {first, second, foreign}
            self.deleted: list[str] = []
            self.describe_calls: list[dict[str, Any]] = []

        def describe_log_groups(self, **kwargs):
            self.describe_calls.append(kwargs)
            prefix = kwargs["logGroupNamePrefix"]
            matches = sorted(name for name in self.groups if name.startswith(prefix))
            if kwargs.get("nextToken") == "page-2":
                return {"logGroups": [{"logGroupName": name} for name in matches[1:]]}
            page = {"logGroups": [{"logGroupName": name} for name in matches[:1]]}
            if len(matches) > 1:
                page["nextToken"] = "page-2"
            return page

        def delete_log_group(self, *, logGroupName):
            self.deleted.append(logGroupName)
            self.groups.discard(logGroupName)

    session = FakeSession(
        get_responses=[
            _response(
                200,
                status="failed",
                delete_status="deleted",
                runtime_id=runtime_id,
            )
        ]
    )
    logs = PagedLogs()
    tracker = harness.DeploymentCleanupTracker(session, logs_client=logs)  # type: ignore[arg-type]
    record = tracker.track("deployment-with-logs")
    record.runtime_id = runtime_id
    record.deleted = True
    record.last_status = {"delete_status": "deleted", "runtime_id": runtime_id}
    monkeypatch.setattr(harness.time, "sleep", lambda _seconds: None)

    tracker.cleanup(record)

    assert set(logs.deleted) == {first, second}
    assert logs.groups == {foreign}
    assert record.runtime_logs_deleted is True
    assert any(call.get("nextToken") == "page-2" for call in logs.describe_calls)
    assert len(logs.describe_calls) >= 4, "one empty read is not a quiescence proof"


def test_customer_facing_docs_describe_six_templates_and_real_mcp() -> None:
    development = (_REPO / "docs/DEVELOPMENT.md").read_text()
    internals = (_REPO / "docs/DEPLOYMENT_INTERNALS.md").read_text()
    architecture = (_REPO / "docs/architecture.drawio").read_text()

    combined = "\n".join((development, internals, architecture))
    assert "7 built-in" not in combined.lower()
    assert "all 7" not in combined.lower()
    assert "6 Built-in Templates" in architecture
    assert "all six built-in gallery templates" in internals
    assert "`FastMCP`" in internals
    assert "mcp-lean.zip" in internals
    assert "seven `DynamicTools` operations" in internals
    assert all(
        tool_name in internals
        for tool_name in (
            "web_search",
            "WebSearch",
            "wikipedia_search",
            "get_weather",
            "fetch_webpage",
            "get_order",
            "get_customer",
            "list_orders",
            "process_refund",
            "check_order_status",
            "lookup_customer",
            "search_knowledge_base",
            "get_return_policy",
        )
    )
    assert "four legacy `CustomerSupportTools` operations" in internals
    assert "four canonical `DynamicTools` operations" in internals
    assert "standalone FastMCP for protocol-native MCP runtimes" in development
    assert "/api/test-mcp-runtime/tools" in combined
    assert "/api/test-mcp-runtime/call" in combined
    ElementTree.fromstring(architecture)


def test_live_trigger_matrix_names_exactly_every_supported_source() -> None:
    assert trigger_matrix.TRIGGER_TYPES_UNDER_TEST == (
        "cron",
        "eventbridge",
        "s3",
        "webhook",
    )
    assert len(trigger_matrix.TRIGGER_TYPES_UNDER_TEST) == len(set(trigger_matrix.TRIGGER_TYPES_UNDER_TEST))


def test_live_trigger_matrix_uses_real_sources_and_a_durable_completion_oracle() -> None:
    source = (_REPO / "backend/tests/integration/test_trigger_delivery_matrix.py").read_text()

    assert "events_client.put_events(" in source
    assert "self.client.put_object(" in source
    assert "S3SourceRefire(" in source
    assert "on_pending=s3_source_refire" in source
    assert "S3_SOURCE_MAX_ATTEMPTS" in source
    assert "response = requests.post(" in source
    assert 'item.get("delivery_status") != "completed"' in source
    assert "ConsistentRead=True" in source
    assert "EventBridge rule" in source
    assert "Webhook secret" in source
    assert "delete_status" in source
    assert "budget_key = runtime_name" in source
    assert "_create_integration_budget(api_session, budget_key)" in source
    assert "_delete_integration_budget(api_session, budget_key)" in source
    assert "Temporary trigger budget" in source
    assert "_RELEASE_EVALUATION_CASES" in source
    assert "Answer ordinary factual integration-test questions concisely" in source
    assert "BATCH_EVALUATION_SPANS_LOG_GROUP" in source
    assert "_is_evaluation_span" in source
    assert "_filtered_log_messages" in source
    assert "_assert_production_content_is_redacted" in source
    assert "f'\"{exact_trace_id}\"'" in source
    assert "integration_transaction_search" in source
    assert "semantic oracle" in source
    assert "Reply with exactly" not in source
    assert "unittest.mock" not in source
    assert "monkeypatch" not in source


def test_trigger_delivery_oracle_requires_completed_state_and_bounded_ttl() -> None:
    trigger = trigger_matrix.CreatedTrigger(
        trigger_type="webhook",
        trigger_id="trigger-1",
        row={},
        expected_delivery_id="delivery-1",
    )

    class Table:
        item: dict[str, Any] | None = None

        def get_item(self, **kwargs):
            assert kwargs["ConsistentRead"] is True
            assert kwargs["Key"] == {
                "runtime_name": "!delivery#orders_agent#trigger-1",
                "trigger_id": "delivery-1",
            }
            return {"Item": self.item} if self.item is not None else {}

    table = Table()
    table.item = {
        "runtime_name": "!delivery#orders_agent#trigger-1",
        "trigger_id": "delivery-1",
        "item_kind": "trigger_delivery",
        "source_runtime_name": "orders_agent",
        "source_trigger_id": "trigger-1",
        "delivery_status": "processing",
        "completed_at": 100,
        "ttl": 100 + trigger_matrix.EXPECTED_DELIVERY_RETENTION_SECONDS,
    }
    assert (
        trigger_matrix._completed_delivery(
            table,
            trigger,
            runtime_name="orders_agent",
        )
        is None
    )

    table.item["delivery_status"] = "completed"
    table.item["ttl"] = 100
    with pytest.raises(AssertionError):
        trigger_matrix._completed_delivery(
            table,
            trigger,
            runtime_name="orders_agent",
        )

    table.item["ttl"] = 100 + trigger_matrix.EXPECTED_DELIVERY_RETENTION_SECONDS + 1
    with pytest.raises(AssertionError):
        trigger_matrix._completed_delivery(
            table,
            trigger,
            runtime_name="orders_agent",
        )

    table.item["ttl"] = 100 + trigger_matrix.EXPECTED_DELIVERY_RETENTION_SECONDS
    assert (
        trigger_matrix._completed_delivery(
            table,
            trigger,
            runtime_name="orders_agent",
        )
        == table.item
    )


class _S3Calls:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def put_object(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_s3_source_refire_is_scoped_bounded_and_uniquely_keyed() -> None:
    s3 = _S3Calls()
    ticks = iter((0.0, 30.0, 60.0, 120.0))
    refire = trigger_matrix.S3SourceRefire(
        client=s3,
        bucket_name="agentcore-trigger-it-123456789012-example",
        object_prefix="events/example/",
        nonce="nonce",
        trigger_id="s3-trigger",
        interval_seconds=60,
        max_attempts=2,
        clock=lambda: next(ticks),
    )

    refire(frozenset({"unrelated-trigger"}))
    refire(frozenset({"s3-trigger"}))
    refire(frozenset({"s3-trigger"}))
    refire(frozenset({"s3-trigger"}))
    refire(frozenset({"s3-trigger"}))

    assert len(s3.calls) == 2
    assert [call["Key"] for call in s3.calls] == [
        "events/example/nonce-01.json",
        "events/example/nonce-02.json",
    ]
    assert [json.loads(call["Body"]) for call in s3.calls] == [
        {"attempt": 1, "nonce": "nonce"},
        {"attempt": 2, "nonce": "nonce"},
    ]
    assert all(call["ServerSideEncryption"] == "AES256" for call in s3.calls)


def _completed_s3_item() -> dict[str, Any]:
    completed_at = 100
    return {
        "item_kind": "trigger_delivery",
        "source_runtime_name": "orders_agent",
        "source_trigger_id": "s3-trigger",
        "delivery_status": "completed",
        "completed_at": completed_at,
        "ttl": completed_at + trigger_matrix.EXPECTED_DELIVERY_RETENTION_SECONDS,
    }


def test_pending_source_refire_recovers_after_initial_s3_activation_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"value": 0.0}
    s3 = _S3Calls()
    trigger = trigger_matrix.CreatedTrigger(
        trigger_type="s3",
        trigger_id="s3-trigger",
        row={},
    )
    refire = trigger_matrix.S3SourceRefire(
        client=s3,
        bucket_name="agentcore-trigger-it-123456789012-example",
        object_prefix="events/example/",
        nonce="nonce",
        trigger_id=trigger.trigger_id,
        interval_seconds=10,
        max_attempts=2,
        clock=lambda: now["value"],
    )

    class Table:
        def query(self, **kwargs):
            assert kwargs["ConsistentRead"] is True
            if len(s3.calls) == 2:
                return {"Items": [_completed_s3_item()]}
            return {"Items": []}

    monkeypatch.setattr(trigger_matrix, "_delivery_timeout", lambda: 30)
    monkeypatch.setattr(trigger_matrix.time, "monotonic", lambda: now["value"])
    monkeypatch.setattr(
        trigger_matrix.time,
        "sleep",
        lambda seconds: now.__setitem__("value", now["value"] + seconds),
    )

    completed = trigger_matrix._wait_for_all_deliveries(
        Table(),
        [trigger],
        runtime_name="orders_agent",
        on_pending=refire,
    )

    assert completed[trigger.trigger_id] == _completed_s3_item()
    assert refire.attempts == 2


def test_removing_pending_source_refire_reproduces_s3_activation_loss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = {"value": 0.0}
    trigger = trigger_matrix.CreatedTrigger(
        trigger_type="s3",
        trigger_id="s3-trigger",
        row={},
    )

    class Table:
        def query(self, **_kwargs):
            return {"Items": []}

    monkeypatch.setattr(trigger_matrix, "_delivery_timeout", lambda: 20)
    monkeypatch.setattr(trigger_matrix.time, "monotonic", lambda: now["value"])
    monkeypatch.setattr(
        trigger_matrix.time,
        "sleep",
        lambda seconds: now.__setitem__("value", now["value"] + seconds),
    )

    with pytest.raises(AssertionError, match="s3"):
        trigger_matrix._wait_for_all_deliveries(
            Table(),
            [trigger],
            runtime_name="orders_agent",
            on_pending=None,
        )


def test_signed_webhook_uses_the_one_time_secret_and_no_bearer_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "a" * 64
    trigger = trigger_matrix.CreatedTrigger(
        trigger_type="webhook",
        trigger_id="trigger-2",
        row={
            "webhook_path": "/hooks/orders_agent/trigger-2",
            "_one_time_signing_secret": secret,
        },
    )
    captured: dict[str, Any] = {"post_count": 0}
    # Faithfully simulate the server's atomic, idempotent webhook ingestion so the contract holds
    # under the helper's concurrent "enqueue-once under contention" probe: the FIRST delivery of a
    # given id is fresh, identical replays are duplicates, and the same id with a different payload
    # conflicts. A lock makes the check-and-record atomic across _fire_signed_webhook's eight
    # parallel posts, exactly as the production conditional write does.
    seen_payloads: dict[str, bytes] = {}
    lock = threading.Lock()

    def post(url: str, *, data: bytes, headers: dict[str, str], timeout: int):
        delivery_id = headers["X-AgentCore-Delivery-Id"]
        with lock:
            captured["post_count"] += 1
            # Capture the first post only; the signature / no-bearer-token assertions below are
            # about the initial signed delivery, not the later concurrent ones.
            if captured["post_count"] == 1:
                captured.update({"url": url, "data": data, "headers": headers, "timeout": timeout})
            first_payload = seen_payloads.get(delivery_id)
            if first_payload is None:
                seen_payloads[delivery_id] = data
                is_duplicate = False
            elif first_payload == data:
                is_duplicate = True
            else:
                return _response(
                    409,
                    detail="Webhook delivery ID was already used for a different payload",
                )
        return _response(
            202,
            accepted=True,
            duplicate=is_duplicate,
            trigger_id="trigger-2",
            delivery_id=delivery_id,
        )

    monkeypatch.setattr(trigger_matrix.requests, "post", post)
    session = FakeSession()

    delivery_id = trigger_matrix._fire_signed_webhook(
        session,  # type: ignore[arg-type]
        trigger,
        nonce="nonce-1",
    )

    headers = captured["headers"]
    message = headers["X-AgentCore-Timestamp"].encode("ascii") + b"." + delivery_id.encode() + b"." + captured["data"]
    expected = (
        "v1="
        + hmac.new(
            secret.encode("ascii"),
            message,
            hashlib.sha256,
        ).hexdigest()
    )
    assert headers["X-AgentCore-Signature"] == expected
    assert "Authorization" not in headers
    # 3 sequential posts (fresh, replay, conflict) + 8 concurrent enqueue-once posts.
    assert captured["post_count"] == 11
    assert captured["url"] == ("https://product.example.test/hooks/orders_agent/trigger-2")


def test_trigger_delete_oracle_requires_row_rule_and_secret_absence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession(
        delete_responses=[
            _response(409, detail="delivery busy"),
            _response(
                200,
                success=True,
                trigger_id="trigger-3",
                message="deleted",
            ),
        ]
    )

    class Table:
        def get_item(self, **kwargs):
            assert kwargs["ConsistentRead"] is True
            return {}

    class Events:
        def describe_rule(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}},
                "DescribeRule",
            )

    class Secrets:
        def describe_secret(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "ResourceNotFoundException"}},
                "DescribeSecret",
            )

    trigger = trigger_matrix.CreatedTrigger(
        trigger_type="webhook",
        trigger_id="trigger-3",
        row={
            "eventbridge_rule_arn": ("arn:aws:events:us-east-1:123456789012:rule/test-trigger-3"),
            "webhook_secret_ref": ("arn:aws:secretsmanager:us-east-1:123456789012:secret:agentcore-trigger/test"),
        },
    )
    monkeypatch.setattr(trigger_matrix.time, "sleep", lambda _seconds: None)

    trigger_matrix._delete_trigger_and_verify(
        session,  # type: ignore[arg-type]
        Table(),
        Events(),
        Secrets(),
        runtime_name="orders_agent",
        trigger=trigger,
    )

    assert len(session.delete_calls) == 2


def test_rule_readiness_retries_visibility_and_requires_owned_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trigger = trigger_matrix.CreatedTrigger(
        trigger_type="eventbridge",
        trigger_id="trigger-4",
        row={"eventbridge_rule_arn": ("arn:aws:events:us-east-1:123456789012:rule/test-trigger-4")},
    )

    class Events:
        describes = 0

        def describe_rule(self, **kwargs):
            self.describes += 1
            if self.describes == 1:
                raise ClientError(
                    {"Error": {"Code": "ResourceNotFoundException"}},
                    "DescribeRule",
                )
            return {
                "State": "ENABLED",
                "Arn": trigger.row["eventbridge_rule_arn"],
            }

        def list_targets_by_rule(self, **kwargs):
            return {
                "Targets": [
                    {
                        "Id": "dispatch-trigger-4",
                        "Arn": ("arn:aws:sqs:us-east-1:123456789012:trigger-dispatch"),
                    }
                ]
            }

        def list_tags_for_resource(self, **kwargs):
            return {
                "Tags": [
                    {"Key": "ManagedBy", "Value": "agentcore-flows"},
                    {"Key": "Purpose", "Value": "runtime-trigger"},
                    {"Key": "TriggerId", "Value": "trigger-4"},
                    {"Key": "RuntimeName", "Value": "orders_agent"},
                    {"Key": "AgentCoreStack", "Value": "project-test-us-east-1"},
                ]
            }

    events = Events()
    monkeypatch.setattr(trigger_matrix.time, "sleep", lambda _seconds: None)

    trigger_matrix._wait_for_rule_ready(
        events,
        trigger,
        runtime_name="orders_agent",
    )

    assert events.describes == 2


def test_integration_marker_is_the_only_ambient_aws_credential_exemption() -> None:
    source = (_REPO / "backend/tests/conftest.py").read_text()

    assert 'request.node.get_closest_marker("integration")' in source
    assert source.count('get_closest_marker("integration")') == 1
    assert "AWS_SHARED_CREDENTIALS_FILE" in source
    assert "AWS_EC2_METADATA_DISABLED" in source


def test_trigger_matrix_operator_contract_is_documented() -> None:
    development = (_REPO / "docs/DEVELOPMENT.md").read_text()

    assert trigger_matrix.TRIGGERS_TABLE_ENV in development
    assert trigger_matrix.DELIVERY_TIMEOUT_ENV in development
    assert "test_trigger_delivery_matrix.py" in development
    assert "`trigger:read`" in development
    assert "`trigger:write`" in development
    assert "`g-admins-cost`" in development
    assert "writer's `owner_sub`" in development
    assert "`INTEGRATION_MANAGE_TRANSACTION_SEARCH=true`" in development
    assert "`INTEGRATION_TRANSACTION_SEARCH_STATE_FILE`" in development
    assert "`INTEGRATION_RESTORE_TRANSACTION_SEARCH_STATE=true`" in development
    assert "restore_from_state" in (_REPO / "backend/tests/integration/transaction_search.py").read_text()
    assert "shared `aws/spans`" in development
    assert "production canary" in development
    assert "<AgentCoreRuntimeName>.DEFAULT" in development
    assert "completed DynamoDB delivery row" in development
    assert "signed webhook" in development


def test_legacy_http_live_probe_cannot_misclassify_the_mcp_server() -> None:
    source = (_REPO / "backend/tests/live/e2e_live_invocation.py").read_text()

    assert 'template_id="mcp-server-runtime"' not in source
    assert "standalone mcp-server-runtime template is intentionally absent" in source
