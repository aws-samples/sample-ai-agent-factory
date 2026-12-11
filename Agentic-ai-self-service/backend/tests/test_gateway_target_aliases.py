"""Primary mirrors must preserve the complete reviewed target inventory."""

from unittest.mock import MagicMock

import pytest
from app.models.deployment_models import DeployRequest, RuntimeConfig
from app.services import aws_agent_registry as registry
from app.services import gateway_deployer
from app.services.admission_spec import spec_for_deploy_request
from app.services.integration_inventory import deployment_integration_identifiers, gateway_targets

from tests.integration import test_template_deployments as gallery

PRIMARY = {"type": "lambda", "functionArn": "arn:aws:lambda:us-east-1:123456789012:function:primary"}
EXTERNAL = {"type": "mcp_server", "endpoint": "https://secondary.example/mcp"}


def request(config):
    return DeployRequest(
        nodeId="node",
        config=RuntimeConfig(name="safe", model={"modelId": "global.anthropic.claude-sonnet-4-6"}),
        gatewayConfig=config,
    )


@pytest.mark.parametrize("alias", ["target_config", "targetConfig"])
def test_primary_dict_mirror_preserves_later_external_target_for_both_gates(alias, monkeypatch):
    deployment = request({"targets": [PRIMARY, EXTERNAL], alias: PRIMARY})
    assert gateway_targets(deployment.gateway_config) == [PRIMARY, EXTERNAL]
    assert len(spec_for_deploy_request(deployment, "alice", home_region="us-east-1").tools) == 2
    identifiers = deployment_integration_identifiers(deployment)
    assert identifiers == ["https://secondary.example/mcp"]

    class Registry:
        def list_records_strict(self, **_kwargs):
            return [{"status": "APPROVED", "endpoint": "https://secondary.example/mcp.evil"}]

    from app.services import registry_providers

    monkeypatch.setattr(registry_providers, "unapproved_integrations_for_provider", lambda _: None)
    monkeypatch.setattr(registry, "get_registry", Registry)
    assert registry.unapproved_integrations(identifiers) == identifiers


@pytest.mark.parametrize(
    "config",
    [
        {"targets": [PRIMARY], "targetConfig": PRIMARY},
        {"targets": [PRIMARY], "target_config": [PRIMARY], "targetConfig": PRIMARY},
        {"target_config": PRIMARY, "targetConfig": [PRIMARY, EXTERNAL]},
    ],
)
def test_normalized_legacy_mirrors_keep_the_complete_list(config):
    expected = [PRIMARY, EXTERNAL] if "targets" not in config else [PRIMARY]
    assert gateway_targets(config) == expected


@pytest.mark.parametrize(
    "config",
    [
        {"targets": [PRIMARY, EXTERNAL], "targetConfig": EXTERNAL},
        {"targets": [PRIMARY, EXTERNAL], "targetConfig": [PRIMARY]},
        {"targets": [EXTERNAL], "targetConfig": {**EXTERNAL, "endpoint": "https://foreign.example/mcp"}},
        {"targets": [], "targetConfig": EXTERNAL},
        {"target_config": EXTERNAL, "targetConfig": {**EXTERNAL, "endpoint": "https://foreign.example/mcp"}},
    ],
)
def test_conflicting_or_nonprimary_external_aliases_are_refused(config):
    with pytest.raises(ValueError, match="disagree"):
        gateway_targets(config)


def test_current_gallery_request_has_no_invented_lambda_target():
    case = next(case for case in gallery.TEMPLATE_CASES if case.template_id == "strands-gateway-agent")
    payload = gallery._template_request_payload(case, "0123456789abcdef")
    assert "targetType" not in payload["gatewayConfig"]
    assert "targetConfig" not in payload["gatewayConfig"]
    deployment = DeployRequest.model_validate(payload)
    assert gateway_targets(deployment.gateway_config) == []
    assert deployment_integration_identifiers(deployment) == []


def test_a_declared_lambda_without_an_arn_remains_an_error():
    targets = gateway_targets({"targets": [{"type": "lambda"}]})
    control = MagicMock()
    with pytest.raises(ValueError, match="missing function_arn"):
        gateway_deployer._deploy_config_targets(control, "gateway-id", "us-east-1", targets)
    control.create_gateway_target.assert_not_called()
