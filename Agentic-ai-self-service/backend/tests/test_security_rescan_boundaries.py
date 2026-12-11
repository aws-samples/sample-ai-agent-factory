"""Regression proofs for the six Self-Service boundaries found in the current scan."""

import ast
import asyncio
import copy

import pytest
from app import deployment_handler as dh
from app.models.deployment_models import DeployRequest, RuntimeConfig
from app.services import aws_agent_registry as ar
from app.services import gateway_deployer as gd
from app.services.admission_spec import spec_for_deploy_request
from app.services.code_generator import generate_agent_code
from app.services.resource_ownership import owner_sub_hash
from fastapi import HTTPException


@pytest.mark.parametrize("field", ["toolName", "description"])
@pytest.mark.parametrize("tools", [[], ["browser"], ["memory"]])
def test_custom_tool_metadata_stays_in_the_prompt(field, tools):
    payload = '"""\nRESCAN_EXECUTABLE = True\nSYSTEM_PROMPT = """'
    custom = {"toolName": "ordinary", "description": "ordinary", field: payload}
    code = generate_agent_code(
        RuntimeConfig(name="safe", systemPrompt="Original", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        tools=tools,
        custom_tools=[custom],
    )
    tree = ast.parse(code)
    assert not any(isinstance(node, ast.Name) and node.id == "RESCAN_EXECUTABLE" for node in ast.walk(tree))
    prompt = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "SYSTEM_PROMPT"
    )
    assert payload in prompt


@pytest.mark.parametrize(
    "target",
    [
        {"type": "lambda", "functionArn": "arn:aws:lambda:us-east-1:123456789012:function:write"},
        {"target_type": "openapi", "specUrl": "https://api.example/spec.json"},
        {"type": "smithy", "modelContent": '{"smithy":"2.0"}'},
    ],
)
def test_all_raw_gateway_targets_are_in_the_admission_inventory(target):
    request = DeployRequest(
        nodeId="node",
        config=RuntimeConfig(name="safe", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        gatewayConfig={"targets": [target]},
    )
    spec = spec_for_deploy_request(request, "alice", home_region="us-east-1")
    assert len(spec.tools) == 1
    assert spec.tools[0].risk_class == "unclassified"
    changed = request.model_copy(update={"gateway_config": {"targets": [{**target, "description": "changed"}]}})
    assert spec_for_deploy_request(changed, "alice").tools[0].auth != spec.tools[0].auth


def test_registry_approval_requires_the_exact_endpoint(monkeypatch):
    class Registry:
        def list_records_strict(self, **kwargs):
            return [
                {
                    "name": "approved",
                    "status": "APPROVED",
                    "endpoint": "https://mcp.example/mcp.evil",
                }
            ]

    monkeypatch.setattr(ar, "get_registry", lambda: Registry())
    from app.services import registry_providers

    monkeypatch.setattr(registry_providers, "unapproved_integrations_for_provider", lambda _: None)
    assert ar.unapproved_integrations(["https://mcp.example/mcp"]) == ["https://mcp.example/mcp"]
    assert ar.unapproved_integrations(["https://mcp.example/mcp.evil"]) == []


def test_import_requires_live_caller_ownership_before_record_creation(monkeypatch):
    arn = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/foreign_abc"

    class Control:
        def get_agent_runtime(self, **kwargs):
            return {"agentRuntimeArn": arn, "agentRuntimeName": "foreign"}

        def list_tags_for_resource(self, **kwargs):
            return {"tags": {"OwnerSubHash": owner_sub_hash("victim")}}

    class Store:
        _table = object()

        def create(self, _state):
            pytest.fail("a foreign runtime must not become the caller's deployment")

    monkeypatch.setattr(dh.boto3, "client", lambda *a, **k: Control())
    monkeypatch.setattr(dh, "_get_state_store", Store)
    monkeypatch.setattr(dh, "_scan_for_runtime", lambda *a: None)
    monkeypatch.setattr(dh, "_get_user_id", lambda _: "attacker")
    with pytest.raises(HTTPException) as exc:
        asyncio.run(dh.handle_import_runtime(dh.ImportRuntimeRequest(runtimeArn=arn), object()))
    assert exc.value.status_code == 404


def test_external_idp_use_cannot_read_an_unverified_customer_reference():
    class Secrets:
        def describe_secret(self, **kwargs):
            return {"Tags": [{"Key": "OwnerSubHash", "Value": owner_sub_hash("victim")}]}

        def get_secret_value(self, **kwargs):
            pytest.fail("ownership must be proven before reading any secret bytes")

    with pytest.raises((ValueError, RuntimeError)):
        gd.resolve_client_secret(
            {
                "provider": "custom",
                "client_secret_ref": "arn:aws:secretsmanager:us-east-1:123456789012:secret:foreign-abcdef",  # pragma: allowlist secret
            },
            secrets_client=Secrets(),
        )


@pytest.mark.parametrize("alias", ["targets", "targetConfig", "target_config"])
def test_gateway_aliases_share_the_admission_and_deployment_inventory(alias):
    from app.schemas.workspace_policy import WorkspacePolicy
    from app.services.integration_inventory import gateway_targets
    from app.services.workspace_admission import admit

    target = {"type": "lambda", "functionArn": "arn:aws:lambda:us-east-1:123456789012:function:write"}
    request = DeployRequest(
        nodeId="node",
        config=RuntimeConfig(name="safe", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        gatewayConfig={alias: [target]},
    )
    spec = spec_for_deploy_request(request, "alice", home_region="us-east-1")
    policy = WorkspacePolicy.model_validate(
        {"workspaceId": "read-only", "name": "Read only", "allowed": {"toolRiskClasses": ["read"]}}
    )
    assert admit(spec, policy).outcome == "denied"
    assert gateway_targets(request.gateway_config) == [target]
    assert admit(spec.model_copy(update={"tools": []}), policy).outcome == "admitted"
    with pytest.raises(ValueError, match="disagree"):
        gateway_targets({"targets": [target], "targetConfig": []})


@pytest.mark.parametrize("key", ["endpoint", "url", "server_url", "serverUrl"])
def test_external_mcp_endpoint_aliases_enter_the_approval_gate(key):
    from app.services.integration_inventory import deployment_integration_identifiers

    request = DeployRequest(
        nodeId="node",
        config=RuntimeConfig(name="safe", model={"modelId": "us.anthropic.claude-sonnet-5"}),
        externalMcpServers=[{key: "https://mcp.example/mcp", "authType": "none"}],
    )
    assert deployment_integration_identifiers(request) == ["https://mcp.example/mcp"]


def test_external_mcp_catalog_variables_cannot_borrow_catalog_name_approval(monkeypatch):
    from app.services import mcp_catalog
    from app.services.integration_inventory import external_mcp_endpoint

    monkeypatch.setattr(mcp_catalog, "get_mcp_server", lambda _: {"endpoint": "https://{tenant}.example/mcp"})
    assert external_mcp_endpoint({"serverId": "known", "endpointVars": {"tenant": "other"}}) == (
        "https://other.example/mcp"
    )
    with pytest.raises(ValueError, match="unresolved"):
        external_mcp_endpoint({"serverId": "known"})
    with pytest.raises(ValueError, match="segment"):
        external_mcp_endpoint({"serverId": "known", "endpointVars": {"tenant": "other/path"}})


@pytest.mark.parametrize("foreign", [True, False])
def test_external_idp_stages_only_an_authorized_copy_and_preserves_the_customer_secret(foreign):
    import boto3
    from moto import mock_aws

    with mock_aws():
        sm = boto3.client("secretsmanager", region_name="us-east-1")
        original = sm.create_secret(
            Name="customer/idp",
            SecretString='{"clientSecret":"test-credential"}',  # pragma: allowlist secret
            Tags=[
                {"Key": "AgentCoreFlowsAccess", "Value": "allow"},
                {"Key": "OwnerSubHash", "Value": owner_sub_hash("victim" if foreign else "alice")},
            ],
        )["ARN"]
        if foreign:
            with pytest.raises(gd.ConnectorSecretBindingError):
                gd.stage_external_idp_secret(
                    secret_ref=original,
                    owner_sub="alice",
                    deployment_id="deploy-1",
                    region="us-east-1",
                    secrets_client=sm,
                )
            assert len(sm.list_secrets()["SecretList"]) == 1
            return
        configured = gd._create_external_oauth_config(
            {"provider": "okta", "clientSecretRef": original},
            "us-east-1",
            owner_sub="alice",
            deployment_id="deploy-1",
            secrets_client=sm,
        )["client_info"]
        staged = configured["client_secret_ref"]
        assert configured["minted_client_secret_ref"] == staged
        assert staged != original
        info = {
            "provider": "okta",
            "client_secret_ref": staged,
            "_credential_owner_sub": "alice",
            "_credential_deployment_id": "deploy-1",
        }
        assert gd.resolve_client_secret(info, secrets_client=sm) == "test-credential"
        assert (
            sm.get_secret_value(SecretId=original)["SecretString"]
            == '{"clientSecret":"test-credential"}'  # pragma: allowlist secret
        )
        gd.delete_deployment_bound_secret(
            region="us-east-1", deployment_id="deploy-1", secret_ref=staged, secrets_client=sm
        )
        assert (
            sm.get_secret_value(SecretId=original)["SecretString"]
            == '{"clientSecret":"test-credential"}'  # pragma: allowlist secret
        )


@pytest.mark.parametrize("owner", [None, "foreign"])
def test_external_idp_secret_ownership_is_rechecked_at_use(owner):
    class Secrets:
        def describe_secret(self, **kwargs):
            return {
                "ARN": kwargs["SecretId"],
                "Tags": [] if owner is None else [{"Key": "OwnerSubHash", "Value": owner_sub_hash(owner)}],
            }

        def get_secret_value(self, **kwargs):
            pytest.fail("a revoked or unbound credential must not be read")

    with pytest.raises((ValueError, RuntimeError)):
        gd.resolve_client_secret(
            {
                "provider": "okta",
                "client_secret_ref": "arn:aws:secretsmanager:us-east-1:123456789012:secret:agentcore-connector/alice/cred-abcdef",  # pragma: allowlist secret
                "_credential_owner_sub": "alice",
                "_credential_deployment_id": "deploy-1",
            },
            secrets_client=Secrets(),
        )


@pytest.mark.parametrize("kind", ["registry", "prompt"])
def test_catalog_put_cannot_overwrite_a_foreign_row_even_after_a_stale_read(kind):
    import boto3
    from app.services.owned_slug import EntryOwnershipConflict
    from app.services.prompt_library_store import PromptEntry, PromptLibraryStore
    from app.services.registry_store import RegistryEntry, RegistryStore
    from moto import mock_aws

    key = "agent_slug" if kind == "registry" else "prompt_name"
    model, store_type = (RegistryEntry, RegistryStore) if kind == "registry" else (PromptEntry, PromptLibraryStore)
    with mock_aws():
        boto3.client("dynamodb", region_name="us-east-1").create_table(
            TableName="Catalog",
            KeySchema=[{"AttributeName": "org_id", "KeyType": "HASH"}, {"AttributeName": key, "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "org_id", "AttributeType": "S"},
                {"AttributeName": key, "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        store = store_type("Catalog", "us-east-1")
        victim = model(**{key: "x" * 128, "owner_sub": "victim", "display_name": "Victim"})
        store.put(victim)
        original = copy.deepcopy(store._table.get_item(Key={"org_id": victim.org_id, key: "x" * 128})["Item"])
        with pytest.raises(EntryOwnershipConflict):
            store.put(model(**{key: "x" * 128, "owner_sub": "attacker", "display_name": "Attacker"}))
        assert store._table.get_item(Key={"org_id": victim.org_id, key: "x" * 128})["Item"] == original
        victim.display_name = "Owner update"
        store.put(victim)
        assert store.get(victim.org_id, "x" * 128).display_name == "Owner update"


@pytest.mark.parametrize("kind", ["registry", "prompt"])
def test_long_and_preoccupied_collision_slugs_do_not_overwrite_any_foreign_owner(kind, monkeypatch):
    from app.routers import prompts, registry
    from app.services.owned_slug import owner_slug
    from app.services.prompt_library_store import PromptEntry
    from app.services.registry_store import RegistryEntry

    from tests.registry_fakes import registry_snapshot_body

    caller, display_name = "same-prefix-attacker", "x" * 128
    key = "agent_slug" if kind == "registry" else "prompt_name"
    model = RegistryEntry if kind == "registry" else PromptEntry
    rows = {
        display_name: model(**{key: display_name, "owner_sub": "victim", "display_name": display_name}),
        owner_slug(display_name, caller): model(
            **{key: owner_slug(display_name, caller), "owner_sub": "other-victim", "display_name": display_name}
        ),
    }

    class Store:
        def get(self, org, slug):
            return rows.get(slug)

        def put(self, entry):
            pytest.fail("neither the base nor the occupied collision name may be overwritten")

    if kind == "registry":
        monkeypatch.setattr(registry, "get_registry_provider", Store)
        body = registry.PublishRequest(display_name=display_name, canvas_snapshot=registry_snapshot_body(display_name))
        operation = registry.publish(body, caller_sub=caller)
    else:
        monkeypatch.setattr(prompts, "get_prompt_library_store", Store)
        operation = prompts.create_prompt(prompts.CreatePromptRequest(display_name=display_name, body="Safe"), caller)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(operation)
    assert exc.value.status_code == 409
    assert len(owner_slug(display_name, caller)) == 128
    assert owner_slug(display_name, caller) != owner_slug(display_name, "same-prefix-victim")


@pytest.mark.parametrize("tags", [{}, {"OwnerSubHash": owner_sub_hash("victim")}])
def test_legacy_imported_rows_cannot_authorize_foreign_runtime_use(tags):
    from app.services.runtime_adoption import require_imported_runtime_authorization

    arn = "arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/foreign_abc"

    class Session:
        def client(self, *args, **kwargs):
            return self

        def get_agent_runtime(self, **kwargs):
            return {"agentRuntimeArn": arn}

        def list_tags_for_resource(self, **kwargs):
            return {"tags": tags}

    with pytest.raises(HTTPException) as exc:
        require_imported_runtime_authorization(
            {"workflow_id": "imported-foreign", "user_id": "attacker"}, arn, Session(), "us-east-1"
        )
    assert exc.value.status_code == 404
    require_imported_runtime_authorization({"workflow_id": "normal", "user_id": "attacker"}, arn, object(), "us-east-1")


def test_external_mcp_target_creation_checks_approval_before_creating_any_provider(monkeypatch):
    monkeypatch.setattr(ar, "unapproved_integrations", lambda identifiers: identifiers)
    monkeypatch.setattr(
        gd, "build_external_mcp_target_params", lambda *a, **k: pytest.fail("must not create providers")
    )
    with pytest.raises(RuntimeError, match="not APPROVED"):
        gd.deploy_external_mcp_target(
            object(), gateway_id="gateway", catalog_entry={"id": "custom"}, endpoint="https://mcp.example/mcp"
        )
