# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The tenant-tag guard of an account that several tenants share: which accounts, and whether the guard is there.

The pure rules (``portal_api/tenant_guard.py``) and the three AWS
Organizations reads behind them (``portal_api/aws/organizations.py``). The
statements the portal looks for are held equal to the file the blueprint's
conformance suite writes from the TypeScript that renders the policy.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from portal_api import authorities, tenant_guard
from portal_api.aws import organizations
from portal_api.config import load_settings
from portal_api.tenant_guard import NOT_FOUND, UNKNOWN, VERIFIED, AttachedPolicy
from tests.conftest import BASE_ENV, CELL_ACCOUNT, CELLS, OTHER_ACCOUNT, REGION
from tests.fakes import FakeOrganization, client_error
from tests.test_posture import accepted_by_the_sdk

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tenant-tag-guard.json"
BLUEPRINT_FIXTURE = Path(__file__).resolve().parents[4] / "tests" / "conformance" / "fixtures" / "tenant-tag-guard.json"
VECTOR = json.loads(FIXTURE.read_text())
AT = "2026-06-01T10:00:00Z"
OPERATIONS = {
    "list_policies_for_target": ("organizations", "ListPoliciesForTarget"),
    "list_parents": ("organizations", "ListParents"),
    "describe_policy": ("organizations", "DescribePolicy"),
}


def guard(*statements: dict[str, Any]) -> str:
    return json.dumps({"Version": "2012-10-17", "Statement": list(statements or VECTOR["statements"])})


def on(level: str, content: str, name: str = "AgenticAI-SCP-14-TenantTagGuard") -> AttachedPolicy:
    return AttachedPolicy(name=name, attached_to=level, content=content)


# --- the statements the portal looks for --------------------------------------------------------------


def test_the_statements_are_those_the_blueprint_attaches():
    assert VECTOR["schema"] == "agenticai.tenant-tag-guard/1.0" and VECTOR["tagKey"] == tenant_guard.TAG_KEY
    assert list(tenant_guard.STATEMENTS) == VECTOR["statements"]
    assert [sid for sid, _ in tenant_guard.REQUIRED] == [s["Sid"] for s in VECTOR["statements"]]
    assert len(tenant_guard.REQUIRED) == 7 and len({required for _, required in tenant_guard.REQUIRED}) == 7
    assert all(statement["Effect"] == "Deny" for statement in tenant_guard.STATEMENTS)
    # Twin: one statement changed in the file, and the two are no longer equal.
    changed = copy.deepcopy(VECTOR["statements"])
    changed[0]["Condition"]["StringNotEquals"]["aws:ResourceTag/tenant-id"] = "another"
    assert list(tenant_guard.STATEMENTS) != changed


@pytest.mark.skipif(not BLUEPRINT_FIXTURE.is_file(), reason="the blueprint's conformance fixtures are not in this tree")
def test_the_copy_held_here_is_the_file_the_conformance_suite_writes():
    assert FIXTURE.read_bytes() == BLUEPRINT_FIXTURE.read_bytes()


def test_a_statement_is_compared_without_its_name_and_in_one_spelling():
    first = VECTOR["statements"][0]
    same = {
        "Sid": "AnotherName",
        "Effect": "Deny",
        "Action": ["BEDROCK-AGENTCORE:untagresource", "bedrock-agentcore:TagResource"],  # any case, any order
        "Resource": [first["Resource"]],  # a list of one
        "Condition": {
            "StringNotEquals": {"aws:ResourceTag/tenant-id": ["${aws:PrincipalTag/tenant-id}"]},
            "ForAnyValue:StringEquals": {"aws:TagKeys": "tenant-id"},  # one value, not a list
        },
    }
    assert tenant_guard.normalise(same) == tenant_guard.normalise(first) == tenant_guard.REQUIRED[0][1]
    for change in (
        {"Effect": "Allow"},
        {"Action": "bedrock-agentcore:TagResource"},
        {"Resource": "arn:aws:bedrock-agentcore:*:*:runtime/one"},
        {"Condition": {**first["Condition"], "StringEquals": {"aws:PrincipalTag/exempt": "true"}}},
        {"Condition": {"ForAnyValue:StringEquals": first["Condition"]["ForAnyValue:StringEquals"]}},
        {"Principal": "*"},
        {"NotAction": first["Action"], "Action": None},
    ):
        other = {key: value for key, value in {**first, **change}.items() if value is not None}
        assert tenant_guard.normalise(other) != tenant_guard.normalise(first), change
    for nothing in (None, "x", [], {"Effect": "Deny"}, {**first, "Action": []}, {**first, "Condition": "x"}):
        assert tenant_guard.normalise(nothing) is None


# --- which accounts are shared ------------------------------------------------------------------------


def cells(*entries: dict[str, Any]) -> Any:
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(list(entries))}).cells


def cell(tenant: str, agent: str = "agent", account: str = CELL_ACCOUNT, region: str = REGION, **more: Any) -> dict:
    reader = f"arn:aws:iam::{account}:role/agenticai-portal-reader"
    return {**CELLS[1], "tenantId": tenant, "agentId": agent, "accountId": account, "region": region} | {
        "readerRoleArn": reader,
        **more,
    }


def test_an_account_and_region_with_cells_of_more_than_one_tenant_is_shared():
    shared = tenant_guard.shared_accounts(
        cells(
            cell("ws3"),
            cell("ws1", accountAlias="shared-nonprod"),
            cell("ws2"),
            cell("ws1", "second"),
            cell("ws1", "third", account=OTHER_ACCOUNT),
            cell("ws9", "x", account=OTHER_ACCOUNT, region="us-west-2"),
        )
    )
    assert [(p.account_id, p.region, p.tenants, p.account_alias, p.partition) for p in shared] == [
        (CELL_ACCOUNT, REGION, ("ws1", "ws2", "ws3"), "shared-nonprod", "aws")
    ]
    # Twins: one tenant with two agents, two tenants in two Regions, two tenants in two accounts.
    assert tenant_guard.shared_accounts(cells(cell("ws1"), cell("ws1", "second"))) == []
    assert tenant_guard.shared_accounts(cells(cell("ws1"), cell("ws2", region="us-west-2"))) == []
    assert tenant_guard.shared_accounts(cells(cell("ws1"), cell("ws2", account=OTHER_ACCOUNT))) == []
    # Several shared places come by account and then Region.
    several = tenant_guard.shared_accounts(
        cells(
            cell("ws1", "a", account=OTHER_ACCOUNT, region="us-west-2"),
            cell("ws2", "b", account=OTHER_ACCOUNT, region="us-west-2"),
            cell("ws1", "c", account=OTHER_ACCOUNT),
            cell("ws9", "d", account=OTHER_ACCOUNT),
            cell("ws1", "e"),
            cell("ws2", "f"),
        )
    )
    assert [(p.account_id, p.region, p.tenants) for p in several] == [
        (CELL_ACCOUNT, REGION, ("ws1", "ws2")),
        (OTHER_ACCOUNT, REGION, ("ws1", "ws9")),
        (OTHER_ACCOUNT, "us-west-2", ("ws1", "ws2")),
    ]
    assert tenant_guard.shared_accounts([]) == []
    # The same rule as the one that decides whose a Runtime is: shared is where the account does not say.
    for entries in ([cell("ws1"), cell("ws2")], [cell("ws1"), cell("ws1", "b")]):
        tenants = [c.tenant_id for c in cells(*entries)]
        assert bool(tenant_guard.shared_accounts(cells(*entries))) == (authorities.tenant_for(tenants) is None)


# --- whether the guard is there ---------------------------------------------------------------------------


def test_every_statement_in_one_policy_on_the_account_is_verified():
    status = tenant_guard.evaluate([on("account", guard())], AT)
    assert status == tenant_guard.Status(VERIFIED, AT, "AgenticAI-SCP-14-TenantTagGuard", "account", None)
    # Other statements in the same policy, and other policies beside it, change nothing.
    extra = {"Sid": "Other", "Effect": "Deny", "Action": "s3:DeleteBucket", "Resource": "*"}
    busy = guard(extra, *VECTOR["statements"])
    assert tenant_guard.evaluate([on("ou", "{}", "Unrelated"), on("ou", busy, "Mixed")], AT).policy_name == "Mixed"


@pytest.mark.parametrize("level", ["account", "ou", "root"])
def test_a_deny_on_any_parent_applies_so_the_guard_may_be_attached_above_the_account(level):
    status = tenant_guard.evaluate([on("account", "{}", "Unrelated"), on(level, guard())], AT)
    assert (status.state, status.attached_to) == (VERIFIED, level)


def test_the_statements_may_be_spread_over_the_account_and_a_parent():
    statements = VECTOR["statements"]
    status = tenant_guard.evaluate(
        [on("account", guard(*statements[:4]), "RuntimeTags"), on("ou", guard(*statements[4:]), "PrincipalTags")], AT
    )
    assert (status.state, status.policy_name, status.attached_to) == (VERIFIED, "RuntimeTags", "account")
    assert status.detail == "The guard's statements are spread over 2 policies."


def test_one_statement_missing_is_not_found_and_the_detail_names_it():
    statements = VECTOR["statements"]
    status = tenant_guard.evaluate([on("account", guard(*statements[:6]))], AT)
    assert (status.state, status.policy_name, status.attached_to) == (NOT_FOUND, None, None)
    assert status.detail == (
        "6 of the guard's 7 statements were found in the 1 service control policy that was read. "
        "Not found: WhatATenantPrincipalCreatesIsItsTenants."
    )
    # The guard without the principal tag statements is the same case: four of seven.
    partial = tenant_guard.evaluate([on("account", guard(*statements[:4]))], AT)
    assert partial.state == NOT_FOUND and partial.detail.startswith("4 of the guard's 7 statements were found")


@pytest.mark.parametrize(
    "change",
    [
        {"Effect": "Allow"},
        {"Condition": {"Null": {"aws:PrincipalTag/tenant-id": "false"}}},  # a condition that differs
        {"Resource": "arn:aws:bedrock-agentcore:*:*:runtime/exempt-*"},
    ],
    ids=["an Allow", "another condition", "another resource"],
)
def test_a_statement_that_carries_the_guards_name_and_differs_is_not_the_guards(change):
    statements = copy.deepcopy(VECTOR["statements"])
    statements[0].update(change)
    status = tenant_guard.evaluate([on("account", guard(*statements))], AT)
    assert status.state == NOT_FOUND
    assert "Found under the guard's name but not equal to the guard's statement: TheTenantTagStaysWithItsTenant." in (
        status.detail or ""
    )
    assert "Not found:" not in (status.detail or "")
    # Twin: the statement as the guard has it, under another name, is the guard's.
    renamed = copy.deepcopy(VECTOR["statements"])
    renamed[0]["Sid"] = "RenamedByTheOperator"
    assert tenant_guard.evaluate([on("account", guard(*renamed))], AT).state == VERIFIED


def test_no_policy_and_a_policy_that_cannot_be_parsed():
    nothing = tenant_guard.evaluate([], AT)
    assert (nothing.state, nothing.detail) == (
        NOT_FOUND,
        "0 of the guard's 7 statements were found in the 0 service control policies that were read. "
        "Not found: " + ", ".join(sid for sid, _ in tenant_guard.REQUIRED) + ".",
    )
    broken = tenant_guard.evaluate([on("account", "{not json")], AT)
    assert broken.state == NOT_FOUND and broken.detail.endswith("1 of the policies could not be parsed.")


# --- the reads of AWS Organizations ----------------------------------------------------------------------


def test_the_guard_on_the_account_is_found_and_an_aws_managed_policy_is_never_asked_for():
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", "AgenticAI-SCP-14-TenantTagGuard", guard())
    status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert (status.state, status.policy_name, status.attached_to, status.checked_at) == (
        VERIFIED,
        "AgenticAI-SCP-14-TenantTagGuard",
        "account",
        AT,
    )
    # The account, its organizational unit and the root, each asked for what is attached to it.
    assert [(label, list(arguments.values())[0]) for label, arguments in organization.calls] == [
        ("list_policies_for_target", CELL_ACCOUNT),
        ("describe_policy", "p-guard0001"),
        ("list_parents", CELL_ACCOUNT),
        ("list_policies_for_target", "ou-ab12-workloads"),
        ("list_parents", "ou-ab12-workloads"),
        ("list_policies_for_target", "r-ab12"),
    ]
    assert accepted_by_the_sdk(organization.calls, OPERATIONS) == 6
    assert "p-FullAWSAccess" not in json.dumps(organization.calls)


def test_the_guard_on_a_parent_is_found_where_it_is_attached():
    for target, level in (("ou-ab12-workloads", "ou"), ("r-ab12", "root")):
        organization = FakeOrganization(CELL_ACCOUNT)
        organization.attach(target, "p-guard0001", "Guard", guard())
        status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
        assert (status.state, status.policy_name, status.attached_to) == (VERIFIED, "Guard", level)
    # A policy attached to two levels is read once.
    organization = FakeOrganization(CELL_ACCOUNT)
    for target in (CELL_ACCOUNT, "ou-ab12-workloads"):
        organization.attach(target, "p-guard0001", "Guard", guard())
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT).attached_to == "account"
    assert [label for label, _ in organization.calls].count("describe_policy") == 1


def test_an_account_with_no_guard_is_not_found():
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach("ou-ab12-workloads", "p-other00001", "DenyRegions", '{"Statement": []}')
    status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert status.state == NOT_FOUND and status.detail.startswith("0 of the guard's 7 statements were found in the 1 ")


@pytest.mark.parametrize(
    ("operation", "code", "said"),
    [
        ("list_policies_for_target", "AccessDeniedException", "AWS Organizations refused the read"),
        ("list_parents", "AccessDeniedException", "a delegated administrator"),
        ("list_policies_for_target", "AWSOrganizationsNotInUseException", organizations.NOT_IN_AN_ORGANIZATION),
        ("list_policies_for_target", "TargetNotFoundException", organizations.NOT_IN_THIS_ORGANIZATION),
        ("list_parents", "ChildNotFoundException", organizations.NOT_IN_THIS_ORGANIZATION),
        ("describe_policy", "TooManyRequestsException", "could not be read (TooManyRequestsException)"),
    ],
)
def test_policies_that_cannot_be_read_are_unknown_with_the_reason(operation, code, said):
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", "Guard", guard())
    organization.fail[operation] = client_error(code, operation)
    status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert (status.state, status.policy_name, status.attached_to) == (UNKNOWN, None, None)
    assert said in (status.detail or "") and CELL_ACCOUNT not in (status.detail or "")
    # Twin: the same organization with the read allowed.
    organization.fail = {}
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == VERIFIED


def test_an_account_outside_the_organization_is_unknown_and_never_not_found():
    status = organizations.guard_status(FakeOrganization(CELL_ACCOUNT), OTHER_ACCOUNT, AT)
    assert (status.state, status.detail) == (UNKNOWN, organizations.NOT_IN_THIS_ORGANIZATION)


def test_the_walk_stops_at_the_root_and_after_seven_levels():
    organization = FakeOrganization(CELL_ACCOUNT)
    # A chain that never reaches a root: each unit's parent is another unit.
    organization.parents = {CELL_ACCOUNT: ("ou-ab12-level000", "ORGANIZATIONAL_UNIT")}
    for n in range(12):
        organization.parents[f"ou-ab12-level{n:03}"] = (f"ou-ab12-level{n + 1:03}", "ORGANIZATIONAL_UNIT")
        organization.attached[f"ou-ab12-level{n:03}"] = []
    organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert [label for label, _ in organization.calls].count("list_policies_for_target") == organizations.MAX_LEVELS


def test_the_region_the_organizations_endpoint_is_signed_for():
    assert organizations.endpoint_region("aws", "eu-west-1") == "us-east-1"
    assert organizations.endpoint_region("aws-us-gov", "us-gov-east-1") == "us-gov-west-1"
    assert organizations.endpoint_region("aws-cn", "cn-north-1") == "cn-northwest-1"
    assert organizations.endpoint_region("aws-iso", "us-iso-east-1") == "us-iso-east-1"
