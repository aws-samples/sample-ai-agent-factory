# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Organizations reads (platform account, the function's own role): the service control policies on an account.

Three reads, and only for an account that several tenants share: the
account's parents up to the root, the service control policies attached to
the account and to each parent, and the content of each. They say whether
the tenant-tag guard is attached (``portal_api/tenant_guard.py``).

AWS Organizations serves these reads to the management account of the
organization and to a member account that is a delegated administrator for
an AWS service, and to no other account. A portal whose account is neither,
an account that is not in the portal's organization, and any other failure
all give the state ``unknown`` with the reason. Nothing here raises, and
nothing here changes an organization.

An AWS managed policy (``FullAWSAccess``) is skipped: its ARN names no
organization, the portal's role may not read it, and it is never the guard.
"""

from __future__ import annotations

import logging
from typing import Any

from portal_api import tenant_guard
from portal_api.aws.session import error_code, paginate
from portal_api.tenant_guard import AttachedPolicy, Status

logger = logging.getLogger(__name__)

# An account, at most five levels of organizational units, and the root.
MAX_LEVELS = 7
SERVICE_CONTROL_POLICY = "SERVICE_CONTROL_POLICY"
# AWS Organizations has one endpoint for a partition. The Region its requests are signed for.
ENDPOINT_REGION = {"aws": "us-east-1", "aws-cn": "cn-northwest-1", "aws-us-gov": "us-gov-west-1"}

NOT_AN_ADMINISTRATOR = (
    "AWS Organizations refused the read ({code}). It serves it to the management account of the organization "
    "and to a delegated administrator, and the portal's role needs the three Organizations reads."
)
NOT_IN_AN_ORGANIZATION = "The portal's account is not a member of an organization, so no policy could be read."
NOT_IN_THIS_ORGANIZATION = (
    "This account is not in the organization of the portal's account, so its policies could not be read."
)
NOT_READ = "AWS Organizations could not be read ({code})."


def endpoint_region(partition: str, fallback: str) -> str:
    """The Region to make the Organizations client for. An unknown partition uses the portal's own Region."""
    return ENDPOINT_REGION.get(partition, fallback)


def attached_policies(client: Any, account_id: str) -> list[AttachedPolicy]:
    """The service control policies on an account and on each of its parents, nearest first. Raises on failure."""
    policies: list[AttachedPolicy] = []
    read: dict[str, str] = {}  # the content of each policy, read once however often it is attached
    target, level = account_id, tenant_guard.ON_ACCOUNT
    for _ in range(MAX_LEVELS):
        for summary in paginate(
            client, "list_policies_for_target", "Policies", TargetId=target, Filter=SERVICE_CONTROL_POLICY
        ):
            policy_id = summary.get("Id")
            if summary.get("AwsManaged") is True or not policy_id:
                continue
            if policy_id not in read:
                described = client.describe_policy(PolicyId=policy_id).get("Policy") or {}
                read[policy_id] = str(described.get("Content") or "")
            policies.append(
                AttachedPolicy(name=str(summary.get("Name") or policy_id), attached_to=level, content=read[policy_id])
            )
        if level == tenant_guard.ON_ROOT:
            break
        parents = paginate(client, "list_parents", "Parents", ChildId=target)
        if not parents:
            break
        target = parents[0]["Id"]
        level = tenant_guard.ON_ROOT if parents[0].get("Type") == "ROOT" else tenant_guard.ON_UNIT
    return policies


def guard_status(client: Any, account_id: str, checked_at: str) -> Status:
    """Whether the tenant-tag guard is on this account or above it. Never raises: a failure is ``unknown``."""
    try:
        policies = attached_policies(client, account_id)
    except Exception as exc:  # noqa: BLE001 - said as unknown, with the error code and nothing else
        code = error_code(exc)
        logger.warning("The service control policies of an account could not be read: %s", code)
        if code in ("AccessDeniedException", "AccessDenied"):
            return tenant_guard.unknown(checked_at, NOT_AN_ADMINISTRATOR.format(code=code))
        if code == "AWSOrganizationsNotInUseException":
            return tenant_guard.unknown(checked_at, NOT_IN_AN_ORGANIZATION)
        if code in ("ChildNotFoundException", "TargetNotFoundException"):
            return tenant_guard.unknown(checked_at, NOT_IN_THIS_ORGANIZATION)
        return tenant_guard.unknown(checked_at, NOT_READ.format(code=code))
    return tenant_guard.evaluate(policies, checked_at)
