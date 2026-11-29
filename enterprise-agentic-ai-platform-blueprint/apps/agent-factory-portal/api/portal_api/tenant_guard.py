# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Whether the tenant-tag guard is attached to an account that several tenants share. Pure rules, no AWS call.

In an account and Region for which the cells name more than one tenant, the
account does not say whose a Runtime is: the portal takes the tenant from
the Runtime's own ``tenant-id`` tag (``authorities.tenant_for``). The tag is
then an authority, and the blueprint guards it with a service control
policy, SCP-14 of the management stage, attached to the accounts the
operator names.

The portal reports whether that guard is there. It reports, and nothing
else: who may contain an agent, and who reads it, do not depend on the
answer.

- ``verified``: every statement of the guard was found in a service control
  policy attached to the account or to one of its parents. A ``Deny`` in a
  policy on any of them applies to the account, so the statements may be
  spread over several policies.
- ``not_found``: the policies were read and one statement or more is not
  among them. A statement counts only when it is equal to the guard's:
  the same effect, actions, resources and conditions. One that carries the
  guard's name and differs (an exemption that was added, another tag key)
  is not the guard's, and the detail says so.
- ``unknown``: the policies could not be read
  (``portal_api/aws/organizations.py``).

``STATEMENTS`` are the guard's statements as ``packages/organizations``
renders them. The file ``tests/fixtures/tenant-tag-guard.json`` is written
from that TypeScript by the blueprint's conformance suite, and a test here
holds this module equal to the file, so the two cannot drift apart.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

VERIFIED = "verified"
NOT_FOUND = "not_found"
UNKNOWN = "unknown"

# Where a policy is attached, as seen from the account.
ON_ACCOUNT = "account"
ON_UNIT = "ou"
ON_ROOT = "root"

TAG_KEY = "tenant-id"
_RUNTIMES = "arn:aws:bedrock-agentcore:*:*:runtime/*"
_TAG_ACTIONS = ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"]
_NAMES_THE_TAG = {"aws:TagKeys": [TAG_KEY]}
_OWN_TENANT = "${aws:PrincipalTag/tenant-id}"

# The statements of the tenant-tag guard, in the order the policy carries them.
STATEMENTS: tuple[dict[str, Any], ...] = (
    {
        "Sid": "TheTenantTagStaysWithItsTenant",
        "Effect": "Deny",
        "Action": _TAG_ACTIONS,
        "Resource": _RUNTIMES,
        "Condition": {
            "ForAnyValue:StringEquals": _NAMES_THE_TAG,
            "StringNotEquals": {"aws:ResourceTag/tenant-id": _OWN_TENANT},
        },
    },
    {
        "Sid": "TheTenantTagIsSetToItsOwnTenant",
        "Effect": "Deny",
        "Action": "bedrock-agentcore:TagResource",
        "Resource": _RUNTIMES,
        "Condition": {
            "Null": {"aws:RequestTag/tenant-id": "false"},
            "StringNotEquals": {"aws:RequestTag/tenant-id": _OWN_TENANT},
        },
    },
    {
        "Sid": "OnlyATenantPrincipalChangesTheTenantTag",
        "Effect": "Deny",
        "Action": _TAG_ACTIONS,
        "Resource": _RUNTIMES,
        "Condition": {
            "ForAnyValue:StringEquals": _NAMES_THE_TAG,
            "Null": {"aws:PrincipalTag/tenant-id": "true"},
        },
    },
    {
        "Sid": "TheTenantTagHasOneSpelling",
        "Effect": "Deny",
        "Action": _TAG_ACTIONS,
        "Resource": _RUNTIMES,
        "Condition": {
            "ForAnyValue:StringEqualsIgnoreCase": _NAMES_THE_TAG,
            "ForAllValues:StringNotEquals": _NAMES_THE_TAG,
        },
    },
    {
        "Sid": "ATenantPrincipalNamesOnlyItsOwnTenant",
        "Effect": "Deny",
        "Action": ["iam:TagRole", "iam:TagUser", "sts:TagSession"],
        "Resource": "*",
        "Condition": {
            "Null": {"aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false"},
            "StringNotEquals": {"aws:RequestTag/tenant-id": _OWN_TENANT},
        },
    },
    {
        "Sid": "ATenantPrincipalDoesNotRemoveATenant",
        "Effect": "Deny",
        "Action": ["iam:UntagRole", "iam:UntagUser"],
        "Resource": "*",
        "Condition": {
            "ForAnyValue:StringEqualsIgnoreCase": _NAMES_THE_TAG,
            "Null": {"aws:PrincipalTag/tenant-id": "false"},
        },
    },
    {
        "Sid": "WhatATenantPrincipalCreatesIsItsTenants",
        "Effect": "Deny",
        "Action": ["iam:CreateRole", "iam:CreateUser"],
        "Resource": "*",
        "Condition": {
            "Null": {"aws:PrincipalTag/tenant-id": "false"},
            "StringNotEquals": {"aws:RequestTag/tenant-id": _OWN_TENANT},
        },
    },
)

# The elements a statement of the guard has. One with any other element is not the guard's.
_ELEMENTS = frozenset({"Sid", "Effect", "Action", "Resource", "Condition"})

Normalised = tuple[str, tuple[str, ...], tuple[str, ...], str]


def _values(value: Any, lower: bool = False) -> tuple[str, ...] | None:
    """A string or a list of strings as a sorted tuple, each once. ``None`` for anything else, and for nothing."""
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items or not all(isinstance(item, str) for item in items):
        return None
    return tuple(sorted({item.lower() if lower else item for item in items}))


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return value if isinstance(value, str) else json.dumps(value)


def _condition(condition: Any) -> str | None:
    """A condition block in one spelling: each value a sorted list of strings, the keys in order."""
    if not isinstance(condition, dict):
        return None
    canonical: dict[str, dict[str, list[str]]] = {}
    for operator, keys in condition.items():
        if not isinstance(keys, dict):
            return None
        canonical[operator] = {
            key: sorted({_scalar(item) for item in (value if isinstance(value, list) else [value])})
            for key, value in keys.items()
        }
    return json.dumps(canonical, sort_keys=True, separators=(",", ":"))


def normalise(statement: Any) -> Normalised | None:
    """A statement without its name and in one spelling, or ``None`` when it cannot be one of the guard's.

    The name (``Sid``) is not part of it. Action names are compared in any
    case, as IAM compares them. An action or a resource given once or as a
    list of one is the same, and so is the order of a list.
    """
    if not isinstance(statement, dict) or not set(statement) <= _ELEMENTS:
        return None
    effect = statement.get("Effect")
    actions = _values(statement.get("Action"), lower=True)
    resources = _values(statement.get("Resource"))
    condition = _condition(statement.get("Condition"))
    if not isinstance(effect, str) or actions is None or resources is None or condition is None:
        return None
    return effect, actions, resources, condition


# Each statement of the guard by its name, as the comparison holds it.
REQUIRED: tuple[tuple[str, Normalised], ...] = tuple(
    (statement["Sid"], normalised) for statement in STATEMENTS if (normalised := normalise(statement)) is not None
)


@dataclass(frozen=True)
class SharedPlace:
    """An account and Region for which the cells name more than one tenant."""

    account_id: str
    region: str
    tenants: tuple[str, ...]  # in order, always more than one
    account_alias: str | None = None
    partition: str = "aws"


def shared_accounts(cells: Iterable[Any]) -> list[SharedPlace]:
    """Every account and Region that several tenants share, by account and then Region.

    The same rule as ``authorities.tenant_for``: one tenant among the cells
    of a place names the tenant, several need the Runtime's own tag.
    """
    places: dict[tuple[str, str], dict[str, Any]] = {}
    for cell in cells:
        place = places.setdefault((cell.account_id, cell.region), {"tenants": set(), "alias": None, "partition": None})
        place["tenants"].add(cell.tenant_id)
        place["alias"] = place["alias"] or cell.account_alias
        place["partition"] = place["partition"] or cell.partition
    return [
        SharedPlace(
            account_id=account_id,
            region=region,
            tenants=tuple(sorted(place["tenants"])),
            account_alias=place["alias"],
            partition=place["partition"] or "aws",
        )
        for (account_id, region), place in sorted(places.items())
        if len(place["tenants"]) > 1
    ]


@dataclass(frozen=True)
class AttachedPolicy:
    """A service control policy on an account or on one of its parents."""

    name: str
    attached_to: str  # ON_ACCOUNT | ON_UNIT | ON_ROOT
    content: str  # the policy's JSON text


@dataclass(frozen=True)
class Status:
    """What is known of the guard on one account."""

    state: str  # VERIFIED | NOT_FOUND | UNKNOWN
    checked_at: str
    policy_name: str | None = None  # with VERIFIED: the policy that holds the statements, or most of them
    attached_to: str | None = None  # with VERIFIED: where that policy is attached
    detail: str | None = None  # why it was not found or could not be checked


def unknown(checked_at: str, detail: str) -> Status:
    return Status(state=UNKNOWN, checked_at=checked_at, detail=detail)


def _statements(content: str) -> list[Any] | None:
    try:
        document = json.loads(content)
    except ValueError:
        return None
    found = document.get("Statement") if isinstance(document, dict) else None
    return found if isinstance(found, list) else [found] if isinstance(found, dict) else []


def evaluate(policies: Sequence[AttachedPolicy], checked_at: str) -> Status:
    """``verified`` or ``not_found`` for the policies on an account and on its parents, nearest first."""
    held: list[set[Normalised]] = []
    named: set[str] = set()
    unparsed = 0
    for policy in policies:
        statements = _statements(policy.content)
        if statements is None:
            unparsed += 1
            held.append(set())
            continue
        held.append({normalised for statement in statements if (normalised := normalise(statement)) is not None})
        named.update(s.get("Sid") for s in statements if isinstance(s, dict) and isinstance(s.get("Sid"), str))
    found_in: dict[str, int] = {}
    for sid, required in REQUIRED:
        index = next((i for i, statements in enumerate(held) if required in statements), None)
        if index is not None:
            found_in[sid] = index
    missing = [sid for sid, _ in REQUIRED if sid not in found_in]
    if not missing:
        indexes = list(found_in.values())
        most = max(sorted(set(indexes)), key=indexes.count)  # the policy with most statements; the nearest on a tie
        spread = len(set(indexes))
        return Status(
            state=VERIFIED,
            checked_at=checked_at,
            policy_name=policies[most].name,
            attached_to=policies[most].attached_to,
            detail=None if spread == 1 else f"The guard's statements are spread over {spread} policies.",
        )
    differing = [sid for sid in missing if sid in named]
    absent = [sid for sid in missing if sid not in named]
    total = len(REQUIRED)
    read = "policy that was read" if len(policies) == 1 else "policies that were read"
    parts = [
        f"{len(found_in)} of the guard's {total} statements were found in the {len(policies)} service control {read}."
    ]
    if absent:
        parts.append(f"Not found: {', '.join(absent)}.")
    if differing:
        parts.append(
            f"Found under the guard's name but not equal to the guard's statement: {', '.join(differing)}. "
            "A statement that was changed is not counted."
        )
    if unparsed:
        parts.append(f"{unparsed} of the policies could not be parsed.")
    return Status(state=NOT_FOUND, checked_at=checked_at, detail=" ".join(parts))
