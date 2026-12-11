"""Contract tests for render-cfn-execution-policy.py."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "pipelines" / "bootstrap" / "render-cfn-execution-policy.py"
REGION = "eu-west-1"
PLATFORM = "111111111111"
WORKSTREAM = "222222222222"
MANAGEMENT = "333333333333"
CONNECTION = "arn:aws:codeconnections:us-west-2:111111111111:connection/example"
OAM_SOURCE_LINK_ACTIONS = {
    "oam:CreateLink",
    "oam:DeleteLink",
    "oam:GetLink",
    "oam:ListLinks",
    "oam:ListTagsForResource",
    "oam:TagResource",
    "oam:UntagResource",
    "oam:UpdateLink",
    "xray:Link",
}


AUDIT = "444444444444"
ORGANIZATION = "o-exampleorg0a"
IAM_MANAGED_POLICY_MAX_CHARS = 6144


def render(role: str, *args: str) -> dict:
    extra = list(args)
    if role == "management" and "--organization-id" not in extra:
        extra += ["--organization-id", ORGANIZATION]
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            role,
            "--account-id",
            {
                "platform": PLATFORM,
                "workstream": WORKSTREAM,
                "management": MANAGEMENT,
                "audit": AUDIT,
                "hub-role-boundary": AUDIT,
            }[role],
            "--region",
            REGION,
            *extra,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def all_actions(policy: dict) -> set[str]:
    return {
        action
        for statement in policy["Statement"]
        for action in (
            statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        )
    }


def by_sid(policy: dict, sid: str) -> dict:
    return next(
        statement for statement in policy["Statement"] if statement["Sid"] == sid
    )


def actions(statement: dict) -> set[str]:
    value = statement["Action"]
    return {value} if isinstance(value, str) else set(value)


def test_platform_policy_scopes_ireland_resources_and_cross_account_roles() -> None:
    policy = render(
        "platform",
        "--target-account-id",
        WORKSTREAM,
        "--target-account-id",
        MANAGEMENT,
        "--connection-arn",
        CONNECTION,
    )

    assert by_sid(policy, "UsePlatformSourceConnection")["Resource"] == CONNECTION
    deployment_roles = by_sid(
        policy, "PassCrossAccountCdkDeploymentRolesToCodePipeline"
    )
    assert set(deployment_roles["Resource"]) == {
        f"arn:aws:iam::{WORKSTREAM}:role/cdk-hnb659fds-deploy-role-{WORKSTREAM}-{REGION}",
        f"arn:aws:iam::{MANAGEMENT}:role/cdk-hnb659fds-deploy-role-{MANAGEMENT}-{REGION}",
    }
    assert deployment_roles["Condition"] == {
        "StringEquals": {"iam:PassedToService": "codepipeline.amazonaws.com"}
    }
    registry = by_sid(policy, "ManageTaggedGaRegistries")
    assert registry["Resource"] == (
        f"arn:aws:agent-registry:{REGION}:{PLATFORM}:registry/*"
    )
    assert "iam:ListEntitiesForPolicy" in actions(
        by_sid(policy, "ManageNamedDeploymentPolicies")
    )
    provision = actions(by_sid(policy, "ProvisionBlueprintResourceFamilies"))
    assert OAM_SOURCE_LINK_ACTIONS <= provision
    assert {"cloudwatch:*", "logs:*"} <= provision
    assert "oam:*" not in provision


def test_workstream_policy_retains_bounded_pass_role_and_delete_read() -> None:
    policy = render("workstream")
    provision = actions(by_sid(policy, "ProvisionWorkstreamResourceFamilies"))
    assert OAM_SOURCE_LINK_ACTIONS <= provision
    assert {"cloudwatch:*", "logs:*"} <= provision
    assert "oam:*" not in provision
    pass_role = by_sid(policy, "PassNamedDeploymentRolesToServices")
    assert pass_role["Condition"]["StringEquals"]["iam:PassedToService"] == [
        "bedrock-agentcore.amazonaws.com",
        "cloudformation.amazonaws.com",
        "ecs-tasks.amazonaws.com",
        "lambda.amazonaws.com",
        "states.amazonaws.com",
    ]
    assert all(
        resource.startswith(f"arn:aws:iam::{WORKSTREAM}:role/")
        for resource in pass_role["Resource"]
    )
    assert "iam:ListEntitiesForPolicy" in actions(
        by_sid(policy, "ManageNamedDeploymentPolicies")
    )


def test_management_policy_scopes_every_regional_arn_to_ireland() -> None:
    policy = render("management")
    assert by_sid(policy, "ReadCdkBootstrapVersion")["Resource"] == (
        f"arn:aws:ssm:{REGION}:{MANAGEMENT}:parameter/cdk-bootstrap/hnb659fds/version"
    )
    assert by_sid(policy, "ProvisionCentralLogStream")["Resource"] == (
        f"arn:aws:kinesis:{REGION}:{MANAGEMENT}:stream/agenticai-central-logs"
    )
    assert by_sid(policy, "ManageLogArchiveAutoDeleteProviderFunction")["Resource"] == (
        f"arn:aws:lambda:{REGION}:{MANAGEMENT}:function:Nonprod-LogArchive-CustomS3AutoDeleteObjects*"
    )
    delete_read = by_sid(policy, "ReadNamedDeploymentPolicyAttachments")
    assert delete_read["Action"] == "iam:ListEntitiesForPolicy"
    assert set(delete_read["Resource"]) == {
        f"arn:aws:iam::{MANAGEMENT}:policy/*AgenticAI*",
        f"arn:aws:iam::{MANAGEMENT}:policy/*agenticai*",
    }


def test_platform_requires_target_accounts_and_own_connection() -> None:
    missing_target = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "platform",
            "--account-id",
            PLATFORM,
            "--region",
            REGION,
            "--connection-arn",
            CONNECTION,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert missing_target.returncode != 0
    assert "requires at least one --target-account-id" in missing_target.stderr

    wrong_connection = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "platform",
            "--account-id",
            PLATFORM,
            "--region",
            REGION,
            "--target-account-id",
            WORKSTREAM,
            "--connection-arn",
            "arn:aws:codeconnections:us-west-2:999999999999:connection/example",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert wrong_connection.returncode != 0
    assert "connection in the Platform account" in wrong_connection.stderr


def test_invalid_account_and_region_fail_closed() -> None:
    for args in (
        ["workstream", "--account-id", "123", "--region", REGION],
        ["workstream", "--account-id", WORKSTREAM, "--region", "ireland"],
    ):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode != 0


def bootstrap_context(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "agenticai/platformNonprodAccountId": PLATFORM,
                "agenticai/platformProdAccountId": "",
                "agenticai/logArchiveAccountId": MANAGEMENT,
                "agenticai/auditAccountId": MANAGEMENT,
                "agenticai/sandboxAccountId": "",
                "agenticai/workloadNonprodAccountId": WORKSTREAM,
                "agenticai/workloadProdAccountId": WORKSTREAM,
            }
        )
    )


def run_bootstrap(tmp_path: Path, **overrides: str) -> subprocess.CompletedProcess[str]:
    context = tmp_path / "context.json"
    bootstrap_context(context)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "cdk-calls.log"
    work_dir = tmp_path / "cdk-work"
    cdk = bin_dir / "cdk"
    cdk.write_text(
        '#!/usr/bin/env bash\nprintf "pwd=%s tmpdir=%s cdkhome=%s args=%s\\n" '
        '"$PWD" "$TMPDIR" "$CDK_HOME" "$*" >> "$CDK_CALLS"\n'
    )
    cdk.chmod(0o755)
    env = {
        "PATH": __import__('os').environ['PATH'],
        "CDK_CLI": str(cdk),
        "CDK_BOOTSTRAP_WORK_DIR": str(work_dir),
        "CDK_CALLS": str(calls),
        "AWS_REGION": REGION,
        "CFN_EXECUTION_POLICY_NAME": "AgenticAICdkExecutionPolicyEuWest1",
    }
    env.update(overrides)
    result = subprocess.run(
        [
            "bash",
            str(ROOT / "pipelines/bootstrap/bootstrap-cross-account.sh"),
            str(context),
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    result.cdk_calls = calls.read_text().splitlines() if calls.exists() else []  # type: ignore[attr-defined]
    return result


def test_bootstrap_resolves_the_local_policy_arn_in_each_account(
    tmp_path: Path,
) -> None:
    result = run_bootstrap(tmp_path)
    assert result.returncode == 0, result.stderr
    calls = result.cdk_calls  # type: ignore[attr-defined]
    assert len(calls) == 3
    work_dir = tmp_path / "cdk-work"
    for account in (PLATFORM, MANAGEMENT, WORKSTREAM):
        call = next(item for item in calls if f"aws://{account}/{REGION}" in item)
        assert f"pwd={work_dir}" in call
        assert f"tmpdir={work_dir}" in call
        assert f"cdkhome={work_dir / 'cdk-home'}" in call
        assert "args=bootstrap " in call
        assert (
            f"arn:aws:iam::{account}:policy/AgenticAICdkExecutionPolicyEuWest1" in call
        )


def test_bootstrap_refuses_a_missing_region(tmp_path: Path) -> None:
    result = run_bootstrap(tmp_path, AWS_REGION="", AWS_DEFAULT_REGION="")
    assert result.returncode != 0
    assert "set AWS_REGION or AWS_DEFAULT_REGION" in result.stderr
    assert result.cdk_calls == []  # type: ignore[attr-defined]


def test_bootstrap_refuses_one_account_arn_for_multiple_accounts(
    tmp_path: Path,
) -> None:
    result = run_bootstrap(
        tmp_path,
        CFN_EXECUTION_POLICY_NAME="",
        CFN_EXECUTION_POLICY_ARN=(
            f"arn:aws:iam::{PLATFORM}:policy/AgenticAICdkExecutionPolicyEuWest1"
        ),
    )
    assert result.returncode != 0
    assert "can bootstrap only one target" in result.stderr
    assert result.cdk_calls == []  # type: ignore[attr-defined]


def test_bootstrap_refuses_application_work_directory(tmp_path: Path) -> None:
    app_dir = tmp_path / "application"
    app_dir.mkdir()
    (app_dir / "cdk.json").write_text('{"app":"must-not-run"}')
    result = run_bootstrap(tmp_path, CDK_BOOTSTRAP_WORK_DIR=str(app_dir))
    assert result.returncode != 0
    assert "must not contain cdk.json" in result.stderr
    assert result.cdk_calls == []  # type: ignore[attr-defined]


def test_audit_policy_pins_omni_hub_roles_and_pass_role_services() -> None:
    policy = render("audit")
    by_sid = {statement["Sid"]: statement for statement in policy["Statement"]}
    manage = by_sid["ReadTagHubRoles"]
    assert all(":role/" in resource for resource in manage["Resource"])
    assert all(f"::{AUDIT}:" in resource for resource in manage["Resource"])
    assert any(resource.endswith("role/CloudWatchOmniOperatorRole") for resource in manage["Resource"])
    # Role names are pinned to the Region: no cross-Region wildcard families.
    assert f"arn:aws:iam::{AUDIT}:role/service-role/AgentCoreEvaluationRole-omni-{REGION}" in manage["Resource"]
    assert f"arn:aws:iam::{AUDIT}:role/AgenticAI-Omni-HubStack-{REGION}-*" in manage["Resource"]
    assert not any(resource.endswith("AgentCoreEvaluationRole-omni-*") or resource.endswith("AgenticAI-Omni-HubStack-*") for resource in manage["Resource"])
    # The organization domain and its access role are the management account's.
    assert not any("CloudWatchOmniDomainAccessRole" in resource for resource in manage["Resource"])
    # The golden-gate runner is managed here but never passed to a service.
    assert any(resource.endswith(f"role/AgenticAIGoldenGateRunner-{REGION}") for resource in manage["Resource"])
    # Only reads and tags are unconditioned; every mutation IAM can condition on a
    # boundary is gated (trust policy and deletion included), and the boundary
    # can never be removed.
    assert set(manage["Action"]) == {
        "iam:GetRole",
        "iam:GetRolePolicy",
        "iam:ListAttachedRolePolicies",
        "iam:ListRolePolicies",
        "iam:TagRole",
        "iam:UntagRole",
    }
    gating = {
        "iam:AttachRolePolicy",
        "iam:CreateRole",
        "iam:DeleteRole",
        "iam:DeleteRolePolicy",
        "iam:DetachRolePolicy",
        "iam:PutRolePolicy",
        "iam:UpdateAssumeRolePolicy",
        "iam:UpdateRole",
        "iam:UpdateRoleDescription",
    }
    # The boundary is set by CreateRole and never granted as a separate step, so
    # the role cannot bound a legacy role itself (and then change it), nor unbound one.
    assert not {"iam:PutRolePermissionsBoundary", "iam:DeleteRolePermissionsBoundary"} & all_actions(policy)
    operator = f"arn:aws:iam::{AUDIT}:role/CloudWatchOmniOperatorRole"
    omni_policies = {
        "arn:aws:iam::aws:policy/CloudWatchOmniSpaceAccessPolicy",
        "arn:aws:iam::aws:policy/CloudWatchOmniModelInferencePolicy",
        "arn:aws:iam::aws:policy/CloudWatchOmniAWSIntegrationPolicy",
    }
    # The operator role: only with the AWS-managed Omni boundary, only the
    # AWS-managed Omni policies attached, and never an inline policy.
    operator_gate = by_sid["BoundedOperatorRole"]
    assert set(operator_gate["Action"]) == gating - {"iam:PutRolePolicy", "iam:DeleteRolePolicy"}
    assert operator_gate["Resource"] == operator
    assert set(operator_gate["Condition"]) == {"StringEquals", "StringEqualsIfExists"}
    assert operator_gate["Condition"]["StringEquals"] == {
        "iam:PermissionsBoundary": "arn:aws:iam::aws:policy/CloudWatchOmniSpaceAccessPolicy"
    }
    assert set(operator_gate["Condition"]["StringEqualsIfExists"]["iam:PolicyARN"]) == omni_policies
    # Every other hub role: only while it carries this Region's blueprint boundary.
    hub_gate = by_sid["BoundedHubRoles"]
    assert set(hub_gate["Action"]) == gating
    assert set(hub_gate["Resource"]) == set(manage["Resource"]) - {operator}
    assert hub_gate["Condition"] == {
        "StringEquals": {"iam:PermissionsBoundary": f"arn:aws:iam::{AUDIT}:policy/AgenticAI-OmniHubRoleBoundary-{REGION}"}
    }
    assert "iam:DeleteRolePermissionsBoundary" not in all_actions(policy)
    for statement in policy["Statement"]:
        if gating & actions(statement) and any(":role/" in resource and "AgenticAI-LogArchive" not in resource for resource in resources(statement)):
            assert statement["Sid"] in {"BoundedOperatorRole", "BoundedHubRoles", "AppSignalsPrereqs"}, statement["Sid"]
        if "iam:PutRolePolicy" in actions(statement):
            assert operator not in resources(statement), statement["Sid"]
    pass_role = by_sid["PassHubRoles"]
    assert pass_role["Action"] == "iam:PassRole"
    assert not any("GoldenGateRunner" in resource for resource in pass_role["Resource"])
    services = set(pass_role["Condition"]["StringEquals"]["iam:PassedToService"])
    assert {"cloudwatch.amazonaws.com", "logs.amazonaws.com", "bedrock-agentcore.amazonaws.com"} <= services
    provision = by_sid["OmniHubUnscoped"]
    assert "cloudwatch:CreateSpace" in provision["Action"]
    assert "xray:UpdateTraceSegmentDestination" in provision["Action"]
    assert provision["Condition"] == {"StringEquals": {"aws:RequestedRegion": REGION}}
    assert "cloudwatch:CreateDomainForOrganization" not in all_actions(policy)
    # Typed actions are pinned: the Region's spaces and dashboards, the
    # organization domain (management account, read only) and the one
    # centralization rule OmniHubStack names.
    space = by_sid["ManageOmniHubSpace"]
    assert {"cloudwatch:GetSpace", "cloudwatch:UpdateSpace", "cloudwatch:DeleteSpace", "cloudwatch:TagResource", "cloudwatch:GetDomainForOrganization"} <= set(space["Action"])
    assert set(space["Resource"]) == {
        f"arn:aws:cloudwatch:{REGION}:{AUDIT}:space/*",
        f"arn:aws:cloudwatch:{REGION}:{AUDIT}:omni-dashboard/*",
        "arn:aws:cloudwatch:*:*:organization-domain/*",
    }
    rule = by_sid["OmniCentralizationRule"]
    assert "observabilityadmin:CreateCentralizationRuleForOrganization" in rule["Action"]
    assert rule["Resource"] == f"arn:aws:observabilityadmin:{REGION}:{AUDIT}:organization-centralization-rule/agenticai-fleet-{REGION}"
    hub_stack = (ROOT / "apps" / "platform-account" / "lib" / "omni-hub-stack.ts").read_text()
    assert "ruleName: `agenticai-fleet-${this.region}`" in hub_stack
    # Never a bare cloudwatch:* or observabilityadmin:* in the hub statement.
    assert "cloudwatch:*" not in provision["Action"]
    assert "observabilityadmin:*" not in provision["Action"]
    assert "ProvisionGovernanceTelemetryStacks" not in by_sid
    assert "organizations:CreatePolicy" not in all_actions(policy)


def test_audit_policy_enumerates_kms_logs_and_oam_for_the_hub_and_the_sink() -> None:
    policy = render("audit")
    granted = all_actions(policy)
    # No service-wide or wildcard action anywhere in the audit document.
    assert not any(action.endswith(":*") or "*" in action for action in granted)

    # Resource-less actions share the hub's unscoped statement; list-handler-only
    # calls CloudFormation never makes during stack operations are absent.
    unscoped = by_sid(policy, "OmniHubUnscoped")
    assert unscoped["Resource"] == "*" and unscoped["Condition"] == {"StringEquals": {"aws:RequestedRegion": REGION}}
    assert "application-signals:StartDiscovery" in unscoped["Action"]
    # Only actions without a resource type live here (Service Authorization Reference).
    assert set(unscoped["Action"]) == {
        "application-signals:StartDiscovery",
        "cloudwatch:CreateSpace",
        "cloudwatch:ListSpaces",
        "cloudwatch:CreateOmniDashboard",
        "observabilityadmin:ListCentralizationRulesForOrganization",
        "xray:GetTraceSegmentDestination",
        "xray:UpdateTraceSegmentDestination",
        "xray:GetIndexingRules",
        "xray:UpdateIndexingRule",
        "logs:PutResourcePolicy",
        "logs:DescribeResourcePolicies",
        "logs:DeleteResourcePolicy",
    }
    assert not any(action.startswith("kms:") for action in unscoped["Action"])
    assert not {"kms:ListKeys", "oam:ListSinks", "oam:CreateSink", "kms:CreateKey"} & set(unscoped["Action"])

    # Keys: the hub stage imports the keys operators deploy (omni-hub-keys), so
    # the document carries no AWS::KMS::Key or AWS::KMS::Alias handler action; it
    # may use a key that carries the ownership tag (the Space handler encrypts on
    # the caller's behalf) and read key metadata, nothing else.
    key_any = f"arn:aws:kms:{REGION}:{AUDIT}:key/*"
    owner = "agenticai:omni-hub"
    assert not {
        "kms:CreateKey",
        "kms:TagResource",
        "kms:UntagResource",
        "kms:PutKeyPolicy",
        "kms:ScheduleKeyDeletion",
        "kms:EnableKey",
        "kms:DisableKey",
        "kms:EnableKeyRotation",
        "kms:DisableKeyRotation",
        "kms:UpdateKeyDescription",
        "kms:CreateAlias",
        "kms:UpdateAlias",
        "kms:DeleteAlias",
        "kms:ListAliases",
        "kms:ListKeys",
        "kms:GetKeyPolicy",
        "kms:Encrypt",
        "kms:CreateGrant",
        "kms:ReEncryptFrom",
        "kms:Sign",
    } & granted
    use = by_sid(policy, "UseOmniHubKeys")
    assert set(use["Action"]) == {"kms:Decrypt", "kms:GenerateDataKey"}
    assert use["Resource"] == key_any
    assert use["Condition"] == {"StringEquals": {f"aws:ResourceTag/{owner}": "true"}}
    metadata = by_sid(policy, "ReadKeyMetadata")
    assert metadata["Action"] == "kms:DescribeKey"
    assert metadata["Resource"] == key_any and "Condition" not in metadata
    for statement in policy["Statement"]:
        if any(action.startswith("kms:") for action in actions(statement)):
            assert statement["Sid"] in {"UseOmniHubKeys", "ReadKeyMetadata"}, statement["Sid"]
    # The tag the policy keys on is the one the keys stack and the hub stack put on what they create.
    assert f'"{owner}"' in (ROOT / "apps" / "platform-account" / "lib" / "omni-hub-stack.ts").read_text()
    assert f'"{owner}"' in (ROOT / "apps" / "platform-account" / "lib" / "omni-hub-keys-stack.ts").read_text()

    # The sink: created (and tagged on create) only in a CloudFormation request
    # for the two AuditStack deployments, everything on an existing sink pinned
    # to those deployments through CloudFormation's reserved tag.
    audit_stacks = {"AgenticAI-Platform-AuditStack", "Nonprod-Audit"}
    create_sink = by_sid(policy, "CreateAuditStackOamSink")
    assert set(create_sink["Action"]) == {"oam:CreateSink", "oam:TagResource"}
    assert create_sink["Resource"] == "*"
    assert set(create_sink["Condition"]["StringEquals"][f"aws:RequestTag/{STACK_TAG}"]) == audit_stacks
    sink = by_sid(policy, "ManageAuditStackOamSink")
    assert sink["Resource"] == f"arn:aws:oam:{REGION}:{AUDIT}:sink/*"
    assert set(sink["Action"]) == {
        "oam:DeleteSink",
        "oam:GetSink",
        "oam:GetSinkPolicy",
        "oam:ListTagsForResource",
        "oam:PutSinkPolicy",
        "oam:TagResource",
        "oam:UntagResource",
    }
    assert set(sink["Condition"]["StringEquals"][f"aws:ResourceTag/{STACK_TAG}"]) == audit_stacks
    for statement in policy["Statement"]:
        if {a for a in actions(statement) if a.startswith("oam:")} - {"oam:ListSinks"}:
            assert statement["Sid"] in {"CreateAuditStackOamSink", "ManageAuditStackOamSink"}, statement["Sid"]
    assert "oam:CreateLink" not in granted
    # Those pins must follow the names the code gives the AuditStack.
    assert '"AgenticAI-Platform-AuditStack"' in (ROOT / "bin" / "agentic-ai-platform.ts").read_text()
    pipeline = (ROOT / "pipelines" / "platform-pipeline-stack.ts").read_text()
    assert re.search(r"""["']Nonprod["']""", pipeline) and re.search(r"""["']Audit["']""", pipeline)

    log_groups = by_sid(policy, "TransactionSearchGroups")
    assert set(log_groups["Action"]) == {"logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutRetentionPolicy"}
    assert set(log_groups["Resource"]) == {
        f"arn:aws:logs:{REGION}:{AUDIT}:log-group:aws/spans:*",
        f"arn:aws:logs:{REGION}:{AUDIT}:log-group:/aws/application-signals/data:*",
    }
    # Never a data-plane log read or a log-group delete.
    assert not {
        "logs:GetLogEvents",
        "logs:FilterLogEvents",
        "logs:StartQuery",
        "logs:Unmask",
        "logs:DeleteLogGroup",
        "logs:DescribeLogGroups",
    } & granted
    prerequisites = by_sid(policy, "AppSignalsPrereqs")
    assert set(prerequisites["Action"]) == {
        "cloudtrail:CreateServiceLinkedChannel",
        "iam:CreateServiceLinkedRole",
        "iam:GetRole",
    }
    assert set(prerequisites["Resource"]) == {
        f"arn:aws:iam::{AUDIT}:role/aws-service-role/application-signals.cloudwatch.amazonaws.com/AWSServiceRoleForCloudWatchApplicationSignals",
        f"arn:aws:cloudtrail:{REGION}:{AUDIT}:channel/aws-service-channel/application-signals/*",
    }
    assert "ManageOmniGoldenGateRunnerRole" not in {s["Sid"] for s in policy["Statement"]}


def test_hub_role_boundary_caps_hub_roles_to_what_they_do_in_this_account() -> None:
    boundary = render("hub-role-boundary")
    sids = {statement["Sid"]: statement for statement in boundary["Statement"]}
    assert set(sids) == {
        "HubLogGroups",
        "HubResourcelessTelemetry",
        "HubEvaluationStartAndList",
        "HubEvaluations",
        "HubJudgeModels",
        "HubCodeEvaluators",
        "HubKeys",
    }
    granted = all_actions(boundary)
    # No service-wide action, nothing that administers the account; the only
    # action wildcard is the GenerateDataKey family the golden-gate runner uses.
    assert not any(action.endswith(":*") for action in granted)
    assert {action for action in granted if "*" in action} == {"kms:GenerateDataKey*"}
    assert not any(action.split(":")[0] in {"iam", "sts", "organizations", "ec2", "s3", "cloudformation"} for action in granted)
    assert not {"kms:PutKeyPolicy", "kms:ScheduleKeyDeletion", "kms:CreateKey", "kms:TagResource", "logs:DeleteLogGroup", "logs:PutResourcePolicy"} & granted
    # Only actions without a resource type use "*"; everything else is pinned to
    # the Audit account (log groups in any Region for the backup-Region copy,
    # foundation models being global, the rest to the Region).
    resourceless = sids["HubResourcelessTelemetry"]
    assert resourceless["Resource"] == "*"
    # Service Authorization Reference: these have no resource type, so a grant
    # pinned to an ARN would silently deny them (StartBatchEvaluation and the
    # field-index policy calls included).
    assert set(resourceless["Action"]) == {
        "cloudwatch:PutMetricData",
        "cloudwatch:PutRecords",
        "logs:DescribeIndexPolicies",
        "logs:DescribeLogGroups",
        "logs:DescribeQueries",
        "logs:PutIndexPolicy",
        "logs:StopQuery",
    }
    # Starting and listing batch evaluations is resource-less as well, but pinned
    # to the hub Region through the request Region.
    start = sids["HubEvaluationStartAndList"]
    assert set(start["Action"]) == {"bedrock-agentcore:StartBatchEvaluation", "bedrock-agentcore:ListBatchEvaluations"}
    assert start["Resource"] == "*"
    assert start["Condition"] == {"StringEquals": {"aws:RequestedRegion": REGION}}
    assert not {"bedrock-agentcore:StartBatchEvaluation", "bedrock-agentcore:ListBatchEvaluations"} & set(sids["HubEvaluations"]["Action"])
    assert not {"logs:PutIndexPolicy", "logs:DescribeIndexPolicies"} & set(sids["HubLogGroups"]["Action"])
    # GetQueryResults and StartQuery take the log group, so they are account-scoped.
    assert {"logs:GetQueryResults", "logs:StartQuery"} <= set(sids["HubLogGroups"]["Action"])
    for sid, statement in sids.items():
        if sid in {"HubResourcelessTelemetry", "HubEvaluationStartAndList"}:
            continue
        for resource in resources(statement):
            assert resource.startswith("arn:aws:"), (sid, resource)
            assert f":{AUDIT}:" in resource or resource == "arn:aws:bedrock:*::foundation-model/*", (sid, resource)
    assert sids["HubLogGroups"]["Resource"] == f"arn:aws:logs:*:{AUDIT}:log-group:*"
    assert set(resources(sids["HubEvaluations"])) == {
        f"arn:aws:bedrock-agentcore:{REGION}:{AUDIT}:dataset/*",
        f"arn:aws:bedrock-agentcore:{REGION}:{AUDIT}:batch-evaluate/*",
    }
    evaluators = sids["HubCodeEvaluators"]
    assert evaluators["Resource"] == f"arn:aws:lambda:{REGION}:{AUDIT}:function:*"
    # Only operator-tagged evaluator functions, never every function in the account.
    assert evaluators["Condition"] == {"StringEquals": {"aws:ResourceTag/agenticai:omni-hub": "true"}}
    keys = sids["HubKeys"]
    assert keys["Resource"] == f"arn:aws:kms:{REGION}:{AUDIT}:key/*"
    assert keys["Condition"] == {"StringEquals": {"aws:ResourceTag/agenticai:omni-hub": "true"}}
    # The ceiling covers what the Dataset integration, evaluation, tag-propagation
    # and golden-gate roles' own policies use.
    assert {
        "logs:IntegrateWithDataset",
        "logs:PutIndexPolicy",
        "logs:StartQuery",
        "logs:TagResource",
        "cloudwatch:PutRecords",
        "bedrock-agentcore:StartBatchEvaluation",
        "bedrock:InvokeModel",
        "lambda:InvokeFunction",
        "kms:Decrypt",
    } <= granted


def test_hub_role_boundary_is_rendered_and_gated_per_hub_region() -> None:
    """A second hub Region gets its own boundary policy, matched by its own audit document.

    IAM policy names are account-wide and the boundary pins Regional resources,
    so one shared `AgenticAI-OmniHubRoleBoundary` would deny the second
    Region's evaluations, evaluator functions and keys. Each Region's name
    carries the Region, and the audit document for that Region gates on it.
    """
    regions = ("eu-west-1", "us-east-1")
    names = {}
    for region in regions:
        boundary = subprocess.run(
            [sys.executable, str(SCRIPT), "hub-role-boundary", "--account-id", AUDIT, "--region", region],
            cwd=ROOT, check=True, capture_output=True, text=True,
        ).stdout
        audit = json.loads(
            subprocess.run(
                [sys.executable, str(SCRIPT), "audit", "--account-id", AUDIT, "--region", region],
                cwd=ROOT, check=True, capture_output=True, text=True,
            ).stdout
        )
        gate = by_sid(audit, "BoundedHubRoles")
        names[region] = gate["Condition"]["StringEquals"]["iam:PermissionsBoundary"]
        assert names[region] == f"arn:aws:iam::{AUDIT}:policy/AgenticAI-OmniHubRoleBoundary-{region}"
        # The Regional statements of the boundary name only that Region.
        sids = {statement["Sid"]: statement for statement in json.loads(boundary)["Statement"]}
        for sid in ("HubEvaluations", "HubCodeEvaluators", "HubKeys"):
            for resource in resources(sids[sid]):
                assert f":{region}:" in resource, (region, sid, resource)
        assert f"arn:aws:bedrock:{region}:{AUDIT}:inference-profile/*" in resources(sids["HubJudgeModels"])
    assert names["eu-west-1"] != names["us-east-1"]
    readme = (ROOT / "README.md").read_text()
    assert "AgenticAI-OmniHubRoleBoundary-<REGION>" in readme and "once per hub Region" in readme


def test_simulator_helper_keeps_one_decision_per_action_and_resource() -> None:
    """IAM nests per-resource decisions under each action; the helper must not collapse them."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_render_cfn_execution_policy_simulation import flatten_decisions

    alias = "arn:aws:kms:eu-west-1:444444444444:alias/agenticai/omni-space-eu-west-1"
    key = "arn:aws:kms:eu-west-1:444444444444:key/11111111-2222-3333-4444-555555555555"
    response = [
        {
            # Several resources: the top level is an ARN template with the aggregate.
            "EvalActionName": "kms:CreateAlias",
            "EvalResourceName": "arn:aws:kms:${Region}:${Account}:${ResourceType}/${Id}",
            "EvalDecision": "implicitDeny",
            "ResourceSpecificResults": [
                {"EvalResourceName": alias, "EvalResourceDecision": "allowed"},
                {"EvalResourceName": key, "EvalResourceDecision": "implicitDeny"},
            ],
        },
        {
            # One resource: the top level is that resource's decision.
            "EvalActionName": "kms:Decrypt",
            "EvalResourceName": key,
            "EvalDecision": "allowed",
            "ResourceSpecificResults": [],
        },
    ]
    assert flatten_decisions(response) == {
        ("kms:CreateAlias", alias): "allowed",
        ("kms:CreateAlias", key): "implicitDeny",
        ("kms:Decrypt", key): "allowed",
    }


def test_audit_policy_grants_no_key_creation_or_change_so_operators_own_the_hub_keys() -> None:
    """The hub's keys come from the operator-deployed `omni-hub-keys` stage.

    Tagging a key at creation would need kms:TagResource on every key of the
    account and Region (KMS, "Controlling access to tags"), which would let the
    role bring any existing key under hub management; so the document carries
    no key creation or change at all, and the README routes operators through
    the keys stage and the one-time tagging of a hub deployed before the tag.
    """
    policy = render("audit")
    kms_actions = {action for action in all_actions(policy) if action.startswith("kms:")}
    assert kms_actions == {"kms:Decrypt", "kms:GenerateDataKey", "kms:DescribeKey"}
    for statement in policy["Statement"]:
        if {"kms:Decrypt", "kms:GenerateDataKey"} & actions(statement):
            assert statement["Condition"] == {"StringEquals": {"aws:ResourceTag/agenticai:omni-hub": "true"}}
    readme = (ROOT / "README.md").read_text()
    assert "stage=omni-hub-keys" in readme
    assert "agenticai/omniHubKeyArns" in readme
    assert "TagKey=agenticai:omni-hub,TagValue=true" in readme
    bin_source = (ROOT / "bin" / "agentic-ai-platform.ts").read_text()
    assert '"omni-hub-keys"' in bin_source and "agenticai/omniHubKeyArns" in bin_source


ORG_STACK = "AgenticAI-Management-OrgStack"
STACK_TAG = "aws:cloudformation:stack-name"
ORGANIZATIONS_MUTATIONS = {
    "organizations:UpdateOrganizationalUnit",
    "organizations:DeleteOrganizationalUnit",
    "organizations:UpdatePolicy",
    "organizations:DeletePolicy",
    "organizations:AttachPolicy",
    "organizations:DetachPolicy",
    "organizations:TagResource",
    "organizations:UntagResource",
}


def resources(statement: dict) -> list[str]:
    value = statement["Resource"]
    return value if isinstance(value, list) else [value]


def test_management_policy_pins_organizations_changes_to_the_org_stack() -> None:
    policy = render("management")
    root = f"arn:aws:organizations::{MANAGEMENT}:root/{ORGANIZATION}/*"
    ou = f"arn:aws:organizations::{MANAGEMENT}:ou/{ORGANIZATION}/*"
    scp = f"arn:aws:organizations::{MANAGEMENT}:policy/{ORGANIZATION}/service_control_policy/*"

    # Creating an OU (under the root) or an SCP is allowed only inside the
    # OrgStack: CloudFormation sends its reserved stack-name tag in every
    # Create request, and a tagged create also authorizes TagResource.
    create = by_sid(policy, "CreateOuAndScpForStack")
    assert set(create["Action"]) == {
        "organizations:CreateOrganizationalUnit",
        "organizations:CreatePolicy",
        "organizations:TagResource",
    }
    assert set(create["Resource"]) == {root, ou, scp}
    assert create["Condition"] == {"StringEquals": {f"aws:RequestTag/{STACK_TAG}": ORG_STACK}}

    # Every change to an existing OU or SCP requires the resource to carry the
    # same tag, which only CloudFormation can apply (aws: prefix).
    mutate = by_sid(policy, "ChangeStackOwnedOuAndScp")
    assert set(mutate["Action"]) == ORGANIZATIONS_MUTATIONS
    assert set(mutate["Resource"]) == {ou, scp}
    assert mutate["Condition"] == {"StringEquals": {f"aws:ResourceTag/{STACK_TAG}": ORG_STACK}}
    destructive = ORGANIZATIONS_MUTATIONS - {"organizations:TagResource"}
    stack_conditions = (
        {"StringEquals": {f"aws:RequestTag/{STACK_TAG}": ORG_STACK}},
        {"StringEquals": {f"aws:ResourceTag/{STACK_TAG}": ORG_STACK}},
    )
    for statement in policy["Statement"]:
        if destructive & actions(statement):
            assert statement["Sid"] == "ChangeStackOwnedOuAndScp"
        if "organizations:TagResource" in actions(statement):
            assert statement.get("Condition") in stack_conditions, statement["Sid"]

    read = by_sid(policy, "ReadOuAndScp")
    assert "Condition" not in read
    assert set(read["Resource"]) == {ou, scp}
    assert set(read["Action"]) == {
        "organizations:DescribeOrganizationalUnit",
        "organizations:DescribePolicy",
        "organizations:ListParents",
        "organizations:ListTagsForResource",
        "organizations:ListTargetsForPolicy",
    }
    unscoped = by_sid(policy, "ReadOrganization")
    assert unscoped["Resource"] == "*"
    assert set(unscoped["Action"]) == {
        "organizations:DescribeOrganization",
        "organizations:ListOrganizationalUnitsForParent",
        "organizations:ListPolicies",
        "organizations:ListRoots",
    }

    granted = all_actions(policy)
    assert "organizations:*" not in granted
    # Creating or deleting the Organization, account membership
    # (invite/move/remove/close) and account ARNs are never part of the stage.
    assert not {
        "organizations:CreateOrganization",
        "organizations:DeleteOrganization",
        "organizations:MoveAccount",
        "organizations:InviteAccountToOrganization",
        "organizations:RemoveAccountFromOrganization",
        "organizations:CloseAccount",
        "iam:CreateServiceLinkedRole",
    } & granted
    assert not any(":account/" in r for s in policy["Statement"] for r in resources(s))


def test_management_log_archive_roles_share_one_lifecycle_statement() -> None:
    policy = render("management")
    roles = by_sid(policy, "ManageLogArchiveRoles")
    assert set(roles["Resource"]) == {
        f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-LogArchive-CWLDestinationRole",
        f"arn:aws:iam::{MANAGEMENT}:role/Nonprod-LogArchive-CustomS3AutoDeleteObjects*",
    }
    assert "iam:PutRolePermissionsBoundary" not in roles["Action"]
    assert "iam:PassRole" not in roles["Action"]
    assert {"iam:CreateRole", "iam:DeleteRole", "iam:AttachRolePolicy", "iam:PutRolePolicy"} <= set(roles["Action"])
    # Each role is still passable to exactly one service.
    assert by_sid(policy, "PassLogArchiveDestinationRoleToCloudWatchLogs")["Condition"] == {
        "StringEquals": {"iam:PassedToService": "logs.amazonaws.com"}
    }
    assert by_sid(policy, "PassLogArchiveAutoDeleteProviderRoleToLambda")["Condition"] == {
        "StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}
    }


def test_management_stack_name_defaults_to_the_org_stack_and_is_validated() -> None:
    # The default must be the stack id bin/agentic-ai-platform.ts gives the stage.
    bin_source = (ROOT / "bin" / "agentic-ai-platform.ts").read_text()
    assert f'"{ORG_STACK}"' in bin_source
    custom = render("management", "--stack-name", "Custom-OrgStack")
    create = by_sid(custom, "CreateOuAndScpForStack")
    mutate = by_sid(custom, "ChangeStackOwnedOuAndScp")
    assert create["Condition"]["StringEquals"][f"aws:RequestTag/{STACK_TAG}"] == "Custom-OrgStack"
    assert mutate["Condition"]["StringEquals"][f"aws:ResourceTag/{STACK_TAG}"] == "Custom-OrgStack"
    assert ORG_STACK not in json.dumps(custom)
    malformed = subprocess.run(
        [
            sys.executable, str(SCRIPT), "management", "--account-id", MANAGEMENT, "--region", REGION,
            "--organization-id", ORGANIZATION, "--stack-name", "not a stack name",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert malformed.returncode != 0
    assert "--stack-name must be a CloudFormation stack name" in malformed.stderr
    without_org = subprocess.run(
        [sys.executable, str(SCRIPT), "management", "--account-id", MANAGEMENT, "--region", REGION, "--stack-name", ORG_STACK],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert without_org.returncode != 0
    assert "--stack-name needs --organization-id" in without_org.stderr
    rejected = subprocess.run(
        [sys.executable, str(SCRIPT), "audit", "--account-id", AUDIT, "--region", REGION, "--stack-name", ORG_STACK],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert rejected.returncode != 0
    assert "apply only to the management policy" in rejected.stderr


def test_management_policy_keeps_the_omni_domain_and_leaves_the_hub_to_audit() -> None:
    policy = render("management")
    domain = by_sid(policy, "ProvisionOmniOrganizationDomain")
    assert "cloudwatch:CreateDomainForOrganization" in domain["Action"]
    assert "cloudwatch:CreateDomainAccessGrantForOrganization" in domain["Action"]
    assert "cloudwatch:CreateSpace" not in domain["Action"]
    role = by_sid(policy, "ManageOmniDomainAccessRole")
    assert role["Resource"] == f"arn:aws:iam::{MANAGEMENT}:role/CloudWatchOmniDomainAccessRole"
    pass_role = by_sid(policy, "PassOmniDomainAccessRoleToCloudWatch")
    assert pass_role["Condition"]["StringEquals"]["iam:PassedToService"] == "cloudwatch.amazonaws.com"
    granted = all_actions(policy)
    assert "cloudwatch:CreateSpace" not in granted
    assert "observabilityadmin:CreateCentralizationRuleForOrganization" not in granted
    assert "xray:UpdateTraceSegmentDestination" not in granted


def test_management_without_organization_id_renders_domain_and_log_archive_only() -> None:
    # The pre-existing invocation still renders and says on stderr that it
    # carries no Organizations grant (stdout stays pure JSON).
    previous = subprocess.run(
        [sys.executable, str(SCRIPT), "management", "--account-id", MANAGEMENT, "--region", REGION],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert previous.returncode == 0
    policy = json.loads(previous.stdout)
    assert not any(action.startswith("organizations:") for action in all_actions(policy))
    assert {s["Sid"] for s in policy["Statement"]} >= {"ProvisionOmniOrganizationDomain", "ManageLogArchiveRoles"}
    assert "cannot deploy the OrgStack" in previous.stderr
    pinned = render("management")
    assert {s["Sid"] for s in pinned["Statement"]} - {s["Sid"] for s in policy["Statement"]} == {
        "CreateOuAndScpForStack",
        "ChangeStackOwnedOuAndScp",
        "ReadOuAndScp",
        "ReadOrganization",
    }
    # What the management document no longer carries, in either form: the Omni
    # hub (space, hub roles, centralization rule, Transaction Search) moved to
    # the audit document, so the Audit account bootstraps from `audit`.
    hub_actions = {
        "cloudwatch:CreateSpace",
        "observabilityadmin:CreateCentralizationRuleForOrganization",
        "xray:UpdateTraceSegmentDestination",
    }
    for document in (policy, pinned):
        assert not hub_actions & all_actions(document)
        assert "ManageOmniHubRoles" not in {s["Sid"] for s in document["Statement"]}
    assert hub_actions <= all_actions(render("audit"))
    malformed = subprocess.run(
        [sys.executable, str(SCRIPT), "management", "--account-id", MANAGEMENT, "--region", REGION, "--organization-id", "org-123"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert malformed.returncode != 0
    assert "must look like o-" in malformed.stderr
    rejected = subprocess.run(
        [sys.executable, str(SCRIPT), "workstream", "--account-id", WORKSTREAM, "--region", REGION, "--organization-id", ORGANIZATION],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert rejected.returncode != 0
    assert "apply only to the management policy" in rejected.stderr


# --- SCPs the OrgStack attaches directly to accounts (the tenant-tag guard) ----

SHARED = "222222222222"
OTHER_SHARED = "555555555555"
ATTACH_TO_ACCOUNTS = "AttachStackScpsToAccounts"


def _management(*args: str) -> subprocess.CompletedProcess[str]:
    """The management document with the organization id, as a finished process (it may be refused)."""
    return subprocess.run(
        [
            sys.executable, str(SCRIPT), "management", "--account-id", MANAGEMENT, "--region", REGION,
            "--organization-id", ORGANIZATION, *args,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def _account_arn(account: str) -> str:
    return f"arn:aws:organizations::{MANAGEMENT}:account/{ORGANIZATION}/{account}"


def test_management_policy_attaches_stack_scps_to_exactly_the_named_accounts() -> None:
    plain = render("management")
    # Given twice and out of order: each account once, in order.
    named = render(
        "management", "--scp-account-id", OTHER_SHARED, "--scp-account-id", SHARED, "--scp-account-id", OTHER_SHARED
    )
    statement = by_sid(named, ATTACH_TO_ACCOUNTS)
    assert statement == {
        "Sid": ATTACH_TO_ACCOUNTS,
        "Effect": "Allow",
        "Action": ["organizations:AttachPolicy", "organizations:DetachPolicy"],
        "Resource": [_account_arn(SHARED), _account_arn(OTHER_SHARED)],
    }
    # Exact accounts of this organization: no pattern, and no account that was not named.
    assert not any("*" in resource for resource in statement["Resource"])
    assert _account_arn(PLATFORM) not in statement["Resource"]
    # The policy side is untouched: the role still attaches and detaches only an SCP that
    # carries the OrgStack's tag, so the account statement opens no other policy to it.
    mutate = by_sid(named, "ChangeStackOwnedOuAndScp")
    assert mutate == by_sid(plain, "ChangeStackOwnedOuAndScp")
    assert mutate["Condition"] == {"StringEquals": {f"aws:ResourceTag/{STACK_TAG}": ORG_STACK}}
    assert not any(":account/" in resource for resource in resources(mutate))
    # Nothing else in the document changed.
    assert [s for s in named["Statement"] if s["Sid"] != ATTACH_TO_ACCOUNTS] == plain["Statement"]
    # The account statement holds the two actions and none that changes, deletes or tags.
    destructive = ORGANIZATIONS_MUTATIONS - {"organizations:TagResource"}
    for document_statement in named["Statement"]:
        if destructive & actions(document_statement):
            assert document_statement["Sid"] in {"ChangeStackOwnedOuAndScp", ATTACH_TO_ACCOUNTS}
    assert actions(statement) == {"organizations:AttachPolicy", "organizations:DetachPolicy"}
    # An account ARN appears in that statement and nowhere else.
    for document_statement in named["Statement"]:
        if document_statement["Sid"] != ATTACH_TO_ACCOUNTS:
            assert not any(":account/" in resource for resource in resources(document_statement))


def test_management_policy_names_no_account_unless_the_operator_names_one() -> None:
    plain = render("management")
    assert ATTACH_TO_ACCOUNTS not in {statement["Sid"] for statement in plain["Statement"]}
    assert not any(":account/" in r for s in plain["Statement"] for r in resources(s))
    # The option follows the stack name like the rest of the Organizations statements.
    custom = render("management", "--stack-name", "Custom-OrgStack", "--scp-account-id", SHARED)
    assert by_sid(custom, ATTACH_TO_ACCOUNTS)["Resource"] == [_account_arn(SHARED)]
    assert by_sid(custom, "ChangeStackOwnedOuAndScp")["Condition"] == {
        "StringEquals": {f"aws:ResourceTag/{STACK_TAG}": "Custom-OrgStack"}
    }
    # The context value and the option are named together where an operator reads them.
    bin_source = (ROOT / "bin" / "agentic-ai-platform.ts").read_text()
    assert '"agenticai/tenantTagGuardAccountIds"' in bin_source
    assert "--scp-account-id" in bin_source
    assert "agenticai/tenantTagGuardAccountIds" in SCRIPT.read_text()


def test_scp_account_option_is_refused_where_it_cannot_apply() -> None:
    assert _management("--scp-account-id", SHARED).returncode == 0
    for malformed in ("22222222222", "2222222222222", "o-exampleorg0a", "ou-ab12-cdefghij", "2222-2222-2222", ""):
        refused = _management("--scp-account-id", malformed)
        assert refused.returncode != 0, malformed
        assert "every --scp-account-id must be a 12-digit AWS account id" in refused.stderr
        assert refused.stdout == ""
    # An SCP does not bind the management account, so naming it would only look like protection.
    own = _management("--scp-account-id", MANAGEMENT)
    assert own.returncode != 0
    assert "does not bind the management account" in own.stderr
    assert _management("--scp-account-id", SHARED, "--scp-account-id", MANAGEMENT).returncode != 0
    # Without the organization there is no account ARN to write.
    without_org = subprocess.run(
        [sys.executable, str(SCRIPT), "management", "--account-id", MANAGEMENT, "--region", REGION, "--scp-account-id", SHARED],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert without_org.returncode != 0
    assert "--scp-account-id needs --organization-id" in without_org.stderr
    # No other document attaches a policy to an account.
    for role, account in (("audit", AUDIT), ("workstream", WORKSTREAM), ("portal", PLATFORM), ("portal-cell", WORKSTREAM)):
        rejected = subprocess.run(
            [sys.executable, str(SCRIPT), role, "--account-id", account, "--region", REGION, "--scp-account-id", SHARED],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert rejected.returncode != 0, role
        assert "--scp-account-id applies only to the management policy" in rejected.stderr
        accepted = subprocess.run(
            [sys.executable, str(SCRIPT), role, "--account-id", account, "--region", REGION],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert accepted.returncode == 0, role


def test_every_account_of_the_organization_is_an_explicit_choice() -> None:
    every = _management("--scp-account-id", "*")
    assert every.returncode == 0
    statement = by_sid(json.loads(every.stdout), ATTACH_TO_ACCOUNTS)
    # One pattern, pinned to the management account and the organization.
    assert statement["Resource"] == [f"arn:aws:organizations::{MANAGEMENT}:account/{ORGANIZATION}/*"]
    assert actions(statement) == {"organizations:AttachPolicy", "organizations:DetachPolicy"}
    assert "every account of the organization" in every.stderr
    # It is not a way to add accounts to a list, and it is never what a named account gives.
    mixed = _management("--scp-account-id", "*", "--scp-account-id", SHARED)
    assert mixed.returncode != 0
    assert "do not combine it with account ids" in mixed.stderr
    named = _management("--scp-account-id", SHARED)
    assert named.returncode == 0 and named.stderr == ""
    assert "*" not in "".join(by_sid(json.loads(named.stdout), ATTACH_TO_ACCOUNTS)["Resource"])


def test_named_accounts_fit_the_management_policy_up_to_three() -> None:
    members = ["111111111111", SHARED, "444444444444", OTHER_SHARED]

    def options(count: int) -> list[str]:
        return [item for member in members[:count] for item in ("--scp-account-id", member)]

    for count in (1, 2, 3):
        rendered = _management(*options(count))
        assert rendered.returncode == 0, count
        size = len(json.dumps(json.loads(rendered.stdout), separators=(",", ":"), sort_keys=True))
        assert size <= IAM_MANAGED_POLICY_MAX_CHARS, f"{count} accounts: {size} characters"
    # A fourth no longer fits one managed policy: refused, with the way out named.
    refused = _management(*options(4))
    assert refused.returncode != 0
    assert refused.stdout == ""
    assert re.search(r"rendered policy is [0-9]{4,} characters", refused.stderr)
    assert "--scp-account-id '*'" in refused.stderr
    every = _management("--scp-account-id", "*")
    assert every.returncode == 0
    assert len(json.dumps(json.loads(every.stdout), separators=(",", ":"), sort_keys=True)) <= IAM_MANAGED_POLICY_MAX_CHARS


def load_renderer():
    spec = importlib.util.spec_from_file_location("render_cfn_execution_policy", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_oversized_policy_is_refused_before_it_reaches_iam(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    renderer = load_renderer()
    argv = [
        "render-cfn-execution-policy.py", "platform", "--account-id", PLATFORM, "--region", REGION,
        "--target-account-id", WORKSTREAM, "--connection-arn", CONNECTION,
    ]
    monkeypatch.setattr(sys, "argv", argv)
    # Shrink the limit below the platform document: the renderer must exit
    # non-zero, name the measured size and the limit, and print no document.
    monkeypatch.setattr(renderer, "IAM_MANAGED_POLICY_MAX_CHARS", 1024)
    with pytest.raises(SystemExit) as refused:
        renderer.main()
    assert refused.value.code not in (0, None)
    message = str(refused.value.code)
    assert re.search(r"rendered policy is [0-9]{4,} characters", message)
    assert "allow 1024" in message
    assert capsys.readouterr().out == ""
    # The real limit lets the same invocation through.
    monkeypatch.setattr(renderer, "IAM_MANAGED_POLICY_MAX_CHARS", IAM_MANAGED_POLICY_MAX_CHARS)
    renderer.main()
    assert json.loads(capsys.readouterr().out)["Version"] == "2012-10-17"


def test_every_rendered_policy_fits_one_iam_managed_policy() -> None:
    for role, policy in (
        ("workstream", render("workstream")),
        ("management", render("management")),
        ("management --stack-name", render("management", "--stack-name", "A" * 128)),
        ("audit", render("audit")),
        ("hub-role-boundary", render("hub-role-boundary")),
        ("platform", render("platform", "--target-account-id", WORKSTREAM, "--connection-arn", CONNECTION)),
    ):
        # IAM counts the document without whitespace; the console-created CDK
        # execution policy is a single managed policy.
        size = len(json.dumps(policy, separators=(",", ":"), sort_keys=True))
        assert size <= IAM_MANAGED_POLICY_MAX_CHARS, f"{role} policy is {size} characters"


def test_workstream_and_platform_policies_grant_transaction_search_opt_in() -> None:
    for role, policy in (
        ("workstream", render("workstream")),
        ("platform", render("platform", "--target-account-id", WORKSTREAM, "--connection-arn", CONNECTION)),
    ):
        actions = {
            action
            for statement in policy["Statement"]
            for action in (statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]])
        }
        assert "xray:UpdateTraceSegmentDestination" in actions, role
        assert "xray:GetTraceSegmentDestination" in actions, role


# --- Agent Factory Portal documents -------------------------------------------


def _render_plain(role: str, account: str = PLATFORM) -> dict:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), role, "--account-id", account, "--region", REGION],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def _by_sid(policy: dict) -> dict[str, dict]:
    return {statement["Sid"]: statement for statement in policy["Statement"]}


def test_portal_policy_is_scoped_to_portal_stacks_roles_and_regions() -> None:
    policy = _render_plain("portal")
    statements = _by_sid(policy)

    assert statements["ManagePortalRoles"]["Resource"] == [
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-AgentFactoryPor*",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalApi-*",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-RegistryRegistrar-*",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-RegistryApprover-*",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalContainment-*",
    ]
    table = statements["PortalAuditTable"]
    assert table["Resource"] == (
        f"arn:aws:dynamodb:{REGION}:{PLATFORM}:table/AgenticAI-AgentFactoryPor*"
    )
    assert not any(
        action.split(":")[1] in {"PutItem", "UpdateItem", "DeleteItem", "Query", "Scan", "GetItem"}
        for action in table["Action"]
    ), "the execution role manages the table, never its data"
    assert statements["ManagePortalPolicies"]["Resource"] == (
        f"arn:aws:iam::{PLATFORM}:policy/AgenticAI-AgentFactoryPor*"
    )
    passed = statements["PassPortalRolesToLambda"]
    assert passed["Condition"] == {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}}
    assert passed["Resource"] == statements["ManagePortalRoles"]["Resource"]

    regional = statements["PortalRegionalServices"]
    assert regional["Condition"] == {
        "StringEquals": {"aws:RequestedRegion": [REGION, "us-east-1"]}
    }
    assert "iam:*" not in json.dumps(policy)
    assert all(
        not action.startswith(("organizations:", "bedrock-agentcore:", "agent-registry:", "codepipeline:"))
        for statement in policy["Statement"]
        for action in (
            statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        )
    ), "the portal execution role must not be able to change the platform or a cell"


def test_portal_policy_grants_no_key_creation_tagging_or_change() -> None:
    policy = _render_plain("portal")
    kms = sorted(
        action
        for statement in policy["Statement"]
        for action in (
            statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        )
        if action.startswith("kms:")
    )
    assert kms == ["kms:DescribeKey"]


def test_portal_policy_manages_the_sweep_queue_without_touching_its_messages() -> None:
    statements = _by_sid(_render_plain("portal"))
    sweep = statements["PortalSweepQueuesAndAlarm"]
    assert sweep["Resource"] == [
        f"arn:aws:sqs:{REGION}:{PLATFORM}:AgenticAI-AgentFactoryPor*",
        f"arn:aws:cloudwatch:{REGION}:{PLATFORM}:alarm:AgenticAI-AgentFactoryPor*",
    ]
    assert not any(
        action.split(":")[1] in {"SendMessage", "ReceiveMessage", "DeleteMessage", "PurgeQueue"}
        for action in sweep["Action"]
    ), "the execution role manages the queue, never its messages"
    mapping = statements["PortalSweeperEventSource"]
    assert mapping["Resource"] == "*"
    assert mapping["Condition"] == {
        "ArnLike": {
            "lambda:FunctionArn": f"arn:aws:lambda:{REGION}:{PLATFORM}:function:AgenticAI-AgentFactoryPor*"
        }
    }
    assert sorted(mapping["Action"]) == [
        "lambda:CreateEventSourceMapping",
        "lambda:DeleteEventSourceMapping",
        "lambda:UpdateEventSourceMapping",
    ]
    # Tags of a mapping, and nothing else of Lambda, on every mapping: found by deploying, where
    # CloudFormation's tagging of the new mapping was refused.
    tags = statements["PortalSweeperEventSourceTags"]
    assert tags["Resource"] == f"arn:aws:lambda:{REGION}:{PLATFORM}:event-source-mapping:*"
    assert sorted(tags["Action"]) == ["lambda:ListTags", "lambda:TagResource", "lambda:UntagResource"]
    # Also found by deploying, twice: on a delete CloudFormation reads the mapping back, and for
    # a mapping that is gone Lambda authorizes that read against "*". Scoped to the function, or
    # to the mapping ARN pattern, the read was refused and the stack ended in DELETE_FAILED.
    read = statements["ReadEventSourceMappings"]
    assert read["Action"] == "lambda:GetEventSourceMapping"
    assert read["Resource"] == "*" and "Condition" not in read


def test_portal_cell_policy_manages_only_the_fleet_reader_role() -> None:
    policy = _render_plain("portal-cell", WORKSTREAM)
    statements = _by_sid(policy)
    assert set(statements) == {
        "ManagePortalRoles",
        "ManagePortalPolicies",
        "ReadBootstrapVersion",
        "ReadIamMetadata",
    }
    assert statements["ReadBootstrapVersion"]["Resource"] == [
        f"arn:aws:ssm:{REGION}:{WORKSTREAM}:parameter/cdk-bootstrap/*/version"
    ]
    assert statements["ManagePortalRoles"]["Resource"] == [
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalFleetReader-*",
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalContainmentTarget-*",
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-ExternalInventoryReader-*",
        # Opt-in per account: the role the portal's cost collector assumes.
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalCostReader-*",
    ]
    actions = {
        action
        for statement in policy["Statement"]
        for action in (
            statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]]
        )
    }
    assert all(action.startswith(("iam:", "ssm:Get")) for action in actions)
    assert "iam:PassRole" not in actions


def test_portal_cell_policy_covers_the_reads_a_cell_adds_to_its_reader_as_it_is() -> None:
    # A cell can add two sets of reads to its fleet reader (posture, data access). Each is one
    # more managed policy on the reader role, so the document needs no statement for them.
    policy = _render_plain("portal-cell", WORKSTREAM)
    statements = _by_sid(policy)
    assert {
        "iam:CreatePolicy",
        "iam:CreatePolicyVersion",
        "iam:DeletePolicy",
        "iam:DeletePolicyVersion",
        "iam:GetPolicy",
        "iam:ListPolicyVersions",
    } <= set(statements["ManagePortalPolicies"]["Action"])
    assert {"iam:AttachRolePolicy", "iam:DetachRolePolicy"} <= set(statements["ManagePortalRoles"]["Action"])
    reader_roles = statements["ManagePortalRoles"]["Resource"][0]
    assert reader_roles == f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalFleetReader-*"

    # CloudFormation names a managed policy that has no name of its own after the stack, then
    # the logical id, then a suffix. The pattern is the beginning of the stack's name.
    pattern = statements["ManagePortalPolicies"]["Resource"]
    assert pattern == f"arn:aws:iam::{WORKSTREAM}:policy/AgenticAI-AgentFactoryPor*"
    prefix = pattern.removesuffix("*")
    naming = (ROOT / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text()
    assert "return `AgenticAI-AgentFactoryPortal-FleetReader-${environment}`;" in naming
    reader = (ROOT / "packages" / "agent-factory-portal" / "src" / "portal-fleet-reader-role-construct.ts").read_text()
    for construct in ("ReadOnly", "PostureReadOnly", "DataAccessReadOnly"):
        assert f'new ManagedPolicy(this, "{construct}", {{' in reader
        for environment in ("nonprod", "prod"):
            generated = f"AgenticAI-AgentFactoryPortal-FleetReader-{environment}-FleetReader{construct}0A1B2C3D-1A2B3C4D5E6F7"
            assert f"arn:aws:iam::{WORKSTREAM}:policy/{generated}".startswith(prefix)
    # None of the three is given a name, which is what keeps them under the pattern.
    assert "managedPolicyName" not in reader
    # Twins: a policy with a name of its own, and the same generated name in another account.
    for other in (
        f"arn:aws:iam::{WORKSTREAM}:policy/PostureReadOnly",
        f"arn:aws:iam::{WORKSTREAM}:policy/AgenticAI-PortalPostureReadOnly-nonprod",
        f"arn:aws:iam::{PLATFORM}:policy/AgenticAI-AgentFactoryPortal-FleetReader-nonprod-FleetReaderPostureReadOnly0A1B2C3D-1A2B3C4D5E6F7",
    ):
        assert not other.startswith(prefix)
    # The role manages IAM for the reader. It holds nothing of the services the reader reads.
    assert all(action.startswith(("iam:", "ssm:Get")) for action in all_actions(policy))
    assert "iam:PassRole" not in all_actions(policy)


def test_portal_extension_policy_scopes_secrets_schedules_registry_ttl_and_governance_roles() -> None:
    policy = _render_plain("portal-extension")
    statements = _by_sid(policy)
    assert list(statements) == [
        "PortalOriginSecrets",
        "GenerateOriginSecret",
        "PortalSchedule",
        "ExpireRegistryDescriptors",
        "PortalScheduleTargets",
        "ManagePortalGovernanceRoles",
        "PassPortalGovernanceRolesToLambda",
    ]
    assert statements["ExpireRegistryDescriptors"] == {
        "Sid": "ExpireRegistryDescriptors",
        "Effect": "Allow",
        "Action": "dynamodb:UpdateTimeToLive",
        "Resource": [
            f"arn:aws:dynamodb:{REGION}:{PLATFORM}:table/AgenticAI-AgentFactoryPortal-{environment}-RegistryCacheDescriptors"
            for environment in ("nonprod", "prod")
        ],
    }

    secrets = statements["PortalOriginSecrets"]
    assert secrets["Effect"] == "Allow" and "Condition" not in secrets
    # One name prefix in the portal's Region and account: the secrets the portal stack names.
    assert secrets["Resource"] == f"arn:aws:secretsmanager:{REGION}:{PLATFORM}:secret:agenticai-portal-*"
    assert sorted(secrets["Action"]) == [
        "secretsmanager:CreateSecret",
        "secretsmanager:DeleteSecret",
        "secretsmanager:DescribeSecret",
        "secretsmanager:GetSecretValue",
        "secretsmanager:TagResource",
        "secretsmanager:UntagResource",
    ]
    # The role creates and deletes a generation. It cannot change the value of one that exists,
    # open one to another principal, or start a rotation.
    for forbidden in (
        "secretsmanager:PutSecretValue",
        "secretsmanager:UpdateSecret",
        "secretsmanager:PutResourcePolicy",
        "secretsmanager:DeleteResourcePolicy",
        "secretsmanager:RotateSecret",
        "secretsmanager:RestoreSecret",
        "secretsmanager:ReplicateSecretToRegions",
    ):
        assert forbidden not in secrets["Action"]

    # The one action without a resource type, and only in the portal's Region.
    generate = statements["GenerateOriginSecret"]
    assert generate["Action"] == "secretsmanager:GetRandomPassword"
    assert generate["Resource"] == "*"
    assert generate["Condition"] == {"StringEquals": {"aws:RequestedRegion": REGION}}

    every = all_actions(policy)
    assert all(action == "dynamodb:UpdateTimeToLive" or action.startswith(("secretsmanager:", "events:", "iam:")) for action in every)
    assert {action for action in every if action.startswith("secretsmanager:")} == {
        *secrets["Action"],
        "secretsmanager:GetRandomPassword",
    }
    assert not any("*" in action for action in every)
    # Every resource that can be named is named: the only "*" is the action with no resource type.
    assert [sid for sid, st in statements.items() if st["Resource"] == "*"] == ["GenerateOriginSecret"]


# What the AWS::Events::Rule handlers call for a rule with a Lambda target and tags, from the
# type's registry schema (read 2026-11-30): create, read, update and delete. iam:PassRole is in
# every one of them and is not granted: the portal's rule has no role. events:ListRules is the
# list handler, which no stack operation calls.
EVENTS_RULE_HANDLER_PERMISSIONS = {
    "create": {"events:DescribeRule", "events:PutRule", "events:PutTargets", "events:TagResource"},
    "read": {"events:DescribeRule", "events:ListTargetsByRule", "events:ListTagsForResource"},
    "update": {
        "events:DescribeRule",
        "events:PutRule",
        "events:RemoveTargets",
        "events:PutTargets",
        "events:UntagResource",
        "events:TagResource",
    },
    "delete": {"events:DescribeRule", "events:DeleteRule", "events:RemoveTargets", "events:ListTargetsByRule"},
}


def test_portal_extension_holds_the_schedule_of_the_cost_collector_and_no_other_rule() -> None:
    statements = _by_sid(_render_plain("portal-extension"))
    schedule = statements["PortalSchedule"]
    targets = statements["PortalScheduleTargets"]
    rule = f"arn:aws:events:{REGION}:{PLATFORM}:rule/AgenticAI-AgentFactoryPor*"

    # One rule name pattern in the portal's Region and account, for both statements.
    assert schedule["Resource"] == rule and targets["Resource"] == rule
    assert schedule["Effect"] == "Allow" and "Condition" not in schedule
    # Exactly what the handlers of AWS::Events::Rule call, and nothing else of Amazon EventBridge.
    needed = set().union(*EVENTS_RULE_HANDLER_PERMISSIONS.values())
    granted = {*schedule["Action"], targets["Action"]}
    assert granted == needed
    assert len(schedule["Action"]) == 8 and targets["Action"] == "events:PutTargets"
    for operation, permissions in EVENTS_RULE_HANDLER_PERMISSIONS.items():
        assert permissions <= granted, operation
    # The role cannot pause or start a schedule, put an event on a bus, open the bus to another
    # account, list every rule of the account, or hand a rule a role.
    for forbidden in (
        "events:EnableRule",
        "events:DisableRule",
        "events:PutEvents",
        "events:PutPermission",
        "events:RemovePermission",
        "events:ListRules",
        "events:CreateEventBus",
        "events:*",
    ):
        assert forbidden not in granted
    # The two statements of the schedule hold nothing of IAM: the rule has no role to be handed.
    assert not any(action.startswith("iam:") for action in granted)
    extension = _by_sid(_render_plain("portal-extension"))
    extension_actions = all_actions(_render_plain("portal-extension"))
    assert not any(action.startswith(("lambda:", "scheduler:")) for action in extension_actions)
    # The one statement of the document that passes a role passes it to AWS Lambda only, so no
    # role can be handed to Amazon EventBridge through it (the governance roles, tested below).
    passing = [sid for sid, st in extension.items() if "iam:PassRole" in actions(st)]
    assert passing == ["PassPortalGovernanceRolesToLambda"]
    assert extension[passing[0]]["Condition"] == {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}}

    # The name the stack gives the rule (packages/agent-factory-portal, portalCostScheduleName).
    naming = (ROOT / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text()
    assert (
        "export function portalCostScheduleName(environment: PortalEnvironment): string {\n"
        "  return `AgenticAI-AgentFactoryPortalCost-${environment}`;\n"
        "}"
    ) in naming
    cost = (ROOT / "packages" / "agent-factory-portal" / "src" / "portal-cost-construct.ts").read_text()
    assert "ruleName: portalCostScheduleName(props.environment)," in cost
    prefix = rule.removesuffix("*")
    for environment in ("nonprod", "prod"):
        assert f"arn:aws:events:{REGION}:{PLATFORM}:rule/AgenticAI-AgentFactoryPortalCost-{environment}".startswith(prefix)
    # Twins: the chargeback rule of the blueprint, a rule of another team, and the portal's own
    # rule name in another Region, in another account, and on a custom event bus of any name.
    for other in (
        f"arn:aws:events:{REGION}:{PLATFORM}:rule/agenticai-chargeback-nonprod",
        f"arn:aws:events:{REGION}:{PLATFORM}:rule/nightly-report",
        f"arn:aws:events:us-east-1:{PLATFORM}:rule/AgenticAI-AgentFactoryPortalCost-nonprod",
        f"arn:aws:events:{REGION}:{WORKSTREAM}:rule/AgenticAI-AgentFactoryPortalCost-nonprod",
        f"arn:aws:events:{REGION}:{PLATFORM}:rule/orders-bus/AgenticAI-AgentFactoryPortalCost-nonprod",
    ):
        assert not other.startswith(prefix)


def test_portal_extension_lets_the_schedule_invoke_only_functions_of_the_portal_stack() -> None:
    targets = _by_sid(_render_plain("portal-extension"))["PortalScheduleTargets"]
    # Documented (Amazon EventBridge User Guide, "Using IAM policy conditions"): a principal that
    # may put targets on a rule may name any target of the account, unless events:TargetArn says
    # otherwise. Every target must be a function of the portal stack, and a request must name one.
    function = f"arn:aws:lambda:{REGION}:{PLATFORM}:function:AgenticAI-AgentFactoryPor*"
    assert targets["Condition"] == {
        "ForAllValues:ArnLike": {"events:TargetArn": function},
        "Null": {"events:TargetArn": "false"},
    }
    # The same function pattern as the `portal` document manages functions under.
    portal = _by_sid(_render_plain("portal"))
    assert function in portal["PortalFunctionsAndLayers"]["Resource"]
    # The collector function has no name of its own, so CloudFormation names it after the stack.
    cost = (ROOT / "packages" / "agent-factory-portal" / "src" / "portal-cost-construct.ts").read_text()
    collector = cost[cost.index('new LambdaFunction(this, "CollectorFunction", {') :]
    assert "functionName" not in collector[: collector.index("});")]
    prefix = function.removesuffix("*")
    assert f"arn:aws:lambda:{REGION}:{PLATFORM}:function:AgenticAI-AgentFactoryPor-CostCollectorFunction1A2-AbCdEfGhIjKl".startswith(prefix)
    # Twins: a function of another stack, and the portal's own function name in another Region.
    for other in (
        f"arn:aws:lambda:{REGION}:{PLATFORM}:function:agenticai-chargeback-nonprod",
        f"arn:aws:lambda:us-east-1:{PLATFORM}:function:AgenticAI-AgentFactoryPor-CostCollectorFunction1A2-AbCdEfGhIjKl",
        f"arn:aws:sqs:{REGION}:{PLATFORM}:AgenticAI-AgentFactoryPortal-nonprod-ActionsSweepQueue1A2B3C4D-AbCdEfGhIjKl",
    ):
        assert not other.startswith(prefix)


def test_portal_document_already_covers_everything_else_the_cost_feature_creates() -> None:
    # The collector's role is named under the stack prefix on purpose, and the function, its log
    # group, the alarm and the snapshot table are named by CloudFormation after the stack. So the
    # `portal` document, which has no room left, needs no change for them.
    statements = _by_sid(_render_plain("portal"))
    naming = (ROOT / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text()
    assert (
        "export function portalCostCollectorRoleName(environment: PortalEnvironment): string {\n"
        "  return `AgenticAI-AgentFactoryPortalCost-${environment}`;\n"
        "}"
    ) in naming

    def covered(sid: str, resource: str) -> bool:
        patterns = statements[sid]["Resource"]
        patterns = patterns if isinstance(patterns, list) else [patterns]
        return any(resource.startswith(pattern.removesuffix("*")) for pattern in patterns if pattern.endswith("*"))

    stack = "AgenticAI-AgentFactoryPortal-nonprod"
    for environment in ("nonprod", "prod"):
        role = f"arn:aws:iam::{PLATFORM}:role/AgenticAI-AgentFactoryPortalCost-{environment}"
        assert covered("ManagePortalRoles", role)
        assert covered("PassPortalRolesToLambda", role)
    assert covered("ManagePortalPolicies", f"arn:aws:iam::{PLATFORM}:policy/{stack}-CostCollectorPolicy0A1B2C3D-1A2B3C4D5E6F7")
    assert covered("PortalFunctionsAndLayers", f"arn:aws:lambda:{REGION}:{PLATFORM}:function:AgenticAI-AgentFactoryPor-CostCollectorFunction1A2-AbCdEfGhIjKl")
    assert covered("PortalLogGroups", f"arn:aws:logs:{REGION}:{PLATFORM}:log-group:{stack}-CostCollectorLogs0A1B2C3D-AbCdEfGhIjKl")
    assert covered("PortalAuditTable", f"arn:aws:dynamodb:{REGION}:{PLATFORM}:table/{stack}-CostSnapshots0A1B2C3D-1A2B3C4D5E6F7")
    assert covered("PortalSweepQueuesAndAlarm", f"arn:aws:cloudwatch:{REGION}:{PLATFORM}:alarm:{stack}-CostCollectorErrorsAlarm0A1B2C3D-1A2B3C4D5E6F7")
    # The role manages the table and never its data: the snapshot is the collector's to write.
    assert not any(
        action.split(":")[1] in {"PutItem", "UpdateItem", "DeleteItem", "Query", "Scan", "GetItem"}
        for action in statements["PortalAuditTable"]["Action"]
    )
    # Twins: the roles a cost reader account and the management account create are not the
    # Platform account's to manage, and neither document of the Platform account names them.
    for other in (
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalCostReader-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalBillingTagReader-nonprod",
    ):
        assert not covered("ManagePortalRoles", other)
    assert "Cost" not in json.dumps(_render_plain("portal"))
    # Nothing for the rule in the first document, so the stage needs both.
    assert "events:" not in json.dumps(_render_plain("portal"))


def test_portal_cell_policy_covers_the_cost_reader_stage() -> None:
    policy = _render_plain("portal-cell", WORKSTREAM)
    statements = _by_sid(policy)
    roles = statements["ManagePortalRoles"]["Resource"]
    naming = (ROOT / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text()
    assert "return `AgenticAI-PortalCostReader-${environment}`;" in naming
    assert "return `AgenticAI-AgentFactoryPortal-CostReader-${environment}`;" in naming
    reader = (ROOT / "packages" / "agent-factory-portal" / "src" / "portal-cost-reader-role-construct.ts").read_text()
    assert 'new ManagedPolicy(this, "CostReadOnly", {' in reader
    # Neither the policy nor anything else in the construct is given a name the pattern misses.
    assert "managedPolicyName" not in reader

    def covers(patterns: list[str], resource: str) -> bool:
        return any(resource.startswith(pattern.removesuffix("*")) for pattern in patterns)

    for environment in ("nonprod", "prod"):
        assert covers(roles, f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalCostReader-{environment}")
        generated = f"AgenticAI-AgentFactoryPortal-CostReader-{environment}-CostReaderCostReadOnly0A1B2C3D-1A2B3C4D5E6F7"
        assert covers([statements["ManagePortalPolicies"]["Resource"]], f"arn:aws:iam::{WORKSTREAM}:policy/{generated}")
    # Twins: the collector's own role and the management account's reader are not a cell's to
    # create, and a cost reader of another account is not this account's.
    for other in (
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-AgentFactoryPortalCost-nonprod",
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalBillingTagReader-nonprod",
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalCost-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalCostReader-nonprod",
    ):
        assert not covers(roles, other)
    # The role manages IAM for the reader. It holds nothing of the services the reader reads.
    assert all(action.startswith(("iam:", "ssm:Get")) for action in all_actions(policy))
    assert not any(action.startswith(("ce:", "budgets:", "cur:", "billing:")) for action in all_actions(policy))
    assert "iam:PassRole" not in all_actions(policy)


def test_portal_billing_policy_manages_the_billing_tag_reader_and_nothing_else() -> None:
    policy = _render_plain("portal-billing", MANAGEMENT)
    statements = _by_sid(policy)
    assert list(statements) == ["ManagePortalRoles", "ManagePortalPolicies", "ReadBootstrapVersion", "ReadIamMetadata"]
    # One role name pattern: the management account is not handed the cell document's list.
    assert statements["ManagePortalRoles"]["Resource"] == [
        f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-PortalBillingTagReader-*"
    ]
    assert statements["ManagePortalPolicies"]["Resource"] == f"arn:aws:iam::{MANAGEMENT}:policy/AgenticAI-AgentFactoryPor*"
    assert statements["ReadBootstrapVersion"]["Resource"] == [
        f"arn:aws:ssm:{REGION}:{MANAGEMENT}:parameter/cdk-bootstrap/*/version"
    ]
    naming = (ROOT / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text()
    assert "return `AgenticAI-PortalBillingTagReader-${environment}`;" in naming
    assert "return `AgenticAI-AgentFactoryPortal-BillingReader-${environment}`;" in naming
    reader = (ROOT / "packages" / "agent-factory-portal" / "src" / "portal-billing-tag-reader-role-construct.ts").read_text()
    assert 'new ManagedPolicy(this, "TagStatusReadOnly", {' in reader
    assert "managedPolicyName" not in reader
    role_prefix = statements["ManagePortalRoles"]["Resource"][0].removesuffix("*")
    policy_prefix = statements["ManagePortalPolicies"]["Resource"].removesuffix("*")
    for environment in ("nonprod", "prod"):
        assert f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-PortalBillingTagReader-{environment}".startswith(role_prefix)
        generated = f"AgenticAI-AgentFactoryPortal-BillingReader-{environment}-BillingTagReaderTagStatusReadOnly0A1B2C3D-1A2B3C4D5E6F7"
        assert f"arn:aws:iam::{MANAGEMENT}:policy/{generated}".startswith(policy_prefix)
    # Twins: no role of a cell or of the Platform account can be created in the management
    # account through this document, and the reader of another account is not in reach.
    for other in (
        f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-PortalFleetReader-nonprod",
        f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-PortalContainmentTarget-nonprod",
        f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-PortalCostReader-nonprod",
        f"arn:aws:iam::{MANAGEMENT}:role/AgenticAI-AgentFactoryPortalCost-nonprod",
        f"arn:aws:iam::{MANAGEMENT}:role/OrganizationAccountAccessRole",
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalBillingTagReader-nonprod",
    ):
        assert not other.startswith(role_prefix)
    # IAM for one role, and the bootstrap version: nothing of billing, and nothing of AWS Organizations.
    every = all_actions(policy)
    assert all(action.startswith(("iam:", "ssm:Get")) for action in every)
    assert not any(action.startswith(("ce:", "budgets:", "organizations:", "billing:")) for action in every)
    assert "iam:PassRole" not in every
    # The cell document does not hold this role, and this document does not hold a cell's.
    cell = _by_sid(_render_plain("portal-cell", MANAGEMENT))
    assert not any("BillingTagReader" in resource for resource in cell["ManagePortalRoles"]["Resource"])
    # The same statements as the cell document, with one role name in place of four.
    assert {sid: st["Action"] for sid, st in statements.items()} == {sid: st["Action"] for sid, st in cell.items()}


def test_portal_billing_is_refused_for_arguments_of_other_documents() -> None:
    for extra in (["--organization-id", ORGANIZATION], ["--target-account-id", WORKSTREAM], ["--scp-account-id", WORKSTREAM]):
        rejected = subprocess.run(
            [sys.executable, str(SCRIPT), "portal-billing", "--account-id", MANAGEMENT, "--region", REGION, *extra],
            capture_output=True,
            text=True,
        )
        assert rejected.returncode != 0, extra
        assert rejected.stdout == ""
    unknown = subprocess.run(
        [sys.executable, str(SCRIPT), "portal-cost", "--account-id", MANAGEMENT, "--region", REGION],
        capture_output=True,
        text=True,
    )
    assert unknown.returncode != 0 and "invalid choice" in unknown.stderr
    # Twin: the plain invocation renders.
    assert _render_plain("portal-billing", MANAGEMENT)["Version"] == "2012-10-17"


# The roles of the governed decisions (release approval, change proposals): the names the
# stack gives them, as packages/agent-factory-portal/src/naming.ts spells them.
PORTAL_GOVERNANCE_ROLE_FUNCTIONS = {
    "portalReleaseApproverRoleName": "AgenticAI-PortalReleaseApprover",
    "portalProposerRoleName": "AgenticAI-PortalProposer",
    "portalChangeApproverRoleName": "AgenticAI-PortalChangeApprover",
}


def test_portal_extension_names_the_roles_of_the_governed_decisions_and_no_other_role() -> None:
    policy = _render_plain("portal-extension")
    statements = _by_sid(policy)
    manage = statements["ManagePortalGovernanceRoles"]
    passed = statements["PassPortalGovernanceRolesToLambda"]
    roles = [f"arn:aws:iam::{PLATFORM}:role/{name}-*" for name in PORTAL_GOVERNANCE_ROLE_FUNCTIONS.values()]
    assert manage["Resource"] == roles
    assert passed["Resource"] == roles
    assert manage["Effect"] == "Allow" and "Condition" not in manage

    # The same lifecycle as the first document holds for the roles it names, and the same
    # condition on handing a role over: to AWS Lambda and to no other service.
    portal = _by_sid(_render_plain("portal"))
    assert manage["Action"] == portal["ManagePortalRoles"]["Action"]
    assert passed["Action"] == "iam:PassRole"
    assert passed["Condition"] == {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}}
    assert passed["Condition"] == portal["PassPortalRolesToLambda"]["Condition"]
    # Managing a role does not include handing it over, creating a policy, or anything wider.
    assert "iam:PassRole" not in manage["Action"]
    assert not any("*" in action for action in manage["Action"])
    for forbidden in (
        "iam:CreatePolicy",
        "iam:CreatePolicyVersion",
        "iam:PutRolePermissionsBoundary",
        "iam:DeleteRolePermissionsBoundary",
        "iam:CreateServiceLinkedRole",
        "iam:CreateInstanceProfile",
        "iam:CreateAccessKey",
        "sts:AssumeRole",
    ):
        assert forbidden not in all_actions(policy)

    # The names the stack gives the three roles.
    naming = (ROOT / "packages" / "agent-factory-portal" / "src" / "naming.ts").read_text()
    for function, name in PORTAL_GOVERNANCE_ROLE_FUNCTIONS.items():
        assert (
            f"export function {function}(environment: PortalEnvironment): string {{\n"
            f"  return `{name}-${{environment}}`;\n"
            "}"
        ) in naming

    def covered(resource: str) -> bool:
        return any(resource.startswith(pattern.removesuffix("*")) for pattern in roles)

    for name in PORTAL_GOVERNANCE_ROLE_FUNCTIONS.values():
        for environment in ("nonprod", "prod"):
            assert covered(f"arn:aws:iam::{PLATFORM}:role/{name}-{environment}")
    # Twins: a role of a near name, the name without an environment, the roles the first document
    # names, a role of the Platform pipeline, and the same name in another account.
    for other in (
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalRelease-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalReleaseApprover",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalReleaseApproverAdmin-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalProposerAdmin-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalApprover-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalApi-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-RegistryApprover-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-PortalContainment-nonprod",
        f"arn:aws:iam::{PLATFORM}:role/AgenticAI-Platform-PipelineDeploy",
        f"arn:aws:iam::{PLATFORM}:role/ops/AgenticAI-PortalReleaseApprover-nonprod",
        f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-PortalReleaseApprover-nonprod",
    ):
        assert not covered(other), other


def test_portal_document_does_not_hold_the_governance_roles_so_the_stage_needs_both() -> None:
    # The first document has no room for a role name. A deployment of release approval or of
    # change proposals through the first document alone stops at the creation of the role, which
    # is the sign that the second document is not attached, or is an older rendering of it.
    portal = _by_sid(_render_plain("portal"))

    def covered(sid: str, resource: str) -> bool:
        patterns = portal[sid]["Resource"]
        patterns = patterns if isinstance(patterns, list) else [patterns]
        return any(resource.startswith(pattern.removesuffix("*")) for pattern in patterns if pattern.endswith("*"))

    for name in PORTAL_GOVERNANCE_ROLE_FUNCTIONS.values():
        for environment in ("nonprod", "prod"):
            role = f"arn:aws:iam::{PLATFORM}:role/{name}-{environment}"
            assert not covered("ManagePortalRoles", role)
            assert not covered("PassPortalRolesToLambda", role)
        assert name.removeprefix("AgenticAI-") not in json.dumps(_render_plain("portal"))
    # Everything else those functions need is held by the first document under the stack's
    # prefix: the policy CloudFormation names after the stack, the function, its log group, and
    # the routes and integrations of the HTTP API.
    stack = "AgenticAI-AgentFactoryPortal-nonprod"
    for construct in ("ReleaseApprover", "Proposer", "ChangeApprover"):
        assert covered("ManagePortalPolicies", f"arn:aws:iam::{PLATFORM}:policy/{stack}-Actions{construct}Policy0A1B2C3D-1A2B3C4D5E6F7")
        assert covered(
            "PortalFunctionsAndLayers",
            f"arn:aws:lambda:{REGION}:{PLATFORM}:function:AgenticAI-AgentFactoryPor-{f'Actions{construct}Function'[:24]}-AbCdEfGhIjKl",
        )
        assert covered("PortalLogGroups", f"arn:aws:logs:{REGION}:{PLATFORM}:log-group:{stack}-Actions{construct}Logs0A1B2C3D-AbCdEfGhIjKl")
    assert "apigateway:*" in portal["PortalRegionalServices"]["Action"]
    # Neither document lets the execution role touch a pipeline, the data of the audit table or
    # a Registry: what the functions may do is in their own policies.
    for document in ("portal", "portal-extension"):
        every = all_actions(_render_plain(document))
        assert not any(action.startswith(("codepipeline:", "agent-registry:", "bedrock-agentcore:")) for action in every)
        assert not any(
            action in {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Query", "dynamodb:Scan", "dynamodb:GetItem"}
            for action in every
        )


def test_portal_extension_names_the_secrets_the_portal_stack_creates() -> None:
    renderer = load_renderer()
    policy = renderer.portal_extension_policy(PLATFORM, REGION)
    pattern = _by_sid(policy)["PortalOriginSecrets"]["Resource"]
    prefix = pattern.removesuffix("*")
    # The names the stack gives the generations (packages/agent-factory-portal,
    # portalOriginSecretName), with the six characters Secrets Manager appends to an ARN.
    # While CloudFront sends generation N the stack holds N-1 (when there is one), N, N+1 and
    # N+2, and a rotation creates N+3: every one of them is a secret this role must create.
    source = (ROOT / "packages" / "agent-factory-portal" / "src" / "portal-origin-secret-construct.ts").read_text()
    assert "`agenticai-portal-${environment}/origin-verify/g${generation}`" in source
    assert "return [generation + 1, generation + 2, generation, generation - 1].filter((g) => g > 0);" in source
    assert "export const PORTAL_ORIGIN_SECRET_MAX_GENERATION = 100000;" in source
    covered = 0
    for environment in ("nonprod", "prod"):
        for sent in (1, 2, 41, 100000):
            for generation in (sent - 1, sent, sent + 1, sent + 2, sent + 3):
                if generation < 1:
                    continue
                secret = (
                    f"arn:aws:secretsmanager:{REGION}:{PLATFORM}:secret:"
                    f"agenticai-portal-{environment}/origin-verify/g{generation}-AbCdEf"
                )
                assert secret.startswith(prefix)
                covered += 1
    assert covered == 2 * (4 + 5 + 5 + 5)
    # Twins: another project's secret, the same name in another Region, and in another account.
    for other in (
        f"arn:aws:secretsmanager:{REGION}:{PLATFORM}:secret:agenticai-inference-prod/m2m-AbCdEf",
        f"arn:aws:secretsmanager:us-east-1:{PLATFORM}:secret:agenticai-portal-nonprod/origin-verify/g1-AbCdEf",
        f"arn:aws:secretsmanager:{REGION}:{WORKSTREAM}:secret:agenticai-portal-nonprod/origin-verify/g1-AbCdEf",
    ):
        assert not other.startswith(prefix)


def test_portal_document_is_unchanged_by_the_extension() -> None:
    # The `portal` document is 36 characters under the managed-policy limit, which is why the
    # extension exists. Adding the extension must not change a byte of it: an operator who
    # attached it before does not have to replace it. When the `portal` document is changed on
    # purpose, update the size and the digest together.
    import hashlib

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "portal", "--account-id", PLATFORM, "--region", REGION],
        capture_output=True,
        check=True,
    )
    policy = json.loads(result.stdout)
    assert len(json.dumps(policy, separators=(",", ":"), sort_keys=True)) == 6108
    assert hashlib.sha256(result.stdout).hexdigest() == (
        "7f39e21af1f69ae701350a471f7c7c2028e098273d06f2ea6d570df38560b285"
    )
    assert "secretsmanager:" not in result.stdout.decode()


def test_portal_extension_is_refused_for_arguments_of_other_documents() -> None:
    rejected = subprocess.run(
        [
            sys.executable, str(SCRIPT), "portal-extension", "--account-id", PLATFORM, "--region", REGION,
            "--target-account-id", WORKSTREAM,
        ],
        capture_output=True,
        text=True,
    )
    assert rejected.returncode != 0
    assert "apply only to the platform policy" in rejected.stderr
    bad_region = subprocess.run(
        [sys.executable, str(SCRIPT), "portal-extension", "--account-id", PLATFORM, "--region", "*"],
        capture_output=True,
        text=True,
    )
    assert bad_region.returncode != 0
    # Twin: the plain invocation renders.
    assert _render_plain("portal-extension")["Version"] == "2012-10-17"


def test_portal_policies_fit_one_iam_managed_policy() -> None:
    for role in ("portal", "portal-extension", "portal-cell", "portal-billing"):
        policy = _render_plain(role)
        size = len(json.dumps(policy, separators=(",", ":"), sort_keys=True))
        assert size <= IAM_MANAGED_POLICY_MAX_CHARS, f"{role} is {size} characters"
