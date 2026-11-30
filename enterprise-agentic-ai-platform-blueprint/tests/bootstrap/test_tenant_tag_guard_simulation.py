"""Opt-in IAM policy simulator check of the tenant-tag guard (SCP-14).

The conformance suite (``tests/conformance/scp-bypass-regression.test.ts``)
says what the guard's statements mean with a small model of IAM's
condition operators. This module puts the same questions to IAM itself
(``SimulateCustomPolicy``, a read-only call that needs no resource to exist):
the requests of ``tests/conformance/fixtures/tenant-tag-guard-cases.json``
against the statements the management stage attaches, as the infrastructure
package exports them
(``packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json``;
the conformance suite's vector, ``tests/conformance/fixtures/tenant-tag-guard.json``,
holds the same bytes).

Each statement is simulated as a policy of its own, beside a policy that
allows everything, so the answer names the statements that denied a request
and not only that it was denied.

What an agreement shows: how IAM reads the statements for a given request,
including a principal without the tenant tag (a policy variable with no
value), a Runtime or Gateway without it (an absent key), a create (asked on
every resource, ``*``, as it is authorized) and a resource pattern with ``?``.
A key a case does not hold is not supplied, so those answers are the
simulator's treatment of a missing key.

What it cannot show, and what is measured live in a guarded account instead:
the statements inside a service control policy, and which keys and which
resource a service puts into a request. In particular, against what Amazon
Bedrock AgentCore authorizes the tags of a create: nothing more than the
create action, a tag request on the family taken literally (the cases on
``runtime-family`` and ``gateway-family``), or a tag request on the new
resource's own ARN (the cases on a Runtime or Gateway that carries no tenant
tag).

Set ``AGENTICAI_SIMULATE_IAM=1`` with credentials that allow
``iam:SimulateCustomPolicy`` (any account; nothing is created) to run it:

    AGENTICAI_SIMULATE_IAM=1 python -m pytest tests/bootstrap -q

Without it, only the offline checks of this module run.

Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
SPDX-License-Identifier: MIT-0
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "conformance" / "fixtures"
# What the infrastructure package exports, and the conformance suite's vector of the same statements.
STATEMENTS = ROOT / "packages" / "organizations" / "src" / "scps" / "scp-14-tenant-tag-guard.statements.json"
VECTOR = FIXTURES / "tenant-tag-guard.json"
CASES = FIXTURES / "tenant-tag-guard-cases.json"
RESOURCE_SIDS = [
    "TheTenantTagStaysWithItsTenant",
    "TheTenantTagIsSetToItsOwnTenant",
    "OnlyATenantPrincipalChangesTheTenantTag",
    "TheTenantTagHasOneSpelling",
    "NoTenantPrincipalClaimsWhatNamesNoTenant",
    "ATenantPrincipalCreatesOnlyForItsOwnTenant",
]
PRINCIPAL_SIDS = [
    "ATenantPrincipalNamesOnlyItsOwnTenant",
    "ATenantPrincipalDoesNotRemoveATenant",
    "WhatATenantPrincipalCreatesIsItsTenants",
]
CREATE_ACTIONS = [
    "bedrock-agentcore:CreateAgentRuntime",
    "bedrock-agentcore:CreateHarness",
    "bedrock-agentcore:CreateGateway",
]
SIMULATE = os.environ.get("AGENTICAI_SIMULATE_IAM") == "1"
ALLOW_EVERYTHING = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}


def guard_statements() -> list[dict[str, Any]]:
    return json.loads(STATEMENTS.read_text())["statements"]


def guard_cases() -> dict[str, Any]:
    return json.loads(CASES.read_text())


def policy_inputs(statements: list[dict[str, Any]]) -> list[str]:
    """A policy that allows everything, then each statement of the guard as a policy of its own.

    With one statement to a policy, the simulator's matched statements name the
    statements that denied a request, by the position of their policy in this list.
    """
    return [
        json.dumps(ALLOW_EVERYTHING),
        *(json.dumps({"Version": "2012-10-17", "Statement": [statement]}) for statement in statements),
    ]


def context_entries(case: dict[str, Any], tag_key: str) -> list[dict[str, Any]]:
    """The context keys a case holds, and no others: an absent key is not supplied."""

    def entry(name: str, values: list[str], kind: str = "string") -> dict[str, Any]:
        return {"ContextKeyName": name, "ContextKeyValues": values, "ContextKeyType": kind}

    entries = []
    if case["principal"] is not None:
        entries.append(entry(f"aws:PrincipalTag/{tag_key}", [case["principal"]]))
    if case["resource"] is not None:
        entries.append(entry(f"aws:ResourceTag/{tag_key}", [case["resource"]]))
    tags = case.get("tags") or {}
    keys = case.get("keys") or list(tags)
    if keys:
        entries.append(entry("aws:TagKeys", list(keys), "stringList"))
    entries.extend(entry(f"aws:RequestTag/{key}", [value]) for key, value in tags.items())
    return entries


def simulation_request(
    case: dict[str, Any], document: dict[str, Any], statements: list[dict[str, Any]]
) -> dict[str, Any]:
    """The SimulateCustomPolicy parameters for one case."""
    request: dict[str, Any] = {
        "PolicyInputList": policy_inputs(statements),
        "ActionNames": [case["action"]],
        "ResourceArns": [document["resources"][case["on"]]],
    }
    entries = context_entries(case, document["tagKey"])
    if entries:
        request["ContextEntries"] = entries
    return request


def refusing_sids(response: dict[str, Any], statements: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """The decision, and the Sids of the guard's statements that matched, in the order of the policy."""
    (result,) = response["EvaluationResults"]
    # "PolicyInputList.1" is the policy that allows everything; ".2" is the guard's first statement.
    positions = sorted(
        {int(matched["SourcePolicyId"].rsplit(".", 1)[1]) for matched in result.get("MatchedStatements", [])}
    )
    return result["EvalDecision"], [statements[position - 2]["Sid"] for position in positions if position >= 2]


def disagreement(case: dict[str, Any], decision: str, sids: list[str]) -> str | None:
    """Why IAM's answer differs from what the case expects, or None when it does not."""
    expected = case["refusedBy"]
    wanted = "explicitDeny" if expected else "allowed"
    if decision != wanted or sids != expected:
        return f"{case['name']}: expected {wanted} by {expected}, IAM said {decision} by {sids}"
    return None


def test_the_cases_ask_about_the_statements_the_management_stage_attaches() -> None:
    statements = guard_statements()
    document = guard_cases()
    sids = [statement["Sid"] for statement in statements]
    assert sids == RESOURCE_SIDS + PRINCIPAL_SIDS
    assert document["tagKey"] == json.loads(STATEMENTS.read_text())["tagKey"] == "tenant-id"
    # One guard in two places: the exported file and the conformance vector are the same bytes.
    assert STATEMENTS.read_bytes() == VECTOR.read_bytes()
    refused = {sid for case in document["cases"] for sid in case["refusedBy"]}
    # Every statement is expected to refuse something, and nothing else is expected to.
    assert refused == set(sids)
    for case in document["cases"]:
        assert case["on"] in document["resources"], case["name"]
        # In the order of the policy, as the simulator's answer is read.
        assert case["refusedBy"] == [sid for sid in sids if sid in case["refusedBy"]], case["name"]
    # Each refusal stands beside a request with the same action on the same kind of resource that passes.
    passing = {(case["action"], case["on"]) for case in document["cases"] if not case["refusedBy"]}
    for case in document["cases"]:
        if case["refusedBy"]:
            assert (case["action"], case["on"]) in passing, case["name"]
    # A create is asked about on every resource, as it is authorized, and nothing else is.
    assert document["resources"]["any"] == "*"
    for case in document["cases"]:
        assert (case["on"] == "any") == (case["action"] in CREATE_ACTIONS), case["name"]
    # Each kind of principal creates each of the three, and the two families are asked about.
    for action in CREATE_ACTIONS:
        senders = {case["principal"] is None for case in document["cases"] if case["action"] == action}
        assert senders == {True, False}, action
    for family in ("runtime-family", "gateway-family"):
        assert document["resources"][family].endswith("/*")
        assert any(case["on"] == family and case["refusedBy"] for case in document["cases"])
        assert any(case["on"] == family and not case["refusedBy"] for case in document["cases"])


def test_a_request_supplies_the_keys_a_case_holds_and_no_others() -> None:
    statements = guard_statements()
    document = guard_cases()
    by_name = {case["name"]: case for case in document["cases"]}
    assert len(policy_inputs(statements)) == 10
    assert json.loads(policy_inputs(statements)[0]) == ALLOW_EVERYTHING
    assert json.loads(policy_inputs(statements)[1])["Statement"] == [statements[0]]

    def keys_of(name: str) -> dict[str, list[str]]:
        request = simulation_request(by_name[name], document, statements)
        return {entry["ContextKeyName"]: entry["ContextKeyValues"] for entry in request.get("ContextEntries", [])}

    assert keys_of("another tenant sets the tag to its own tenant") == {
        "aws:PrincipalTag/tenant-id": ["tenant-b"],
        "aws:ResourceTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-b"],
    }
    # A principal without a tenant, and a Runtime without the tag: the key is absent, not empty.
    untagged = keys_of("a principal without a tenant gives a tenant to a Runtime that names none")
    assert "aws:PrincipalTag/tenant-id" not in untagged and "aws:ResourceTag/tenant-id" not in untagged
    assert keys_of("another tenant removes the tenant tag among other keys")["aws:TagKeys"] == ["team", "tenant-id"]
    # A key in another spelling is supplied as the request spells it.
    assert keys_of("another tenant adds the tag under another spelling with its own tenant") == {
        "aws:PrincipalTag/tenant-id": ["tenant-b"],
        "aws:ResourceTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["Tenant-Id"],
        "aws:RequestTag/Tenant-Id": ["tenant-b"],
    }
    # A create without tags names no tag key at all.
    assert keys_of("a tenant principal creates a role without the tenant tag") == {
        "aws:PrincipalTag/tenant-id": ["tenant-b"]
    }
    # A create names the tags of the request, on every resource: it has no ARN and no resource tag.
    created = simulation_request(by_name["a tenant principal creates a Runtime for another tenant"], document, statements)
    assert created["ActionNames"] == ["bedrock-agentcore:CreateAgentRuntime"]
    assert created["ResourceArns"] == ["*"]
    assert keys_of("a tenant principal creates a Runtime for another tenant") == {
        "aws:PrincipalTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-b"],
    }
    assert "ContextEntries" not in simulation_request(
        by_name["a principal without a tenant creates a Runtime without tags"], document, statements
    )
    # The tags of a create, as a tag request on the family taken literally.
    family = simulation_request(
        by_name["a create's tags on the Runtime family: a tenant principal with its own tenant"], document, statements
    )
    assert family["ResourceArns"] == ["arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/*"]
    request = simulation_request(by_name["another tenant removes the tag"], document, statements)
    assert request["ActionNames"] == ["bedrock-agentcore:UntagResource"]
    assert request["ResourceArns"] == [document["resources"]["runtime"]]
    list_typed = [entry for entry in request["ContextEntries"] if entry["ContextKeyType"] == "stringList"]
    assert [entry["ContextKeyName"] for entry in list_typed] == ["aws:TagKeys"]


def test_the_answer_is_read_by_the_position_of_each_statement() -> None:
    statements = guard_statements()

    def answer(decision: str, *positions: int) -> dict[str, Any]:
        matched = [{"SourcePolicyId": f"PolicyInputList.{position}", "SourcePolicyType": "IAM Policy"} for position in positions]
        return {"EvaluationResults": [{"EvalDecision": decision, "MatchedStatements": matched}]}

    # The policy that allows everything is not one of the guard's statements.
    assert refusing_sids(answer("allowed", 1), statements) == ("allowed", [])
    assert refusing_sids(answer("explicitDeny", 4, 2, 3), statements) == (
        "explicitDeny",
        [
            "TheTenantTagStaysWithItsTenant",
            "TheTenantTagIsSetToItsOwnTenant",
            "OnlyATenantPrincipalChangesTheTenantTag",
        ],
    )
    assert refusing_sids(answer("explicitDeny", 10, 5), statements) == (
        "explicitDeny",
        ["TheTenantTagHasOneSpelling", "WhatATenantPrincipalCreatesIsItsTenants"],
    )
    assert refusing_sids(answer("explicitDeny", 7, 6), statements) == (
        "explicitDeny",
        ["NoTenantPrincipalClaimsWhatNamesNoTenant", "ATenantPrincipalCreatesOnlyForItsOwnTenant"],
    )
    case = {"name": "example", "refusedBy": ["TheTenantTagStaysWithItsTenant"]}
    assert disagreement(case, "explicitDeny", ["TheTenantTagStaysWithItsTenant"]) is None
    # A denial by another statement, a missing denial and an unexpected one are all disagreements.
    assert disagreement(case, "explicitDeny", ["TheTenantTagIsSetToItsOwnTenant"]) is not None
    assert disagreement(case, "allowed", []) is not None
    assert disagreement({"name": "example", "refusedBy": []}, "explicitDeny", ["TheTenantTagStaysWithItsTenant"]) is not None
    assert disagreement({"name": "example", "refusedBy": []}, "allowed", []) is None
    # An implicit deny would mean the request never reached the allow: not what a passing case is.
    assert disagreement({"name": "example", "refusedBy": []}, "implicitDeny", []) is not None


@pytest.mark.skipif(
    not SIMULATE,
    reason="set AGENTICAI_SIMULATE_IAM=1 (needs iam:SimulateCustomPolicy) to run the simulator checks",
)
def test_iam_refuses_and_allows_what_the_conformance_model_says() -> None:
    boto3 = pytest.importorskip("boto3")
    iam = boto3.client("iam", region_name="us-east-1")
    statements = guard_statements()
    document = guard_cases()
    disagreements = []
    for case in document["cases"]:
        decision, sids = refusing_sids(
            iam.simulate_custom_policy(**simulation_request(case, document, statements)), statements
        )
        problem = disagreement(case, decision, sids)
        if problem:
            disagreements.append(problem)
    assert disagreements == []
