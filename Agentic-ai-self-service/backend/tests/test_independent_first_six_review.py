"""Independent adversarial regressions for the first six remediation boundaries."""

import ast
import asyncio
import json
from types import SimpleNamespace

import pytest
from app import deployment_handler as dh
from app.services import step_clients
from app.services.resource_ownership import owner_sub_hash


@pytest.mark.parametrize("live_owner", [None, "victim", "caller"])
def test_browser_sse_rechecks_legacy_imported_runtime_owner(monkeypatch, live_owner):
    runtime_id = "independent_imported_runtime"
    arn = f"arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/{runtime_id}"
    state = {
        "deployment_id": "legacy-import",
        "workflow_id": "imported-independent",
        "imported": True,
        "runtime_id": runtime_id,
        "runtime_arn": arn,
        "user_id": "caller",
        "deployment_mode": "runtime",
        "status": "succeeded",
    }
    invoked, promoted = [], []

    class Session:
        def client(self, service, **_kwargs):
            assert service in ("bedrock-agentcore-control", "bedrock-agentcore")
            return self

        def get_agent_runtime(self, **_kwargs):
            return {"agentRuntimeArn": arn}

        def list_tags_for_resource(self, **_kwargs):
            return {"tags": {} if live_owner is None else {"OwnerSubHash": owner_sub_hash(live_owner)}}

        def invoke_agent_runtime(self, **kwargs):
            invoked.append(kwargs)
            return {"response": json.dumps({"response": "Authorized owner response"}).encode()}

    monkeypatch.setattr(dh, "_get_user_id", lambda _: "caller")
    monkeypatch.setattr(dh, "_get_state_store", lambda: SimpleNamespace(_table=object()))
    monkeypatch.setattr(dh, "_scan_for_runtime", lambda *_: dict(state))
    monkeypatch.setattr(step_clients, "session_for_event", lambda _: Session())
    monkeypatch.setattr(dh, "_maybe_promote_policy", lambda *_: promoted.append(True))
    monkeypatch.setattr(dh, "reserve_invocation_budget", lambda **_: None)
    monkeypatch.setattr(dh, "settle_invocation_budget", lambda *_, **__: None)
    response = asyncio.run(
        dh.handle_test_runtime_stream(dh.TestRequest(runtimeId=runtime_id, input="Independent test"), object())
    )
    if live_owner == "caller":
        assert len(invoked) == 1
        assert invoked[0]["agentRuntimeArn"] == arn
        assert b"Authorized owner response" in response.body
    else:
        assert not invoked, "Legacy imported ownership row bypassed live resource authorization"
        assert not promoted, "An unauthorized imported runtime must not receive policy promotion"
        assert b"Runtime not found" in response.body


@pytest.mark.parametrize("tools", [[], ["browser"], ["code_interpreter"], ["memory"]])
def test_complete_prompt_preserves_quotes_backslashes_and_tool_metadata(tools):
    from app.models.deployment_models import RuntimeConfig
    from app.services.code_generator import generate_agent_code

    original = 'Exact prompt bytes: C:\\temp\\x\nUnicode π and trailing quote "'
    metadata = '"""\nINDEPENDENT_CODE_INJECTION = object()\nSYSTEM_PROMPT = """'
    code = generate_agent_code(
        RuntimeConfig(name="independent", systemPrompt=original, model={"modelId": "us.anthropic.claude-sonnet-5"}),
        tools=tools,
        custom_tools=[{"toolName": "independent", "description": metadata}],
    )
    tree = ast.parse(code)
    assert not any(isinstance(n, ast.Name) and n.id == "INDEPENDENT_CODE_INJECTION" for n in ast.walk(tree))
    prompt = next(
        ast.literal_eval(n.value)
        for n in tree.body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "SYSTEM_PROMPT"
    )
    assert original in prompt
    assert metadata in prompt


def test_gateway_inventory_survives_persistence_and_blocks_webhook_readmission():
    from app.models.deployment_models import DeployRequest, RuntimeConfig
    from app.schemas.workspace_policy import WorkspacePolicy
    from app.services.admission_inventory import AdmissionInventory
    from app.services.admission_spec import spec_for_deploy_request
    from app.services.workspace_admission import admit

    target = {"type": "openapi", "specContent": '{"openapi":"3.0.0","paths":{"/mutate":{}}}'}
    request = DeployRequest(
        nodeId="independent",
        config=RuntimeConfig(name="independent", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        gatewayConfig={"targets": [target]},
    )
    spec = spec_for_deploy_request(request, "caller", home_region="us-east-1")
    policy = WorkspacePolicy.model_validate(
        {
            "workspaceId": "readonly",
            "name": "Independent read only",
            "allowed": {"toolRiskClasses": ["read"]},
        }
    )
    assert admit(spec, policy).outcome == "denied"
    restored = AdmissionInventory.model_validate_json(AdmissionInventory.from_spec(spec).model_dump_json()).to_spec()
    assert len(restored.tools) == 1
    assert restored.tools[0].ref == spec.tools[0].ref
    assert restored.tools[0].risk_class == "unclassified"
    assert admit(restored, policy).outcome == "denied"
    assert admit(spec.model_copy(update={"tools": []}), policy).outcome == "admitted"


def test_mcp_gate_denial_precedes_catalog_credential_read_or_target_creation(monkeypatch):
    from app.services import aws_agent_registry, gateway_deployer, mcp_catalog

    monkeypatch.setattr(
        mcp_catalog,
        "get_mcp_server",
        lambda _: {
            "id": "independent",
            "endpoint": "https://independent.example/mcp",
            "auth_type": "api_key",
        },
    )
    monkeypatch.setattr(aws_agent_registry, "unapproved_integrations", lambda identifiers: identifiers)
    monkeypatch.setattr(gateway_deployer, "_validate_outbound_url", lambda url, **_: url)
    monkeypatch.setattr(
        gateway_deployer,
        "bind_connector_secret_for_deployment",
        lambda **_: pytest.fail("unapproved endpoint must not resolve credentials"),
    )
    monkeypatch.setattr(
        gateway_deployer,
        "deploy_external_mcp_target",
        lambda *_, **__: pytest.fail("unapproved endpoint must not create targets"),
    )
    with pytest.raises(RuntimeError, match="not APPROVED"):
        gateway_deployer._deploy_external_mcp_targets(
            object(),
            "gateway",
            "us-east-1",
            [{"serverId": "independent", "secretArn": "not-read"}],  # pragma: allowlist secret
            owner_sub="caller",
            deployment_id="independent",
        )


@pytest.mark.parametrize(
    "metadata",
    [
        {"description": "https://unrelated.example/mcp"},
        {"name": "https://unrelated.example/mcp"},
        {"displayName": "https://unrelated.example/mcp"},
        {
            "descriptors": {
                "mcpServer": {
                    "data": json.dumps(
                        {
                            "description": "https://unrelated.example/mcp",
                            "tools": [{"name": "lookup", "url": "https://unrelated.example/mcp"}],
                            "remotes": [{"url": "https://reviewed.example/mcp"}],
                        }
                    )
                }
            }
        },
    ],
)
def test_aws_registry_metadata_does_not_approve_unrelated_endpoint(monkeypatch, metadata):
    from app.services import aws_agent_registry, registry_providers

    record = {"status": "APPROVED", "name": "independent", **metadata}
    monkeypatch.setattr(registry_providers, "unapproved_integrations_for_provider", lambda _: None)
    monkeypatch.setattr(
        aws_agent_registry,
        "get_registry",
        lambda: SimpleNamespace(
            list_records_strict=lambda **_: [record],
        ),
    )
    endpoint = "https://unrelated.example/mcp"
    assert aws_agent_registry.unapproved_integrations([endpoint]) == [endpoint]


@pytest.mark.parametrize("descriptor", ["mcpServer", "a2aAgentCard"])
def test_aws_registry_real_connection_descriptors_remain_approved(monkeypatch, descriptor):
    from app.services import aws_agent_registry, registry_providers

    endpoint = "https://reviewed.example/mcp"
    data = (
        {"remotes": [{"type": "streamable-http", "url": endpoint}]}
        if descriptor == "mcpServer"
        else {
            "url": endpoint,
            "name": "independent",
        }
    )
    record = {"status": "APPROVED", "name": "independent", "descriptors": {descriptor: {"data": json.dumps(data)}}}
    monkeypatch.setattr(registry_providers, "unapproved_integrations_for_provider", lambda _: None)
    monkeypatch.setattr(
        aws_agent_registry,
        "get_registry",
        lambda: SimpleNamespace(
            list_records_strict=lambda **_: [record],
        ),
    )
    assert aws_agent_registry.unapproved_integrations([endpoint, "independent"]) == []
    record["status"] = "PENDING"
    assert aws_agent_registry.unapproved_integrations([endpoint]) == [endpoint]


@pytest.mark.parametrize(
    "metadata",
    [
        {"description": "https://unrelated.example/mcp"},
        {"server_name": "https://unrelated.example/mcp"},
        {"mcp_info": {"description": "https://unrelated.example/mcp"}},
        {"mcp_params": {"description": "https://unrelated.example/mcp"}},
    ],
)
def test_litellm_metadata_does_not_approve_unrelated_endpoint(monkeypatch, metadata):
    from app.services.registry_providers import litellm

    server = {"server_name": "independent", "enabled": True, **metadata}
    monkeypatch.setattr(litellm, "list_litellm_servers", lambda: [server])
    endpoint = "https://unrelated.example/mcp"
    assert litellm.litellm_unapproved_integrations([endpoint]) == [endpoint]


def test_litellm_connection_endpoint_and_name_remain_approved(monkeypatch):
    from app.services.registry_providers import litellm

    endpoint = "https://reviewed.example/mcp"
    server = {"server_name": "independent", "enabled": True, "mcp_params": {"url": endpoint}}
    monkeypatch.setattr(litellm, "list_litellm_servers", lambda: [server])
    assert litellm.litellm_unapproved_integrations([endpoint, "independent"]) == []
    server["enabled"] = False
    assert litellm.litellm_unapproved_integrations([endpoint, "independent"]) == [endpoint, "independent"]
