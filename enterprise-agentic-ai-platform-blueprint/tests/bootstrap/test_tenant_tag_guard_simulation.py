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
value), a Runtime or Gateway without it (an absent key), a policy variable
on the resource's tag (the first and the third statement leave out a tag
request whose tenant is the one the resource carries), the patterns of the
fifth statement (``ForAnyValue:StringLike`` on the request's tag keys), the
removal that the sixth statement names beside the tag request (a tenant
principal on a Runtime, a Gateway or a Runtime endpoint without the tag),
the family taken literally as the resource of a tag request, and a create
asked about on every resource (``*``). A key a case does not hold is not
supplied, so those answers are the simulator's treatment of a missing key.
A tenant tag that is there with an empty value is supplied with the empty
value; the simulator takes it and answers for a tag that is there, as IAM
was measured to do for a live request (asked on 2026-12-01).

What it cannot show, and what is measured live instead:

- The statements inside a service control policy, and which keys and which
  resource a service puts into a request. The simulator is handed both. For
  a create they were measured on 2026-11-30: Amazon Bedrock AgentCore
  authorizes the create action of a Runtime or a Gateway against the family
  taken literally, and the tags of the create as a tag request on the same
  string, which carries the request's tags as the resource's own; the tags
  of a Runtime endpoint's create as two tag requests, one on the Runtime's
  own ARN and one on the endpoints of that Runtime taken literally. The
  cases hold each of those requests that way.
- What authorization sees of a tag that was just changed. For some minutes
  after a tenant is assigned to a Runtime or Gateway that named none, a
  live request can still be answered for a resource without the tag
  (measured on 2026-11-30). The cases of that measurement's series state
  the request once for each state, and the simulator answers each as it is
  stated. That a request met the one state or the other is the
  measurement's.
- A create action on a family. The simulator answers ``implicitDeny`` with
  no matched statement to ``CreateAgentRuntime`` on ``runtime/*`` and to
  ``CreateGateway`` on ``gateway/*``, whatever the policy says. Measured on
  2026-11-30 with one policy that allows everything and no statement of the
  guard: the three create actions are ``allowed`` on ``*`` and
  ``implicitDeny`` on a family. These actions name no resource type, and the
  simulator does not match them against an ARN. It answered the same way
  for the statements as they are, on 2026-12-01. The eight cases of that kind
  are therefore asked about twice: as the case states it, where the answer
  expected of the simulator is that implicit deny, and on ``*``, where the
  simulator does match the action and the answer expected is the case's
  own. The statements that name a create action stand on ``*``, so that
  second answer is the one the statements give on the family as well. The
  live answer to the create on the family is the measurement's.
- A case that holds a tag key in two spellings or in three. IAM reads the
  name of a tag condition key in any spelling, so such a request hands the
  simulator one key under two names, and the simulator does not take it
  (``InvalidInput: Duplicate context key``). Those cases state what was
  measured live: with two spellings of which one is the policy's, IAM reads
  the other. With three, or with two neither of which is the policy's,
  which value IAM reads is not known, and the case states the statements
  that refuse the request whichever it reads.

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
    "TheTenantTagIsSetInOneSpellingOnly",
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
TAG_RESOURCE = "bedrock-agentcore:TagResource"
UNTAG_RESOURCE = "bedrock-agentcore:UntagResource"
# Where a create was measured to be authorized: the family taken literally, by the name the case table gives it.
# A harness's create is asked about on every resource only.
FAMILY_OF = {
    "bedrock-agentcore:CreateAgentRuntime": "runtime-family",
    "bedrock-agentcore:CreateGateway": "gateway-family",
}
# The statements that read the tenant a resource carries through a policy variable, and that variable.
READ_THE_TENANT_THAT_IS_THERE = ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"]
THE_TENANT_THAT_IS_THERE = "${aws:ResourceTag/tenant-id}"
SIMULATE = os.environ.get("AGENTICAI_SIMULATE_IAM") == "1"
ALLOW_EVERYTHING = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}]}


def guard_statements() -> list[dict[str, Any]]:
    return json.loads(STATEMENTS.read_text())["statements"]


def guard_cases() -> dict[str, Any]:
    return json.loads(CASES.read_text())


def holds_two_spellings(case: dict[str, Any]) -> bool:
    """Whether a case holds one tag key in two spellings, such as ``tenant-id`` and ``Tenant-Id``.

    In the tags of the request or in the tags the resource carries. The simulator does not take such a
    request: it would be handed one condition key under two names.
    """
    for tags in (case.get("tags") or {}, case.get("carries") or {}):
        if len({key.lower() for key in tags}) < len(tags):
            return True
    return False


def is_a_create_on_a_family(case: dict[str, Any]) -> bool:
    """Whether a case is a create action on the family taken literally (``runtime/*``, ``gateway/*``).

    The simulator does not match such an action against an ARN: it answers ``implicitDeny`` with no
    matched statement, whatever the policy says (see the module's docstring).
    """
    return FAMILY_OF.get(case["action"]) == case["on"]


def simulated_cases(document: dict[str, Any]) -> list[dict[str, Any]]:
    """The cases that are put to the simulator: all but those that hold a tag key in two spellings."""
    return [case for case in document["cases"] if not holds_two_spellings(case)]


def on_every_resource(case: dict[str, Any]) -> dict[str, Any]:
    """The same request on ``*``, where the simulator matches a create action."""
    return {**case, "on": "any"}


def expected_of_the_simulator(case: dict[str, Any]) -> tuple[str, list[str]]:
    """The decision and the statements the simulator is expected to answer for a case as the case states it.

    For every case but a create action on a family, that is what the case says: an explicit deny by the
    statements of ``refusedBy``, or ``allowed``. For a create action on a family it is what the simulator
    was measured to answer whatever the policy says: an implicit deny, and no statement.
    """
    if is_a_create_on_a_family(case):
        return "implicitDeny", []
    return ("explicitDeny" if case["refusedBy"] else "allowed"), list(case["refusedBy"])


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
    if case.get("carries"):
        # The tags the resource carries, as they are spelled. Only a case in two spellings says them that
        # way, and such a case is not put to the simulator.
        entries.extend(entry(f"aws:ResourceTag/{key}", [value]) for key, value in case["carries"].items())
    elif case["resource"] is not None:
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
    """Why the simulator's answer differs from what is expected of it for the case, or None when it does not."""
    wanted, expected = expected_of_the_simulator(case)
    if decision != wanted or sids != expected:
        where = f" (asked on {case['on']})"
        return f"{case['name']}{where}: expected {wanted} by {expected}, IAM said {decision} by {sids}"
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
    # A create is asked about in two places: on every resource, where the create statement and the statement
    # about the spelling of a tag that is set stand, and on the family taken literally, where a Runtime's and a
    # Gateway's create were measured to be authorized. Nothing but a create is asked about on every resource,
    # and a harness's create nowhere else.
    assert document["resources"]["any"] == "*"
    for case in document["cases"]:
        create = case["action"] in CREATE_ACTIONS
        if case["on"] == "any":
            assert create, case["name"]
        if create:
            assert case["on"] in ("any", FAMILY_OF.get(case["action"])), case["name"]
    # Each kind of principal creates each of the three.
    for action in CREATE_ACTIONS:
        senders = {case["principal"] is None for case in document["cases"] if case["action"] == action}
        assert senders == {True, False}, action
    # Both halves of a create are asked about on each family, each with a refusal and a request that passes.
    for action, family in FAMILY_OF.items():
        assert document["resources"][family].endswith("/*")
        for half in (action, TAG_RESOURCE):
            answers = {bool(case["refusedBy"]) for case in document["cases"] if (case["on"], case["action"]) == (family, half)}
            assert answers == {True, False}, (family, half)
    # The tag request of a create carries the tenant it asks for as the resource's own, as the service sends it:
    # one value, or both spellings as they are spelled when the request names the tag twice. The create action
    # carries no resource tag.
    for case in document["cases"]:
        if case["on"] not in FAMILY_OF.values():
            continue
        if case["action"] == TAG_RESOURCE:
            asked = {key: value for key, value in (case.get("tags") or {}).items() if key.lower() == document["tagKey"]}
            if len(asked) > 1:
                assert case.get("carries") == asked and case["resource"] is None, case["name"]
            else:
                assert "carries" not in case, case["name"]
                assert case["resource"] == (next(iter(asked.values())) if asked else None), case["name"]
        else:
            assert case["resource"] is None and "carries" not in case, case["name"]
    # Three statements read the resource's tag. The claim statement names only what exists (an id of two
    # characters or more). The first and the third name the whole family, where the tag request of a create
    # carries the tag it asks for as the resource's own, and each leaves that request out: its tenant is the
    # one the resource carries. They read that tenant through a policy variable, beside the condition that
    # the resource carries the tag.
    by_sid = {statement["Sid"]: statement for statement in statements}
    reading = [statement["Sid"] for statement in statements if "aws:ResourceTag/" in json.dumps(statement["Condition"])]
    assert reading == [*READ_THE_TENANT_THAT_IS_THERE, "NoTenantPrincipalClaimsWhatNamesNoTenant"]
    claim = by_sid["NoTenantPrincipalClaimsWhatNamesNoTenant"]
    assert all(resource.endswith("/??*") for resource in claim["Resource"])
    assert "${" not in json.dumps(claim)
    # It names the removal beside the tag request, in the order of the first statement: a tenant principal
    # neither sets nor removes the tenant tag where the resource carries none. (Until the fourth live
    # measurement it named the tag request alone.)
    assert claim["Action"] == ["bedrock-agentcore:TagResource", UNTAG_RESOURCE] == by_sid[READ_THE_TENANT_THAT_IS_THERE[0]]["Action"]
    claimed = [case for case in document["cases"] if "NoTenantPrincipalClaimsWhatNamesNoTenant" in case["refusedBy"]]
    assert {case["action"] for case in claimed} == {TAG_RESOURCE, UNTAG_RESOURCE}
    assert {case["on"] for case in claimed} == {"runtime", "gateway", "runtime-endpoint"}
    assert all(case["principal"] is not None and case["resource"] is None for case in claimed)
    # Twin: the same removal by a principal without a tenant tag passes.
    twin = next(case for case in document["cases"] if case["name"] == "a principal without a tenant removes the tenant tag of a Runtime that names none")
    assert (twin["action"], twin["principal"], twin["resource"], twin["refusedBy"]) == (UNTAG_RESOURCE, None, None, [])
    for sid in READ_THE_TENANT_THAT_IS_THERE:
        statement = by_sid[sid]
        assert all(resource.endswith("/*") and "?" not in resource for resource in statement["Resource"]), sid
        assert statement["Condition"]["StringNotEquals"]["aws:RequestTag/tenant-id"] == THE_TENANT_THAT_IS_THERE, sid
        assert statement["Condition"]["Null"]["aws:ResourceTag/tenant-id"] == "false", sid
    assert [sid for sid in sids if THE_TENANT_THAT_IS_THERE in json.dumps(by_sid[sid])] == READ_THE_TENANT_THAT_IS_THERE
    # The fifth statement holds one pattern for each letter of the key, and stands on every resource.
    fifth = by_sid["TheTenantTagIsSetInOneSpellingOnly"]
    assert fifth["Resource"] == "*"
    assert fifth["Condition"]["ForAnyValue:StringLike"]["aws:TagKeys"] == [
        "T?????-??",
        "tE????-??",
        "teN???-??",
        "tenA??-??",
        "tenaN?-??",
        "tenanT-??",
        "tenant-I?",
        "tenant-iD",
    ]


def test_a_case_that_holds_the_tag_in_two_spellings_is_not_put_to_the_simulator() -> None:
    document = guard_cases()
    by_name = {case["name"]: case for case in document["cases"]}
    twice = [case for case in document["cases"] if holds_two_spellings(case)]
    # Every placement that was measured live: 35 cases. 31 hold two spellings of which one is the policy's. Four
    # hold three spellings, or two neither of which is the policy's: the requests of the fourth measurement,
    # which state the statements that refuse them whichever value IAM reads. The first two are the ones the
    # file held before the statement that refuses them was there.
    assert len(twice) == 35
    assert [case["measured"] for case in twice if "tenant-id" not in case["tags"]] == ["CS1", "CS2"]
    assert [case["measured"] for case in twice if len([key for key in case["tags"] if key.lower() == "tenant-id"]) == 3] == ["CS3", "CS4"]
    assert [case["name"] for case in twice[:2]] == [
        "the Runtime's own tenant sets its own tenant with another tenant under another spelling beside it",
        "the Runtime's own tenant sets its own tenant under both spellings",
    ]
    # In a tag request on a Runtime and on a Gateway, in each half of a create, in a harness's create and on a
    # role. Each is refused.
    assert {case["on"] for case in twice} == {"runtime", "gateway", "runtime-family", "gateway-family", "any", "role"}
    assert all(case["refusedBy"] for case in twice)
    simulated = simulated_cases(document)
    assert len(document["cases"]) == 205
    assert len(simulated) == len(document["cases"]) - len(twice) == 170
    # Such a request would hand the simulator one condition key under two names, which it does not take
    # (InvalidInput: Duplicate context key).
    for case in twice:
        names = [entry["ContextKeyName"].lower() for entry in context_entries(case, document["tagKey"])]
        assert len(names) - len(set(names)) >= 1, case["name"]
    # The tag request of a create in two spellings carries both as the resource's own: two keys under two names.
    carried = [case for case in document["cases"] if case.get("carries")]
    assert [(case["action"], case["on"]) for case in carried] == [(TAG_RESOURCE, "gateway-family")] * 2
    for case in carried:
        assert case in twice
        names = [entry["ContextKeyName"].lower() for entry in context_entries(case, document["tagKey"])]
        assert len(names) - len(set(names)) == 2, case["name"]
    # Twin: no case that is put to the simulator does.
    for case in simulated:
        names = [entry["ContextKeyName"].lower() for entry in context_entries(case, document["tagKey"])]
        assert len(names) == len(set(names)), case["name"]
    # A key that only looks like another spelling is another key: that case is put to the simulator, and it
    # rests on the patterns of the fifth statement alone.
    lookalike = by_name["the Runtime's own tenant sets its own tenant with a key beside it that only looks like another spelling"]
    assert set(lookalike["tags"]) == {"tenant-id", "Target-Id"}
    assert lookalike in simulated and lookalike["refusedBy"] == ["TheTenantTagIsSetInOneSpellingOnly"]


def test_a_create_action_on_a_family_is_expected_as_the_simulator_answers_it_and_asked_again_on_every_resource() -> None:
    statements = guard_statements()
    document = guard_cases()
    by_sid = {statement["Sid"]: statement for statement in statements}
    simulated = simulated_cases(document)
    on_a_family = [case for case in simulated if is_a_create_on_a_family(case)]
    # The eight cases the simulator answers with an implicit deny and no matched statement, whatever the case
    # expects and whatever the policy says. Measured on 2026-12-01 for these statements, and on 2026-11-30 for
    # the ten that stood before the sixth named a removal, for the nine of the build before, and with one policy
    # that allows everything and no statement of the guard: the create actions name no resource type, and the
    # simulator does not match them against an ARN.
    assert [case["name"] for case in on_a_family] == [
        "a create on the Runtime family: a principal without a tenant creates for a tenant",
        "a create on the Runtime family: a tenant principal creates for another tenant",
        "a create on the Runtime family: a tenant principal creates for its own tenant",
        "a create on the Runtime family: a tenant principal creates for its own tenant under another spelling",
        "a create on the Gateway family: a principal without a tenant creates for a tenant",
        "a create on the Gateway family: a tenant principal creates for another tenant",
        "a create on the Gateway family: a tenant principal creates for its own tenant",
        "a create on the Gateway family: a principal without a tenant creates with other tags only",
    ]
    # Both answers are among them: the simulator's implicit deny is no refusal by the guard and no pass.
    assert {bool(case["refusedBy"]) for case in on_a_family} == {True, False}
    for case in on_a_family:
        assert case["action"] in FAMILY_OF and document["resources"][case["on"]].endswith("/*"), case["name"]
        own = ("explicitDeny" if case["refusedBy"] else "allowed"), case["refusedBy"]
        # As the case states it, the simulator is expected to answer what it can: the implicit deny.
        assert expected_of_the_simulator(case) == ("implicitDeny", [])
        assert disagreement(case, "implicitDeny", []) is None
        # The case's own answer there is reported. The day the simulator matches such an action against a
        # family, this module fails and says so, and the exception can go.
        assert disagreement(case, *own) is not None
        # The same request on every resource, where the simulator does match the action: the case's own answer.
        twin = on_every_resource(case)
        assert not is_a_create_on_a_family(twin)
        assert expected_of_the_simulator(twin) == own
        assert disagreement(twin, *own) is None
        assert disagreement(twin, "implicitDeny", []) is not None
        request = simulation_request(twin, document, statements)
        assert request["ResourceArns"] == ["*"] and request["ActionNames"] == [case["action"]]
        assert request.get("ContextEntries") == simulation_request(case, document, statements).get("ContextEntries")
        # Why the answer on `*` is the statements' answer on the family as well: every statement that refuses
        # the case stands on every resource.
        for sid in case["refusedBy"]:
            assert by_sid[sid]["Resource"] == "*", (case["name"], sid)
    # The statements that name a create action at all are the fifth and the create statement, both on `*`.
    naming = [
        statement["Sid"]
        for statement in statements
        if set(CREATE_ACTIONS) & set(statement["Action"] if isinstance(statement["Action"], list) else [statement["Action"]])
    ]
    assert naming == ["TheTenantTagIsSetInOneSpellingOnly", "ATenantPrincipalCreatesOnlyForItsOwnTenant"]
    assert [by_sid[sid]["Resource"] for sid in naming] == ["*", "*"]
    # Twins: every other case that is put to the simulator is expected as the case states it. Among them are a
    # tag request on a family, which the simulator does match, and a create on every resource.
    others = [case for case in simulated if not is_a_create_on_a_family(case)]
    assert len(others) == 162
    for case in others:
        assert expected_of_the_simulator(case) == (("explicitDeny" if case["refusedBy"] else "allowed"), case["refusedBy"]), case["name"]
        assert disagreement(case, "implicitDeny", []) is not None, case["name"]
    assert {FAMILY_OF[action] for action in FAMILY_OF} <= {case["on"] for case in others if case["action"] == TAG_RESOURCE}
    assert {case["action"] for case in others if case["on"] == "any"} == set(CREATE_ACTIONS)
    # A create action on a family that names the tag in two spellings is not put to the simulator at all.
    assert len([case for case in document["cases"] if is_a_create_on_a_family(case)]) == len(on_a_family) + 6


def test_a_request_supplies_the_keys_a_case_holds_and_no_others() -> None:
    statements = guard_statements()
    document = guard_cases()
    by_name = {case["name"]: case for case in document["cases"]}
    assert len(policy_inputs(statements)) == 11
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
    # A create on every resource, where the create statement stands: the tags of the request, and no resource tag.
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
    # The same create where it was measured to be authorized: the create action on the family taken literally.
    name = "a create on the Runtime family: a tenant principal creates for another tenant"
    measured = simulation_request(by_name[name], document, statements)
    assert measured["ActionNames"] == ["bedrock-agentcore:CreateAgentRuntime"]
    assert measured["ResourceArns"] == ["arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/*"]
    assert keys_of(name) == keys_of("a tenant principal creates a Runtime for another tenant")
    # The tags of a create, as a tag request on the same string. It carries the tenant it asks for as the
    # resource's own, which is what the service sends: the key the first and the third statement read. Each
    # leaves this request out, because the tenant it asks for is the one the resource carries; without that
    # condition they refused the stock pipeline's create.
    name = "a create's tags on the Runtime family: a principal without a tenant"
    family = simulation_request(by_name[name], document, statements)
    assert family["ActionNames"] == [TAG_RESOURCE]
    assert family["ResourceArns"] == ["arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/*"]
    assert keys_of(name) == {
        "aws:ResourceTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-a"],
    }
    assert keys_of("a create's tags on the Gateway family: a tenant principal with another tenant") == {
        "aws:PrincipalTag/tenant-id": ["tenant-b"],
        "aws:ResourceTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-a"],
    }
    # A create that names no tenant sends a tag request that carries none.
    assert keys_of("a create's tags on the Gateway family: a principal without a tenant, other tags only") == {
        "aws:TagKeys": ["team"],
        "aws:RequestTag/team": ["travel"],
    }
    # The tags of a Runtime endpoint's create, as the tag request on the endpoints of the Runtime taken
    # literally, which carries the tenant the request asks for as the resource's own.
    name = "an endpoint's tags on the endpoint family: a principal without a tenant"
    endpoint = simulation_request(by_name[name], document, statements)
    assert endpoint["ActionNames"] == [TAG_RESOURCE]
    assert endpoint["ResourceArns"] == [
        "arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/travel_agent-0123456789/runtime-endpoint/*"
    ]
    assert keys_of(name) == {
        "aws:ResourceTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-a"],
    }
    # A key that only looks like another spelling is supplied as it is spelled, beside the tag.
    name = "the Runtime's own tenant sets its own tenant with a key beside it that only looks like another spelling"
    assert keys_of(name) == {
        "aws:PrincipalTag/tenant-id": ["tenant-a"],
        "aws:ResourceTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id", "Target-Id"],
        "aws:RequestTag/tenant-id": ["tenant-a"],
        "aws:RequestTag/Target-Id": ["x"],
    }
    # A Runtime endpoint that exists is asked about by its own ARN, with the endpoint's own tag as the
    # resource's: measured live, IAM reads that tag and not the Runtime's.
    name = "a tenant gives its own tenant to a Runtime endpoint that names none, on a Runtime that names that tenant"
    existing = simulation_request(by_name[name], document, statements)
    assert existing["ActionNames"] == [TAG_RESOURCE]
    assert existing["ResourceArns"] == [
        "arn:aws:bedrock-agentcore:eu-west-1:444444444444:runtime/travel_agent-0123456789/runtime-endpoint/travel_endpoint"
    ]
    assert keys_of(name) == {
        "aws:PrincipalTag/tenant-id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-a"],
    }
    # A request of the series after an assignment is stated once for each thing authorization can see: no
    # resource tag while the tag that was assigned is not yet seen, and the tag once it is seen.
    unseen = "another tenant removes the tag of a Runtime that was just assigned a tenant, while authorization does not yet see it"
    seen = "another tenant removes the tag of a Runtime that was just assigned a tenant, once authorization sees it"
    assert simulation_request(by_name[unseen], document, statements)["ActionNames"] == [UNTAG_RESOURCE]
    assert keys_of(unseen) == {"aws:PrincipalTag/tenant-id": ["tenant-b"], "aws:TagKeys": ["tenant-id"]}
    assert keys_of(seen) == {**keys_of(unseen), "aws:ResourceTag/tenant-id": ["tenant-a"]}
    assert by_name[unseen]["refusedBy"] == ["NoTenantPrincipalClaimsWhatNamesNoTenant"]
    assert by_name[seen]["refusedBy"] == ["TheTenantTagStaysWithItsTenant"]
    # A tenant tag that is there with an empty value is supplied with the empty value, and the case is put to
    # the simulator like any other: it answers for a tag that is there.
    name = "a principal without a tenant gives a tenant to a Runtime whose tenant tag is there with an empty value"
    assert keys_of(name) == {
        "aws:ResourceTag/tenant-id": [""],
        "aws:TagKeys": ["tenant-id"],
        "aws:RequestTag/tenant-id": ["tenant-a"],
    }
    assert by_name[name] in simulated_cases(document)
    assert expected_of_the_simulator(by_name[name]) == (
        "explicitDeny",
        ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"],
    )
    # A case that says what the resource carries tag by tag supplies each as it is spelled. It holds two
    # spellings, so it is built here and not put to the simulator.
    name = "a create's tags on the Gateway family: a tenant principal with another tenant and its own tenant under another spelling"
    assert keys_of(name) == {
        "aws:PrincipalTag/tenant-id": ["tenant-a"],
        "aws:ResourceTag/tenant-id": ["tenant-b"],
        "aws:ResourceTag/Tenant-Id": ["tenant-a"],
        "aws:TagKeys": ["tenant-id", "Tenant-Id"],
        "aws:RequestTag/tenant-id": ["tenant-b"],
        "aws:RequestTag/Tenant-Id": ["tenant-a"],
    }
    assert by_name[name] not in simulated_cases(document)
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
    assert refusing_sids(answer("explicitDeny", 11, 5, 6), statements) == (
        "explicitDeny",
        ["TheTenantTagHasOneSpelling", "TheTenantTagIsSetInOneSpellingOnly", "WhatATenantPrincipalCreatesIsItsTenants"],
    )
    assert refusing_sids(answer("explicitDeny", 8, 7), statements) == (
        "explicitDeny",
        ["NoTenantPrincipalClaimsWhatNamesNoTenant", "ATenantPrincipalCreatesOnlyForItsOwnTenant"],
    )
    assert refusing_sids(answer("explicitDeny", 10, 9), statements) == (
        "explicitDeny",
        ["ATenantPrincipalNamesOnlyItsOwnTenant", "ATenantPrincipalDoesNotRemoveATenant"],
    )
    # An implicit deny names no statement.
    assert refusing_sids(answer("implicitDeny"), statements) == ("implicitDeny", [])
    case = {"name": "example", "action": TAG_RESOURCE, "on": "runtime", "refusedBy": ["TheTenantTagStaysWithItsTenant"]}
    assert disagreement(case, "explicitDeny", ["TheTenantTagStaysWithItsTenant"]) is None
    # A denial by another statement, a missing denial and an unexpected one are all disagreements.
    assert disagreement(case, "explicitDeny", ["TheTenantTagIsSetToItsOwnTenant"]) is not None
    assert disagreement(case, "allowed", []) is not None
    passing = {"name": "example", "action": TAG_RESOURCE, "on": "runtime", "refusedBy": []}
    assert disagreement(passing, "explicitDeny", ["TheTenantTagStaysWithItsTenant"]) is not None
    assert disagreement(passing, "allowed", []) is None
    # An implicit deny would mean the request never reached the allow: not what a passing case is.
    assert disagreement(passing, "implicitDeny", []) is not None
    # But for a create action on a family, where it is the one answer the simulator gives.
    created = {"name": "example", "action": "bedrock-agentcore:CreateGateway", "on": "gateway-family", "refusedBy": []}
    assert disagreement(created, "implicitDeny", []) is None
    assert disagreement(created, "allowed", []) == "example (asked on gateway-family): expected implicitDeny by [], IAM said allowed by []"
    assert disagreement(on_every_resource(created), "allowed", []) is None
    assert disagreement(on_every_resource(created), "implicitDeny", []) == "example (asked on any): expected allowed by [], IAM said implicitDeny by []"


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
    asked = 0
    for case in simulated_cases(document):
        # A create action on a family is asked about twice: as the case states it, where the simulator is
        # expected to answer its implicit deny, and on every resource, where it is expected to answer as the
        # case says. Every other case is asked about as it stands.
        for request in [case, on_every_resource(case)] if is_a_create_on_a_family(case) else [case]:
            asked += 1
            decision, sids = refusing_sids(
                iam.simulate_custom_policy(**simulation_request(request, document, statements)), statements
            )
            problem = disagreement(request, decision, sids)
            if problem:
                disagreements.append(problem)
    assert asked == 170 + 8
    assert disagreements == []
