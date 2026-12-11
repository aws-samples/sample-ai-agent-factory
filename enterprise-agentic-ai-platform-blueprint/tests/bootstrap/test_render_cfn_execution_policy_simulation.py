"""Opt-in IAM policy simulator checks for the rendered execution policies.

The contract tests next door assert the shape of the documents. This module
asks IAM itself (``SimulateCustomPolicy``, a read-only call that needs no
resources to exist) whether the boundaries behave as documented:

* the audit role never creates, tags or changes a KMS key, uses only keys that
  carry ``agenticai:omni-hub=true`` and reads key metadata;
* the audit role creates the operator role only with the AWS-managed Omni
  boundary and only the AWS-managed Omni policies, and every other hub role
  only with the blueprint boundary, which it can never remove;
* the management role changes an OU or SCP only when it carries the OrgStack's
  CloudFormation stack-name tag;
* the portal's execution role manages one Amazon EventBridge rule, the
  schedule of the cost collector, and that rule can be pointed only at
  functions of the portal stack;
* the portal's execution role manages the three roles of the governed
  decisions and hands them to AWS Lambda and to no other service.

Every context key a statement conditions on is supplied explicitly, so a result
never depends on the simulator's treatment of a missing key.

Set ``AGENTICAI_SIMULATE_IAM=1`` with credentials that allow
``iam:SimulateCustomPolicy`` (any account; nothing is created) to run it:

    AGENTICAI_SIMULATE_IAM=1 python -m pytest tests/bootstrap -q

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

boto3 = pytest.importorskip("boto3") if os.environ.get("AGENTICAI_SIMULATE_IAM") == "1" else None

pytestmark = pytest.mark.skipif(
    os.environ.get("AGENTICAI_SIMULATE_IAM") != "1",
    reason="set AGENTICAI_SIMULATE_IAM=1 (needs iam:SimulateCustomPolicy) to run the simulator checks",
)

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "pipelines" / "bootstrap" / "render-cfn-execution-policy.py"
REGION = "eu-west-1"
AUDIT = "444444444444"
MANAGEMENT = "333333333333"
ORGANIZATION = "o-exampleorg0a"
OWNER_TAG = "agenticai:omni-hub"
STACK_TAG = "aws:cloudformation:stack-name"
KEY = f"arn:aws:kms:{REGION}:{AUDIT}:key/11111111-2222-3333-4444-555555555555"
SPACE_ALIAS = f"arn:aws:kms:{REGION}:{AUDIT}:alias/agenticai/omni-space-{REGION}"
OPERATOR_ROLE = f"arn:aws:iam::{AUDIT}:role/CloudWatchOmniOperatorRole"
EVALUATION_ROLE = f"arn:aws:iam::{AUDIT}:role/service-role/AgentCoreEvaluationRole-omni-{REGION}"
OMNI_BOUNDARY = "arn:aws:iam::aws:policy/CloudWatchOmniSpaceAccessPolicy"
HUB_BOUNDARY = f"arn:aws:iam::{AUDIT}:policy/AgenticAI-OmniHubRoleBoundary-{REGION}"
ADMINISTRATOR = "arn:aws:iam::aws:policy/AdministratorAccess"
SCP = f"arn:aws:organizations::{MANAGEMENT}:policy/{ORGANIZATION}/service_control_policy/p-examplepol"


def render(*args: str) -> str:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def context(*pairs: tuple[str, str]) -> list[dict]:
    return [{"ContextKeyName": key, "ContextKeyValues": [value], "ContextKeyType": "string"} for key, value in pairs]


def flatten_decisions(results: list[dict]) -> dict[tuple[str, str], str]:
    """One decision per (action, resource) pair from a SimulateCustomPolicy response.

    With several resource ARNs IAM returns one ``EvaluationResult`` per action
    whose top-level ``EvalResourceName`` is an ARN template and whose
    ``EvalDecision`` is the aggregate; the decision for each resource lives in
    ``ResourceSpecificResults``. With one resource the top level is that
    resource's decision.
    """
    decided: dict[tuple[str, str], str] = {}
    for result in results:
        specific = result.get("ResourceSpecificResults") or []
        if specific:
            for entry in specific:
                decided[(result["EvalActionName"], entry["EvalResourceName"])] = entry["EvalResourceDecision"]
        else:
            decided[(result["EvalActionName"], result["EvalResourceName"])] = result["EvalDecision"]
    return decided


def decisions_per_resource(
    document: str,
    actions: list[str],
    resources: list[str],
    ctx: list[dict] | None = None,
    boundary: str | None = None,
) -> dict[tuple[str, str], str]:
    """One decision per (action, resource) pair; nothing is collapsed."""
    iam = boto3.client("iam", region_name="us-east-1")
    params = {"PolicyInputList": [document], "ActionNames": actions, "ResourceArns": resources}
    if ctx:
        params["ContextEntries"] = ctx
    if boundary:
        params["PermissionsBoundaryPolicyInputList"] = [boundary]
    decided = flatten_decisions(iam.simulate_custom_policy(**params)["EvaluationResults"])
    assert len(decided) == len(actions) * len(resources), decided
    return decided


def decisions(
    document: str,
    actions: list[str],
    resources: list[str],
    ctx: list[dict] | None = None,
    boundary: str | None = None,
) -> dict[str, str]:
    """Decision per action for exactly one resource (a second one would be hidden)."""
    assert len(resources) == 1, "use decisions_per_resource for several resources"
    return {action: decision for (action, _resource), decision in decisions_per_resource(document, actions, resources, ctx, boundary).items()}


ADMINISTRATOR_DOCUMENT = json.dumps(
    {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}
)


@pytest.fixture(scope="module")
def audit_document() -> str:
    return render("audit", "--account-id", AUDIT, "--region", REGION)


@pytest.fixture(scope="module")
def boundary_document() -> str:
    return render("hub-role-boundary", "--account-id", AUDIT, "--region", REGION)


@pytest.fixture(scope="module")
def management_document() -> str:
    return render("management", "--account-id", MANAGEMENT, "--region", REGION, "--organization-id", ORGANIZATION)


def test_audit_role_never_creates_tags_or_changes_a_key(audit_document: str) -> None:
    # Not even a request that carries the ownership tag creates or tags a key.
    create = decisions(
        audit_document,
        ["kms:CreateKey", "kms:TagResource"],
        ["*"],
        context((f"aws:RequestTag/{OWNER_TAG}", "true"), ("aws:RequestedRegion", REGION)),
    )
    assert set(create.values()) == {"implicitDeny"}
    # Nor does a key that already carries the tag become changeable.
    owned = decisions(
        audit_document,
        ["kms:PutKeyPolicy", "kms:ScheduleKeyDeletion", "kms:DisableKey", "kms:TagResource", "kms:UntagResource", "kms:EnableKeyRotation"],
        [KEY],
        context((f"aws:ResourceTag/{OWNER_TAG}", "true")),
    )
    assert set(owned.values()) == {"implicitDeny"}
    # Alias operations authorize against the alias and the key: both sides denied.
    aliases = decisions_per_resource(
        audit_document,
        ["kms:CreateAlias", "kms:UpdateAlias", "kms:DeleteAlias"],
        [SPACE_ALIAS, KEY],
        context((f"aws:ResourceTag/{OWNER_TAG}", "true")),
    )
    assert len(aliases) == 6 and set(aliases.values()) == {"implicitDeny"}


def test_audit_role_uses_only_keys_that_carry_the_hub_tag(audit_document: str) -> None:
    owned = decisions(audit_document, ["kms:Decrypt", "kms:GenerateDataKey"], [KEY], context((f"aws:ResourceTag/{OWNER_TAG}", "true")))
    assert set(owned.values()) == {"allowed"}
    unowned = decisions(audit_document, ["kms:Decrypt", "kms:GenerateDataKey", "kms:Encrypt"], [KEY], context((f"aws:ResourceTag/{OWNER_TAG}", "false")))
    assert set(unowned.values()) == {"implicitDeny"}
    assert decisions(audit_document, ["kms:Encrypt"], [KEY], context((f"aws:ResourceTag/{OWNER_TAG}", "true"))) == {"kms:Encrypt": "implicitDeny"}
    # Key metadata is readable for any key in the account and Region, as documented.
    assert decisions(audit_document, ["kms:DescribeKey"], [KEY], context((f"aws:ResourceTag/{OWNER_TAG}", "false"))) == {"kms:DescribeKey": "allowed"}


def test_audit_role_creates_the_operator_role_only_within_the_omni_boundary(audit_document: str) -> None:
    omni = context(("iam:PermissionsBoundary", OMNI_BOUNDARY))
    assert decisions(audit_document, ["iam:CreateRole"], [OPERATOR_ROLE], omni) == {"iam:CreateRole": "allowed"}
    # The boundary is set at creation only: bounding an existing role is an operator step.
    assert decisions(audit_document, ["iam:PutRolePermissionsBoundary"], [OPERATOR_ROLE], omni) == {"iam:PutRolePermissionsBoundary": "implicitDeny"}
    # The blueprint boundary is not the operator role's; neither is an inline policy.
    assert decisions(audit_document, ["iam:CreateRole"], [OPERATOR_ROLE], context(("iam:PermissionsBoundary", HUB_BOUNDARY))) == {"iam:CreateRole": "implicitDeny"}
    assert decisions(audit_document, ["iam:PutRolePolicy"], [OPERATOR_ROLE], omni) == {"iam:PutRolePolicy": "implicitDeny"}
    # Only the AWS-managed Omni policies can be attached to it.
    attach_omni = context(("iam:PermissionsBoundary", OMNI_BOUNDARY), ("iam:PolicyARN", OMNI_BOUNDARY))
    assert decisions(audit_document, ["iam:AttachRolePolicy"], [OPERATOR_ROLE], attach_omni) == {"iam:AttachRolePolicy": "allowed"}
    attach_admin = context(("iam:PermissionsBoundary", OMNI_BOUNDARY), ("iam:PolicyARN", ADMINISTRATOR))
    assert decisions(audit_document, ["iam:AttachRolePolicy"], [OPERATOR_ROLE], attach_admin) == {"iam:AttachRolePolicy": "implicitDeny"}


def test_audit_role_creates_hub_roles_only_within_the_blueprint_boundary(audit_document: str) -> None:
    bounded = context(("iam:PermissionsBoundary", HUB_BOUNDARY))
    gated = ["iam:CreateRole", "iam:PutRolePolicy", "iam:AttachRolePolicy"]
    assert set(decisions(audit_document, gated, [EVALUATION_ROLE], bounded).values()) == {"allowed"}
    # Even when the approved boundary is the one being requested, putting it on an
    # existing role is not the execution role's to do (an operator bounds legacy roles).
    assert decisions(audit_document, ["iam:PutRolePermissionsBoundary"], [EVALUATION_ROLE], bounded) == {"iam:PutRolePermissionsBoundary": "implicitDeny"}
    # Without a boundary, with the operator's AWS-managed one, or with an administrator boundary: no.
    assert set(decisions(audit_document, gated, [EVALUATION_ROLE]).values()) == {"implicitDeny"}
    assert set(decisions(audit_document, gated, [EVALUATION_ROLE], context(("iam:PermissionsBoundary", OMNI_BOUNDARY))).values()) == {"implicitDeny"}
    assert set(decisions(audit_document, gated, [EVALUATION_ROLE], context(("iam:PermissionsBoundary", ADMINISTRATOR))).values()) == {"implicitDeny"}
    # The boundary can never be removed, and no other role name is in reach.
    assert decisions(audit_document, ["iam:DeleteRolePermissionsBoundary"], [EVALUATION_ROLE]) == {"iam:DeleteRolePermissionsBoundary": "implicitDeny"}
    assert decisions(audit_document, ["iam:CreateRole"], [f"arn:aws:iam::{AUDIT}:role/SomethingElse"], bounded) == {"iam:CreateRole": "implicitDeny"}
    # Trust, description and deletion changes are gated the same way: a role that
    # predates the boundary cannot be re-trusted through the execution role.
    trust = ["iam:UpdateAssumeRolePolicy", "iam:UpdateRole", "iam:DeleteRole", "iam:DetachRolePolicy", "iam:DeleteRolePolicy"]
    assert set(decisions(audit_document, trust, [EVALUATION_ROLE], bounded).values()) == {"allowed"}
    assert set(decisions(audit_document, trust, [EVALUATION_ROLE]).values()) == {"implicitDeny"}
    assert set(decisions(audit_document, trust, [EVALUATION_ROLE], context(("iam:PermissionsBoundary", OMNI_BOUNDARY))).values()) == {"implicitDeny"}
    operator_trust = ["iam:UpdateAssumeRolePolicy", "iam:UpdateRole", "iam:DeleteRole"]
    assert set(decisions(audit_document, operator_trust, [OPERATOR_ROLE], context(("iam:PermissionsBoundary", OMNI_BOUNDARY))).values()) == {"allowed"}
    assert set(decisions(audit_document, operator_trust, [OPERATOR_ROLE]).values()) == {"implicitDeny"}
    # Another Region's evaluation role is out of reach even with this Region's boundary.
    other_region_role = f"arn:aws:iam::{AUDIT}:role/service-role/AgentCoreEvaluationRole-omni-us-east-1"
    assert decisions(audit_document, ["iam:UpdateAssumeRolePolicy"], [other_region_role], bounded) == {"iam:UpdateAssumeRolePolicy": "implicitDeny"}
    # Reads and tags need no boundary (TagRole accepts no boundary condition key).
    assert set(decisions(audit_document, ["iam:GetRole", "iam:TagRole"], [EVALUATION_ROLE]).values()) == {"allowed"}


def test_hub_role_boundary_is_a_ceiling_that_still_lets_the_hub_roles_work(boundary_document: str) -> None:
    """An administrator identity policy under the boundary keeps only what the hub roles do."""
    log_group = f"arn:aws:logs:{REGION}:{AUDIT}:log-group:/centralized/555555555555/{REGION}/aws/spans"
    allowed = decisions(
        ADMINISTRATOR_DOCUMENT,
        ["logs:GetLogEvents", "logs:StartQuery", "logs:GetQueryResults", "logs:PutLogEvents", "logs:IntegrateWithDataset"],
        [log_group],
        boundary=boundary_document,
    )
    assert set(allowed.values()) == {"allowed"}
    # Actions without a resource type are authorized against "*"; the Service
    # Authorization Reference lists these that way, so the ceiling must too.
    resourceless = decisions(
        ADMINISTRATOR_DOCUMENT,
        ["logs:PutIndexPolicy", "logs:DescribeIndexPolicies", "logs:StopQuery", "logs:DescribeQueries"],
        ["*"],
        boundary=boundary_document,
    )
    assert set(resourceless.values()) == {"allowed"}
    # Starting and listing batch evaluations: resource-less, but only in the hub Region.
    batch = ["bedrock-agentcore:StartBatchEvaluation", "bedrock-agentcore:ListBatchEvaluations"]
    assert set(decisions(ADMINISTRATOR_DOCUMENT, batch, ["*"], context(("aws:RequestedRegion", REGION)), boundary=boundary_document).values()) == {"allowed"}
    assert set(decisions(ADMINISTRATOR_DOCUMENT, batch, ["*"], context(("aws:RequestedRegion", "us-east-1")), boundary=boundary_document).values()) == {"implicitDeny"}
    denied = decisions(
        ADMINISTRATOR_DOCUMENT,
        ["logs:DeleteLogGroup", "logs:PutResourcePolicy", "iam:CreateRole", "sts:AssumeRole", "kms:PutKeyPolicy"],
        ["*"],
        boundary=boundary_document,
    )
    assert set(denied.values()) == {"implicitDeny"}
    assert decisions(ADMINISTRATOR_DOCUMENT, ["logs:GetLogEvents"], [f"arn:aws:logs:{REGION}:999999999999:log-group:other"], boundary=boundary_document) == {"logs:GetLogEvents": "implicitDeny"}
    assert decisions(ADMINISTRATOR_DOCUMENT, ["kms:Decrypt"], [KEY], context((f"aws:ResourceTag/{OWNER_TAG}", "true")), boundary=boundary_document) == {"kms:Decrypt": "allowed"}
    assert decisions(ADMINISTRATOR_DOCUMENT, ["kms:Decrypt"], [KEY], context((f"aws:ResourceTag/{OWNER_TAG}", "false")), boundary=boundary_document) == {"kms:Decrypt": "implicitDeny"}
    # Code evaluators: only functions operators tagged as hub evaluators, never an unrelated one.
    function = f"arn:aws:lambda:{REGION}:{AUDIT}:function:cloudwatchCodeEvaluator-x"
    assert set(decisions(ADMINISTRATOR_DOCUMENT, ["lambda:InvokeFunction", "lambda:GetFunction"], [function], context((f"aws:ResourceTag/{OWNER_TAG}", "true")), boundary=boundary_document).values()) == {"allowed"}
    assert set(decisions(ADMINISTRATOR_DOCUMENT, ["lambda:InvokeFunction", "lambda:GetFunction"], [function], boundary=boundary_document).values()) == {"implicitDeny"}


def test_audit_role_touches_only_the_hubs_own_space_dashboards_and_rule(audit_document: str) -> None:
    space = f"arn:aws:cloudwatch:{REGION}:{AUDIT}:space/2e98b6d1-0ebb-4359-a608-12a1147dc089"
    other_region_space = f"arn:aws:cloudwatch:us-east-1:{AUDIT}:space/2e98b6d1-0ebb-4359-a608-12a1147dc089"
    lifecycle = ["cloudwatch:GetSpace", "cloudwatch:UpdateSpace", "cloudwatch:DeleteSpace", "cloudwatch:TagResource"]
    assert set(decisions(audit_document, lifecycle, [space]).values()) == {"allowed"}
    assert set(decisions(audit_document, lifecycle, [other_region_space]).values()) == {"implicitDeny"}
    # Tagging is pinned to spaces and dashboards: an alarm is out of reach.
    assert decisions(audit_document, ["cloudwatch:TagResource"], [f"arn:aws:cloudwatch:{REGION}:{AUDIT}:alarm:anything"]) == {"cloudwatch:TagResource": "implicitDeny"}
    # Resource-less creation only in the hub Region.
    assert decisions(audit_document, ["cloudwatch:CreateSpace"], ["*"], context(("aws:RequestedRegion", REGION))) == {"cloudwatch:CreateSpace": "allowed"}
    assert decisions(audit_document, ["cloudwatch:CreateSpace"], ["*"], context(("aws:RequestedRegion", "us-east-1"))) == {"cloudwatch:CreateSpace": "implicitDeny"}
    # The centralization rule: only the one OmniHubStack names.
    rule = f"arn:aws:observabilityadmin:{REGION}:{AUDIT}:organization-centralization-rule/agenticai-fleet-{REGION}"
    other_rule = f"arn:aws:observabilityadmin:{REGION}:{AUDIT}:organization-centralization-rule/someone-elses-rule"
    rule_actions = ["observabilityadmin:CreateCentralizationRuleForOrganization", "observabilityadmin:UpdateCentralizationRuleForOrganization", "observabilityadmin:DeleteCentralizationRuleForOrganization"]
    assert set(decisions(audit_document, rule_actions, [rule]).values()) == {"allowed"}
    assert set(decisions(audit_document, rule_actions, [other_rule]).values()) == {"implicitDeny"}


PLATFORM = "111111111111"
PORTAL_RULE = f"arn:aws:events:{REGION}:{PLATFORM}:rule/AgenticAI-AgentFactoryPortalCost-nonprod"
PORTAL_FUNCTION = f"arn:aws:lambda:{REGION}:{PLATFORM}:function:AgenticAI-AgentFactoryPor-CostCollectorFunction1A2-AbCdEfGhIjKl"
OTHER_FUNCTION = f"arn:aws:lambda:{REGION}:{PLATFORM}:function:someone-elses-function"


def targets(*arns: str) -> list[dict]:
    """The targets of one PutTargets request, as the multi-valued key Amazon EventBridge sets."""
    return [{"ContextKeyName": "events:TargetArn", "ContextKeyValues": list(arns), "ContextKeyType": "stringList"}]


@pytest.fixture(scope="module")
def portal_extension_document() -> str:
    return render("portal-extension", "--account-id", PLATFORM, "--region", REGION)


def test_portal_role_manages_only_the_schedule_of_the_cost_collector(portal_extension_document: str) -> None:
    schedule = [
        "events:PutRule",
        "events:DescribeRule",
        "events:DeleteRule",
        "events:RemoveTargets",
        "events:ListTargetsByRule",
        "events:TagResource",
        "events:UntagResource",
        "events:ListTagsForResource",
    ]
    for rule in (PORTAL_RULE, PORTAL_RULE.replace("-nonprod", "-prod")):
        assert set(decisions(portal_extension_document, schedule, [rule]).values()) == {"allowed"}
    # Another rule of the account, and the portal's own rule name in another Region or account.
    for rule in (
        f"arn:aws:events:{REGION}:{PLATFORM}:rule/agenticai-chargeback-nonprod",
        PORTAL_RULE.replace(REGION, "us-east-1"),
        PORTAL_RULE.replace(PLATFORM, "222222222222"),
    ):
        assert set(decisions(portal_extension_document, schedule, [rule]).values()) == {"implicitDeny"}
    # It cannot pause or start the schedule, put an event on a bus, or open the bus to an account.
    others = ["events:EnableRule", "events:DisableRule", "events:PutEvents", "events:PutPermission", "events:ListRules"]
    assert set(decisions(portal_extension_document, others, [PORTAL_RULE], targets(PORTAL_FUNCTION)).values()) == {"implicitDeny"}


def test_portal_schedule_invokes_only_functions_of_the_portal_stack(portal_extension_document: str) -> None:
    put = ["events:PutTargets"]
    api = PORTAL_FUNCTION.replace("CostCollectorFunction1A2", "ApiHandler5E7490E8")
    assert decisions(portal_extension_document, put, [PORTAL_RULE], targets(PORTAL_FUNCTION)) == {"events:PutTargets": "allowed"}
    assert decisions(portal_extension_document, put, [PORTAL_RULE], targets(PORTAL_FUNCTION, api)) == {"events:PutTargets": "allowed"}
    # Any target that is not a function of the portal stack refuses the whole request.
    for refused in (
        targets(OTHER_FUNCTION),
        targets(PORTAL_FUNCTION, OTHER_FUNCTION),
        targets(PORTAL_FUNCTION.replace(REGION, "us-east-1")),
        targets(f"arn:aws:sqs:{REGION}:{PLATFORM}:AgenticAI-AgentFactoryPortal-nonprod-ActionsSweepQueue1A2B3C4D-AbCdEfGhIjKl"),
    ):
        assert decisions(portal_extension_document, put, [PORTAL_RULE], refused) == {"events:PutTargets": "implicitDeny"}
    # A request that names no target is refused too (the Null condition), and so is a target of
    # the portal on a rule that is not the portal's.
    assert decisions(portal_extension_document, put, [PORTAL_RULE]) == {"events:PutTargets": "implicitDeny"}
    other_rule = f"arn:aws:events:{REGION}:{PLATFORM}:rule/agenticai-chargeback-nonprod"
    assert decisions(portal_extension_document, put, [other_rule], targets(PORTAL_FUNCTION)) == {"events:PutTargets": "implicitDeny"}


GOVERNANCE_ROLES = [
    f"arn:aws:iam::{PLATFORM}:role/{name}-{environment}"
    for name in ("AgenticAI-PortalReleaseApprover", "AgenticAI-PortalProposer", "AgenticAI-PortalChangeApprover")
    for environment in ("nonprod", "prod")
]


def passed_to(service: str) -> list[dict]:
    return context(("iam:PassedToService", service))


def test_portal_role_manages_and_passes_only_the_roles_of_the_governed_decisions(portal_extension_document: str) -> None:
    lifecycle = [
        "iam:CreateRole",
        "iam:DeleteRole",
        "iam:GetRole",
        "iam:AttachRolePolicy",
        "iam:DetachRolePolicy",
        "iam:UpdateAssumeRolePolicy",
        "iam:UpdateRole",
        "iam:TagRole",
        "iam:UntagRole",
    ]
    managed = decisions_per_resource(portal_extension_document, lifecycle, GOVERNANCE_ROLES)
    assert len(managed) == len(lifecycle) * 6 and set(managed.values()) == {"allowed"}
    # Handed to AWS Lambda, and to no other service.
    passed = decisions_per_resource(portal_extension_document, ["iam:PassRole"], GOVERNANCE_ROLES, passed_to("lambda.amazonaws.com"))
    assert set(passed.values()) == {"allowed"}
    for service in ("events.amazonaws.com", "codepipeline.amazonaws.com", "cloudformation.amazonaws.com", "ec2.amazonaws.com"):
        refused = decisions_per_resource(portal_extension_document, ["iam:PassRole"], GOVERNANCE_ROLES, passed_to(service))
        assert set(refused.values()) == {"implicitDeny"}, service
    # Twins: a role of a near name, the roles the first document names, a role of the Platform
    # pipeline, and a governance role of another account.
    others = [
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalRelease-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalReleaseApprover",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalApi-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-RegistryApprover-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-Platform-PipelineDeploy",
        "arn:aws:iam::222222222222:role/AgenticAI-PortalReleaseApprover-nonprod",
    ]
    out_of_reach = decisions_per_resource(
        portal_extension_document, [*lifecycle, "iam:PassRole"], others, passed_to("lambda.amazonaws.com")
    )
    assert set(out_of_reach.values()) == {"implicitDeny"}
    # The execution role gains nothing of a pipeline through this document, nor the data of a table.
    pipeline = f"arn:aws:codepipeline:{REGION}:{PLATFORM}:agenticai-workload-ws1-travel-agent"
    approval = decisions_per_resource(
        portal_extension_document,
        ["codepipeline:PutApprovalResult", "codepipeline:GetPipelineState", "codepipeline:StartPipelineExecution"],
        [pipeline, f"{pipeline}/Prod/ProdApproval"],
    )
    assert set(approval.values()) == {"implicitDeny"}
    # It cannot widen a governance role with a boundary change or assume one.
    widened = decisions_per_resource(
        portal_extension_document, ["iam:PutRolePermissionsBoundary", "iam:DeleteRolePermissionsBoundary", "sts:AssumeRole"], GOVERNANCE_ROLES[:1]
    )
    assert set(widened.values()) == {"implicitDeny"}


def test_management_role_changes_only_the_org_stacks_scps(management_document: str) -> None:
    mutations = ["organizations:UpdatePolicy", "organizations:DeletePolicy", "organizations:DetachPolicy"]
    owned = decisions(management_document, mutations, [SCP], context((f"aws:ResourceTag/{STACK_TAG}", "AgenticAI-Management-OrgStack")))
    assert set(owned.values()) == {"allowed"}
    foreign = decisions(management_document, mutations, [SCP], context((f"aws:ResourceTag/{STACK_TAG}", "Some-Other-Stack")))
    assert set(foreign.values()) == {"implicitDeny"}
    assert set(decisions(management_document, mutations, [SCP]).values()) == {"implicitDeny"}
    assert json.loads(management_document)["Version"] == "2012-10-17"
