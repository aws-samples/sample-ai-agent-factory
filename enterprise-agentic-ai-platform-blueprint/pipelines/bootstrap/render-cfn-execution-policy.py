#!/usr/bin/env python3
"""Render scoped CDK CloudFormation execution policies for this blueprint.

The output mirrors the live-proven role-specific policies while making every
regional ARN explicit. It never calls AWS and never creates a policy. Validate
the rendered document with IAM Access Analyzer before using it as a CDK
bootstrap CloudFormation execution policy.

Examples:
  python3 pipelines/bootstrap/render-cfn-execution-policy.py workstream \
    --account-id 111111111111 --region eu-west-1

  python3 pipelines/bootstrap/render-cfn-execution-policy.py platform \
    --account-id 111111111111 --region eu-west-1 \
    --target-account-id 222222222222 --target-account-id 333333333333 \
    --connection-arn arn:aws:codeconnections:us-west-2:111111111111:connection/example

  python3 pipelines/bootstrap/render-cfn-execution-policy.py management \
    --account-id 333333333333 --region eu-west-1 --organization-id o-exampleorg0a

  python3 pipelines/bootstrap/render-cfn-execution-policy.py management \
    --account-id 333333333333 --region eu-west-1 --organization-id o-exampleorg0a \
    --scp-account-id 222222222222

  python3 pipelines/bootstrap/render-cfn-execution-policy.py audit \
    --account-id 444444444444 --region eu-west-1

  python3 pipelines/bootstrap/render-cfn-execution-policy.py hub-role-boundary \
    --account-id 444444444444 --region eu-west-1

  python3 pipelines/bootstrap/render-cfn-execution-policy.py portal \
    --account-id 111111111111 --region eu-west-1

  python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-extension \
    --account-id 111111111111 --region eu-west-1

  python3 pipelines/bootstrap/render-cfn-execution-policy.py portal-billing \
    --account-id 333333333333 --region eu-west-1

The Agent Factory Portal's execution role in the Platform account takes two
documents, `portal` and `portal-extension`: the first is within a few
characters of the managed-policy limit, so what the portal stack has needed
since is rendered as a second managed policy for the same role. Attach both.

`portal-cell` is the document of an account that deploys a role for the
portal: the fleet reader, the containment roles, the external reader and the
cost reader. `portal-billing` is the document of the management (payer)
account for the one optional stage there, `agent-factory-portal-billing-reader`:
it manages the billing tag reader role and nothing else, so the management
account is not handed the cell document's wider list of role names.

Each rendered document must fit one IAM managed policy (6,144 characters
without whitespace); the script exits non-zero instead of emitting a document
IAM would refuse.

With `--organization-id` the management document also carries the OU and SCP
lifecycle of that organization: CloudFormation may create OUs and SCPs only
as part of the OrgStack (default `--stack-name AgenticAI-Management-OrgStack`)
and change or delete only the OUs and SCPs that stack created, keyed on the
reserved aws:cloudformation:stack-name tag CloudFormation applies itself. A
scoped document cannot cover creating the Organization (its id does not exist
yet): create it once, then render with the id and deploy the stage against
the existing organization. Without `--organization-id` the document carries
only the Omni organization domain and the LogArchive statements; the Omni hub
statements it used to carry now render as `audit`.

With `--scp-account-id` (repeatable, needs `--organization-id`) the management
document also lets the role attach an SCP of the OrgStack directly to the
named member accounts, and detach it again. The tenant-tag guard (SCP-14,
context `agenticai/tenantTagGuardAccountIds`) is attached that way: name the
same accounts here as in that context value. The document has room for about
three; `--scp-account-id '*'` names every account of the organization
instead. Without the option the document names no account and is what it was.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from typing import Any

ACCOUNT_ID = re.compile(r"^[0-9]{12}$")
REGION = re.compile(r"^[a-z]{2}(?:-[a-z0-9]+)+-[0-9]+$")
ORGANIZATION_ID = re.compile(r"^o-[a-z0-9]{10,32}$")
# CloudFormation stack names: a letter, then letters, digits and hyphens.
STACK_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,127}$")
# The `management` stage stack id in bin/agentic-ai-platform.ts.
MANAGEMENT_STACK_NAME = "AgenticAI-Management-OrgStack"
# CloudFormation stamps every OU and SCP it creates with this reserved tag
# inside the Create request, and no principal can set an `aws:`-prefixed tag
# through the Organizations API, so the tag identifies one stack's resources.
CFN_STACK_NAME_TAG = "aws:cloudformation:stack-name"
ROLES = (
    "platform",
    "workstream",
    "management",
    "audit",
    "hub-role-boundary",
    "portal",
    "portal-extension",
    "portal-cell",
    "portal-billing",
)
# IAM counts a managed policy's characters without whitespace. Each rendered
# role becomes one CDK CloudFormation execution policy, so it must fit.
IAM_MANAGED_POLICY_MAX_CHARS = 6144
POLICY_NAME_PATTERNS = ("*AgenticAI*", "*agenticai*")


def arn(service: str, region: str, account: str, resource: str) -> str:
    return f"arn:aws:{service}:{region}:{account}:{resource}"


def iam_arn(account: str, resource: str) -> str:
    return f"arn:aws:iam::{account}:{resource}"


def project_role_arns(account: str) -> list[str]:
    return [
        iam_arn(account, "role/cdk-*"),
        iam_arn(account, "role/*AgenticAI*"),
        iam_arn(account, "role/*agenticai*"),
    ]


def project_policy_arns(account: str) -> list[str]:
    return [
        iam_arn(account, "policy/cdk-*"),
        *(iam_arn(account, f"policy/{pattern}") for pattern in POLICY_NAME_PATTERNS),
    ]


def managed_policy_actions() -> list[str]:
    return [
        "iam:CreatePolicy",
        "iam:CreatePolicyVersion",
        "iam:DeletePolicy",
        "iam:DeletePolicyVersion",
        "iam:GetPolicy",
        "iam:GetPolicyVersion",
        "iam:ListEntitiesForPolicy",
        "iam:ListPolicyVersions",
        "iam:SetDefaultPolicyVersion",
        "iam:TagPolicy",
        "iam:UntagPolicy",
    ]


def named_role_statement(account: str) -> dict[str, Any]:
    return {
        "Sid": "ManageNamedDeploymentRoles",
        "Effect": "Allow",
        "Action": [
            "iam:AttachRolePolicy",
            "iam:CreateRole",
            "iam:DeleteRole",
            "iam:DeleteRolePolicy",
            "iam:DetachRolePolicy",
            "iam:GetRole",
            "iam:GetRolePolicy",
            "iam:ListAttachedRolePolicies",
            "iam:ListRolePolicies",
            "iam:PutRolePolicy",
            "iam:TagRole",
            "iam:UntagRole",
            "iam:UpdateAssumeRolePolicy",
            "iam:UpdateRole",
            "iam:UpdateRoleDescription",
        ],
        "Resource": project_role_arns(account),
    }


def pass_role_statement(account: str, services: Sequence[str]) -> dict[str, Any]:
    return {
        "Sid": "PassNamedDeploymentRolesToServices",
        "Effect": "Allow",
        "Action": "iam:PassRole",
        "Resource": project_role_arns(account),
        "Condition": {"StringEquals": {"iam:PassedToService": list(services)}},
    }


def named_policy_statement(account: str) -> dict[str, Any]:
    return {
        "Sid": "ManageNamedDeploymentPolicies",
        "Effect": "Allow",
        "Action": managed_policy_actions(),
        "Resource": project_policy_arns(account),
    }


def read_iam_metadata_statement() -> dict[str, Any]:
    return {
        "Sid": "ReadIamMetadata",
        "Effect": "Allow",
        "Action": [
            "iam:GetPolicy",
            "iam:GetPolicyVersion",
            "iam:GetRole",
            "iam:GetRolePolicy",
            "iam:ListAttachedRolePolicies",
            "iam:ListPolicyVersions",
            "iam:ListRolePolicies",
            "iam:ListRoles",
        ],
        "Resource": "*",
    }


def service_linked_role_statement(services: Sequence[str]) -> dict[str, Any]:
    return {
        "Sid": "CreateRequiredServiceLinkedRoles",
        "Effect": "Allow",
        "Action": "iam:CreateServiceLinkedRole",
        "Resource": "*",
        "Condition": {"StringEquals": {"iam:AWSServiceName": list(services)}},
    }


OAM_SOURCE_LINK_ACTIONS = [
    "oam:CreateLink",
    "oam:DeleteLink",
    "oam:GetLink",
    "oam:ListLinks",
    "oam:ListTagsForResource",
    "oam:TagResource",
    "oam:UntagResource",
    "oam:UpdateLink",
    "xray:Link",
]

# ADR-13/ADR-15: a cell or hub may opt into Transaction Search declaratively
# (AWS::XRay::TransactionSearchConfig). These are the exact account-wide
# settings that resource manages; nothing else in xray is granted here.
TRANSACTION_SEARCH_ACTIONS = [
    "xray:GetTraceSegmentDestination",
    "xray:UpdateTraceSegmentDestination",
    "xray:GetIndexingRules",
    "xray:UpdateIndexingRule",
    "logs:PutResourcePolicy",
    "logs:DescribeResourcePolicies",
    "logs:DeleteResourcePolicy",
]

# ADR-15: CloudWatch Omni hub (Audit/Observability account). The Observability
# Admin actions below are the ones the organization centralization rule, the
# Dataset integration and the delegated-administrator path need. Access grants
# and the Dataset integration are applied post-deploy by
# scripts/omni/omni_space_bootstrap.py with the operator's own credentials.
# Centralization-rule actions take the rule ARN (Service Authorization
# Reference); OmniHubStack names its rule agenticai-fleet-<region>, so the audit
# document pins them to exactly that rule. Listing rules has no resource type.
OMNI_HUB_OBSERVABILITY_ADMIN_ACTIONS = [
    "observabilityadmin:CreateCentralizationRuleForOrganization",
    "observabilityadmin:UpdateCentralizationRuleForOrganization",
    "observabilityadmin:DeleteCentralizationRuleForOrganization",
    "observabilityadmin:GetCentralizationRuleForOrganization",
    "observabilityadmin:ListTagsForResource",
    "observabilityadmin:TagResource",
    "observabilityadmin:UntagResource",
]
OMNI_CENTRALIZATION_RULE_NAME_PREFIX = "agenticai-fleet"
# Space and dashboard lifecycle and tagging take the space / dashboard ARN;
# reading the organization domain takes the domain ARN, which belongs to the
# management account and lives in the Identity Center Region.
OMNI_HUB_SPACE_ACTIONS = [
    "cloudwatch:GetSpace",
    "cloudwatch:UpdateSpace",
    "cloudwatch:DeleteSpace",
    "cloudwatch:GetOmniDashboard",
    "cloudwatch:UpdateOmniDashboard",
    "cloudwatch:DeleteOmniDashboard",
    "cloudwatch:TagResource",
    "cloudwatch:UntagResource",
    "cloudwatch:ListTagsForResource",
]
# No resource type: authorized against "*", kept to the hub Region by request.
OMNI_HUB_RESOURCELESS_ACTIONS = [
    "application-signals:StartDiscovery",
    "cloudwatch:CreateSpace",
    "cloudwatch:ListSpaces",
    "cloudwatch:CreateOmniDashboard",
    "observabilityadmin:ListCentralizationRulesForOrganization",
]


def workstream_policy(account: str) -> dict[str, Any]:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ProvisionWorkstreamResourceFamilies",
                "Effect": "Allow",
                "Action": [
                    "apigateway:*",
                    "bedrock:*",
                    "bedrock-agentcore:*",
                    "cloudwatch:*",
                    "cognito-idp:*",
                    "dynamodb:*",
                    "ec2:*",
                    "ecr:*",
                    "ecs:*",
                    "elasticloadbalancing:*",
                    "events:*",
                    "kms:*",
                    "lambda:*",
                    "logs:*",
                    *OAM_SOURCE_LINK_ACTIONS,
                    *TRANSACTION_SEARCH_ACTIONS,
                    "s3:*",
                    "secretsmanager:*",
                    "servicequotas:*",
                    "sns:*",
                    "sqs:*",
                    "ssm:*",
                    "states:*",
                    "wafv2:*",
                ],
                "Resource": "*",
            },
            named_role_statement(account),
            pass_role_statement(
                account,
                [
                    "bedrock-agentcore.amazonaws.com",
                    "cloudformation.amazonaws.com",
                    "ecs-tasks.amazonaws.com",
                    "lambda.amazonaws.com",
                    "states.amazonaws.com",
                ],
            ),
            named_policy_statement(account),
            read_iam_metadata_statement(),
            service_linked_role_statement(
                [
                    "bedrock-agentcore.amazonaws.com",
                    "ecs.amazonaws.com",
                    "elasticloadbalancing.amazonaws.com",
                ],
            ),
        ],
    }


def platform_policy(
    account: str,
    region: str,
    target_accounts: Sequence[str],
    connection_arn: str,
    application_id: str,
    tenant_id: str,
    agent_id: str,
    cost_centre: str,
) -> dict[str, Any]:
    environments = ["nonprod", "prod"]
    tag_keys = ["application-id", "agent-id", "tenant-id", "cost-centre", "environment"]
    request_tags = {
        "aws:RequestTag/application-id": application_id,
        "aws:RequestTag/agent-id": agent_id,
        "aws:RequestTag/tenant-id": tenant_id,
        "aws:RequestTag/cost-centre": cost_centre,
        "aws:RequestTag/environment": environments,
    }
    registry_arn = arn("agent-registry", region, account, "registry/*")
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ProvisionBlueprintResourceFamilies",
                "Effect": "Allow",
                "Action": [
                    "apigateway:*",
                    "bedrock:*",
                    "bedrock-agentcore:*",
                    "cloudwatch:*",
                    "codebuild:*",
                    "codepipeline:*",
                    "cognito-idp:*",
                    "dynamodb:*",
                    "ec2:*",
                    "ecr:*",
                    "ecs:*",
                    "elasticloadbalancing:*",
                    "kms:*",
                    "lambda:*",
                    "logs:*",
                    *OAM_SOURCE_LINK_ACTIONS,
                    *TRANSACTION_SEARCH_ACTIONS,
                    "s3:*",
                    "secretsmanager:*",
                    "servicequotas:*",
                    "sns:*",
                    "ssm:*",
                    "wafv2:*",
                ],
                "Resource": "*",
            },
            {
                "Sid": "UsePlatformSourceConnection",
                "Effect": "Allow",
                "Action": [
                    "codeconnections:GetConnection",
                    "codeconnections:PassConnection",
                    "codeconnections:UseConnection",
                    "codestar-connections:GetConnection",
                    "codestar-connections:PassConnection",
                    "codestar-connections:UseConnection",
                ],
                "Resource": connection_arn,
            },
            named_role_statement(account),
            pass_role_statement(
                account,
                [
                    "bedrock-agentcore.amazonaws.com",
                    "cloudformation.amazonaws.com",
                    "codebuild.amazonaws.com",
                    "codepipeline.amazonaws.com",
                    "ecs-tasks.amazonaws.com",
                    "lambda.amazonaws.com",
                ],
            ),
            named_policy_statement(account),
            read_iam_metadata_statement(),
            service_linked_role_statement(
                [
                    "bedrock-agentcore.amazonaws.com",
                    "codebuild.amazonaws.com",
                    "codepipeline.amazonaws.com",
                    "ecs.amazonaws.com",
                    "elasticloadbalancing.amazonaws.com",
                ],
            ),
            {
                "Sid": "PassCrossAccountCdkDeploymentRolesToCodePipeline",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": [
                    iam_arn(
                        target,
                        f"role/cdk-hnb659fds-deploy-role-{target}-{region}",
                    )
                    for target in target_accounts
                ],
                "Condition": {
                    "StringEquals": {
                        "iam:PassedToService": "codepipeline.amazonaws.com"
                    }
                },
            },
            {
                "Sid": "PassCrossAccountCfnExecutionRolesToCloudFormation",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": [
                    iam_arn(
                        target,
                        f"role/cdk-hnb659fds-cfn-exec-role-{target}-{region}",
                    )
                    for target in target_accounts
                ],
                "Condition": {
                    "StringEquals": {
                        "iam:PassedToService": "cloudformation.amazonaws.com"
                    }
                },
            },
            {
                "Sid": "CreateTaggedGaRegistryResources",
                "Effect": "Allow",
                "Action": [
                    "agent-registry:CreateRegistry",
                    "agent-registry:TagResource",
                ],
                "Resource": "*",
                "Condition": {
                    "StringEquals": request_tags,
                    "ForAllValues:StringEquals": {"aws:TagKeys": tag_keys},
                },
            },
            {
                "Sid": "CreateTaggedGaRegistryRecords",
                "Effect": "Allow",
                "Action": "agent-registry:CreateRegistryRecord",
                "Resource": registry_arn,
                "Condition": {
                    "StringEquals": {
                        "aws:ResourceTag/application-id": application_id,
                        "aws:ResourceTag/environment": environments,
                        **request_tags,
                    },
                    "ForAllValues:StringEquals": {"aws:TagKeys": tag_keys},
                },
            },
            {
                "Sid": "ManageTaggedGaRegistries",
                "Effect": "Allow",
                "Action": [
                    "agent-registry:GetRegistry",
                    "agent-registry:ListRegistryRecords",
                    "agent-registry:UpdateRegistry",
                    "agent-registry:DeleteRegistry",
                    "agent-registry:ListTagsForResource",
                    "agent-registry:TagResource",
                    "agent-registry:UntagResource",
                ],
                "Resource": registry_arn,
                "Condition": {
                    "StringEquals": {
                        "aws:ResourceTag/application-id": application_id,
                        "aws:ResourceTag/environment": environments,
                    }
                },
            },
            {
                "Sid": "ManageTaggedGaRegistryRecords",
                "Effect": "Allow",
                "Action": [
                    "agent-registry:GetRegistryRecord",
                    "agent-registry:UpdateRegistryRecord",
                    "agent-registry:DeleteRegistryRecord",
                    "agent-registry:ListTagsForResource",
                    "agent-registry:TagResource",
                    "agent-registry:UntagResource",
                ],
                "Resource": f"{registry_arn}/record/*",
                "Condition": {
                    "StringEquals": {
                        "aws:ResourceTag/application-id": application_id,
                        "aws:ResourceTag/environment": environments,
                    }
                },
            },
        ],
    }


# Role lifecycle the Omni stacks need on their own, exactly named roles.
OMNI_ROLE_MANAGEMENT_ACTIONS = [
    "iam:AttachRolePolicy",
    "iam:CreateRole",
    "iam:DeleteRole",
    "iam:DeleteRolePolicy",
    "iam:DetachRolePolicy",
    "iam:GetRole",
    "iam:GetRolePolicy",
    "iam:ListAttachedRolePolicies",
    "iam:ListInstanceProfilesForRole",
    "iam:ListRolePolicies",
    "iam:PutRolePermissionsBoundary",
    "iam:DeleteRolePermissionsBoundary",
    "iam:PutRolePolicy",
    "iam:TagRole",
    "iam:UntagRole",
    "iam:UpdateAssumeRolePolicy",
    "iam:UpdateRole",
    "iam:UpdateRoleDescription",
]

# Roles the Audit account's OmniHubStack creates must carry a permissions
# boundary, so a template deployed through the execution role cannot turn one of
# them into an administrator through an inline policy, a managed-policy
# attachment or a new trust policy. The operator role keeps the AWS-managed
# boundary the Omni documentation prescribes and may only receive the AWS-managed
# Omni policies (it has no inline policy); every other hub role carries the
# blueprint boundary rendered by `hub-role-boundary`. The actions that set or
# widen a role's permissions are gated on the boundary that role must carry,
# and a boundary can never be removed (no iam:DeleteRolePermissionsBoundary).
# The boundary document pins datasets, batch evaluations, evaluator functions
# and keys to one Region, so each hub Region has its own policy (IAM policy
# names are account-wide): the name carries the Region, and the audit document
# for that Region gates on exactly that policy.
OMNI_HUB_ROLE_BOUNDARY_NAME_PREFIX = "AgenticAI-OmniHubRoleBoundary"


def hub_role_boundary_name(region: str) -> str:
    """Name of the hub-role permissions boundary for one hub Region."""
    return f"{OMNI_HUB_ROLE_BOUNDARY_NAME_PREFIX}-{region}"


OPERATOR_ROLE_BOUNDARY_ARN = "arn:aws:iam::aws:policy/CloudWatchOmniSpaceAccessPolicy"
OPERATOR_ROLE_POLICY_ARNS = [
    OPERATOR_ROLE_BOUNDARY_ARN,
    "arn:aws:iam::aws:policy/CloudWatchOmniModelInferencePolicy",
    "arn:aws:iam::aws:policy/CloudWatchOmniAWSIntegrationPolicy",
]
# Every role mutation IAM lets a policy condition on iam:PermissionsBoundary
# (Service Authorization Reference) is gated on the boundary the role must
# carry: creating a role and setting or widening its permissions, but also
# changing its trust policy, description or session duration, detaching or
# deleting policies and deleting the role. The boundary itself is set by
# CreateRole and never granted as a separate step: neither
# PutRolePermissionsBoundary (which IAM gates on the boundary being requested,
# so the role could otherwise bound a legacy role itself and then change it)
# nor DeleteRolePermissionsBoundary is in the document. A role that predates
# the boundary (created with operator credentials) therefore cannot be
# re-trusted or otherwise touched through the execution role until an operator
# puts the boundary on it. The operator role has no inline policy, so it gets
# no PutRolePolicy / DeleteRolePolicy.
OPERATOR_ROLE_GATED_ACTIONS = [
    "iam:AttachRolePolicy",
    "iam:CreateRole",
    "iam:DeleteRole",
    "iam:DetachRolePolicy",
    "iam:UpdateAssumeRolePolicy",
    "iam:UpdateRole",
    "iam:UpdateRoleDescription",
]
ROLE_BOUNDARY_GATED_ACTIONS = [
    "iam:AttachRolePolicy",
    "iam:CreateRole",
    "iam:DeleteRole",
    "iam:DeleteRolePolicy",
    "iam:DetachRolePolicy",
    "iam:PutRolePolicy",
    "iam:UpdateAssumeRolePolicy",
    "iam:UpdateRole",
    "iam:UpdateRoleDescription",
]
# Reads and tags: no permissions change, and TagRole/UntagRole accept no
# boundary condition key.
ROLE_READ_AND_TAG_ACTIONS = [
    "iam:GetRole",
    "iam:GetRolePolicy",
    "iam:ListAttachedRolePolicies",
    "iam:ListRolePolicies",
    "iam:TagRole",
    "iam:UntagRole",
]

# LogArchiveStack roles (CloudWatch Logs destination, S3 auto-delete provider):
# the union of what CloudFormation's IAM::Role handler calls for the two roles.
LOG_ARCHIVE_ROLE_ACTIONS = [
    "iam:AttachRolePolicy",
    "iam:CreateRole",
    "iam:DeleteRole",
    "iam:DeleteRolePolicy",
    "iam:DetachRolePolicy",
    "iam:GetRole",
    "iam:GetRolePolicy",
    "iam:ListAttachedRolePolicies",
    "iam:ListInstanceProfilesForRole",
    "iam:ListRolePolicies",
    "iam:PutRolePolicy",
    "iam:TagRole",
    "iam:UntagRole",
    "iam:UpdateAssumeRolePolicy",
    "iam:UpdateRole",
]

# `management` stage (OrgStack): the OU hierarchy and SCPs 01-14 through the
# AWS::Organizations::* CloudFormation handlers. Every action below is one
# those handlers call (their registry schemas list the same set).
# CloudFormation sends its reserved aws:cloudformation:* tags inside each
# CreateOrganizationalUnit / CreatePolicy request and the resources keep them,
# so creation requires the stack-name request tag and every later change
# requires the matching resource tag: the role cannot rename, delete, detach or
# re-tag an OU or SCP that an operator or another stack created. A tagged
# create also authorizes organizations:TagResource (dependent action), which
# the same request-tag condition covers.
ORGANIZATIONS_CREATE_ACTIONS = [
    "organizations:CreateOrganizationalUnit",
    "organizations:CreatePolicy",
    "organizations:TagResource",
]
ORGANIZATIONS_MUTATE_ACTIONS = [
    "organizations:UpdateOrganizationalUnit",
    "organizations:DeleteOrganizationalUnit",
    "organizations:UpdatePolicy",
    "organizations:DeletePolicy",
    "organizations:AttachPolicy",
    "organizations:DetachPolicy",
    "organizations:TagResource",
    "organizations:UntagResource",
]
ORGANIZATIONS_READ_ACTIONS = [
    "organizations:DescribeOrganizationalUnit",
    "organizations:DescribePolicy",
    "organizations:ListParents",
    "organizations:ListTagsForResource",
    "organizations:ListTargetsForPolicy",
]
# Reads that take no resource, or only the root. Creating or deleting the
# Organization itself is never granted: a scoped document is pinned to an
# organization id that only exists once the Organization does, so the stage
# adopts an existing organization when it deploys through this role.
ORGANIZATION_READ_ACTIONS = [
    "organizations:DescribeOrganization",
    "organizations:ListOrganizationalUnitsForParent",
    "organizations:ListPolicies",
    "organizations:ListRoots",
]


# `--scp-account-id '*'`: every account of the organization, for an
# organization with more shared accounts than the document has room to name.
EVERY_ACCOUNT = "*"


def scp_account_statement(
    account: str, organization_id: str, scp_account_ids: Sequence[str]
) -> dict[str, Any]:
    """Attaching the OrgStack's SCPs directly to named member accounts.

    The stage attaches some SCPs to accounts, not to an OU: the tenant-tag
    guard (SCP-14, `agenticai/tenantTagGuardAccountIds`) is attached to the
    accounts that several tenants share and to nothing else. The Service
    Authorization Reference lists the policy (required) and the target as
    resources of AttachPolicy and DetachPolicy, so the role needs both:

    - the policy side stays under ChangeStackOwnedOuAndScp, which requires the
      stack-name tag, so only an SCP this stack created can be attached or
      detached, here as there;
    - the target side is this statement. A member account carries no stack tag
      to condition on, so the accounts are named one by one, and the list is
      what keeps the role away from every other account of the organization.

    The document has room for about three named accounts (it is refused when
    it no longer fits one managed policy). `EVERY_ACCOUNT` trades the list for
    one pattern: the role can then attach the stack's SCPs to any account.

    Not measured yet: that AWS Organizations authorizes an account target
    against exactly this ARN. A wrong statement fails the deployment of the
    stage (AccessDenied on AttachPolicy), not security.
    """
    return {
        "Sid": "AttachStackScpsToAccounts",
        "Effect": "Allow",
        "Action": ["organizations:AttachPolicy", "organizations:DetachPolicy"],
        "Resource": [
            f"arn:aws:organizations::{account}:account/{organization_id}/{member}"
            for member in sorted(set(scp_account_ids))
        ],
    }


def organizations_statements(
    account: str,
    organization_id: str,
    stack_name: str,
    scp_account_ids: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """OU and SCP lifecycle for the `management` stage.

    Resources are pinned to one organization; creating (and tagging) an OU or
    SCP requires CloudFormation's stack-name request tag for `stack_name`, and
    changing or deleting one requires the matching resource tag, so only the
    OUs and SCPs that stack created are ever mutable through this role.

    With `scp_account_ids` the role may also attach those SCPs directly to the
    named member accounts (`scp_account_statement`). Without, the document
    names no account.
    """
    root = f"arn:aws:organizations::{account}:root/{organization_id}/*"
    ou = f"arn:aws:organizations::{account}:ou/{organization_id}/*"
    scp = f"arn:aws:organizations::{account}:policy/{organization_id}/service_control_policy/*"
    account_targets = (
        [scp_account_statement(account, organization_id, scp_account_ids)]
        if scp_account_ids
        else []
    )
    return [
        {
            # OUs are created directly under the root (the parent is the resource
            # CreateOrganizationalUnit authorizes against; the stage never nests
            # them); the dependent TagResource is authorized on the new OU or SCP.
            "Sid": "CreateOuAndScpForStack",
            "Effect": "Allow",
            "Action": ORGANIZATIONS_CREATE_ACTIONS,
            "Resource": [root, ou, scp],
            "Condition": {
                "StringEquals": {f"aws:RequestTag/{CFN_STACK_NAME_TAG}": stack_name}
            },
        },
        {
            "Sid": "ChangeStackOwnedOuAndScp",
            "Effect": "Allow",
            "Action": ORGANIZATIONS_MUTATE_ACTIONS,
            "Resource": [ou, scp],
            "Condition": {
                "StringEquals": {f"aws:ResourceTag/{CFN_STACK_NAME_TAG}": stack_name}
            },
        },
        *account_targets,
        {
            "Sid": "ReadOuAndScp",
            "Effect": "Allow",
            "Action": ORGANIZATIONS_READ_ACTIONS,
            "Resource": [ou, scp],
        },
        {
            "Sid": "ReadOrganization",
            "Effect": "Allow",
            "Action": ORGANIZATION_READ_ACTIONS,
            "Resource": "*",
        },
    ]


def omni_domain_statements(account: str) -> list[dict[str, Any]]:
    """ADR-15 CloudWatch Omni organization domain (OmniDomainStack), management account.

    Only the organization domain, its access grants and the domain access role
    live in the management account; the space, the hub roles and the
    centralization rule belong to the Audit account (`audit_policy`).
    """
    domain_role = iam_arn(account, "role/CloudWatchOmniDomainAccessRole")
    return [
        {
            "Sid": "ProvisionOmniOrganizationDomain",
            "Effect": "Allow",
            "Action": [
                "cloudwatch:CreateDomainForOrganization",
                "cloudwatch:GetDomainForOrganization",
                "cloudwatch:UpdateDomainForOrganization",
                "cloudwatch:DeleteDomainForOrganization",
                "cloudwatch:CreateDomainAccessGrantForOrganization",
                "cloudwatch:DeleteDomainAccessGrantForOrganization",
                "cloudwatch:TagResource",
                "cloudwatch:UntagResource",
                "cloudwatch:ListTagsForResource",
            ],
            "Resource": "*",
        },
        {
            "Sid": "ManageOmniDomainAccessRole",
            "Effect": "Allow",
            "Action": OMNI_ROLE_MANAGEMENT_ACTIONS,
            "Resource": domain_role,
        },
        {
            "Sid": "PassOmniDomainAccessRoleToCloudWatch",
            "Effect": "Allow",
            "Action": "iam:PassRole",
            "Resource": domain_role,
            "Condition": {
                "StringEquals": {"iam:PassedToService": "cloudwatch.amazonaws.com"}
            },
        },
    ]


def omni_hub_statements(account: str, region: str) -> list[dict[str, Any]]:
    """ADR-15 CloudWatch Omni hub (OmniHubStack) in the Audit/Observability account.

    The space, its roles and keys, Transaction Search and the organization
    centralization rule. Role management is pinned to the exact Omni role
    families and gated on the hub role boundary; passing roles is pinned per
    consuming service. The organization domain itself is the management
    account's (`omni_domain_statements`).
    """
    operator_role = iam_arn(account, "role/CloudWatchOmniOperatorRole")
    # The Region's hub roles only: the evaluation role is named for the Region,
    # and the stack's generated role names start with the stack name, which
    # carries the Region (AgenticAI-Omni-HubStack-<region>-...).
    hub_roles = [
        iam_arn(account, f"role/CloudWatchOmniDatasetIntegrationRole-{region}"),
        iam_arn(account, f"role/service-role/AgentCoreEvaluationRole-omni-{region}"),
        iam_arn(account, f"role/AgenticAI-Omni-HubStack-{region}-*"),
    ]
    # The golden-gate runner (agenticai/omniGoldenGateRunnerPrincipalArns) is
    # assumed by the workload pipeline, never passed to a service.
    runner_role = iam_arn(account, f"role/AgenticAIGoldenGateRunner-{region}")
    omni_roles = [operator_role, *hub_roles]
    bounded_roles = [*hub_roles, runner_role]
    managed_roles = [operator_role, *bounded_roles]
    hub_boundary = iam_arn(account, f"policy/{hub_role_boundary_name(region)}")
    return [
        {
            # Actions with no resource type (Service Authorization Reference):
            # creating the space and its dashboards, listing, Application Signals
            # discovery and Transaction Search; "*" is the only resource they
            # accept, so the request Region keeps them to the hub Region.
            "Sid": "OmniHubUnscoped",
            "Effect": "Allow",
            "Action": [*OMNI_HUB_RESOURCELESS_ACTIONS, *TRANSACTION_SEARCH_ACTIONS],
            "Resource": "*",
            "Condition": {"StringEquals": {"aws:RequestedRegion": region}},
        },
        {
            # Space and dashboard lifecycle and tags: this account's and Region's
            # spaces and dashboards only. The organization domain the space joins
            # is the management account's, read-only.
            "Sid": "ManageOmniHubSpace",
            "Effect": "Allow",
            "Action": [*OMNI_HUB_SPACE_ACTIONS, "cloudwatch:GetDomainForOrganization"],
            "Resource": [
                arn("cloudwatch", region, account, "space/*"),
                arn("cloudwatch", region, account, "omni-dashboard/*"),
                "arn:aws:cloudwatch:*:*:organization-domain/*",
            ],
        },
        {
            "Sid": "OmniCentralizationRule",
            "Effect": "Allow",
            "Action": OMNI_HUB_OBSERVABILITY_ADMIN_ACTIONS,
            "Resource": arn(
                "observabilityadmin",
                region,
                account,
                f"organization-centralization-rule/{OMNI_CENTRALIZATION_RULE_NAME_PREFIX}-{region}",
            ),
        },
        {
            # The operator role: created, changed and deleted only while it
            # carries the AWS-managed Omni boundary, and given only the documented
            # AWS-managed Omni policies; it has no inline policy, so
            # iam:PutRolePolicy is not granted on it.
            "Sid": "BoundedOperatorRole",
            "Effect": "Allow",
            "Action": OPERATOR_ROLE_GATED_ACTIONS,
            "Resource": operator_role,
            "Condition": {
                "StringEquals": {"iam:PermissionsBoundary": OPERATOR_ROLE_BOUNDARY_ARN},
                "StringEqualsIfExists": {"iam:PolicyARN": OPERATOR_ROLE_POLICY_ARNS},
            },
        },
        {
            # Every other hub role: created, changed (permissions, trust,
            # description) and deleted only while it carries this Region's
            # blueprint boundary (CreateRole checks the requested boundary, the
            # other actions the one the role carries).
            "Sid": "BoundedHubRoles",
            "Effect": "Allow",
            "Action": ROLE_BOUNDARY_GATED_ACTIONS,
            "Resource": bounded_roles,
            "Condition": {"StringEquals": {"iam:PermissionsBoundary": hub_boundary}},
        },
        {
            "Sid": "ReadTagHubRoles",
            "Effect": "Allow",
            "Action": ROLE_READ_AND_TAG_ACTIONS,
            "Resource": managed_roles,
        },
        {
            "Sid": "PassHubRoles",
            "Effect": "Allow",
            "Action": "iam:PassRole",
            "Resource": omni_roles,
            "Condition": {
                "StringEquals": {
                    "iam:PassedToService": [
                        "cloudwatch.amazonaws.com",
                        "logs.amazonaws.com",
                        "bedrock-agentcore.amazonaws.com",
                        "logs-centralization.observabilityadmin.amazonaws.com",
                    ]
                }
            },
        },
        {
            "Sid": "OmniServiceLinkedRoles",
            "Effect": "Allow",
            "Action": "iam:CreateServiceLinkedRole",
            "Resource": "*",
            "Condition": {
                "StringEquals": {
                    "iam:AWSServiceName": [
                        "omni.cloudwatch.amazonaws.com",
                        "logs-centralization.observabilityadmin.amazonaws.com",
                    ]
                }
            },
        },
    ]


# AuditStack is instantiated twice: the platform stage (bin, stack id
# AgenticAI-Platform-AuditStack) and the pipeline's Nonprod stage (stack name
# Nonprod-Audit). AWS::Oam::Sink declares cloudFormationSystemTags, so
# CloudFormation stamps aws:cloudformation:stack-name inside CreateSink and the
# sink lifecycle is pinned to those stacks the way the management document pins
# OUs and SCPs. Extend the list when the AuditStack is deployed under another name.
AUDIT_STACK_NAMES = ["AgenticAI-Platform-AuditStack", "Nonprod-Audit"]
# The hub's keys are deployed by operators (OmniHubKeysStack, `omni-hub-keys`
# stage) and carry agenticai:omni-hub=true; OmniHubStack puts the same tag on
# everything it creates. CloudFormation applies no system tags to KMS keys (the
# live AWS::KMS::Key schema sets cloudFormationSystemTags false), so that tag is
# how the audit document recognizes a hub key: the role may use a key that
# carries it (the AWS::CloudWatch::Space handler encrypts with the space key on
# the caller's behalf) and read key metadata, and never creates, tags or changes
# a key. Tagging a key at creation would need kms:TagResource on every key of
# the account and Region (KMS, "Controlling access to tags"), which is the
# claim-any-key path this keeps out of the pipeline role.
OMNI_HUB_OWNERSHIP_TAG = "agenticai:omni-hub"
APPLICATION_SIGNALS_SLR = (
    "role/aws-service-role/application-signals.cloudwatch.amazonaws.com/"
    "AWSServiceRoleForCloudWatchApplicationSignals"
)


def audit_telemetry_statements(account: str, region: str) -> list[dict[str, Any]]:
    """KMS use, Logs, OAM and Transaction Search prerequisites for the Audit account.

    Every action is one the CloudFormation handlers for AWS::Oam::Sink,
    AWS::CloudWatch::Space and AWS::XRay::TransactionSearchConfig call (registry
    schemas plus the Transaction Search prerequisites), pinned to the hub's
    operator-provisioned keys (ownership tag), the AuditStack's sink and the two
    Transaction Search log groups. No AWS::KMS::Key or AWS::KMS::Alias handler
    action is granted: the hub stage imports its keys (`omni-hub-keys`).
    """
    key_any = arn("kms", region, account, "key/*")
    sink_any = arn("oam", region, account, "sink/*")
    return [
        {
            # The AWS::CloudWatch::Space handler encrypts with the space key on the
            # caller's behalf; only keys that carry the ownership tag.
            "Sid": "UseOmniHubKeys",
            "Effect": "Allow",
            "Action": ["kms:Decrypt", "kms:GenerateDataKey"],
            "Resource": key_any,
            "Condition": {
                "StringEquals": {f"aws:ResourceTag/{OMNI_HUB_OWNERSHIP_TAG}": "true"}
            },
        },
        {
            # The Space and TransactionSearchConfig handlers describe the keys they
            # are given; metadata only, no key material and no change.
            "Sid": "ReadKeyMetadata",
            "Effect": "Allow",
            "Action": "kms:DescribeKey",
            "Resource": key_any,
        },
        {
            # Tag-on-create: CloudFormation puts its reserved stack-name tag in the
            # CreateSink request, which nothing else can, so the dependent
            # TagResource is granted only for that request.
            "Sid": "CreateAuditStackOamSink",
            "Effect": "Allow",
            "Action": ["oam:CreateSink", "oam:TagResource"],
            "Resource": "*",
            "Condition": {
                "StringEquals": {f"aws:RequestTag/{CFN_STACK_NAME_TAG}": AUDIT_STACK_NAMES}
            },
        },
        {
            # Everything on an existing sink, pinned to the sinks the two AuditStack
            # deployments created.
            "Sid": "ManageAuditStackOamSink",
            "Effect": "Allow",
            "Action": [
                "oam:DeleteSink",
                "oam:GetSink",
                "oam:GetSinkPolicy",
                "oam:ListTagsForResource",
                "oam:PutSinkPolicy",
                "oam:TagResource",
                "oam:UntagResource",
            ],
            "Resource": sink_any,
            "Condition": {
                "StringEquals": {f"aws:ResourceTag/{CFN_STACK_NAME_TAG}": AUDIT_STACK_NAMES}
            },
        },
        {
            # AWS::XRay::TransactionSearchConfig creates exactly these two log groups.
            "Sid": "TransactionSearchGroups",
            "Effect": "Allow",
            "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutRetentionPolicy"],
            "Resource": [
                arn("logs", region, account, "log-group:aws/spans:*"),
                arn("logs", region, account, "log-group:/aws/application-signals/data:*"),
            ],
        },
        {
            # Transaction Search prerequisites: application-signals:StartDiscovery
            # creates and reads this service-linked role and a CloudTrail channel
            # (each action only matches its own service's ARN).
            "Sid": "AppSignalsPrereqs",
            "Effect": "Allow",
            "Action": [
                "cloudtrail:CreateServiceLinkedChannel",
                "iam:CreateServiceLinkedRole",
                "iam:GetRole",
            ],
            "Resource": [
                iam_arn(account, APPLICATION_SIGNALS_SLR),
                arn(
                    "cloudtrail",
                    region,
                    account,
                    "channel/aws-service-channel/application-signals/*",
                ),
            ],
        },
    ]


# What the hub roles' own policies use (OmniHubSpaceConstruct, the evaluation
# execution role, the centralization tag-propagation role and the golden-gate
# runner), and nothing more: the boundary below is their ceiling. Each action is
# placed by the resource type the Service Authorization Reference gives it: an
# action with no resource type is authorized against "*" only, so pinning it to
# an ARN would silently deny it (IAM policy simulator, 2026-11-24).
HUB_ROLE_LOG_GROUP_ACTIONS = [
    "logs:AssociateKmsKey",
    "logs:CreateLogGroup",
    "logs:CreateLogStream",
    "logs:DescribeLogStreams",
    "logs:FilterLogEvents",
    "logs:GetLogEvents",
    "logs:GetQueryResults",
    "logs:IntegrateWithDataset",
    "logs:ListTagsForResource",
    "logs:PutLogEvents",
    "logs:PutRetentionPolicy",
    "logs:StartQuery",
    "logs:TagResource",
    "logs:UntagResource",
]
# No resource type in the Service Authorization Reference (the JSON service
# reference, confirmed in the IAM policy simulator): StartBatchEvaluation and
# ListBatchEvaluations (the batch-evaluate ARN applies only to Get, Stop and
# Delete), the field-index policy calls, DescribeLogGroups, DescribeQueries and
# StopQuery (GetQueryResults and StartQuery take the log group), PutRecords and
# PutMetricData.
HUB_ROLE_RESOURCELESS_ACTIONS = [
    "cloudwatch:PutMetricData",
    "cloudwatch:PutRecords",
    "logs:DescribeIndexPolicies",
    "logs:DescribeLogGroups",
    "logs:DescribeQueries",
    "logs:PutIndexPolicy",
    "logs:StopQuery",
]
# Resource-less too, but kept to the hub Region through aws:RequestedRegion (the
# golden-gate runner's own statement carries the same condition).
HUB_ROLE_EVALUATION_START_ACTIONS = [
    "bedrock-agentcore:ListBatchEvaluations",
    "bedrock-agentcore:StartBatchEvaluation",
]
HUB_ROLE_EVALUATION_ACTIONS = [
    "bedrock-agentcore:DeleteBatchEvaluation",
    "bedrock-agentcore:GetBatchEvaluation",
    "bedrock-agentcore:GetDataset",
    "bedrock-agentcore:ListDatasetExamples",
    "bedrock-agentcore:ListDatasetVersions",
    "bedrock-agentcore:StopBatchEvaluation",
]


def hub_role_boundary_policy(account: str, region: str) -> dict[str, Any]:
    """Permissions boundary for the roles the Audit account's OmniHubStack creates.

    A boundary grants nothing: it caps what a role's own policies can grant to
    what the hub roles do (Dataset forwarding, evaluations, centralization tag
    propagation, the golden-dataset gate), in this account and Region: log
    groups of the account (any Region, because the tag-propagation role covers a
    backup Region), the account's datasets and batch evaluations, judge models
    and inference profiles, the account's evaluator functions and keys that
    carry the hub ownership tag. Create it once per hub Region in the Audit
    account as `AgenticAI-OmniHubRoleBoundary-<region>` (the document pins that
    Region's resources and IAM policy names are account-wide, so Regions cannot
    share one); the audit document rendered for the same Region refuses to
    create or widen a hub role without it, and never lets it be removed.
    """
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "HubLogGroups",
                "Effect": "Allow",
                "Action": HUB_ROLE_LOG_GROUP_ACTIONS,
                "Resource": f"arn:aws:logs:*:{account}:log-group:*",
            },
            {
                "Sid": "HubResourcelessTelemetry",
                "Effect": "Allow",
                "Action": HUB_ROLE_RESOURCELESS_ACTIONS,
                "Resource": "*",
            },
            {
                "Sid": "HubEvaluationStartAndList",
                "Effect": "Allow",
                "Action": HUB_ROLE_EVALUATION_START_ACTIONS,
                "Resource": "*",
                "Condition": {"StringEquals": {"aws:RequestedRegion": region}},
            },
            {
                "Sid": "HubEvaluations",
                "Effect": "Allow",
                "Action": HUB_ROLE_EVALUATION_ACTIONS,
                "Resource": [
                    arn("bedrock-agentcore", region, account, "dataset/*"),
                    arn("bedrock-agentcore", region, account, "batch-evaluate/*"),
                ],
            },
            {
                "Sid": "HubJudgeModels",
                "Effect": "Allow",
                "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                "Resource": [
                    "arn:aws:bedrock:*::foundation-model/*",
                    arn("bedrock", region, account, "inference-profile/*"),
                    arn("bedrock", region, account, "application-inference-profile/*"),
                ],
            },
            {
                # Code-based evaluators are operator-provisioned functions; only the
                # ones operators tag agenticai:omni-hub=true are inside the ceiling,
                # so a template cannot point a hub role at an unrelated function.
                "Sid": "HubCodeEvaluators",
                "Effect": "Allow",
                "Action": ["lambda:GetFunction", "lambda:InvokeFunction"],
                "Resource": arn("lambda", region, account, "function:*"),
                "Condition": {
                    "StringEquals": {f"aws:ResourceTag/{OMNI_HUB_OWNERSHIP_TAG}": "true"}
                },
            },
            {
                "Sid": "HubKeys",
                "Effect": "Allow",
                "Action": ["kms:Decrypt", "kms:DescribeKey", "kms:Encrypt", "kms:GenerateDataKey*"],
                "Resource": arn("kms", region, account, "key/*"),
                "Condition": {
                    "StringEquals": {f"aws:ResourceTag/{OMNI_HUB_OWNERSHIP_TAG}": "true"}
                },
            },
        ],
    }


def audit_policy(account: str, region: str) -> dict[str, Any]:
    """Audit/Observability account: AuditStack (OAM sink) and the `omni-hub` stage."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            *audit_telemetry_statements(account, region),
            *omni_hub_statements(account, region),
            {
                "Sid": "ReadCdkBootstrapVersion",
                "Effect": "Allow",
                "Action": ["ssm:GetParameter", "ssm:GetParameters"],
                "Resource": arn(
                    "ssm",
                    region,
                    account,
                    "parameter/cdk-bootstrap/hnb659fds/version",
                ),
            },
        ],
    }


def management_policy(
    account: str,
    region: str,
    organization_id: str | None,
    stack_name: str | None,
    scp_account_ids: Sequence[str] = (),
) -> dict[str, Any]:
    """Management account document; the OU/SCP lifecycle needs the organization id."""
    organizations = (
        organizations_statements(
            account,
            organization_id,
            stack_name or MANAGEMENT_STACK_NAME,
            scp_account_ids,
        )
        if organization_id
        else []
    )
    destination_role = iam_arn(account, "role/AgenticAI-LogArchive-CWLDestinationRole")
    provider_role = iam_arn(
        account, "role/Nonprod-LogArchive-CustomS3AutoDeleteObjects*"
    )
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ProvisionGovernanceTelemetryStacks",
                "Effect": "Allow",
                "Action": ["kms:*", "logs:*", "oam:*", "s3:*"],
                "Resource": "*",
            },
            *organizations,
            *omni_domain_statements(account),
            {
                "Sid": "ReadCdkBootstrapVersion",
                "Effect": "Allow",
                "Action": ["ssm:GetParameter", "ssm:GetParameters"],
                "Resource": arn(
                    "ssm",
                    region,
                    account,
                    "parameter/cdk-bootstrap/hnb659fds/version",
                ),
            },
            {
                "Sid": "ProvisionCentralLogStream",
                "Effect": "Allow",
                "Action": [
                    "kinesis:AddTagsToStream",
                    "kinesis:CreateStream",
                    "kinesis:DecreaseStreamRetentionPeriod",
                    "kinesis:DeleteStream",
                    "kinesis:DescribeStream",
                    "kinesis:DescribeStreamSummary",
                    "kinesis:IncreaseStreamRetentionPeriod",
                    "kinesis:ListTagsForStream",
                    "kinesis:RemoveTagsFromStream",
                    "kinesis:StartStreamEncryption",
                    "kinesis:StopStreamEncryption",
                    "kinesis:UpdateShardCount",
                    "kinesis:UpdateStreamMode",
                ],
                "Resource": arn(
                    "kinesis", region, account, "stream/agenticai-central-logs"
                ),
            },
            {
                "Sid": "ManageLogArchiveRoles",
                "Effect": "Allow",
                "Action": LOG_ARCHIVE_ROLE_ACTIONS,
                "Resource": [destination_role, provider_role],
            },
            {
                "Sid": "PassLogArchiveDestinationRoleToCloudWatchLogs",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": destination_role,
                "Condition": {
                    "StringEquals": {"iam:PassedToService": "logs.amazonaws.com"}
                },
            },
            {
                "Sid": "ReadLogArchiveAutoDeleteManagedPolicy",
                "Effect": "Allow",
                "Action": ["iam:GetPolicy", "iam:GetPolicyVersion"],
                "Resource": "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
            },
            {
                "Sid": "PassLogArchiveAutoDeleteProviderRoleToLambda",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": provider_role,
                "Condition": {
                    "StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}
                },
            },
            {
                "Sid": "ManageLogArchiveAutoDeleteProviderFunction",
                "Effect": "Allow",
                "Action": [
                    "lambda:CreateFunction",
                    "lambda:DeleteFunction",
                    "lambda:GetFunction",
                    "lambda:GetFunctionConfiguration",
                    "lambda:GetRuntimeManagementConfig",
                    "lambda:InvokeFunction",
                    "lambda:ListTags",
                    "lambda:PutRuntimeManagementConfig",
                    "lambda:TagResource",
                    "lambda:UntagResource",
                    "lambda:UpdateFunctionCode",
                    "lambda:UpdateFunctionConfiguration",
                ],
                "Resource": arn(
                    "lambda",
                    region,
                    account,
                    "function:Nonprod-LogArchive-CustomS3AutoDeleteObjects*",
                ),
            },
            {
                "Sid": "ReadNamedDeploymentPolicyAttachments",
                "Effect": "Allow",
                "Action": "iam:ListEntitiesForPolicy",
                "Resource": [
                    iam_arn(account, f"policy/{pattern}")
                    for pattern in POLICY_NAME_PATTERNS
                ],
            },
        ],
    }


# Agent Factory Portal (docs/AGENT_FACTORY_PORTAL.md). The portal stages are
# opt-in and separate from the Platform pipeline, so they get their own
# documents instead of widening the `platform` one: `portal` for the Platform
# account (the us-east-1 edge stack and the portal stack share it; IAM is
# global and every regional ARN names its Region), `portal-extension` for what
# that stack has needed since (`portal` is full), `portal-cell` for the roles
# an account deploys for the portal (the read-only fleet reader, and by
# opt-in the containment roles, the external reader and the cost reader), and
# `portal-billing` for the one optional role in the management account.
# CloudFormation truncates the stack name when it generates physical names for
# roles, functions and log groups, so the prefix stops where the shortest
# generated name does.
PORTAL_STACK_PREFIX = "AgenticAI-AgentFactoryPor"
PORTAL_EDGE_REGION = "us-east-1"


def portal_role_arns(account: str) -> list[str]:
    return [
        iam_arn(account, f"role/{PORTAL_STACK_PREFIX}*"),
        iam_arn(account, "role/AgenticAI-PortalApi-*"),
        # Governed actions (opt-in): the registrar and approver functions.
        iam_arn(account, "role/AgenticAI-RegistryRegistrar-*"),
        iam_arn(account, "role/AgenticAI-RegistryApprover-*"),
        iam_arn(account, "role/AgenticAI-PortalContainment-*"),
    ]


def portal_iam_statements(account: str, role_arns: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "Sid": "ManagePortalRoles",
            "Effect": "Allow",
            "Action": named_role_statement(account)["Action"],
            "Resource": role_arns,
        },
        {
            "Sid": "ManagePortalPolicies",
            "Effect": "Allow",
            "Action": managed_policy_actions(),
            "Resource": iam_arn(account, f"policy/{PORTAL_STACK_PREFIX}*"),
        },
    ]


def bootstrap_version_statement(account: str, regions: Sequence[str]) -> dict[str, Any]:
    """Every CDK stack resolves its bootstrap version parameter at deployment."""
    return {
        "Sid": "ReadBootstrapVersion",
        "Effect": "Allow",
        "Action": ["ssm:GetParameter", "ssm:GetParameters"],
        "Resource": [
            arn("ssm", r, account, "parameter/cdk-bootstrap/*/version") for r in regions
        ],
    }


def portal_policy(account: str, region: str) -> dict[str, Any]:
    """Execution policy for the `agent-factory-portal-edge` and `agent-factory-portal` stages."""
    regions = sorted({region, PORTAL_EDGE_REGION})
    role_arns = portal_role_arns(account)
    log_groups = [
        arn("logs", r, account, f"log-group:{name}")
        for r in regions
        for name in (
            f"{PORTAL_STACK_PREFIX}*",
            f"/aws/lambda/{PORTAL_STACK_PREFIX}*",
            "aws-waf-logs-agenticai-portal-*",
        )
    ]
    return {
        "Version": "2012-10-17",
        "Statement": [
            *portal_iam_statements(account, role_arns),
            bootstrap_version_statement(account, regions),
            {
                "Sid": "PassPortalRolesToLambda",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": role_arns,
                "Condition": {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}},
            },
            read_iam_metadata_statement(),
            {
                "Sid": "PortalFunctionsAndLayers",
                "Effect": "Allow",
                "Action": "lambda:*",
                "Resource": [
                    arn("lambda", region, account, f"function:{PORTAL_STACK_PREFIX}*"),
                    arn("lambda", region, account, "layer:*"),
                ],
            },
            {
                "Sid": "PortalBuckets",
                "Effect": "Allow",
                "Action": "s3:*",
                "Resource": [
                    "arn:aws:s3:::agenticai-agentfactory*",
                    "arn:aws:s3:::agenticai-agentfactory*/*",
                ],
            },
            {
                "Sid": "ReadCdkAssets",
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:GetBucketLocation", "s3:ListBucket"],
                "Resource": [
                    f"arn:aws:s3:::cdk-*-assets-{account}-{region}",
                    f"arn:aws:s3:::cdk-*-assets-{account}-{region}/*",
                ],
            },
            {
                "Sid": "PortalLogGroups",
                "Effect": "Allow",
                "Action": "logs:*",
                "Resource": [*log_groups, *(f"{group}:*" for group in log_groups)],
            },
            {
                "Sid": "PortalRegionalServices",
                "Effect": "Allow",
                "Action": [
                    "apigateway:*",
                    "cognito-idp:*",
                    # API Gateway and AWS WAF access logging are log deliveries;
                    # these actions have no resource type.
                    "logs:CreateLogDelivery",
                    "logs:DeleteLogDelivery",
                    "logs:GetLogDelivery",
                    "logs:ListLogDeliveries",
                    "logs:UpdateLogDelivery",
                    "logs:DescribeLogGroups",
                    "logs:DescribeResourcePolicies",
                    "logs:PutResourcePolicy",
                    "logs:DeleteResourcePolicy",
                    "wafv2:*",
                ],
                "Resource": "*",
                "Condition": {"StringEquals": {"aws:RequestedRegion": regions}},
            },
            {
                # The portal stacks never create, tag or change a key: an
                # optional log-encryption key is provisioned by operators and
                # passed as context, so the role only reads key metadata and
                # lets CloudWatch Logs associate the key with a log group.
                "Sid": "DescribeOperatorProvidedKeys",
                "Effect": "Allow",
                "Action": "kms:DescribeKey",
                "Resource": [arn("kms", r, account, "key/*") for r in regions],
            },
            {
                # Registration audit trail (opt-in governed actions).
                "Sid": "PortalAuditTable",
                "Effect": "Allow",
                "Action": [
                    "dynamodb:CreateTable",
                    "dynamodb:DeleteTable",
                    "dynamodb:DescribeTable",
                    "dynamodb:UpdateTable",
                    "dynamodb:DescribeContinuousBackups",
                    "dynamodb:UpdateContinuousBackups",
                    "dynamodb:DescribeTimeToLive",
                    "dynamodb:ListTagsOfResource",
                    "dynamodb:TagResource",
                    "dynamodb:UntagResource",
                ],
                "Resource": arn("dynamodb", region, account, f"table/{PORTAL_STACK_PREFIX}*"),
            },
            {
                # Background containment sweeps: one queue, its dead-letter
                # queue and the alarm on it. Names are generated from the
                # stack name.
                "Sid": "PortalSweepQueuesAndAlarm",
                "Effect": "Allow",
                "Action": [
                    "sqs:CreateQueue",
                    "sqs:DeleteQueue",
                    "sqs:GetQueueAttributes",
                    "sqs:GetQueueUrl",
                    "sqs:SetQueueAttributes",
                    "sqs:ListQueueTags",
                    "sqs:TagQueue",
                    "sqs:UntagQueue",
                    "cloudwatch:PutMetricAlarm",
                    "cloudwatch:DescribeAlarms",
                    "cloudwatch:DeleteAlarms",
                    "cloudwatch:TagResource",
                    "cloudwatch:UntagResource",
                ],
                "Resource": [
                    arn("sqs", region, account, f"{PORTAL_STACK_PREFIX}*"),
                    arn("cloudwatch", region, account, f"alarm:{PORTAL_STACK_PREFIX}*"),
                ],
            },
            {
                # The queue is the only event source of the sweeper function.
                "Sid": "PortalSweeperEventSource",
                "Effect": "Allow",
                "Action": [
                    "lambda:CreateEventSourceMapping",
                    "lambda:UpdateEventSourceMapping",
                    "lambda:DeleteEventSourceMapping",
                ],
                "Resource": "*",
                "Condition": {
                    "ArnLike": {
                        "lambda:FunctionArn": arn("lambda", region, account, f"function:{PORTAL_STACK_PREFIX}*")
                    }
                },
            },
            {
                # CloudFormation tags the mapping it creates. A mapping has a
                # generated id, so its tags cannot be scoped by name, and the
                # function condition above does not apply to tagging.
                "Sid": "PortalSweeperEventSourceTags",
                "Effect": "Allow",
                "Action": ["lambda:TagResource", "lambda:UntagResource", "lambda:ListTags"],
                "Resource": arn("lambda", region, account, "event-source-mapping:*"),
            },
            {
                # CloudFormation reads a mapping back after deleting it, and
                # the delete finishes only when that read answers "not found".
                # For a mapping that no longer exists Lambda authorizes the
                # read against "*" (measured: a statement on the mapping ARN
                # pattern, and one conditioned on the function, were both
                # refused), so this read-only action is not scoped.
                "Sid": "ReadEventSourceMappings",
                "Effect": "Allow",
                "Action": "lambda:GetEventSourceMapping",
                "Resource": "*",
            },
            {
                "Sid": "PortalDistribution",
                "Effect": "Allow",
                "Action": "cloudfront:*",
                "Resource": "*",
            },
            {
                "Sid": "ReadRegistryParameters",
                "Effect": "Allow",
                "Action": ["ssm:GetParameter", "ssm:GetParameters"],
                "Resource": arn("ssm", region, account, "parameter/agenticai/registry/v1/*"),
            },
        ],
    }


# Secrets the portal stack creates carry this name prefix
# (`agenticai-portal-<env>/origin-verify/g<generation>`). It is a name, never
# a value, and the identifier says so: static analysis takes a variable with
# "secret" in its name for a secret, and the rendered document is printed.
PORTAL_ORIGIN_VERIFY_NAME_PREFIX = "agenticai-portal-"

# What the AWS::Events::Rule handlers call for a rule with a Lambda target and
# tags (create, read, update and delete in the type's registry schema), apart
# from events:PutTargets, which has a statement of its own, and iam:PassRole,
# which a rule without a role never needs. events:ListRules is the type's list
# handler and is not called for a stack operation.
PORTAL_SCHEDULE_ACTIONS = [
    "events:DeleteRule",
    "events:DescribeRule",
    "events:ListTagsForResource",
    "events:ListTargetsByRule",
    "events:PutRule",
    "events:RemoveTargets",
    "events:TagResource",
    "events:UntagResource",
]


# The roles of the governed decisions the portal stack gained after `portal`
# was full: release approval and change proposals (both opt-in). Each is the
# role of one AWS Lambda function of the portal stack, named as
# packages/agent-factory-portal/src/naming.ts names it, with the environment
# in place of the `*`. The `portal` document names every other role of the
# stack; these three are named here and nowhere else.
PORTAL_GOVERNANCE_ROLE_NAMES = (
    "AgenticAI-PortalReleaseApprover-*",
    "AgenticAI-PortalProposer-*",
    "AgenticAI-PortalChangeApprover-*",
)


def portal_extension_policy(account: str, region: str) -> dict[str, Any]:
    """Second execution policy for the `agent-factory-portal` stage.

    The `portal` document has no room left, so what the portal stack needs
    beyond it is rendered here and attached to the same CloudFormation
    execution role as a second managed policy. Statements for later portal
    features belong in this document too.

    It also grants the table handler permission to enable expiration on the
    Registry descriptor cache. Both the cache refresh and the cost collector
    use the scoped Portal schedule permissions below.

    The origin secret: the value Amazon CloudFront adds to every request it
    sends to the portal API, kept as generations of AWS Secrets Manager
    secrets. Everything else that feature creates (the authorizer function
    and its role, the API Gateway authorizers, the distribution's API
    behaviour, the web ACL rules) is covered by `portal`.

    The schedule of the cost collector (opt-in, `agenticai/portalCost=true`):
    one Amazon EventBridge rule of the default event bus, which the stack
    names `AgenticAI-AgentFactoryPortalCost-<environment>`. The actions are
    the ones the AWS::Events::Rule handlers call (its registry schema, read
    2026-11-30), without `iam:PassRole`: the rule invokes the collector
    through the function's resource policy and has no role. The rule may
    target the portal's own functions and nothing else. Everything else the
    cost feature creates is covered by `portal`: the collector's role
    (`AgenticAI-AgentFactoryPortalCost-<environment>`, under the stack
    prefix), its function, log group and alarm, and the snapshot table.

    The roles of the governed decisions (opt-in,
    `agenticai/portalReleaseApproval=true` and
    `agenticai/portalChangeProposals=true`): the role of the release approval
    function and the roles of the two proposal functions, by name
    (`PORTAL_GOVERNANCE_ROLE_NAMES`). The role may create, change and delete
    those roles and pass them to AWS Lambda, and to no other service: the
    same two statements `portal` holds for the roles it names. It gains no
    action on a pipeline, on the audit table's data or on a Registry: what
    those functions may do is in the managed policies of the stack, which
    `portal` holds by the stack's prefix, like their functions, log groups
    and routes.
    """
    rule = arn("events", region, account, f"rule/{PORTAL_STACK_PREFIX}*")
    governance_roles = [iam_arn(account, f"role/{name}") for name in PORTAL_GOVERNANCE_ROLE_NAMES]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                # Create and delete a generation, and read it back.
                # CloudFormation resolves the dynamic reference that hands the
                # value to the distribution with GetSecretValue. No action
                # here changes the value or the resource policy of a secret.
                "Sid": "PortalOriginSecrets",
                "Effect": "Allow",
                "Action": [
                    "secretsmanager:CreateSecret",
                    "secretsmanager:DeleteSecret",
                    "secretsmanager:DescribeSecret",
                    "secretsmanager:GetSecretValue",
                    "secretsmanager:TagResource",
                    "secretsmanager:UntagResource",
                ],
                "Resource": arn(
                    "secretsmanager", region, account, f"secret:{PORTAL_ORIGIN_VERIFY_NAME_PREFIX}*"
                ),
            },
            {
                # The service generates the value; this action has no
                # resource type.
                "Sid": "GenerateOriginSecret",
                "Effect": "Allow",
                "Action": "secretsmanager:GetRandomPassword",
                "Resource": "*",
                "Condition": {"StringEquals": {"aws:RequestedRegion": region}},
            },
            {
                # Create, change, tag and delete the portal's schedule, and
                # read it back. Nothing here starts, stops or reads a rule of
                # another name, or puts an event on a bus.
                "Sid": "PortalSchedule",
                "Effect": "Allow",
                "Action": PORTAL_SCHEDULE_ACTIONS,
                "Resource": rule,
            },
            {
                "Sid": "ExpireRegistryDescriptors",
                "Effect": "Allow",
                "Action": "dynamodb:UpdateTimeToLive",
                "Resource": [
                    arn("dynamodb", region, account, f"table/AgenticAI-AgentFactoryPortal-{environment}-RegistryCacheDescriptors")
                    for environment in ("nonprod", "prod")
                ],
            },
            {
                # What the schedule invokes. Without the condition a role that
                # may put targets on a rule may name any target of the account
                # (documented). Every target must be a function of the portal
                # stack, and the request must name one: ForAllValues alone
                # would also be true for a request that names none.
                "Sid": "PortalScheduleTargets",
                "Effect": "Allow",
                "Action": "events:PutTargets",
                "Resource": rule,
                "Condition": {
                    "ForAllValues:ArnLike": {
                        "events:TargetArn": arn(
                            "lambda", region, account, f"function:{PORTAL_STACK_PREFIX}*"
                        )
                    },
                    "Null": {"events:TargetArn": "false"},
                },
            },
            {
                # The roles of the release approval function and of the two
                # proposal functions: the lifecycle `portal` holds for the
                # roles it names, for three more names.
                "Sid": "ManagePortalGovernanceRoles",
                "Effect": "Allow",
                "Action": named_role_statement(account)["Action"],
                "Resource": governance_roles,
            },
            {
                # Handed to the functions of the stack and to nothing else:
                # the schedule above has no role, and no other service is
                # passed one.
                "Sid": "PassPortalGovernanceRolesToLambda",
                "Effect": "Allow",
                "Action": "iam:PassRole",
                "Resource": governance_roles,
                "Condition": {"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}},
            },
        ],
    }


def portal_cell_policy(account: str, region: str) -> dict[str, Any]:
    """Execution policy for the `agent-factory-portal-fleet-reader` stage.

    The document also covers the two sets of reads a cell can add to its
    reader (`agenticai/portalPostureReads`, `agenticai/portalDataAccessReads`)
    and needs no statement for them: each is one more managed policy on the
    reader role that is already here. CloudFormation names such a policy
    after the stack, so `ManagePortalPolicies` holds creating, changing and
    deleting it, and `ManagePortalRoles` holds attaching it to the role and
    detaching it. Give one of those policies a name of its own and this
    document no longer covers it.

    It also covers the `agent-factory-portal-cost-reader` stage, with which an
    account lets the portal's scheduled cost collector read its cost: one more
    role, `AgenticAI-PortalCostReader-<environment>`, and its one managed
    policy, named after the stack like the others. An account that had this
    document attached before the cost reader existed attaches it again before
    it deploys that stage.
    """
    return {
        "Version": "2012-10-17",
        "Statement": [
            *portal_iam_statements(
                account,
                [
                    iam_arn(account, "role/AgenticAI-PortalFleetReader-*"),
                    # Opt-in per cell: containment authority and the external
                    # inventory reader.
                    iam_arn(account, "role/AgenticAI-PortalContainmentTarget-*"),
                    iam_arn(account, "role/AgenticAI-ExternalInventoryReader-*"),
                    # Opt-in per account: billed cost for the portal's collector.
                    iam_arn(account, "role/AgenticAI-PortalCostReader-*"),
                ],
            ),
            bootstrap_version_statement(account, [region]),
            read_iam_metadata_statement(),
        ],
    }


def portal_payer_policy(account: str, region: str) -> dict[str, Any]:
    """Execution policy for the `agent-factory-portal-billing-reader` stage.

    The document is `portal-billing`; the function is named for the account
    it is for, because static analysis takes the result of a function with
    "billing" in its name for private data, and this is a policy document.

    That stage is deployed in the management (payer) account and creates one
    role, `AgenticAI-PortalBillingTagReader-<environment>`, with one managed
    policy named after the stack. The document manages that role and those
    policies and nothing else: it is the cell document with one role name, so
    the management account's execution role cannot create a fleet reader, a
    containment target or a cost reader there. It holds no billing action and
    no Organizations action.
    """
    return {
        "Version": "2012-10-17",
        "Statement": [
            *portal_iam_statements(
                account,
                [iam_arn(account, "role/AgenticAI-PortalBillingTagReader-*")],
            ),
            bootstrap_version_statement(account, [region]),
            read_iam_metadata_statement(),
        ],
    }


def connection_arn(value: str, account: str) -> str:
    pattern = re.compile(
        rf"^arn:aws:(?:codeconnections|codestar-connections):[a-z0-9-]+:{account}:connection/[A-Za-z0-9-]+$"
    )
    if not pattern.fullmatch(value):
        raise argparse.ArgumentTypeError(
            "connection ARN must be a connection in the Platform account"
        )
    return value


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("account_role", choices=ROLES)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--target-account-id", action="append", default=[])
    parser.add_argument("--connection-arn")
    parser.add_argument(
        "--organization-id",
        help="AWS Organization id (o-...). Management policy only: adds the OU and "
        "SCP lifecycle pinned to that organization. Without it the document "
        "cannot deploy the OU/SCP stage.",
    )
    parser.add_argument(
        "--stack-name",
        help="CloudFormation stack name of the management stage (default "
        f"{MANAGEMENT_STACK_NAME}; needs --organization-id). The management "
        "policy lets the role create OUs and SCPs only for this stack and "
        "change only the ones it created.",
    )
    parser.add_argument(
        "--scp-account-id",
        action="append",
        default=[],
        help="A member account the management stage attaches an SCP to directly "
        "(repeat for each account; needs --organization-id). Name the accounts "
        "of agenticai/tenantTagGuardAccountIds. The management policy then "
        "lets the role attach and detach the stack's own SCPs on exactly "
        "these accounts. '*' alone names every account of the organization, "
        "for more accounts than the document has room to name.",
    )
    parser.add_argument("--application-id", default="demo")
    parser.add_argument("--tenant-id", default="demo")
    parser.add_argument("--agent-id", default="primary")
    parser.add_argument("--cost-centre", default="engineering")
    args = parser.parse_args()
    if not ACCOUNT_ID.fullmatch(args.account_id):
        parser.error("--account-id must be a 12-digit AWS account id")
    if not REGION.fullmatch(args.region):
        parser.error("--region must be a concrete AWS Region code")
    if any(not ACCOUNT_ID.fullmatch(item) for item in args.target_account_id):
        parser.error("every --target-account-id must be a 12-digit AWS account id")
    if args.account_role == "platform":
        if not args.target_account_id:
            parser.error("platform policy requires at least one --target-account-id")
        if not args.connection_arn:
            parser.error("platform policy requires --connection-arn")
        try:
            args.connection_arn = connection_arn(args.connection_arn, args.account_id)
        except argparse.ArgumentTypeError as error:
            parser.error(str(error))
    elif args.target_account_id or args.connection_arn:
        parser.error(
            "target accounts and connection ARN apply only to the platform policy"
        )
    if args.account_role == "management":
        if args.organization_id and not ORGANIZATION_ID.fullmatch(args.organization_id):
            parser.error("--organization-id must look like o-xxxxxxxxxx")
        if args.stack_name is not None and not args.organization_id:
            parser.error("--stack-name needs --organization-id")
        if args.organization_id and args.stack_name is None:
            args.stack_name = MANAGEMENT_STACK_NAME
        if args.stack_name is not None and not STACK_NAME.fullmatch(args.stack_name):
            parser.error("--stack-name must be a CloudFormation stack name")
        if args.scp_account_id and not args.organization_id:
            parser.error("--scp-account-id needs --organization-id")
        if EVERY_ACCOUNT in args.scp_account_id:
            if set(args.scp_account_id) != {EVERY_ACCOUNT}:
                parser.error(
                    f"--scp-account-id {EVERY_ACCOUNT} already names every account; "
                    "do not combine it with account ids"
                )
            print(
                f"note: --scp-account-id {EVERY_ACCOUNT} lets the role attach the "
                "OrgStack's SCPs directly to every account of the organization. "
                "Name the accounts instead when the document has room for them.",
                file=sys.stderr,
            )
        elif any(not ACCOUNT_ID.fullmatch(item) for item in args.scp_account_id):
            parser.error(
                "every --scp-account-id must be a 12-digit AWS account id "
                f"(or {EVERY_ACCOUNT} alone, for every account)"
            )
        if args.account_id in args.scp_account_id:
            parser.error(
                "--scp-account-id must name member accounts: a service control policy "
                "does not bind the management account"
            )
        if not args.organization_id:
            print(
                "note: no --organization-id, so the management document carries no "
                "OU/SCP lifecycle and cannot deploy the OrgStack. Create the "
                "Organization first, then re-render with its id.",
                file=sys.stderr,
            )
    elif args.organization_id or args.stack_name:
        parser.error(
            "--organization-id and --stack-name apply only to the management policy"
        )
    elif args.scp_account_id:
        parser.error("--scp-account-id applies only to the management policy")
    return args


def policy_size(policy: dict[str, Any]) -> int:
    """Characters IAM counts toward the managed-policy limit (whitespace excluded)."""
    return len(json.dumps(policy, separators=(",", ":"), sort_keys=True))


def render(args: argparse.Namespace) -> dict[str, Any]:
    if args.account_role == "workstream":
        return workstream_policy(args.account_id)
    if args.account_role == "management":
        return management_policy(
            args.account_id,
            args.region,
            args.organization_id,
            args.stack_name,
            args.scp_account_id,
        )
    if args.account_role == "audit":
        return audit_policy(args.account_id, args.region)
    if args.account_role == "hub-role-boundary":
        return hub_role_boundary_policy(args.account_id, args.region)
    if args.account_role == "portal":
        return portal_policy(args.account_id, args.region)
    if args.account_role == "portal-extension":
        return portal_extension_policy(args.account_id, args.region)
    if args.account_role == "portal-cell":
        return portal_cell_policy(args.account_id, args.region)
    if args.account_role == "portal-billing":
        return portal_payer_policy(args.account_id, args.region)
    return platform_policy(
        args.account_id,
        args.region,
        sorted(set(args.target_account_id)),
        args.connection_arn,
        args.application_id,
        args.tenant_id,
        args.agent_id,
        args.cost_centre,
    )


def main() -> None:
    args = parse_args()
    policy = render(args)
    size = policy_size(policy)
    if size > IAM_MANAGED_POLICY_MAX_CHARS:
        named_accounts = [item for item in args.scp_account_id if item != EVERY_ACCOUNT]
        hint = (
            f" The accounts named with --scp-account-id ({len(set(named_accounts))}) "
            f"do not fit: name fewer, or pass --scp-account-id '{EVERY_ACCOUNT}' for "
            "every account of the organization."
            if named_accounts
            else ""
        )
        raise SystemExit(
            f"rendered policy is {size} characters without whitespace; IAM managed "
            f"policies allow {IAM_MANAGED_POLICY_MAX_CHARS}. Trim or split the role "
            f"before creating the policy.{hint}"
        )
    print(json.dumps(policy, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
