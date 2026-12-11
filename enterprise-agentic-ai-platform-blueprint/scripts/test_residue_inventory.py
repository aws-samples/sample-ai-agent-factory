"""Offline tests for scripts/residue_inventory.py name matchers.

The inventory is only as good as its matchers: a matcher that is too narrow
reports a dirty account as clean, one that is too broad reports another
team's resources as this project's residue. These tests pin both directions,
and keep the KMS description list in sync with the constructs' source.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location("residue_inventory", Path(__file__).with_name("residue_inventory.py"))
inv = importlib.util.module_from_spec(SPEC)
sys.modules["residue_inventory"] = inv
SPEC.loader.exec_module(inv)

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    "name",
    [
        "AgenticAI-demo-primary-prod-RuntimeMemory",
        "Nonprod-InferenceGateway",
        "Prod-Registry",
        "agenticai-d03-prod-demo-primary-reg-validator",
        "WorkloadPipelineAssetsDocke-QcOLryFpcJIg",
    ],
)
def test_project_names_match(name):
    assert inv.is_project_name(name)


@pytest.mark.parametrize(
    "name",
    [
        "IagRegistryStack",
        "BedrockRouterStack",
        "FAST-stack",
        "ukiaipl-core",
        "cdk-hnb659fds-assets",
        "",
        # Generic CDK stage prefixes from another team's pipeline in a shared account.
        "Prod-PaymentsService",
        "Nonprod-Frontend-Fn1234",
        "Prod-RegistryOfSomethingElse",
    ],
)
def test_unrelated_names_do_not_match(name):
    assert not inv.is_project_name(name)


@pytest.mark.parametrize(
    "name",
    ["Nonprod-Audit", "Nonprod-LogArchive-CustomS3AutoDeleteObjectsCustom-G6wbBAIOySHl", "Prod-Guardrail", "Prod-InferenceGateway-InferenceGatewayM2mSecretPop-Wjnnusi6Dug2"],
)
def test_this_projects_stage_stacks_match(name):
    assert inv.is_project_name(name)


@pytest.mark.parametrize(
    "group,expected",
    [
        ("/aws/lambda/AgenticAI-D03-WorkstreamG-LogRetentionaae0aa3c5b4d-3YsT17wa2qYO", True),
        ("/aws/codebuild/WorkloadPipelineAssetsDocke-QcOLryFpcJIg", True),
        ("/aws/bedrock-agentcore/runtimes/AgenticAI_D03_prod_demo_primary_runtime-6H9L6D4QXc-DEFAULT", True),
        ("/aws/lambda/Nonprod-LogArchive-CustomS3AutoDeleteObjectsCustom-G6wbBAIOySHl", True),
        ("/agenticai/gateway/nonprod/access", True),
        ("aws-waf-logs-agenticai-portal-nonprod", True),
        ("aws-waf-logs-someone-elses-acl", False),
        ("/aws/lambda/AgenticAI-AgentFactoryPor-CustomCDKBucketDeploymen-AbCdEf", True),
        ("/aws/lambda/IagRegistryStack-Handler", False),
        ("/aws/lambda/some-other-function", False),
        ("/aws/lambda/Prod-PaymentsService-Handler-abc", False),
        ("/aws/codebuild/Nonprod-Frontend-Build", False),
    ],
)
def test_log_group_matcher(group, expected):
    assert inv.is_project_log_group(group) is expected


@pytest.mark.parametrize(
    "bucket,expected",
    [
        ("agenticai-aiact-nonprod-123456789012-us-east-1", True),
        ("agenticai-platformpipelin-platformpipelineartifact-nkfxv8rxwqxq", True),
        ("nonprod-logarchive-archiveaccesslogs-abc", True),
        ("aws-cloudtrail-logs-123456789012-3ec67777", False),
        ("cdk-hnb659fds-assets-123456789012-us-west-2", False),
        ("prod-payments-artifacts", False),
        ("nonprod-frontend-site", False),
    ],
)
def test_bucket_matcher(bucket, expected):
    assert inv.is_project_bucket(bucket) is expected


@pytest.mark.parametrize(
    "secret,expected",
    [
        ("agenticai/inference-m2m/agenticai-inference-prod", True),
        ("bedrock-agentcore-identity!default/oauth2/AgenticAI_D03_prod_demo_primary_inference-3eeb676d", True),
        ("bedrock-agentcore-identity!default/oauth2/iag-provider-1234", False),
        ("prod/database/password", False),
        # A generation of the portal's origin secret, left behind by a failed teardown.
        ("agenticai-portal-nonprod/origin-verify/g2", True),
        ("portal-nonprod/origin-verify/g2", False),
    ],
)
def test_secret_matcher(secret, expected):
    assert inv.is_project_secret(secret) is expected


@pytest.mark.parametrize(
    "description,expected",
    [
        ("EU AI Act record-keeping CMK (nonprod/demo/primary).", True),
        ("CMK for AgentCore evaluation-gates corpus + run history (nonprod).", True),
        ("CMK for the cross-account inference M2M secret (agenticai-inference-prod).", True),
        ("Workstream-local AgentCore Memory CMK for prod-demo-primary.", True),
        ("CMK for short-lived AgenticAI pipeline artifacts", True),
        # Another team's AgentCore key must not be counted as this project's.
        ("IAG AgentCore registry key", False),
        ("CMK for AgentCore things another team built", False),
        ("", False),
    ],
)
def test_key_description_matcher(description, expected):
    assert inv.is_project_key_description(description) is expected


def _emitted_key_descriptions() -> list[str]:
    """Every `description:` of a `new Key(...)` in the constructs, with each
    template expression replaced by a representative value."""
    out = []
    for root in ("packages", "apps", "pipelines"):
        for path in (REPO / root).rglob("*.ts"):
            if "node_modules" in path.parts or path.name.endswith(".test.ts"):
                continue
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"new (?:kms\.)?Key\([^;]*?description:\s*([`'\"])(.*?)\1", text, re.S):
                description = re.sub(r"\$\{[^}]+\}", "x-value", match.group(2))
                out.append(description)
    return sorted(set(out))


def test_every_key_description_the_code_emits_is_recognised():
    emitted = _emitted_key_descriptions()
    assert len(emitted) >= 25, "the source scan found too few keys; the scan itself is broken"
    unrecognised = [d for d in emitted if not inv.is_project_key_description(d)]
    assert unrecognised == [], (
        "a construct emits a KMS key description the residue inventory does not recognise; "
        f"add it to PROJECT_KEY_DESCRIPTION: {unrecognised}"
    )


@pytest.mark.parametrize(
    "name,expected",
    [
        ("AgenticAI-AgentFactoryPortal-nonprod", True),
        ("AgenticAI-PortalApi-nonprod", True),
        ("AgenticAI-PortalFleetReader-nonprod", True),
        ("AgenticAI-RegistryApprover-prod", True),
        ("agenticai-portal-nonprod", True),
        ("agenticai-portal-nonprod-ipv4", True),
        # The queue of background containment sweeps and its dead-letter queue (generated names).
        ("AgenticAI-AgentFactoryPortal-nonprod-ActionsSweepQueue1A2B3C4D-AbCdEfGhIjKl", True),
        ("AgenticAI-AgentFactoryPortal-nonprod-ActionsSweepDeadLetters9Z8Y7X6W-MnOpQrStUvWx", True),
        # The containment roles, and the sweeper's own role in the Platform account and in a cell.
        ("AgenticAI-PortalContainment-nonprod", True),
        ("AgenticAI-PortalContainmentTarget-prod", True),
        ("AgenticAI-PortalContainment-Sweeper-nonprod", True),
        ("AgenticAI-PortalContainmentTarget-Sweep-prod", True),
        ("PortalContainment-Sweeper-of-another-team", False),
        ("portal-of-another-team", False),
        # Billed cost: the collector's role and its schedule (one name), the role an account
        # deploys for it, the role of the management account, their stacks, and the snapshot
        # table and the alarm (generated names).
        ("AgenticAI-AgentFactoryPortalCost-nonprod", True),
        ("AgenticAI-PortalCostReader-prod", True),
        ("AgenticAI-PortalBillingTagReader-nonprod", True),
        ("AgenticAI-AgentFactoryPortal-CostReader-nonprod", True),
        ("AgenticAI-AgentFactoryPortal-BillingReader-prod", True),
        ("AgenticAI-AgentFactoryPortal-nonprod-CostSnapshots0A1B2C3D-1A2B3C4D5E6F7", True),
        ("AgenticAI-AgentFactoryPortal-nonprod-CostCollectorErrorsAlarm0A1B2C3D-1A2B3C4D5E6F7", True),
        ("PortalCostReader-of-another-team", False),
        ("cost-collector-nightly", False),
        # Release approval and change proposals: the three roles (named), and their functions and
        # log groups (generated names).
        ("AgenticAI-PortalReleaseApprover-nonprod", True),
        ("AgenticAI-PortalProposer-prod", True),
        ("AgenticAI-PortalChangeApprover-nonprod", True),
        ("AgenticAI-AgentFactoryPor-ActionsReleaseApproverFunc-AbCdEfGhIjKl", True),
        ("AgenticAI-AgentFactoryPortal-nonprod-ActionsChangeApproverLogs0A1B2C3D-AbCdEfGhIjKl", True),
        ("PortalReleaseApprover-of-another-team", False),
        ("release-approver", False),
    ],
)
def test_agent_factory_portal_resources_are_recognised(name, expected):
    assert inv.is_project_name(name) is expected


def test_queues_are_listed_by_name_and_only_this_projects():
    class Sqs:
        def can_paginate(self, operation):
            return False

        def list_queues(self, **_kwargs):
            return {
                "QueueUrls": [
                    "https://sqs.eu-west-1.amazonaws.com/111111111111/AgenticAI-AgentFactoryPortal-nonprod-ActionsSweepQueue1A2B3C4D-AbCdEfGhIjKl",
                    "https://sqs.eu-west-1.amazonaws.com/111111111111/orders-of-another-team",
                ]
            }

    inventory = inv.Inventory.__new__(inv.Inventory)
    inventory.client = lambda _service: Sqs()
    assert inventory.queues() == ["AgenticAI-AgentFactoryPortal-nonprod-ActionsSweepQueue1A2B3C4D-AbCdEfGhIjKl"]


def test_rules_are_listed_by_name_and_only_this_projects():
    # The schedule of the portal's cost collector is an Amazon EventBridge rule. A teardown that
    # left it behind would leave a schedule with nothing to invoke, and nothing else lists rules.
    class Events:
        def __init__(self):
            self.calls = []

        def can_paginate(self, operation):
            return False

        def list_rules(self, **kwargs):
            self.calls.append(kwargs)
            return {
                "Rules": [
                    {"Name": "AgenticAI-AgentFactoryPortalCost-nonprod"},
                    {"Name": "agenticai-chargeback-nonprod"},
                    {"Name": "nightly-report-of-another-team"},
                    {"Name": "AutoScalingManagedRule"},
                ]
            }

    events = Events()
    inventory = inv.Inventory.__new__(inv.Inventory)
    inventory.client = lambda service: events if service == "events" else None
    assert inventory.rules() == ["AgenticAI-AgentFactoryPortalCost-nonprod", "agenticai-chargeback-nonprod"]
    # The default event bus only: no bus is named.
    assert events.calls == [{}]
    # The name the portal gives its schedule is the one the constructs' naming module holds.
    naming = (REPO / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text(encoding="utf-8")
    assert "return `AgenticAI-AgentFactoryPortalCost-${environment}`;" in naming


def test_the_inventory_lists_rules_as_a_surface_of_its_own():
    inventory = inv.Inventory.__new__(inv.Inventory)
    inventory.rows = {}
    seen = []
    inventory.surface = lambda label, fn: seen.append(label)
    inventory.collect(include_global=False)
    assert "eventbridge rules" in seen
    assert seen.index("eventbridge rules") == seen.index("sqs queues") + 1


@pytest.mark.parametrize(
    "comment,expected",
    [
        ("Agent Factory Portal (nonprod)", True),
        ("Agent Factory Portal (prod)", True),
        ("Some other distribution", False),
        ("", False),
    ],
)
def test_portal_distribution_comment_matcher(comment, expected):
    assert bool(inv.PROJECT_DISTRIBUTION_COMMENT.match(comment)) is expected
