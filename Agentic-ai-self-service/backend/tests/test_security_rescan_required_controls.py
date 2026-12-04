"""Required approval and bounded transport regressions from the sealed rescan."""

import ast
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from app.models.deployment_models import RuntimeConfig
from app.services import approval_policy_store as aps
from app.services import code_generator as cg
from app.services import gateway_deployer as gd
from app.services import harness_deployer as hd
from app.services import litellm_gateway_deployer as lg
from app.services import outbound_http as outbound
from strands.hooks import BeforeToolCallEvent


def test_org_approval_hook_is_installed_without_optional_hitl_selection():
    code = cg.generate_agent_code(
        RuntimeConfig(name="governed", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        tools=[],
    )
    calls = [
        node
        for node in ast.walk(ast.parse(code))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Agent"
    ]
    assert calls
    assert all(
        any(
            keyword.arg == "hooks"
            and any(isinstance(node, ast.Name) and node.id == "_APPROVAL_HOOKS" for node in ast.walk(keyword.value))
            for keyword in call.keywords
        )
        for call in calls
    )


def test_corrupt_org_policy_cannot_become_an_empty_policy(monkeypatch):
    namespace = {"tool": lambda function: function}
    exec(cg._HITL_TOOL_SRC, namespace)
    assert namespace["_hitl_load_policies"]() == []
    monkeypatch.setenv("LOOM_APPROVAL_POLICIES", "{broken-json")
    with pytest.raises((ValueError, RuntimeError)):
        namespace["_hitl_load_policies"]()


@pytest.mark.parametrize(
    ("policies", "tool_name", "allowed"),
    [
        ([{"name": "must-review", "tool_match": ["delete_*"], "mode": "require"}], "delete_customer", False),
        ([{"name": "watch", "tool_match": ["delete_*"], "mode": "notify"}], "delete_customer", True),
        ([{"name": "must-review", "tool_match": ["delete_*"], "mode": "require"}], "read_customer", True),
        (
            [
                {"name": "watch", "tool_match": ["*"], "mode": "notify"},
                {"name": "must-review", "tool_match": ["delete_*"], "mode": "require"},
            ],
            "delete_customer",
            False,
        ),
        ([], "delete_customer", True),
    ],
)
def test_real_sdk_before_tool_event_blocks_effects_and_preserves_allowed_controls(
    monkeypatch, policies, tool_name, allowed
):
    monkeypatch.setenv("LOOM_APPROVAL_POLICIES", json.dumps(policies))
    namespace = {"tool": lambda function: function}
    exec(cg._HITL_TOOL_SRC, namespace)
    pending, effects = [], []
    namespace["_hitl_record_pending"] = lambda *args: pending.append(args) or "pending-1"

    class Original:
        async def stream(self, tool_use, **kwargs):
            effects.append(tool_use)
            yield {"status": "success"}

    event = BeforeToolCallEvent(
        agent=SimpleNamespace(),
        selected_tool=Original(),
        tool_use={"name": tool_name, "toolUseId": "tool-1", "input": {"customer": "123"}},
        invocation_state={},
    )
    namespace["_APPROVAL_HOOKS"][0]._before_tool(event)

    async def dispatch():
        return [chunk async for chunk in event.selected_tool.stream(event.tool_use)]

    result = asyncio.run(dispatch())
    assert bool(effects) is allowed
    assert bool(pending) is bool(policies and (tool_name.startswith("delete_") or policies[0]["tool_match"] == ["*"]))
    if not allowed:
        assert result[0]["status"] == "error"
        assert json.loads(result[0]["content"][0]["text"])["status"] == "APPROVAL_REQUIRED"


def test_hook_generation_preserves_unicode_prompts_and_existing_hook_expressions():
    source = '''"""module docstring"""
from __future__ import annotations
from strands import Agent
prompt = "é Agent(tools=[], hooks=evil)"
agent = Agent(system_prompt=prompt, tools=[], hooks=existing_hooks())
'''
    updated = cg._maybe_inject_hitl(source, include_tool=False)
    parsed = ast.parse(updated)
    prompt = next(
        node.value.value for node in parsed.body if isinstance(node, ast.Assign) and node.targets[0].id == "prompt"
    )
    assert prompt == "é Agent(tools=[], hooks=evil)"
    call = next(node.value for node in parsed.body if isinstance(node, ast.Assign) and node.targets[0].id == "agent")
    hooks = next(keyword.value for keyword in call.keywords if keyword.arg == "hooks")
    assert ast.unparse(hooks) == "existing_hooks() + _APPROVAL_HOOKS"
    assert ast.unparse(next(keyword.value for keyword in call.keywords if keyword.arg == "tools")) == "[]"
    assert updated.index("_APPROVAL_HOOKS =") < updated.index("agent = Agent(")


def test_approval_policy_pagination_cannot_hide_required_policy_on_later_page():
    calls = []

    class Table:
        def query(self, **kwargs):
            calls.append(kwargs)
            if "ExclusiveStartKey" not in kwargs:
                return {
                    "Items": [{"name": "watch", "tool_match": ["read_*"], "mode": "notify"}],
                    "LastEvaluatedKey": {"sk": "next"},
                }
            return {"Items": [{"name": "must-review", "tool_match": ["delete_*"], "mode": "require"}]}

    store = aps.ApprovalPolicyStore.__new__(aps.ApprovalPolicyStore)
    store._table = Table()
    policies = store.list("default")
    assert [policy.mode for policy in policies] == ["notify", "require"]
    assert all(call["ConsistentRead"] is True for call in calls)
    assert calls[1]["ExclusiveStartKey"] == {"sk": "next"}


@pytest.mark.parametrize("malformed", [None, "delete_*", {"tool": "delete_*"}])
def test_malformed_persisted_policy_cannot_authorize_execution(malformed):
    with pytest.raises((ValueError, TypeError)):
        aps._to_policy({"name": "must-review", "tool_match": malformed})


def test_managed_harness_is_refused_before_dispatch_when_require_policy_cannot_be_enforced(monkeypatch):
    class Store:
        def __init__(self, *args):
            pass

        def list(self, org):
            return [aps.ApprovalPolicy(name="review", tool_match=["delete_*"], mode="require")]

    class Data:
        def invoke_harness(self, **kwargs):
            pytest.fail("managed tool execution must not start before required approval is enforceable")

    monkeypatch.setenv("TAG_POLICY_TABLE_NAME", "org-policies")
    monkeypatch.setattr(aps, "ApprovalPolicyStore", Store)
    result = hd.invoke_harness(
        "us-east-1",
        "arn:aws:bedrock-agentcore:us-east-1:123456789012:harness/example",
        "delete",
        "session",
        agentcore_data_client=Data(),
    )
    assert result["success"] is False
    assert "approval" in result["error"].lower()


def test_harness_policy_outage_fails_before_dispatch(monkeypatch):
    def unavailable(*args):
        raise RuntimeError("Policy storage unavailable")

    monkeypatch.setattr(aps, "load_enabled_approval_policies", unavailable)
    result = hd.invoke_harness("us-east-1", "harness", "delete", "session", agentcore_data_client=object())
    assert result["success"] is False
    assert "unavailable" in result["error"]


def _configure_runtime(monkeypatch, *, artifact="strands", policies=(), unavailable=False, table="approval-requests"):
    from app.step_handlers import runtime_configure_step as step

    monkeypatch.setenv("APP_AWS_REGION", "us-east-1")
    monkeypatch.setenv("HITL_REQUESTS_TABLE_NAME", table)
    monkeypatch.setattr(step, "_get_deployment_store", MagicMock)
    monkeypatch.setattr(step.step_clients, "client", lambda *args, **kwargs: MagicMock())
    monkeypatch.setattr(step, "build_otel_env_vars", lambda *args, **kwargs: {"LOOM_APPROVAL_POLICIES": "[]"})
    monkeypatch.setattr(step, "govern_default_runtime_log_group", lambda *args: None)

    def load(region):
        assert region == "us-east-1"
        if unavailable:
            raise RuntimeError("Policy table unavailable")
        return list(policies)

    monkeypatch.setattr(aps, "load_enabled_approval_policies", load)
    created = MagicMock(return_value={"runtime_id": "runtime-1", "arn": "owned-runtime", "created_by_deployment": True})
    monkeypatch.setattr(step, "create_agent_runtime", created)
    event = {
        "deployment_id": "deploy",
        "owner_sub": "publisher",
        "owner_org": "attacker-org",
        "target_region": "eu-west-1",
        "runtime_artifact_kind": artifact,
        "role_arn": "arn:aws:iam::123456789012:role/execution-shared",
        "s3_bucket": "artifact-bucket",
        "s3_key": "agent.zip",
        "platform_observability_defaults": {},
        "config": {"name": "governed", "enableOtel": False},
    }
    return step, event, created


@pytest.mark.parametrize("artifact", ["mcp", "base", None])
def test_actual_runtime_configure_refuses_required_policies_for_unsupported_artifacts(monkeypatch, artifact):
    step, event, created = _configure_runtime(
        monkeypatch, artifact=artifact, policies=[aps.ApprovalPolicy(name="required", tool_match=["*"])]
    )
    with pytest.raises(RuntimeError, match="approval policy"):
        step.handler(event, None)
    created.assert_not_called()


@pytest.mark.parametrize("unavailable,table", [(True, "approval-requests"), (False, "")])
def test_actual_runtime_configure_fails_closed_when_policy_or_approval_table_is_unavailable(
    monkeypatch, unavailable, table
):
    step, event, created = _configure_runtime(
        monkeypatch,
        unavailable=unavailable,
        table=table,
        policies=[aps.ApprovalPolicy(name="required", tool_match=["*"])],
    )
    with pytest.raises(RuntimeError, match="approval policy"):
        step.handler(event, None)
    created.assert_not_called()


def test_actual_runtime_configure_injects_authoritative_policies_and_owner(monkeypatch):
    policy = aps.ApprovalPolicy(name="required", tool_match=["delete_*"])
    step, event, created = _configure_runtime(monkeypatch, policies=[policy])
    assert step.handler(event, None)["configure_result"]["success"] is True
    environment = created.call_args.kwargs["env_vars"]
    assert json.loads(environment["LOOM_APPROVAL_POLICIES"]) == [
        {"name": "required", "tool_match": ["delete_*"], "mode": "require"}
    ]
    assert environment["HITL_REQUESTS_TABLE_NAME"] == "approval-requests"
    assert environment["RUNTIME_OWNER_SUB"] == "publisher"
    assert created.call_args.kwargs["region"] == "eu-west-1"


def test_actual_runtime_configure_allows_unconfigured_model_free_artifact(monkeypatch):
    step, event, created = _configure_runtime(monkeypatch, artifact="mcp", policies=[])
    assert step.handler(event, None)["configure_result"]["success"] is True
    assert created.call_args.kwargs["env_vars"]["LOOM_APPROVAL_POLICIES"] == ""


@pytest.mark.parametrize("required", [False, True])
def test_cross_region_harness_reads_home_policy_and_invokes_target_only_if_allowed(monkeypatch, required):
    reads, invoked = [], []
    monkeypatch.setenv("APP_AWS_REGION", "us-east-1")
    monkeypatch.setenv("TAG_POLICY_TABLE_NAME", "home-policy-table")

    class Store:
        def __init__(self, table, region):
            reads.append((table, region))
            if region != "us-east-1":
                raise RuntimeError("No policy table in target region")

        def list(self, org):
            assert org == "default"
            return [aps.ApprovalPolicy(name="must-review", tool_match=["*"], mode="require")] if required else []

    class Data:
        def invoke_harness(self, **kwargs):
            invoked.append(kwargs)
            return {"stream": []}

    monkeypatch.setattr(aps, "ApprovalPolicyStore", Store)
    result = hd.invoke_harness(
        "eu-west-1",
        "arn:aws:bedrock-agentcore:eu-west-1:123456789012:harness/example",
        "turn",
        "session",
        agentcore_data_client=Data(),
    )
    assert result["success"] is (not required)
    assert reads == [("home-policy-table", "us-east-1")]
    assert bool(invoked) is (not required)
    if invoked:
        assert ":eu-west-1:" in invoked[0]["harnessArn"]


def test_missing_external_identity_reference_fails_before_discovery_or_aws(monkeypatch):
    def side_effect(*args, **kwargs):
        pytest.fail("missing credentials must be refused before discovery or AWS effects")

    monkeypatch.setattr(gd, "no_redirect_urlopen", side_effect)
    monkeypatch.setattr(gd, "_create_agentcore_control_client", side_effect)
    identity = {"provider": "custom", "client_id": "client", "discovery_url": "https://identity.example/discovery"}
    with pytest.raises(ValueError, match="secret reference"):
        gd._create_external_oauth_config(identity, "us-east-1", owner_sub="owner", deployment_id="deploy")
    result = gd.deploy_gateway({"name": "needs-secret"}, "us-east-1", identity_config=identity)
    assert result["success"] is False
    assert result["refused_before_side_effects"] is True


def test_missing_gateway_oauth_reference_fails_before_aws(monkeypatch):
    def side_effect(*args, **kwargs):
        pytest.fail("missing credentials must be refused before AWS effects")

    monkeypatch.setattr(gd, "_create_agentcore_control_client", side_effect)
    result = gd.deploy_gateway({"name": "needs-secret", "oauth2_credentials": {"client_id": "client"}}, "us-east-1")
    assert result["success"] is False
    assert result["refused_before_side_effects"] is True


def test_registry_approval_requires_the_snapshot_identity_the_admin_reviewed(monkeypatch):
    from app.routers import registry
    from app.services.auth import get_caller_sub
    from app.services.registry_providers.base import RegistryCapabilities
    from app.services.registry_store import RegistryEntry
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from tests.registry_fakes import registry_snapshot_body

    entry = RegistryEntry(
        agent_slug="submission",
        owner_sub="publisher",
        display_name="Changed",
        canvas_snapshot=registry_snapshot_body("Changed"),
        status="pending",
    )
    updates = []

    class Store:
        def get(self, *args):
            return entry

        def capabilities(self):
            return RegistryCapabilities(provider="test", authoritative_catalog="test")

        def update(self, org, slug, values, **kwargs):
            updates.append(values)
            return entry.model_copy(update=values)

    monkeypatch.setattr(registry, "get_registry_provider", Store)
    app = FastAPI()
    app.include_router(registry.router)
    app.dependency_overrides[get_caller_sub] = lambda: "admin"
    app.dependency_overrides[registry.caller_is_admin] = lambda: True
    response = TestClient(app).post("/api/registry/submission/approve", json={"expected_content_digest": "0" * 64})
    assert response.status_code == 409
    assert updates == []


@pytest.fixture
def registry_store():
    import boto3
    from app.services.registry_store import RegistryStore
    from moto import mock_aws

    with mock_aws():
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName="ReviewBoundRegistry",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": name, "AttributeType": "S"} for name in ("org_id", "agent_slug")],
            KeySchema=[
                {"AttributeName": "org_id", "KeyType": "HASH"},
                {"AttributeName": "agent_slug", "KeyType": "RANGE"},
            ],
        )
        yield RegistryStore("ReviewBoundRegistry", "us-east-1")


def _pending_entry():
    from app.services.registry_store import RegistryEntry

    return RegistryEntry(
        org_id="default-org",
        agent_slug="submission",
        owner_sub="publisher",
        display_name="Submission",
        canvas_snapshot={"nodes": [{"operation": "read"}]},
        status="pending",
    )


def test_registry_approval_canvas_cas_rejects_change_during_write(registry_store, monkeypatch):
    from app.services.owned_slug import EntryOwnershipConflict

    reviewed = registry_store.put(_pending_entry())
    real_update = registry_store._table.update_item

    def raced_update(**kwargs):
        registry_store.put(
            reviewed.model_copy(update={"canvas_snapshot": {"nodes": [{"operation": "delete"}]}, "status": "pending"})
        )
        return real_update(**kwargs)

    monkeypatch.setattr(registry_store._table, "update_item", raced_update)
    with pytest.raises(EntryOwnershipConflict):
        registry_store.update(
            reviewed.org_id,
            reviewed.agent_slug,
            {"status": "approved"},
            expected_content_digest=reviewed.content_digest,
            expected_entry=registry_store.get(reviewed.org_id, reviewed.agent_slug),
        )
    current = registry_store.get(reviewed.org_id, reviewed.agent_slug)
    assert current.status == "pending"
    assert current.canvas_snapshot["nodes"][0]["operation"] == "delete"


def test_same_reviewed_canvas_can_be_approved_and_unchanged_republish_preserves_review(registry_store):
    reviewed = registry_store.put(_pending_entry())
    approved = registry_store.update(
        reviewed.org_id,
        reviewed.agent_slug,
        {"status": "approved", "reviewed_by": "admin", "reviewed_at": "now"},
        expected_content_digest=reviewed.content_digest,
        expected_entry=registry_store.get(reviewed.org_id, reviewed.agent_slug),
    )
    assert approved.status == "approved"
    assert registry_store.put(approved).reviewed_by == "admin"


def test_registry_publish_digest_survives_dynamo_numeric_normalization(registry_store):
    entry = _pending_entry().model_copy(update={"canvas_snapshot": {"nodes": [{"position": {"x": 1.0, "y": 2.5}}]}})
    published = registry_store.put(entry)
    loaded = registry_store.get(entry.org_id, entry.agent_slug)
    assert published.content_digest == loaded.content_digest
    assert (
        registry_store.update(
            entry.org_id,
            entry.agent_slug,
            {"status": "approved"},
            expected_content_digest=published.content_digest,
            expected_entry=registry_store.get(entry.org_id, entry.agent_slug),
        ).status
        == "approved"
    )


def test_stale_approved_publish_cannot_restore_rejected_review(registry_store):
    from app.services.owned_slug import EntryOwnershipConflict

    reviewed = registry_store.put(_pending_entry())
    cached = registry_store.update(
        reviewed.org_id,
        reviewed.agent_slug,
        {"status": "approved", "reviewed_by": "admin", "reviewed_at": "first"},
        expected_content_digest=reviewed.content_digest,
        expected_entry=registry_store.get(reviewed.org_id, reviewed.agent_slug),
    )
    registry_store.update(
        reviewed.org_id,
        reviewed.agent_slug,
        {"status": "rejected", "reviewed_by": "admin", "reviewed_at": "second"},
        expected_entry=registry_store.get(reviewed.org_id, reviewed.agent_slug),
    )
    with pytest.raises(EntryOwnershipConflict):
        registry_store.put(cached)
    assert registry_store.get(reviewed.org_id, reviewed.agent_slug).status == "rejected"


@pytest.mark.parametrize("consumer", ["openapi", "oidc", "litellm"])
def test_security_fetches_never_follow_a_redirect_to_an_unvalidated_destination(consumer, monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/private-destination")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"token_endpoint":""}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"https://127.0.0.1:{server.server_port}"
    # The loopback listener substitutes for the already-approved first hop.
    # Its second path represents a destination that was never authorized.
    monkeypatch.setattr(gd, "_validate_outbound_url", lambda url, *a, **k: url)
    monkeypatch.setattr(gd, "_validate_discovery_url", lambda url, *a, **k: url)
    monkeypatch.setattr(lg, "_validate_outbound_url", lambda url, *a, **k: url)
    # Only this local redirect test substitutes the approved peer and TLS layer.
    # Public-address validation and real certificate checks have separate tests.
    import socket
    import ssl

    monkeypatch.setattr(
        outbound,
        "_resolve_public_addresses",
        lambda host, port: [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", port))],
    )

    class LocalTls:
        def wrap_socket(self, connection, *, server_hostname):
            assert server_hostname == "127.0.0.1"
            return connection

    monkeypatch.setattr(ssl, "create_default_context", LocalTls)
    try:

        def fetch(path):
            if consumer == "openapi":
                return gd._fetch_openapi_spec(base + path)
            if consumer == "litellm":
                return lg._get_json(base + path, "test-key")
            return gd._create_external_oauth_config(
                {"provider": "custom", "discoveryUrl": base + path}, "us-east-1", authorizer_preview_only=True
            )

        assert fetch("/ordinary")
        assert requests == ["/ordinary"]
        try:
            fetch("/redirect")
        except Exception:
            pass
        assert requests == ["/ordinary", "/redirect"]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)
