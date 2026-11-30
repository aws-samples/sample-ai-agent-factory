# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The proposer function and the change approver function through their Lambda handlers.

Over one audit table fake and a stand-in for what the functions read to
check a change. Every refusal has its positive twin, in the same test or
right beside it.

1. A proposal is made.
2. A proposal is taken back.
3. A proposal is decided, and an approval yields its descriptor.
4. What an approval checks again.
5. The audit trail: what is written, what is only logged, and when a write fails.
6. Two functions, two roles, and their routes.
7. What release approval reads of an approved proposal.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import iter_route_contexts
from mangum import Mangum

from portal_api import proposals
from portal_api.actions import app as actions_app
from portal_api.actions import audit_writer, proposal_checks, proposal_flow
from portal_api.app import create_app
from portal_api.aws import audit as audit_reader
from tests.proposal_functions import (
    ANN,
    ANN2,
    CHANGE_APPROVER,
    DEMOTE,
    DEV,
    DEV2,
    DEV_TOO,
    NO_WORKSTREAM,
    NOT_FOUND,
    PAT,
    PAT_TOO,
    PROMOTE,
    PROPOSER,
    REASON,
    SEC,
    SEC_TOO,
    SRE,
    TABLE,
    VIEW,
    Functions,
    refusals_logged,
)
from tests.proposal_world import gateway_check
from tests.test_api import event
from tests.test_sweeper_role import LeadingKeys

ROOT = Path(__file__).resolve().parent.parent
REQUESTS, DECISIONS = "PROPOSAL-REQUESTS#ws1/travel-agent", "PROPOSALS#ws1/travel-agent"


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Functions:
    return Functions(monkeypatch)


# --- 1. a proposal is made --------------------------------------------------------------------------------


def test_a_developer_of_the_tenant_asks_for_a_tool_and_nothing_but_the_proposal_is_recorded(world):
    code, body = world.propose(DEV)
    assert code == 201, body
    proposal_id = body["proposal_id"]
    ref = proposals.parse_proposal_id(proposal_id)
    assert (ref.tenant_id, ref.agent_id) == ("ws1", "travel-agent")
    assert body == {
        "action": "proposal_create",
        "outcome": "allowed",
        "proposal_id": proposal_id,
        "status": "proposed",
        "tenant_id": "ws1",
        "agent_id": "travel-agent",
        "kind": "tool_subscription",
        "note": proposal_flow.CREATED_NOTE.format(key="agenticai/gaRegistryExpectedToolIds"),
        "request_id": body["request_id"],
        "audit_complete": True,
    }
    # The answer says what a proposal is: nothing is changed by it, nor by its approval, and where
    # the Workload pipeline takes the value from today.
    assert "Nothing that is deployed was changed" in body["note"] and "waits for the decision" in body["note"]
    assert (
        "only when it is merged in the repository and the Workload pipeline of the Workstream has run" in body["note"]
    )
    assert "{" not in body["note"] and "not from a file of the repository" in body["note"]
    # The proposal itself: one item, in the partition of what was proposed, under its serial.
    (item,) = world.items("MADE#")
    assert (item["pk"], item["sk"]) == (REQUESTS, f"MADE#{ref.serial}")
    assert item["proposal_id"] == proposal_id and item["proposal_kind"] == "tool_subscription"
    assert json.loads(item["change"]) == {"add": ["tool-hidden"], "remove": []}
    assert (item["proposed_by"], item["proposed_by_label"], item["proposed_by_role"]) == (
        "dev-1",
        "dev@example.com",
        "developer",
    )
    assert item["reason"] == REASON and item["request_id"] == body["request_id"] and "check" not in item
    # Its two events, and nothing in the partition of the decisions.
    assert world.trail() == [("proposal_create", "intent", "allowed"), ("proposal_create", "result", "allowed")]
    intent, result = world.events()
    assert intent["pk"] == result["pk"] == REQUESTS and intent["sk"].startswith("EVENT#")
    assert intent["reason"] == (
        "proposal of a change of tool subscriptions; held: PRO-01-P, PRO-02-P, PRO-06-P, PRO-04-P"
    )
    assert (result["reason"], result["status_after"], result["proposal_id"]) == (REASON, "proposed", proposal_id)
    assert (result["tenant_id"], result["agent_id"], result["actor_subject"]) == ("ws1", "travel-agent", "dev-1")
    assert not [key for key in world.dynamo.items if key[0].startswith("PROPOSALS#")]
    # A tool to add is checked against the Platform Registry alone: no cell was asked for anything.
    assert world.reader.calls == ["approved_tool_ids"]
    assert world.status(proposal_id) == "proposed" and item["proposed_at"] <= intent["at"]


def test_a_promotion_is_proposed_with_the_check_that_was_made_for_it(world):
    code, body = world.propose(SEC, "policy_mode", PROMOTE)
    assert code == 201, body
    assert body["note"] == proposal_flow.CREATED_NOTE.format(key="agenticai/gatewayPolicyEngineMode")
    made = world.state(body["proposal_id"]).made
    assert made.change == {"from": "LOG_ONLY", "to": "ENFORCE"} and made.proposed_by_role == "security"
    assert made.check["verdict"] == "clean" and made.check["acknowledged"] is False
    assert made.check["totals"] == {"allow": 12, "deny": 0, "no_determining_policy": 0, "mismatch_errors": 0}
    assert made.check["gateways"][0]["gateway_name"] == "ws1-tools"
    assert world.reader.calls == ["gateways", "promotion_checks"]
    assert world.events()[0]["reason"].endswith("held: PRO-01-P, PRO-02-P, PRO-06-P, PRO-08-P, PRO-05-P")
    # Twin: a return to logging needs the mode and no check, and stores none.
    world.decide("approve", PAT, body["proposal_id"])
    world.reader.calls.clear()
    world.reader.found = [proposals.GatewayMode("ws1-tools", "nonprod", "enforce")]
    back = world.made(SEC, "policy_mode", change=DEMOTE)
    assert world.reader.calls == ["gateways"] and world.state(back).made.check is None


@pytest.mark.parametrize(
    ("claims", "kind", "role"),
    [
        (VIEW, "tool_subscription", "readonly"),
        (SRE, "tool_subscription", "sre"),
        (ANN, "tool_subscription", "approver"),
        (ANN, "policy_mode", "approver"),
        # A role that proposes one kind and not the other.
        (DEV, "policy_mode", "developer"),
        (SEC, "tool_subscription", "security"),
    ],
)
def test_a_role_that_may_not_propose_this_kind_is_refused_and_leaves_nothing_in_the_history(
    world, caplog, claims, kind, role
):
    code, body = world.propose(claims, kind)
    assert code == 403 and "PRO-01-N" in body["detail"] and f"'{role}'" in body["detail"], body
    assert body["action"] == "proposal_create" and body["request_id"]
    assert world.dynamo.items == {} and world.reader.calls == []
    # The refusal is in the function's log, with the request id the answer carries.
    (logged,) = refusals_logged(caplog)
    assert body["request_id"] in logged and "PRO-01-N" in logged
    # Twin: a role that may, for the same Workstream.
    allowed = DEV if kind == "tool_subscription" else SEC
    assert world.propose(allowed, kind)[0] == 201


def test_a_workstream_of_another_tenant_answers_as_one_that_is_not_configured(world, caplog):
    unknown = world.propose(DEV, agent="no-such-agent")
    assert unknown == NO_WORKSTREAM
    # A developer of ws2 names the Workstream of ws1, and a developer of ws1 the one of ws2.
    assert world.propose(DEV2) == unknown
    assert world.propose(DEV, tenant="ws2", agent="claims-agent") == unknown
    assert world.propose(DEV, tenant="ws2", agent="travel-agent") == unknown  # no cell carries the two together
    assert world.dynamo.items == {} and world.dynamo.calls == [] and world.reader.calls == []
    # Each is logged with its reason; the answers say nothing of it.
    logged = refusals_logged(caplog)
    assert len(logged) == 4 and sum("PRO-02-N" in line for line in logged) == 2
    assert all("answered 404 as for one that does not exist" in line for line in logged)
    # A role that may not propose this kind is told so (403) whichever Workstream it names: the
    # answer rests on the role and the kind alone, and says nothing of what exists.
    for tenant, agent in (("ws1", "travel-agent"), ("ws2", "claims-agent"), ("ws1", "no-such-agent")):
        code, body = world.propose(DEV2, "policy_mode", tenant=tenant, agent=agent)
        assert code == 403 and "PRO-01-N" in body["detail"], (tenant, agent, body)
    # Twins: each developer for a Workstream of the tenant they hold, and platform for both.
    assert world.propose(DEV)[0] == 201 and world.propose(DEV2, tenant="ws2", agent="claims-agent")[0] == 201
    assert world.propose(PAT)[0] == 201 and world.propose(PAT, tenant="ws2", agent="claims-agent")[0] == 201


def test_a_request_without_a_person_is_refused_before_anything_else(world):
    assert world.propose(None) == (401, {"detail": "Not authenticated"})
    stranger = {"sub": "x-1", "cognito:groups": "[strangers]"}
    assert world.propose(stranger) == (403, {"detail": "No portal role is assigned to this identity"})
    assert world.decide("approve", None, "ws1.travel-agent.20260101T000000Z-000000000000")[0] == 401
    assert world.withdraw(None, "ws1.travel-agent.20260101T000000Z-000000000000")[0] == 401
    assert world.dynamo.items == {}


@pytest.mark.parametrize(
    ("change", "where"),
    [
        ({"reason": "too short"}, "reason"),
        ({"kind": "something else"}, None),
        ({"change": {"add": [], "remove": []}}, "remove"),
        ({"note": "something more"}, "note"),
        ({"change": {"add": ["tool-hidden"], "remove": ["tool-hidden"]}}, "remove"),
        ({"change": {"add": ["Not A Tool Id"], "remove": []}}, "add"),
        ({"acknowledge_denies": True}, "acknowledge_denies"),
    ],
)
def test_a_body_that_is_not_a_proposal_is_refused_with_the_field_it_is_about(world, change, where):
    code, body = world.propose(DEV, **change)
    assert code == 422 and isinstance(body["detail"], list), body
    for item in body["detail"]:
        assert set(item) == {"loc", "msg", "type"}
    if where is not None:
        assert [item for item in body["detail"] if where in item["loc"]], body
    assert world.dynamo.items == {}
    # Twin: the same request without the change is taken.
    assert world.propose(DEV)[0] == 201


def test_a_tool_that_has_no_approved_record_is_refused_and_the_refusal_is_on_record_once_a_day(world, monkeypatch):
    day = ["2026-11-30"]
    ticks = iter(range(1, 10_000))
    monkeypatch.setattr(audit_writer, "now_stamp", lambda: f"{day[0]}T10:00:00.{next(ticks):06d}Z")
    code, body = world.propose(DEV, change={"add": ["tool-new"], "remove": []})
    assert code == 403 and "PRO-04-N" in body["detail"] and "tool-new" in body["detail"], body
    assert body["action"] == "proposal_create"
    # The developer holds the role and the tenant, so the refusal is in the Workstream's history: once.
    assert world.trail() == [("proposal_create", "result", "denied")]
    (denied,) = world.events()
    assert denied["pk"] == REQUESTS and denied["sk"].startswith("OTHER#") and denied["request_id"] == body["request_id"]
    assert "proposal_id" not in denied and world.items("MADE#") == []
    for _ in range(3):
        assert world.propose(DEV, change={"add": ["tool-other"], "remove": []})[0] == 403
    assert len(world.events()) == 1
    # Another person's refusal is that person's own, and so is the same person's on another day.
    assert world.propose(DEV_TOO, change={"add": ["tool-new"], "remove": []})[0] == 403
    assert len(world.events()) == 2
    day[0] = "2026-12-01"
    assert world.propose(DEV, change={"add": ["tool-new"], "remove": []})[0] == 403
    assert len(world.events()) == 3
    # Twin: a tool with an approved record.
    world.reader.approved = world.reader.approved | {"tool-new"}
    assert world.propose(DEV, change={"add": ["tool-new"], "remove": []})[0] == 201


def test_a_tool_to_remove_must_be_served_by_a_gateway_of_the_workstream_now(world):
    code, body = world.propose(DEV, change={"add": [], "remove": ["tool-hidden"]})
    assert code == 403 and "PRO-04-N" in body["detail"] and "nothing to remove: tool-hidden" in body["detail"]
    # To know what is served, the Workstream's gateways are read, with the tools their targets stand for.
    assert world.reader.calls == ["gateways:tools"]
    world.reader.calls.clear()
    # Twin: the tool the gateways serve. Nothing is asked of the registry for a change that adds nothing.
    code, body = world.propose(DEV, change={"add": [], "remove": ["tool-echo"]})
    assert code == 201 and world.reader.calls == ["gateways:tools"]
    assert world.state(body["proposal_id"]).made.change == {"add": [], "remove": ["tool-echo"]}


def test_a_workstream_holds_ten_proposals_that_wait_and_the_eleventh_is_refused(world):
    made = [world.made(DEV) for _ in range(10)]
    code, body = world.propose(DEV)
    assert code == 403 and "PRO-06-N" in body["detail"] and "10 proposals" in body["detail"], body
    assert len(world.items("MADE#")) == 10
    # Another Workstream of the same tenant has room of its own.
    assert world.propose(DEV, agent="quiet-agent")[0] == 201
    # Twin: once one of the ten is settled, the next is taken.
    assert world.withdraw(DEV, made[0])[0] == 200
    assert world.propose(DEV)[0] == 201
    assert world.propose(DEV)[0] == 403


def test_one_change_of_the_policy_mode_waits_at_a_time(world):
    first = world.made(SEC, "policy_mode")
    code, body = world.propose(PAT, "policy_mode")
    assert code == 403 and "PRO-06-N" in body["detail"] and "already waits" in body["detail"], body
    # Twins: a change of tool subscriptions is taken beside it, and a change of mode once the first is settled.
    assert world.propose(DEV)[0] == 201
    assert world.decide("reject", PAT, first)[0] == 200
    assert world.propose(PAT, "policy_mode")[0] == 201


def test_a_change_of_mode_starts_from_the_mode_the_reader_reports_now(world):
    world.reader.found = [proposals.GatewayMode("ws1-tools", "nonprod", "enforce")]
    code, body = world.propose(SEC, "policy_mode", PROMOTE)
    assert code == 409 and "PRO-08-N" in body["detail"], body
    assert "starts from LOG_ONLY" in body["detail"] and "ws1-tools (nonprod): ENFORCE" in body["detail"]
    assert world.items("MADE#") == [] and world.trail() == [("proposal_create", "result", "denied")]
    # No gateway carries the Workstream's tags: the mode is not known.
    world.reader.found = []
    code, body = world.propose(PAT, "policy_mode", DEMOTE)
    assert code == 409 and "PRO-08-N" in body["detail"] and "tenant-id and agent-id tags" in body["detail"]
    # Twin: the change that starts from the mode the gateways are in.
    world.reader.found = [proposals.GatewayMode("ws1-tools", "nonprod", "enforce")]
    assert world.propose(SEC, "policy_mode", DEMOTE)[0] == 201


def test_a_promotion_whose_check_counted_denials_needs_the_proposers_acknowledgement(world):
    world.reader.checks = [gateway_check(verdict="would_deny", allow=40, deny=2, no_policy=1)]
    code, body = world.propose(SEC, "policy_mode", PROMOTE)
    assert code == 403 and "PRO-05-N" in body["detail"], body
    assert "counted 3 decision(s) that would have been denied (ws1-tools)" in body["detail"]
    assert world.items("MADE#") == []
    # Twin: with the acknowledgement the proposal is taken, and the counts are stored with it.
    code, body = world.propose(SEC, "policy_mode", PROMOTE, acknowledge_denies=True)
    assert code == 201, body
    check = world.state(body["proposal_id"]).made.check
    assert check["verdict"] == "would_deny" and check["acknowledged"] is True
    assert (check["totals"]["deny"], check["totals"]["no_determining_policy"]) == (2, 1)


@pytest.mark.parametrize(
    ("verdict", "said"), [("no_traffic", "found no decision"), ("not_readable", "could not be read")]
)
def test_a_promotion_whose_check_says_nothing_is_refused_with_or_without_an_acknowledgement(world, verdict, said):
    world.reader.checks = [gateway_check(verdict=verdict)]
    for acknowledge in (False, True):
        code, body = world.propose(SEC, "policy_mode", PROMOTE, acknowledge_denies=acknowledge)
        assert code == 403 and "PRO-05-N" in body["detail"] and said in body["detail"], body
    assert world.items("MADE#") == []
    # Twin: a check that counted calls and no denial.
    world.reader.checks = [gateway_check(verdict="clean")]
    assert world.propose(SEC, "policy_mode", PROMOTE)[0] == 201


def test_a_cell_that_does_not_let_the_functions_in_is_asked_nothing_and_the_refusal_says_so(world):
    world.reader.not_granted = ["prod"]
    code, body = world.propose(SEC, "policy_mode", PROMOTE)
    assert code == 409 and "PRO-08-N" in body["detail"], body
    assert "this Workstream's prod cell does not let the portal check a proposed change there" in body["detail"]
    assert "agenticai/portalProposalChecks" in body["detail"] and "nothing was read there" in body["detail"]
    code, body = world.propose(DEV, change={"add": [], "remove": ["tool-echo"]})
    assert code == 409 and "PRO-04-N" in body["detail"] and "tools to remove" in body["detail"], body
    world.reader.not_granted = ["nonprod", "prod"]
    assert "nonprod and prod cell" in world.propose(PAT, "policy_mode", DEMOTE)[1]["detail"]
    assert world.reader.calls == [] and world.items("MADE#") == []
    # Twin: a change that only adds tools needs no cell, and is taken all the same.
    assert world.propose(DEV)[0] == 201 and world.reader.calls == ["approved_tool_ids"]
    # Twin: with the cells open, the same changes are taken.
    world.reader.not_granted = None
    assert world.propose(SEC, "policy_mode", PROMOTE)[0] == 201
    assert world.propose(DEV, change={"add": [], "remove": ["tool-echo"]})[0] == 201


def test_a_read_that_fails_decides_nothing_and_records_nothing(world, caplog):
    world.reader.fail = proposal_checks.ReadFailed("The Tool Gateways of the Workstream could not be read", "Throttled")
    code, body = world.propose(SEC, "policy_mode", PROMOTE)
    assert code == 502, body
    assert body["detail"] == "The Tool Gateways of the Workstream could not be read (Throttled). Nothing was recorded."
    assert body["action"] == "proposal_create" and body["request_id"] in refusals_logged(caplog)[0]
    assert world.dynamo.items == {}
    # Twin: the same request once the read works.
    world.reader.fail = None
    assert world.propose(SEC, "policy_mode", PROMOTE)[0] == 201


# --- 2. a proposal is taken back ----------------------------------------------------------------------------


def test_the_person_who_made_a_proposal_takes_it_back_while_it_waits(world):
    proposal_id = world.made(DEV)
    code, body = world.withdraw(DEV, proposal_id)
    assert code == 200, body
    assert body == {
        "action": "proposal_withdraw",
        "outcome": "allowed",
        "proposal_id": proposal_id,
        "status": "withdrawn",
        "reason": "No longer needed by the team.",
        "descriptor": None,
        "note": None,
        "request_id": body["request_id"],
        "audit_complete": True,
    }
    (claim,) = world.items("WITHDRAWN#")
    assert claim["pk"] == REQUESTS and claim["actor_subject"] == "dev-1" and claim["request_id"] == body["request_id"]
    assert world.trail()[2:] == [("proposal_withdraw", "intent", "allowed"), ("proposal_withdraw", "result", "allowed")]
    result = world.events()[-1]
    assert (result["status_before"], result["status_after"], result["proposal_id"]) == (
        "proposed",
        "withdrawn",
        proposal_id,
    )
    assert world.status(proposal_id) == "withdrawn"
    assert not [key for key in world.dynamo.items if key[0].startswith("PROPOSALS#")]
    # Settled: it is not withdrawn twice, and nobody decides it.
    code, body = world.withdraw(DEV, proposal_id)
    assert code == 409 and body["detail"] == (
        "this proposal is withdrawn; only a proposal that waits for a decision can be withdrawn"
    )
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 409 and "this proposal is withdrawn" in body["detail"] and "can be approved" in body["detail"]
    assert world.status(proposal_id) == "withdrawn" and world.items("VERDICT#") == []


def test_only_its_proposer_takes_a_proposal_back(world, caplog):
    proposal_id = world.made(DEV)
    # Another developer of the tenant, and the platform role: both may propose, neither made this one.
    for claims in (DEV_TOO, PAT):
        code, body = world.withdraw(claims, proposal_id)
        assert code == 403 and "PRO-07-N" in body["detail"], body
        assert world.withdraw(claims, proposal_id)[0] == 403
    # Each has a part in the Workstream's proposals, so each refusal is on record: once.
    denied = [e for e in world.events() if e["outcome"] == "denied"]
    assert [(e["action"], e["actor_subject"], e["sk"][:6]) for e in denied] == [
        ("proposal_withdraw", "dev-9", "OTHER#"),
        ("proposal_withdraw", "pat-1", "OTHER#"),
    ]
    assert {e["proposal_id"] for e in denied} == {proposal_id} and {e["pk"] for e in denied} == {REQUESTS}
    # A role that proposes nothing is refused for the role, and that is only logged.
    caplog.clear()
    code, body = world.withdraw(ANN, proposal_id)
    assert code == 403 and "PRO-01-N" in body["detail"] and len(refusals_logged(caplog)) == 1
    assert len([e for e in world.events() if e["outcome"] == "denied"]) == 2
    assert world.status(proposal_id) == "proposed"
    # Twin: its proposer.
    assert world.withdraw(DEV, proposal_id)[0] == 200


@pytest.mark.parametrize("action", ["withdraw", "approve", "reject"])
def test_a_proposal_of_another_tenant_answers_as_one_that_does_not_exist(world, caplog, action):
    proposal_id = world.made(PAT, tenant="ws1")
    stranger = DEV2 if action == "withdraw" else ANN2
    world.dynamo.calls.clear()
    world.dynamo.queried.clear()

    def ask(claims: dict, target: str) -> tuple[int, Any]:
        return world.withdraw(claims, target) if action == "withdraw" else world.decide(action, claims, target)

    unknown = ask(stranger, "ws2.claims-agent.20200101T000000Z-ffffffffffff")
    assert unknown == NOT_FOUND
    assert ask(stranger, proposal_id) == unknown
    # Nothing of another tenant's proposal was read for it, and nothing was written.
    assert not [call for call in world.dynamo.calls if call == "put_item"]
    assert not [key for key in world.dynamo.queried if "ws1/" in key]
    assert [line for line in refusals_logged(caplog) if "PRO-02-N" in line and proposal_id in line]
    # An id of any other form answers the same, and what was sent is not repeated in the log.
    caplog.clear()
    for strange in ("no-such-proposal", "ws1.travel-agent", "ws9.nobody.20200101T000000Z-ffffffffffff", "x" * 300):
        assert ask(PAT, strange) == unknown, strange
    assert all("(not a proposal id)" in line or "ws9.nobody" in line for line in refusals_logged(caplog))
    assert world.status(proposal_id) == "proposed"
    # Twin: a person who holds the tenant.
    assert ask(PAT_TOO if action != "withdraw" else PAT, proposal_id)[0] == 200


# --- 3. a proposal is decided -------------------------------------------------------------------------------


def test_a_second_person_approves_and_is_handed_the_change_descriptor(world):
    proposal_id = world.made(DEV)
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 200, body
    descriptor = body["descriptor"]
    assert body == {
        "action": "proposal_approve",
        "outcome": "allowed",
        "proposal_id": proposal_id,
        "status": "approved",
        "reason": "Reviewed with the owners of the Workstream.",
        "descriptor": descriptor,
        "note": proposal_flow.APPROVED_NOTE.format(key="agenticai/gaRegistryExpectedToolIds"),
        "request_id": body["request_id"],
        "audit_complete": True,
    }
    # The answer says what was handed back, what it does not do, and where the pipeline takes the
    # value from today: by the context key of this kind of change, as the descriptor does.
    assert "nothing that is deployed was changed" in body["note"] and "{" not in body["note"]
    assert descriptor["applies_to"]["context_key"] in body["note"]
    assert "the person who operates the pipeline deploys the Workload pipeline stack again" in body["note"]
    assert (
        "only when it is merged in the repository and the Workload pipeline of the Workstream has run" in body["note"]
    )
    # The descriptor is the proposal that was approved, and names the two people by role.
    assert (descriptor["proposal_id"], descriptor["kind"]) == (proposal_id, "tool_subscription")
    assert (descriptor["tenant_id"], descriptor["agent_id"]) == ("ws1", "travel-agent")
    assert descriptor["environments"] == ["nonprod", "prod"]
    assert descriptor["change"] == {"add": ["tool-hidden"], "remove": []}
    assert descriptor["applies_to"]["context_key"] == "agenticai/gaRegistryExpectedToolIds"
    assert descriptor["proposed"]["by_role"] == "developer" and descriptor["proposed"]["reason"] == REASON
    assert (
        descriptor["approved"]["by_role"] == "approver" and descriptor["approved"]["request_id"] == body["request_id"]
    )
    text = json.dumps(descriptor, sort_keys=True)
    assert "@" not in text and "dev-1" not in text and "ann-1" not in text
    canonical = json.dumps(
        {k: v for k, v in descriptor.items() if k != "sha256"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    )
    assert descriptor["sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    # The decision: its claim with the descriptor, and its confirmation, in the partition of the decisions.
    (claim,) = world.items("VERDICT#")
    (stands,) = world.items("STANDS#")
    assert claim["pk"] == stands["pk"] == DECISIONS and claim["decision"] == "approve"
    assert json.loads(claim["descriptor"]) == descriptor and claim["proposed_by"] == "dev-1"
    assert (claim["actor_subject"], claim["actor_label"], claim["actor_role"]) == (
        "ann-1",
        "ann@example.com",
        "approver",
    )
    assert stands["request_id"] == claim["request_id"] == body["request_id"]
    state = world.state(proposal_id)
    assert state.status == "approved" and state.descriptor == descriptor
    # Its two events name the proposal and who proposed it: that is what release approval reads.
    intent, result = world.events("PROPOSALS#")
    assert (intent["action"], intent["phase"], result["phase"], result["outcome"]) == (
        "proposal_approve",
        "intent",
        "result",
        "allowed",
    )
    assert intent["reason"].endswith("held: PRO-01-P, PRO-02-P, PRO-03-P, PRO-04-P")
    for recorded in (intent, result):
        assert (recorded["proposal_id"], recorded["proposed_by"]) == (proposal_id, "dev-1")
        assert recorded["sk"].startswith("EVENT#")
    assert (result["status_before"], result["status_after"]) == ("proposed", "approved")
    # Nothing but the audit table was written, and no cell was asked for a change that only adds a tool.
    assert world.reader.calls == ["approved_tool_ids", "approved_tool_ids"]


def test_a_second_person_rejects_and_no_descriptor_exists(world):
    proposal_id = world.made(DEV)
    world.reader.calls.clear()
    code, body = world.decide("reject", ANN, proposal_id, "The agents do not need this tool yet.")
    assert code == 200 and (body["action"], body["status"]) == ("proposal_reject", "rejected"), body
    assert body["descriptor"] is None and body["note"] is None
    (claim,) = world.items("VERDICT#")
    assert claim["decision"] == "reject" and "descriptor" not in claim and len(world.items("STANDS#")) == 1
    state = world.state(proposal_id)
    assert state.status == "rejected" and state.descriptor is None
    assert state.decision.reason == "The agents do not need this tool yet."
    # A rejection checks nothing of what is deployed: anyone who may decide may reject.
    assert world.reader.calls == []
    # Settled: neither an approval, nor a second rejection, nor a withdrawal follows.
    for action in ("approve", "reject"):
        code, body = world.decide(action, PAT, proposal_id)
        assert code == 409 and "this proposal is rejected" in body["detail"], body
    assert world.withdraw(DEV, proposal_id)[0] == 409
    assert world.status(proposal_id) == "rejected" and len(world.items("VERDICT#")) == 1


@pytest.mark.parametrize(
    ("proposer", "second", "kind"),
    [(PAT, PAT_TOO, "tool_subscription"), (SEC, SEC_TOO, "policy_mode"), (PAT, SEC, "policy_mode")],
)
def test_the_person_who_made_a_proposal_cannot_decide_it_whatever_the_role(world, proposer, second, kind):
    proposal_id = world.made(proposer, kind)
    for action in ("approve", "reject", "approve"):
        code, body = world.decide(action, proposer, proposal_id)
        assert code == 403 and "PRO-03-N" in body["detail"], body
        assert body["action"] == f"proposal_{action}"
    # The proposer may decide proposals of this kind, so the refusals are on record: once for each decision.
    denied = [e for e in world.events("PROPOSALS#") if e["outcome"] == "denied"]
    assert sorted(e["action"] for e in denied) == ["proposal_approve", "proposal_reject"]
    assert {e["sk"][:6] for e in denied} == {"OTHER#"} and {e["proposal_id"] for e in denied} == {proposal_id}
    assert world.status(proposal_id) == "proposed" and world.items("VERDICT#") == []
    # Twin: a second person of the same role, or of another that may decide.
    code, body = world.decide("approve", second, proposal_id)
    assert code == 200 and body["descriptor"]["proposal_id"] == proposal_id, body


@pytest.mark.parametrize(
    ("claims", "kind", "said"),
    [
        (DEV, "tool_subscription", "a decision on a proposal needs"),
        (VIEW, "tool_subscription", "a decision on a proposal needs"),
        (SRE, "policy_mode", "a decision on a proposal needs"),
        # An approver decides tool subscriptions and no change of the policy mode.
        (ANN, "policy_mode", "a decision on a change of the policy mode needs the platform or security role"),
    ],
)
def test_a_role_that_may_not_decide_this_kind_is_refused_and_leaves_nothing_in_the_history(
    world, caplog, claims, kind, said
):
    proposal_id = world.made(PAT, kind)
    for action in ("approve", "reject"):
        code, body = world.decide(action, claims, proposal_id)
        assert code == 403 and "PRO-01-N" in body["detail"] and said in body["detail"], body
    assert not world.events("PROPOSALS#") and len(refusals_logged(caplog)) == 2
    assert world.status(proposal_id) == "proposed"
    # Twin: a role that decides this kind.
    assert world.decide("approve", ANN if kind == "tool_subscription" else SEC, proposal_id)[0] == 200


def test_a_decision_that_was_taken_is_not_taken_again(world):
    proposal_id = world.made(DEV)
    assert world.decide("approve", ANN, proposal_id)[0] == 200
    descriptor = world.state(proposal_id).descriptor
    for action in ("approve", "reject", "approve"):
        code, body = world.decide(action, SEC, proposal_id)
        assert code == 409 and "this proposal is approved" in body["detail"], body
    code, body = world.withdraw(DEV, proposal_id)
    assert code == 409 and body["detail"] == (
        "this proposal is approved; only a proposal that waits for a decision can be withdrawn"
    )
    # Each of those refusals is on record once, and the decision and its descriptor are what they were.
    denied = [(e["action"], e["actor_subject"]) for e in world.events() if e["outcome"] == "denied"]
    assert sorted(denied) == [
        ("proposal_approve", "sec-1"),
        ("proposal_reject", "sec-1"),
        ("proposal_withdraw", "dev-1"),
    ]
    state = world.state(proposal_id)
    assert state.status == "approved" and state.descriptor == descriptor and state.decision.actor_subject == "ann-1"
    assert len(world.items("VERDICT#")) == 1 and world.items("WITHDRAWN#") == []


# --- 4. what an approval checks again -----------------------------------------------------------------------


def test_an_approval_asks_again_whether_the_tools_are_still_what_the_proposal_assumed(world):
    proposal_id = world.made(DEV, change={"add": ["tool-hidden"], "remove": ["tool-echo"]})
    # The tool lost its approved record since.
    world.reader.approved = frozenset({"tool-echo"})
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 403 and "PRO-04-N" in body["detail"] and "tool-hidden" in body["detail"], body
    # The tool to remove is served no more.
    world.reader.approved = frozenset({"tool-echo", "tool-hidden"})
    world.reader.served = frozenset()
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 403 and "nothing to remove: tool-echo" in body["detail"], body
    assert world.status(proposal_id) == "proposed" and world.items("VERDICT#") == []
    # The two refusals are by the same rule for the same person and proposal: on record once.
    assert [e["outcome"] for e in world.events("PROPOSALS#")] == ["denied"]
    # Twins: a rejection asks nothing, and with everything as the proposal assumed the approval is taken.
    world.reader.served = frozenset({"tool-echo"})
    assert world.decide("approve", ANN, proposal_id)[0] == 200


def test_an_approval_asks_again_what_mode_the_gateways_are_in(world):
    proposal_id = world.made(SEC, "policy_mode", change=PROMOTE)
    world.reader.found = [proposals.GatewayMode("ws1-tools", "nonprod", "enforce")]
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 409 and "PRO-08-N" in body["detail"] and "ws1-tools (nonprod): ENFORCE" in body["detail"], body
    assert world.status(proposal_id) == "proposed"
    # Twin: a rejection is still open to the same person, and settles the proposal.
    assert world.decide("reject", PAT, proposal_id)[0] == 200


def test_an_approval_runs_the_promotion_check_again_and_the_acknowledgement_is_the_proposers(world):
    # Proposed on a clean check, without an acknowledgement.
    clean = world.made(SEC, "policy_mode", change=PROMOTE)
    world.reader.checks = [gateway_check(verdict="would_deny", allow=50, deny=4)]
    code, body = world.decide("approve", PAT, clean)
    assert code == 403 and "PRO-05-N" in body["detail"], body
    assert "now counts 4 decision(s)" in body["detail"] and "reject it, and propose the change again" in body["detail"]
    assert world.decide("reject", PAT, clean)[0] == 200
    # Proposed with the acknowledgement: the approval passes, and the counts of that moment are kept with it.
    acknowledged = world.made(SEC, "policy_mode", change=PROMOTE, acknowledge_denies=True)
    world.reader.checks = [gateway_check(verdict="would_deny", allow=60, deny=7, no_policy=2)]
    code, body = world.decide("approve", PAT, acknowledged)
    assert code == 200, body
    state = world.state(acknowledged)
    assert state.made.check["totals"]["deny"] == 4 and state.decision.check["totals"]["deny"] == 7
    assert state.decision.check["acknowledged"] is True
    descriptor = body["descriptor"]
    assert descriptor["promotion_check"]["totals"] == {
        "allow": 60,
        "deny": 7,
        "no_determining_policy": 2,
        "mismatch_errors": 0,
    }
    assert descriptor["promotion_check"]["check_sha256"] == state.decision.check["check_sha256"]
    assert descriptor["applies_to"] == {
        "context_key": "agenticai/gatewayPolicyEngineMode",
        "expected_current_value": "LOG_ONLY",
        "new_value": "ENFORCE",
    }
    assert world.events("PROPOSALS#")[-2]["reason"].endswith("held: PRO-01-P, PRO-02-P, PRO-03-P, PRO-08-P, PRO-05-P")


@pytest.mark.parametrize("verdict", ["no_traffic", "not_readable"])
def test_a_check_that_says_nothing_when_the_proposal_is_approved_stops_the_approval(world, verdict):
    proposal_id = world.made(SEC, "policy_mode", change=PROMOTE, acknowledge_denies=False)
    world.reader.checks = [gateway_check(verdict=verdict)]
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 403 and "PRO-05-N" in body["detail"] and "cannot be approved" in body["detail"], body
    assert world.status(proposal_id) == "proposed"
    # Twin: the check reads again, and counted no denial.
    world.reader.checks = [gateway_check(verdict="clean")]
    assert world.decide("approve", PAT, proposal_id)[0] == 200


def test_an_approval_that_cannot_be_checked_is_not_taken_and_a_rejection_still_is(world):
    proposal_id = world.made(SEC, "policy_mode", change=PROMOTE)
    world.reader.calls.clear()
    world.reader.not_granted = ["nonprod"]
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 409 and "does not let the portal check a proposed change there" in body["detail"], body
    assert world.reader.calls == []
    world.reader.not_granted = None
    world.reader.fail = proposal_checks.ReadFailed("The Tool Gateways of the Workstream could not be read", "Timeout")
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 502 and "(Timeout). Nothing was recorded." in body["detail"], body
    assert world.status(proposal_id) == "proposed" and world.items("VERDICT#") == []
    assert world.decide("reject", PAT, proposal_id)[0] == 200


# --- 5. the audit trail ---------------------------------------------------------------------------------------


def test_nothing_is_recorded_when_the_trail_cannot_be_read_or_the_intent_cannot_be_written(world):
    world.dynamo.fail_query = True
    assert world.propose(DEV) == (503, {"detail": "The audit trail could not be read, so nothing was recorded"})
    world.dynamo.fail_query = False
    world.dynamo.fail_put_numbers = {1}
    assert world.propose(DEV) == (503, {"detail": "The audit trail could not be written, so nothing was recorded"})
    assert world.dynamo.items == {}
    proposal_id = world.made(DEV)
    before = dict(world.dynamo.items)
    world.dynamo.fail_put_numbers = {world.dynamo._puts + 1}
    assert world.decide("approve", ANN, proposal_id)[0] == 503
    world.dynamo.fail_put_numbers = {world.dynamo._puts + 1}
    assert world.withdraw(DEV, proposal_id)[0] == 503
    assert world.dynamo.items == before and world.status(proposal_id) == "proposed"
    world.dynamo.fail_query = True
    assert world.decide("approve", ANN, proposal_id)[0] == 503 and world.withdraw(DEV, proposal_id)[0] == 503
    world.dynamo.fail_query = False
    # Twin: with the table back, the decision is taken.
    assert world.decide("approve", ANN, proposal_id)[0] == 200


def test_a_proposal_whose_write_is_not_answered_is_said_to_be_not_known(world):
    world.dynamo.fail_put_numbers = {2}  # the intent is written, the proposal's own item is not answered
    code, body = world.propose(DEV)
    assert code == 502 and body["action"] == "proposal_create" and body["request_id"], body
    assert body["detail"].startswith("It is not known whether the proposal was recorded (ProvisionedThroughput")
    assert "Read the proposals again before trying again" in body["detail"]
    # The intent stands without a result: the history shows that something was begun.
    assert world.trail() == [("proposal_create", "intent", "allowed")]


def test_an_action_whose_result_cannot_be_written_stands_and_says_so(world):
    world.dynamo.fail_put_numbers = {3}
    code, body = world.propose(DEV)
    assert code == 201 and body["audit_complete"] is False, body
    proposal_id = body["proposal_id"]
    assert world.status(proposal_id) == "proposed" and world.trail() == [("proposal_create", "intent", "allowed")]
    # An approval: its intent, its claim and its confirmation are written, its result is not.
    world.dynamo.fail_put_numbers = {world.dynamo._puts + 4}
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 200 and body["audit_complete"] is False and body["descriptor"], body
    assert world.status(proposal_id) == "approved"
    assert world.trail("PROPOSALS#") == [("proposal_approve", "intent", "allowed")]


def test_each_function_keeps_to_the_leading_keys_of_its_role(world):
    """A whole life of three proposals under the two roles' keys: refused, made, decided and withdrawn."""
    both = ("PROPOSAL-REQUESTS#", "PROPOSALS#")
    proposer = LeadingKeys(world.dynamo.items, write=("PROPOSAL-REQUESTS#",), read=both)
    approver = LeadingKeys(world.dynamo.items, write=("PROPOSALS#",), read=both)
    world.tables = {PROPOSER: proposer, CHANGE_APPROVER: approver}
    assert world.propose(DEV, change={"add": ["tool-new"], "remove": []})[0] == 403
    first = world.made(PAT)
    assert world.decide("approve", PAT, first)[0] == 403
    assert world.withdraw(DEV_TOO, first)[0] == 403
    assert world.decide("approve", ANN, first)[0] == 200
    second = world.made(SEC, "policy_mode")
    assert world.withdraw(SEC, second)[0] == 200
    third = world.made(DEV)
    assert world.decide("reject", ANN, third)[0] == 200
    assert proposer.denied == [] and approver.denied == []
    assert [world.status(each) for each in (first, second, third)] == ["approved", "withdrawn", "rejected"]
    # Every item lies in a partition of the function that wrote it.
    for (partition, sort_key), item in world.dynamo.items.items():
        kind = sort_key.split("#", 1)[0]
        if kind in ("MADE", "WITHDRAWN"):
            assert partition.startswith("PROPOSAL-REQUESTS#")
        elif kind in ("VERDICT", "STANDS"):
            assert partition.startswith("PROPOSALS#")
        else:
            action = item["action"]["S"]
            mine = partition.startswith("PROPOSAL-REQUESTS#")
            assert mine is (action in ("proposal_create", "proposal_withdraw")), (partition, action)


def test_neither_role_can_write_what_the_other_records(world):
    """The two-person rule in IAM: with the other role's keys, each half of the flow records nothing."""
    both = ("PROPOSAL-REQUESTS#", "PROPOSALS#")
    proposal_id = world.made(DEV)
    before = dict(world.dynamo.items)
    # The change approver's code under the proposer's role: it cannot write a decision.
    wrong = LeadingKeys(world.dynamo.items, write=("PROPOSAL-REQUESTS#",), read=both)
    world.tables = {CHANGE_APPROVER: wrong}
    assert world.decide("approve", ANN, proposal_id) == (
        503,
        {"detail": "The audit trail could not be written, so nothing was recorded"},
    )
    assert wrong.denied == [("PutItem", "PROPOSALS#ws1/travel-agent")]
    # The proposer's code under the change approver's role: it cannot write a proposal or a withdrawal.
    wrong = LeadingKeys(world.dynamo.items, write=("PROPOSALS#",), read=both)
    world.tables = {PROPOSER: wrong}
    assert world.propose(DEV)[0] == 503 and world.withdraw(DEV, proposal_id)[0] == 503
    assert set(wrong.denied) == {("PutItem", "PROPOSAL-REQUESTS#ws1/travel-agent")}
    assert world.dynamo.items == before and world.status(proposal_id) == "proposed"
    # A role that reads only its own partition cannot decide either: no trail, no decision.
    blind = LeadingKeys(world.dynamo.items, write=("PROPOSALS#",), read=("PROPOSALS#",))
    world.tables = {CHANGE_APPROVER: blind}
    assert world.decide("approve", ANN, proposal_id)[0] == 503
    # Twin: each function under its own keys.
    world.tables = {}
    assert world.decide("approve", ANN, proposal_id)[0] == 200


def test_the_claims_of_the_event_carry_no_weight(world):
    """A principal that invokes a function directly writes the event. Who the caller is comes from the token."""
    proposal_id = world.made(DEV)
    world.monkeypatch.setenv("PORTAL_ACTION_ROLE", CHANGE_APPROVER)
    request = event(f"/proposals/{proposal_id}/approve", "POST", DEV)  # the token of the proposer
    request["requestContext"]["authorizer"] = {"jwt": {"claims": ANN, "scopes": []}, "lambda": {"subject": "ann-1"}}
    request["body"] = json.dumps({"reason": "Approving as somebody else."})
    request["headers"]["content-type"] = "application/json"
    response = world.handlers[CHANGE_APPROVER](request, None)
    assert response["statusCode"] == 403 and "PRO-01-N" in response["body"]  # a developer decides nothing
    assert world.status(proposal_id) == "proposed"


# --- 6. two functions, two roles, and their routes ------------------------------------------------------------


def test_each_function_serves_its_own_two_routes_and_no_other_function_serves_them(world):
    proposal_id = world.made(DEV)
    missing = (404, {"detail": "Not found"})
    body = {"reason": "Reviewed with the owners of the Workstream."}
    # The proposer function has no route for a decision, and the change approver none for a proposal.
    for action in ("approve", "reject"):
        assert world.post(f"/proposals/{proposal_id}/{action}", ANN, body, function=PROPOSER) == missing
    assert world.post(f"/proposals/{proposal_id}/withdraw", DEV, body, function=CHANGE_APPROVER) == missing
    proposal = {"tenant_id": "ws1", "agent_id": "travel-agent", "kind": "tool_subscription"}
    proposal |= {"change": {"add": ["tool-hidden"], "remove": []}, "reason": REASON}
    assert world.post("/proposals", DEV, proposal, function=CHANGE_APPROVER) == missing
    # A function that is configured for another part than its handler's answers 404 for everything.
    assert world.post(f"/proposals/{proposal_id}/approve", ANN, body, configured=PROPOSER) == missing
    assert world.post("/proposals", DEV, proposal, configured=CHANGE_APPROVER) == missing
    assert world.status(proposal_id) == "proposed" and len(world.items("MADE#")) == 1
    # The read API serves no write, and the other action functions do not know the routes.
    read = Mangum(create_app(), lifespan="off")
    for path in ("/proposals", f"/proposals/{proposal_id}/approve", f"/proposals/{proposal_id}/withdraw"):
        assert read(event(path, "POST", PAT), None)["statusCode"] == 405
    for part in ("registrar", "approver", "containment", "release-approver"):
        world.monkeypatch.setenv("PORTAL_ACTION_ROLE", part)
        other = Mangum(actions_app.create_action_app(part), lifespan="off")
        for path in ("/proposals", f"/proposals/{proposal_id}/approve", f"/proposals/{proposal_id}/withdraw"):
            assert other(event(path, "POST", PAT), None)["statusCode"] == 404, (part, path)


def test_each_half_of_the_flow_is_run_only_by_the_function_whose_role_can_write_it(world):
    """Were a route wired to the wrong function, the flow itself refuses: its part is in its own settings."""
    from portal_api.actions.engine import ActionError
    from portal_api.config import load_action_settings
    from portal_api.models.proposals import ProposalReasonInput
    from tests.proposal_world import person

    proposal_id = world.made(DEV)
    env = {key: value for key, value in __import__("os").environ.items() if key.startswith("PORTAL_")}
    reason = ProposalReasonInput(reason="Reviewed with the owners.")
    ann = person("ann-1", "approvers", "approver")
    as_proposer = proposal_flow.ProposalService(
        load_action_settings({**env, "PORTAL_ACTION_ROLE": PROPOSER}), world.dynamo, ann, world.reader
    )
    with pytest.raises(ActionError) as refused:
        as_proposer.decide("approve", proposal_id, reason)
    assert refused.value.status == 404
    dev = person("dev-1", "devs", "developer")
    as_approver = proposal_flow.ProposalService(
        load_action_settings({**env, "PORTAL_ACTION_ROLE": CHANGE_APPROVER}), world.dynamo, dev, world.reader
    )
    with pytest.raises(ActionError) as refused:
        as_approver.withdraw(proposal_id, reason)
    assert refused.value.status == 404
    with pytest.raises(ActionError):
        as_approver.decide("publish", proposal_id, reason)  # no such decision exists
    assert world.status(proposal_id) == "proposed"


@pytest.mark.parametrize(
    ("entry", "paths"),
    [
        ("proposer_handler", ["/api/v1/proposals", "/api/v1/proposals/{proposal_id}/withdraw"]),
        (
            "change_approver_handler",
            ["/api/v1/proposals/{proposal_id}/approve", "/api/v1/proposals/{proposal_id}/reject"],
        ),
    ],
)
def test_the_entry_points_load_the_two_functions_and_the_build_copies_them(entry, paths):
    script = (
        f"import {entry} as entry\n"
        "from fastapi.routing import iter_route_contexts\n"
        "routes = list(iter_route_contexts(entry.app.routes))\n"
        "assert sorted(route.path for route in routes) == " + repr(paths) + ", routes\n"
        "assert all(route.methods == {'POST'} for route in routes)\n"
        "assert callable(entry.handler)\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr
    copied = next(line for line in (ROOT / "build.sh").read_text().splitlines() if line.startswith("cp handler.py"))
    assert f"{entry}.py" in copied.split()
    source = (ROOT / f"{entry}.py").read_text()
    assert "MIT-0" in source and "create_action_app(" in source and "\nhandler = " in source


def test_the_two_applications_have_only_post_routes_and_the_read_api_only_get():
    for part, count in ((PROPOSER, 2), (CHANGE_APPROVER, 2)):
        routes = list(iter_route_contexts(actions_app.create_action_app(part).routes))
        assert len(routes) == count and all(route.methods == {"POST"} for route in routes)
    with pytest.raises(ValueError, match="proposer or change-approver"):
        actions_app.create_action_app("proposals")


# --- 7. what release approval reads of an approved proposal ----------------------------------------------------


def approved_since(world: Functions, days: int = 30) -> Any:
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
    return audit_reader.read_approved_proposals(world.dynamo, TABLE, "ws1", "travel-agent", since)


def test_an_approval_names_its_proposer_where_release_approval_looks_for_it(world):
    assert approved_since(world).proposers == frozenset() and approved_since(world).settled
    approved = world.made(DEV)
    # A proposal that waits, one that is refused a decision, one that is rejected and one that is withdrawn name nobody.
    rejected = world.made(PAT)
    assert world.decide("approve", PAT, rejected)[0] == 403  # its own proposer: refused, and on record
    assert world.decide("reject", ANN, rejected)[0] == 200
    withdrawn = world.made(DEV_TOO)
    assert world.withdraw(DEV_TOO, withdrawn)[0] == 200
    assert approved_since(world).proposers == frozenset()
    # Twin: the approval names the person who proposed, and the proposal.
    assert world.decide("approve", ANN, approved)[0] == 200
    found = approved_since(world)
    assert found.settled and found.proposers == frozenset({"dev-1"})
    assert [(e.proposal_id, e.proposed_by, e.phase) for e in found.events] == [(approved, "dev-1", "result")]
    # What that read asked for is the range of what was done: the refusals lie beside it and are not read.
    world.dynamo.prefixes.clear()
    approved_since(world)
    assert world.dynamo.prefixes == [("PROPOSALS#ws1/travel-agent", "EVENT#")]
    assert [e for e in world.events("PROPOSALS#") if e["sk"].startswith("OTHER#")]


def test_the_proposer_of_an_approved_proposal_cannot_approve_the_release_and_another_person_can(monkeypatch):
    """Slice C reads what slice D writes: the release approval function over the proposal functions' own records."""
    from tests import test_release

    release = test_release.World(monkeypatch)
    cells = json.loads(__import__("os").environ["PORTAL_CELLS"])
    proposing = Functions(monkeypatch, cells)
    proposing.dynamo = release.dynamo
    # The platform person proposes, and a second person approves.
    proposal_id = proposing.made(PAT)
    assert proposing.decide("approve", ANN, proposal_id)[0] == 200
    monkeypatch.setenv("PORTAL_ACTION_ROLE", "release-approver")
    code, body = release.post("approve", claims=PAT)
    assert code == 403 and "REL-03-N" in body["detail"], body
    assert release.waits()
    # The proposer may still reject, and another person may approve.
    code, body = release.post("approve", claims=test_release.ANN3)
    assert code == 200 and body["decision"] == "Approved", body
