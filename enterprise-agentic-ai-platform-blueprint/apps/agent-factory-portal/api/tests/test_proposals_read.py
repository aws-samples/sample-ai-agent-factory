# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Change proposals in the read API: ``GET /proposals`` and ``GET /proposals/{proposal_id}``.

On the three-tenant fleet (``tests/read_scope_world.py``), whose Workstreams
of ``ws1`` and ``ws2`` hold four proposals each, made and settled by the
functions' own code. The properties of the read scope run over both routes
in ``tests/test_read_scope_routes.py``; this file holds what is particular
to them.

1. The list.
2. One proposal, in each status.
3. What is not found, and a deployment that takes no proposals.
4. What the caller is told of proposing and deciding.
5. How fresh a read is, and how much it reads.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import pytest

from portal_api import proposals
from portal_api.actions import audit_writer
from portal_api.actions.proposal_flow import ProposalService
from portal_api.aws import audit as audit_reader
from portal_api.config import load_action_settings
from portal_api.models.portal import AuditEvent
from portal_api.models.proposals import ProposalReasonInput, ToolSubscriptionInput
from tests import read_scope_world as w
from tests.proposal_world import FakeReader, person
from tests.read_scope_world import TABLE, World

WS1, WS2 = w.PROPOSALS["ws1"], w.PROPOSALS["ws2"]
NOT_FOUND = (404, {"detail": "Proposal not found"})
NOT_ACTIVE = (404, {"detail": "Change proposals are not switched on in this deployment."})
# The person who made the proposals of ws1, signed in as a developer of ws1.
PROPOSER_WS1 = {"sub": "proposer-of-ws1", "cognito:groups": "[devs1]"}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def listed(world: World, claims: dict[str, str], query: str = "") -> list[dict[str, Any]]:
    status, body = world.get("/proposals", claims, query)
    assert status == 200, (status, body)
    return body


def one(world: World, proposal_id: str, claims: dict[str, str] = w.DEV1) -> dict[str, Any]:
    status, body = world.get(f"/proposals/{proposal_id}", claims)
    assert status == 200, (status, body)
    return body


def function(world: World, part: str, who: Any, reader: FakeReader | None = None) -> ProposalService:
    """One of the two proposal functions over the fleet's audit table."""
    env = {**world.env, "PORTAL_ACTION_ROLE": part, "PORTAL_GROUP_TENANT_MAP": json.dumps(w.TENANT_MAP)}
    return ProposalService(load_action_settings(env), world.dynamo, who, reader or FakeReader())


def asked_for_a_tool(tenant: str = "ws1", agent: str = "alpha-agent") -> ToolSubscriptionInput:
    return ToolSubscriptionInput(
        tenant_id=tenant,
        agent_id=agent,
        kind="tool_subscription",
        change={"add": ["tool-echo"], "remove": []},
        reason="One more tool for the agents of the team.",
    )


DEVELOPER = person("sub-devs1", "devs1", "developer", "devs1@example.com")
APPROVER = person("sub-appr1", "appr1", "approver", "appr1@example.com")


# --- 1. the list ----------------------------------------------------------------------------------------------


def test_the_list_holds_the_proposals_of_the_callers_workstreams_newest_first(world):
    mine = listed(world, w.DEV1)
    assert [(p["proposal_id"], p["status"], p["kind"]) for p in mine] == [
        (WS1["withdrawn"], "withdrawn", "policy_mode"),
        (WS1["rejected"], "rejected", "tool_subscription"),
        (WS1["approved"], "approved", "policy_mode"),
        (WS1["waiting"], "proposed", "tool_subscription"),
    ]
    assert {(p["tenant_id"], p["agent_id"]) for p in mine} == {("ws1", "alpha-agent")}
    assert [p["proposal_id"] for p in listed(world, w.DEV2)] == list(reversed(WS2.values()))
    assert listed(world, w.READER0) == []
    # The fleet readers read both tenants'. Reading gives no authority: each is still decided by its own rules.
    both = sorted([*WS1.values(), *WS2.values()])
    for claims in (w.SECURITY, w.SRE, w.FINOPS, w.PLATFORM, w.AUDITOR):
        assert sorted(p["proposal_id"] for p in listed(world, claims)) == both
    # A row of the list holds no history; the proposal's own read does.
    assert {p["events"] for p in mine} == {None} and {p["events_truncated"] for p in mine} == {False}


def test_a_filter_narrows_the_list_and_never_widens_it(world):
    assert [p["proposal_id"] for p in listed(world, w.DEV1, "status=approved")] == [WS1["approved"]]
    assert [p["status"] for p in listed(world, w.DEV1, "status=proposed")] == ["proposed"]
    assert len(listed(world, w.DEV1, "tenant_id=ws1")) == 4 and len(listed(world, w.DEV1, "agent_id=alpha-agent")) == 4
    assert listed(world, w.DEV1, "tenant_id=ws2") == [] and listed(world, w.DEV1, "agent_id=beta-agent") == []
    assert len(listed(world, w.SECURITY, "tenant_id=ws2")) == 4
    assert len(listed(world, w.SECURITY, "status=withdrawn")) == 2
    assert listed(world, w.SECURITY, "tenant_id=ws1&agent_id=beta-agent") == []
    for query in ("status=pending", "status=descriptor", "tenant_id=ws%201", "agent_id=../x"):
        assert world.get("/proposals", w.DEV1, query)[0] == 422, query


# --- 2. one proposal, in each status ----------------------------------------------------------------------------


def test_a_proposal_that_waits_has_no_decision_and_no_descriptor(world):
    body = one(world, WS1["waiting"])
    assert {name: body[name] for name in ("proposal_id", "tenant_id", "agent_id", "kind", "change", "status")} == {
        "proposal_id": WS1["waiting"],
        "tenant_id": "ws1",
        "agent_id": "alpha-agent",
        "kind": "tool_subscription",
        "change": {"add": ["tool-hidden"], "remove": []},
        "status": "proposed",
    }
    assert body["reason"] == "The agents of ws1 need the second tool."
    assert (body["proposed_by_label"], body["proposed_by_role"]) == ("proposer-of-ws1@example.com", "platform")
    assert body["proposed_at"] == "2026-01-15T10:01:00.000001Z" and body["proposed_by_me"] is False
    for name in ("decided_by_label", "decided_by_role", "decided_at", "decision_reason", "withdrawn_at"):
        assert body[name] is None, name
    assert body["check"] is None and body["decision_check"] is None and body["descriptor"] is None
    # Its history, newest first: the proposer's own attempt to approve it is on record as a refusal.
    assert [(e["action"], e["phase"], e["outcome"]) for e in body["events"]] == [
        ("proposal_approve", "result", "denied"),
        ("proposal_create", "result", "allowed"),
        ("proposal_create", "intent", "allowed"),
    ]
    assert "PRO-03-N" in body["events"][0]["reason"] and body["events_truncated"] is False
    assert {e["proposal_id"] for e in body["events"]} == {WS1["waiting"]}


def test_an_approved_proposal_carries_the_descriptor_the_approval_handed_out_for_every_reader_the_same(world):
    body = one(world, WS1["approved"])
    assert (body["status"], body["change"]) == ("approved", {"from": "LOG_ONLY", "to": "ENFORCE"})
    assert (body["decided_by_label"], body["decided_by_role"]) == ("decider-of-ws1@example.com", "platform")
    assert body["decision_reason"] == "The denials of ws1 are the test calls." and body["decided_at"]
    # The check as it stood when the proposal was made, with the proposer's acknowledgement, and when it was approved.
    assert body["check"]["verdict"] == "would_deny" and body["check"]["acknowledged"] is True
    assert body["check"]["totals"] == {"allow": 40, "deny": 2, "no_determining_policy": 1, "mismatch_errors": 0}
    assert body["decision_check"]["check_sha256"] == body["check"]["check_sha256"]
    descriptor = body["descriptor"]
    assert descriptor["proposal_id"] == WS1["approved"] and descriptor["change"] == body["change"]
    assert descriptor["sha256"] == proposals.canonical_sha256(descriptor, without="sha256")
    assert descriptor["path"] == "changes/ws1/alpha-agent/20260115T100200Z-0000000000a2.json"
    assert "It changes nothing by itself." in descriptor["effect"]
    # It is the stored document: every reader is given the same one, word for word.
    stored = json.loads(
        world.dynamo.items[("PROPOSALS#ws1/alpha-agent", "VERDICT#20260115T100200Z-0000000000a2")]["descriptor"]["S"]
    )
    assert descriptor == stored
    for claims in (w.APPROVER1, w.READER1, w.SECURITY, w.PLATFORM, w.AUDITOR):
        assert one(world, WS1["approved"], claims)["descriptor"] == descriptor
    # And in the order it was built in, which begins with what the file is and ends with its hash:
    # the file a page writes from it reads from the top, and is the same file for every reader.
    assert list(descriptor)[:5] == ["schema_version", "proposal_id", "kind", "tenant_id", "agent_id"]
    assert list(descriptor)[-1] == "sha256" and list(descriptor) == list(stored)
    assert [(e["action"], e["phase"], e["outcome"]) for e in body["events"]] == [
        ("proposal_approve", "result", "allowed"),
        ("proposal_approve", "intent", "allowed"),
        ("proposal_create", "result", "allowed"),
        ("proposal_create", "intent", "allowed"),
    ]
    # A row of the list holds neither the descriptor nor the two checks: they are the large part of a
    # proposal, and the proposal's own read and the download carry them.
    row = next(p for p in listed(world, w.DEV1) if p["proposal_id"] == WS1["approved"])
    assert (row["descriptor"], row["check"], row["decision_check"], row["events"]) == (None, None, None, None)
    assert {name: row[name] for name in row if name not in ("descriptor", "check", "decision_check", "events")} == {
        name: body[name] for name in body if name not in ("descriptor", "check", "decision_check", "events")
    }


NO_DESCRIPTOR = (404, {"detail": "This proposal has no change descriptor: only an approved proposal has one."})


def test_the_descriptor_of_an_approved_proposal_is_served_as_the_file_a_person_adds_to_the_repository(world):
    descriptor = one(world, WS1["approved"])["descriptor"]
    world.dynamo.prefixes.clear()
    status, body, headers = world.call(f"/proposals/{WS1['approved']}/descriptor", w.DEV1)
    assert status == 200 and headers["content-type"].startswith("application/json"), (status, body)
    # A download, named as the last segment of the path the descriptor names, and never kept by a cache.
    name = descriptor["path"].rsplit("/", 1)[-1]
    assert name == "20260115T100200Z-0000000000a2.json"
    assert headers["content-disposition"] == f'attachment; filename="{name}"'
    assert headers["cache-control"] == "no-store" and headers["x-portal-read-scope"] == "tenants"
    # The file is the proposal's own descriptor: indented JSON with a final newline, its fields in
    # the order the approval handed them out in, which is the text the page writes from it.
    assert json.loads(body) == descriptor
    assert body == json.dumps(descriptor, indent=2, ensure_ascii=False) + "\n" and body.startswith(
        '{\n  "schema_version"'
    )
    assert proposals.canonical_sha256(json.loads(body), without="sha256") == descriptor["sha256"]
    assert "It changes nothing by itself." in body and "agenticai/gatewayPolicyEngineMode" in body
    # The proposal's four items by their keys, and nothing of its history.
    requests, decisions = "PROPOSAL-REQUESTS#ws1/alpha-agent", "PROPOSALS#ws1/alpha-agent"
    serial = "20260115T100200Z-0000000000a2"
    assert world.dynamo.prefixes == [
        (requests, f"MADE#{serial}"),
        (requests, f"WITHDRAWN#{serial}"),
        (decisions, f"VERDICT#{serial}"),
        (decisions, f"STANDS#{serial}"),
    ]
    # Every reader of the tenant is handed the same file, byte for byte.
    for claims in (w.APPROVER1, w.READER1, w.SECURITY, w.PLATFORM, w.AUDITOR):
        assert world.call(f"/proposals/{WS1['approved']}/descriptor", claims)[:2] == (200, body)


def test_a_proposal_that_is_not_approved_has_no_descriptor_to_download_and_the_answer_says_so(world):
    for which in ("waiting", "rejected", "withdrawn"):
        assert world.get(f"/proposals/{WS1[which]}/descriptor", w.DEV1) == NO_DESCRIPTOR, which
        assert world.get(f"/proposals/{WS1[which]}/descriptor", w.SECURITY) == NO_DESCRIPTOR, which
    # Twin: the approved one, for the same callers.
    for claims in (w.DEV1, w.SECURITY):
        assert world.call(f"/proposals/{WS1['approved']}/descriptor", claims)[0] == 200
    # A proposal with two claims and no confirmed decision reads as withdrawn, and has none either.
    serial = WS1["waiting"].rsplit(".", 1)[-1]
    by = {"at": "2026-01-16T09:00:00.000001Z", "request_id": "r", "actor_subject": "s"}
    approval = proposals.Verdict(decision="approve", reason="x", actor_label="d", actor_role="approver", **by)
    approval = dataclasses.replace(approval, descriptor={"proposal_id": WS1["waiting"]})
    world.dynamo.items[("PROPOSALS#ws1/alpha-agent", f"VERDICT#{serial}")] = {
        "pk": {"S": "PROPOSALS#ws1/alpha-agent"},
        "sk": {"S": f"VERDICT#{serial}"},
        **{k: {"S": v} for k, v in approval.fields(WS1["waiting"], "proposer-of-ws1").items() if v},
    }
    taken = proposals.Withdrawal(reason="x", actor_label="p", actor_role="developer", **by)
    world.dynamo.items[("PROPOSAL-REQUESTS#ws1/alpha-agent", f"WITHDRAWN#{serial}")] = {
        "pk": {"S": "PROPOSAL-REQUESTS#ws1/alpha-agent"},
        "sk": {"S": f"WITHDRAWN#{serial}"},
        **{k: {"S": v} for k, v in taken.fields(WS1["waiting"]).items() if v},
    }
    assert one(world, WS1["waiting"])["status"] == "withdrawn"
    assert world.get(f"/proposals/{WS1['waiting']}/descriptor", w.DEV1) == NO_DESCRIPTOR


def test_the_descriptor_of_another_tenants_proposal_answers_as_one_that_does_not_exist(world, monkeypatch):
    world.dynamo.queried.clear()
    for hidden in WS2.values():
        assert world.get(f"/proposals/{hidden}/descriptor", w.DEV1) == NOT_FOUND
    for strange in (w.UNKNOWN_PROPOSAL, "no-such-proposal", "ws7.nobody.20260115T100100Z-0000000000a1"):
        assert world.get(f"/proposals/{strange}/descriptor", w.DEV1) == NOT_FOUND
    # Nothing was asked of the table: whether such a proposal exists, or is approved, is not looked up.
    assert world.dynamo.queried == []
    assert world.get(f"/proposals/{'x' * 400}/descriptor", w.DEV1)[0] == 422
    # Twins: its own tenant, and a fleet reader.
    for claims in (w.DEV2, w.SECURITY):
        assert world.call(f"/proposals/{WS2['approved']}/descriptor", claims)[0] == 200
    # A deployment that takes no proposals says so here as well, and reads nothing.
    off = World(monkeypatch, proposals=False)
    assert off.get(f"/proposals/{WS1['approved']}/descriptor", w.DEV1) == NOT_ACTIVE
    assert off.dynamo.queried == []


def test_a_rejected_and_a_withdrawn_proposal_say_who_settled_them_and_hold_no_descriptor(world):
    rejected = one(world, WS1["rejected"])
    assert (rejected["status"], rejected["decision_reason"]) == ("rejected", "An agent of ws1 still calls it.")
    assert rejected["decided_by_label"] == "decider-of-ws1@example.com" and rejected["descriptor"] is None
    assert rejected["decision_check"] is None and rejected["withdrawn_at"] is None
    withdrawn = one(world, WS1["withdrawn"])
    assert (withdrawn["status"], withdrawn["withdrawal_reason"]) == ("withdrawn", "The policies of ws1 were fixed.")
    assert withdrawn["withdrawn_at"] and withdrawn["descriptor"] is None
    # A withdrawal is not a decision: nobody decided this proposal.
    assert withdrawn["decided_by_label"] is None and withdrawn["decision_reason"] is None
    assert [(e["action"], e["outcome"]) for e in withdrawn["events"] if e["phase"] == "result"] == [
        ("proposal_withdraw", "allowed"),
        ("proposal_create", "allowed"),
    ]


def test_the_person_who_made_a_proposal_is_told_so_and_nobody_else_is(world):
    for proposal_id in WS1.values():
        assert one(world, proposal_id, PROPOSER_WS1)["proposed_by_me"] is True
        for claims in (w.DEV1, w.APPROVER1, w.PLATFORM):
            assert one(world, proposal_id, claims)["proposed_by_me"] is False
    assert {p["proposed_by_me"] for p in listed(world, PROPOSER_WS1)} == {True}
    assert {p["proposed_by_me"] for p in listed(world, w.DEV1)} == {False}
    # It is decided on the subject, never on what is recorded beside it.
    same_label = {"sub": "somebody-else", "email": "proposer-of-ws1@example.com", "cognito:groups": "[devs1]"}
    assert one(world, WS1["waiting"], same_label)["proposed_by_me"] is False


def test_a_proposal_with_two_claims_and_no_confirmed_decision_reads_as_withdrawn(world):
    """A decision and a withdrawal that were claimed at the same moment: nobody was told that the decision stands."""
    serial = proposals.parse_proposal_id(WS1["waiting"]).serial
    claim = proposals.Withdrawal(
        "2026-01-16T09:00:00.000000Z", "Taken back.", "r-1", "proposer-of-ws1", "p", "platform"
    )
    decided = proposals.Verdict(
        "approve",
        "2026-01-16T09:00:00.000001Z",
        "Fine.",
        "r-2",
        "d-1",
        "d",
        "platform",
        {"proposal_id": WS1["waiting"]},
    )
    requests, decisions = "PROPOSAL-REQUESTS#ws1/alpha-agent", "PROPOSALS#ws1/alpha-agent"
    audit_writer.put_once(world.dynamo, TABLE, requests, f"WITHDRAWN#{serial}", claim.fields(WS1["waiting"]))
    audit_writer.put_once(
        world.dynamo, TABLE, decisions, f"VERDICT#{serial}", decided.fields(WS1["waiting"], "proposer-of-ws1")
    )
    body = one(world, WS1["waiting"])
    assert body["status"] == "withdrawn" and body["descriptor"] is None and body["decided_by_label"] is None
    assert next(p for p in listed(world, w.DEV1) if p["proposal_id"] == WS1["waiting"])["status"] == "withdrawn"
    # Twin: with the decision's confirmation the same items read as approved, in the list and by id.
    audit_writer.put_once(
        world.dynamo, TABLE, decisions, f"STANDS#{serial}", proposals.stands_fields(WS1["waiting"], "t", "r-2")
    )
    body = one(world, WS1["waiting"])
    assert body["status"] == "approved" and body["descriptor"] == {"proposal_id": WS1["waiting"]}
    assert body["withdrawn_at"] is None and body["decided_by_label"] == "d"
    assert next(p for p in listed(world, w.DEV1) if p["proposal_id"] == WS1["waiting"])["status"] == "approved"


# --- 3. what is not found, and a deployment that takes no proposals ----------------------------------------------


def test_a_proposal_of_another_tenant_is_not_read_at_all_and_answers_as_one_that_does_not_exist(world):
    world.dynamo.queried.clear()
    for hidden in WS2.values():
        assert world.get(f"/proposals/{hidden}", w.DEV1) == NOT_FOUND
    assert world.get(f"/proposals/{w.UNKNOWN_PROPOSAL}", w.DEV1) == NOT_FOUND
    # Nothing was asked of the table for them: whether such a proposal exists is not looked up.
    assert world.dynamo.queried == []
    # An id of the caller's own tenant that names no proposal is looked up, and is not found either.
    assert world.get("/proposals/ws1.alpha-agent.20200101T000000Z-ffffffffffff", w.DEV1) == NOT_FOUND
    assert world.dynamo.queried == ["PROPOSAL-REQUESTS#ws1/alpha-agent"]
    # A Workstream that is not configured, and anything that is not an id, for every caller.
    for strange in (
        "ws1.omega-agent.20260115T100100Z-0000000000a1",
        "ws7.nobody.20260115T100100Z-0000000000a1",
        "no-such-proposal",
        "ws1.alpha-agent",
        f"{WS1['waiting']}.x",
    ):
        for claims in (w.DEV1, w.PLATFORM):
            assert world.get(f"/proposals/{strange}", claims) == NOT_FOUND, strange
    assert world.get(f"/proposals/{'x' * 400}", w.DEV1)[0] == 422
    # Twins: its own tenant, and the fleet readers.
    assert one(world, WS2["approved"], w.DEV2)["status"] == "approved"
    assert one(world, WS2["approved"], w.SECURITY)["tenant_id"] == "ws2"


def test_an_item_that_is_not_a_complete_proposal_is_no_proposal(world):
    key = ("PROPOSAL-REQUESTS#ws1/alpha-agent", "MADE#20260115T100100Z-0000000000a1")
    del world.dynamo.items[key]["change"]
    assert world.get(f"/proposals/{WS1['waiting']}", w.DEV1) == NOT_FOUND
    # The list leaves it out and still serves the others.
    assert [p["proposal_id"] for p in listed(world, w.DEV1)] == [WS1["withdrawn"], WS1["rejected"], WS1["approved"]]


def test_a_deployment_that_takes_no_proposals_says_so_and_reads_nothing(monkeypatch):
    world = World(monkeypatch, proposals=False)
    world.dynamo.queried.clear()
    for claims in (w.DEV1, w.PLATFORM, w.READER0):
        assert world.get("/proposals", claims) == NOT_ACTIVE
        assert world.get(f"/proposals/{WS1['waiting']}", claims) == NOT_ACTIVE
        assert world.get("/proposals/no-such-proposal", claims) == NOT_ACTIVE
    assert world.dynamo.queried == []
    assert not [key for key in world.dynamo.items if key[0].startswith("PROPOSAL")]
    # Twin: the same fleet with the opt-in.
    assert len(listed(World(monkeypatch), w.DEV1)) == 4


def test_without_an_audit_table_the_reads_say_that_the_configuration_is_incomplete(world):
    world.settings = dataclasses.replace(world.settings, audit_table=None)
    world.service.settings = world.settings
    for path in ("/proposals", f"/proposals/{WS1['waiting']}"):
        status, body = world.get(path, w.DEV1)
        assert status == 500 and "PORTAL_AUDIT_TABLE is not set" in body["detail"], body


def test_a_list_that_cannot_be_read_whole_is_an_error_and_never_a_shorter_list(world):
    world.dynamo.fail_query = True
    assert world.get("/proposals", w.SECURITY) == (502, {"detail": "An AWS service call failed (InternalServerError)"})
    assert world.get(f"/proposals/{WS1['waiting']}", w.DEV1)[0] == 502
    world.dynamo.fail_query = False
    assert len(listed(world, w.SECURITY)) == 8


# --- 4. what the caller is told of proposing and deciding ----------------------------------------------------------


@pytest.mark.parametrize(
    ("claims", "role", "proposes", "decides"),
    [
        (w.PLATFORM, "platform", True, True),
        (w.SECURITY, "security", True, True),
        (w.DEV1, "developer", True, False),
        (w.APPROVER1, "approver", False, True),
        (w.SRE, "sre", False, False),
        (w.FINOPS, "finops", False, False),
        (w.READER1, "readonly", False, False),
        (w.AUDITOR, "readonly", False, False),
    ],
)
def test_the_profile_says_whether_the_callers_role_may_propose_or_decide(monkeypatch, claims, role, proposes, decides):
    body = World(monkeypatch).get("/users/me", claims)[1]
    assert body["portal_role"] == role
    assert (body["can_propose"], body["can_decide_proposals"]) == (proposes, decides)
    # Twin: in a deployment that takes no proposals nothing is offered, to anybody.
    off = World(monkeypatch, proposals=False).get("/users/me", claims)[1]
    assert (off["can_propose"], off["can_decide_proposals"]) == (False, False)


# --- 5. how fresh a read is, and how much it reads -----------------------------------------------------------------


def test_a_proposal_shows_as_soon_as_it_is_made_and_a_decision_as_soon_as_it_is_taken(world):
    """Nothing of a proposal is kept by the read API: a page that reads again is shown what is on record."""
    before = listed(world, w.DEV1)
    made = function(world, "proposer", DEVELOPER).create(asked_for_a_tool())
    after = listed(world, w.DEV1)
    assert [p["proposal_id"] for p in after] == [made.proposal_id, *(p["proposal_id"] for p in before)]
    assert one(world, made.proposal_id)["status"] == "proposed"
    assert one(world, made.proposal_id, {"sub": "sub-devs1", "cognito:groups": "[devs1]"})["proposed_by_me"] is True
    decided = function(world, "change-approver", APPROVER).decide(
        "approve", made.proposal_id, ProposalReasonInput(reason="Reviewed with the owners.")
    )
    shown = one(world, made.proposal_id)
    assert shown["status"] == "approved" and shown["descriptor"] == decided.descriptor
    # The file a page offers after it has read again is the one the approval handed out, line for line.
    assert json.dumps(shown["descriptor"], indent=2) == json.dumps(decided.descriptor, indent=2)
    assert shown["decided_by_label"] == "appr1@example.com" and shown["decided_by_role"] == "approver"
    assert listed(world, w.DEV1)[0]["status"] == "approved"


def test_each_read_asks_the_table_for_a_bounded_number_of_things(world):
    table = world.dynamo
    table.prefixes.clear()
    one(world, WS1["approved"])
    requests, decisions = "PROPOSAL-REQUESTS#ws1/alpha-agent", "PROPOSALS#ws1/alpha-agent"
    serial = "20260115T100200Z-0000000000a2"
    # The proposal's four items by their keys, then its events in the two ranges of the two partitions.
    assert table.prefixes == [
        (requests, f"MADE#{serial}"),
        (requests, f"WITHDRAWN#{serial}"),
        (decisions, f"VERDICT#{serial}"),
        (decisions, f"STANDS#{serial}"),
        (requests, "EVENT#"),
        (requests, "OTHER#"),
        (decisions, "EVENT#"),
        (decisions, "OTHER#"),
    ]
    # The list: four requests for a Workstream that has proposals, one for a Workstream that has none.
    table.prefixes.clear()
    listed(world, w.DEV_ONE)  # holds ws1 and hub9: one Workstream each
    assert sorted(table.prefixes) == sorted(
        [
            (requests, "MADE#"),
            (requests, "WITHDRAWN#"),
            (decisions, "VERDICT#"),
            (decisions, "STANDS#"),
            ("PROPOSAL-REQUESTS#hub9/hub-tools", "MADE#"),
        ]
    )
    # A filter by tenant reads only that tenant's Workstreams.
    table.prefixes.clear()
    listed(world, w.SECURITY, "tenant_id=ws2")
    assert {partition for partition, _ in table.prefixes} == {
        "PROPOSAL-REQUESTS#ws2/beta-agent",
        "PROPOSALS#ws2/beta-agent",
    }


def test_the_list_holds_the_newest_proposals_of_a_workstream_and_an_older_one_is_still_read_by_its_id(
    world, monkeypatch
):
    monkeypatch.setattr(proposals, "LIST_LIMIT", 2)
    # The two newest, and the older one that still waits: the older one that is settled is left out.
    assert [p["proposal_id"] for p in listed(world, w.DEV1)] == [WS1["withdrawn"], WS1["rejected"], WS1["waiting"]]
    assert [p["status"] for p in listed(world, w.DEV1)] == ["withdrawn", "rejected", "proposed"]
    # Nothing was left out that the list is meant to hold, so the answer does not say that it was cut.
    assert "x-portal-list-truncated" not in world.call("/proposals", w.DEV1)[2]
    for which in ("approved", "waiting"):
        assert one(world, WS1[which])["proposal_id"] == WS1[which]


def test_a_history_that_is_longer_than_is_read_says_so_and_the_status_is_still_exact(world):
    # Two hundred and fifty later events of other proposals of the Workstream, in the partition of what was proposed.
    for n in range(250):
        event = AuditEvent(
            event_id=f"later-{n:04d}",
            request_id=f"later-request-{n:04d}",
            at=f"2026-02-01T10:00:00.{n:06d}Z",
            phase="result",
            action="proposal_create",
            outcome="allowed",
            reason="Another proposal of the Workstream.",
            actor_subject="somebody",
            actor_label="somebody",
            actor_role="developer",
            tenant_id="ws1",
            agent_id="alpha-agent",
            proposal_id="ws1.alpha-agent.20260201T100000Z-00000000ffff",
        )
        audit_writer.put_event(world.dynamo, TABLE, audit_reader.proposal_requests_key("ws1", "alpha-agent"), event)
    body = one(world, WS1["approved"])
    # The proposal's own events in that partition lie beyond the 200 that are read: the answer says so.
    assert body["events_truncated"] is True
    assert [(e["action"], e["phase"]) for e in body["events"]] == [
        ("proposal_approve", "result"),
        ("proposal_approve", "intent"),
    ]
    assert body["status"] == "approved" and body["descriptor"]["proposal_id"] == WS1["approved"]
    # Twin: a proposal of a Workstream whose history is short is read whole.
    assert one(world, WS2["approved"], w.DEV2)["events_truncated"] is False
