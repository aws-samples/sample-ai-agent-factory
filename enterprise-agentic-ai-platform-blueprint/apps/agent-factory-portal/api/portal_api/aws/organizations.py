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

**The management account.** A service control policy has no effect on the
users and roles of the organization's management account (AWS Organizations
User Guide, "SCP effects on permissions"). The guard attached to that
account, or to a parent of it, would look attached and bind nobody. The
ARN of every policy an organization owns names the management account
(``arn:<partition>:organizations::<management account>:policy/...``), and
the list of the policies on a target returns that ARN, so the reads above
already say which account that is: no further read and no further
permission. An account that is the management account is reported as
``not_found``, with that reason, whatever is attached.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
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
# The ARN of a policy that an organization owns. Its account field is the organization's management account.
_OWNED_POLICY = re.compile(r"arn:[a-z0-9-]{1,20}:organizations::(?P<account>[0-9]{12}):policy/.{1,300}", re.ASCII)


def endpoint_region(partition: str, fallback: str) -> str:
    """The Region to make the Organizations client for. An unknown partition uses the portal's own Region."""
    return ENDPOINT_REGION.get(partition, fallback)


@dataclass(frozen=True)
class PoliciesRead:
    """What was read for one account: the policies on it and on its parents, and whose organization it is."""

    policies: list[AttachedPolicy] = field(default_factory=list)  # nearest first
    # The management account of the organization, as the ARNs of the policies name it. Empty when no
    # policy the organization owns is attached anywhere on the way to the root.
    management_accounts: frozenset[str] = frozenset()


def read_policies(client: Any, account_id: str) -> PoliciesRead:
    """The service control policies on an account and on each of its parents, nearest first. Raises on failure."""
    policies: list[AttachedPolicy] = []
    read: dict[str, str] = {}  # the content of each policy, read once however often it is attached
    owners: set[str] = set()
    target, level = account_id, tenant_guard.ON_ACCOUNT
    for _ in range(MAX_LEVELS):
        for summary in paginate(
            client, "list_policies_for_target", "Policies", TargetId=target, Filter=SERVICE_CONTROL_POLICY
        ):
            policy_id = summary.get("Id")
            if summary.get("AwsManaged") is True or not policy_id:
                continue
            owned = _OWNED_POLICY.fullmatch(str(summary.get("Arn") or ""))
            if owned:
                owners.add(owned.group("account"))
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
    return PoliciesRead(policies=policies, management_accounts=frozenset(owners))


def attached_policies(client: Any, account_id: str) -> list[AttachedPolicy]:
    """The service control policies on an account and on each of its parents, nearest first. Raises on failure."""
    return read_policies(client, account_id).policies


def guard_status(client: Any, account_id: str, checked_at: str, partition: str = "aws") -> Status:
    """Whether the tenant-tag guard is on this account or above it. Never raises: a failure is ``unknown``.

    ``partition`` is the partition of the account: the guard counts when
    its statements are attached in the form that matches resources there.
    Nothing is asked of AWS Organizations when this package holds no copy
    of the guard's statements: there is then nothing to look for.
    """
    guard = tenant_guard.load_guard()
    if guard is None:
        return tenant_guard.unknown(checked_at, tenant_guard.NO_STATEMENTS)
    try:
        read = read_policies(client, account_id)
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
    if account_id in read.management_accounts:
        # What is attached is not looked at: on this account it binds nobody.
        return tenant_guard.not_bound(checked_at)
    return tenant_guard.evaluate(read.policies, checked_at, guard=guard, partition=partition)
