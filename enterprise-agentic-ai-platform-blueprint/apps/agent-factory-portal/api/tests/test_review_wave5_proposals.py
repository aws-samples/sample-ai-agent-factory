# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Regression tests for the proposal findings of the review of wave 5. Nothing touches the network.

PROP-1 (an acknowledgement given on a clean check), PROP-2 (the rule about
waiting proposals counted the newest hundred only), PROP-3 with W5R-07 (the
size of the list), and the parts of PROP-4, W5R-03, W5R-05, W5R-06 and
W5R-09 that are the API's to hold. Each test names its finding, fails on the
code the review read, and keeps a twin that shows what is still taken.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Any

import pytest

from portal_api import proposals, release
from portal_api.actions import proposal_checks
from portal_api.aws import agentcore, proposal_store
from portal_api.config import load_action_settings, load_settings
from portal_api.mappers import proposals as proposal_mapper
from portal_api.models.proposals import Proposal, ProposalCreated, ProposalDecision
from portal_api.routes.users import _registration_tenants
from tests import read_scope_world as w
from tests.conftest import BASE_ENV, FakeClient
from tests.proposal_functions import (
    ANN,
    ANN2,
    CELLS,
    DEV,
    DEV2,
    DEV_TOO,
    NO_WORKSTREAM,
    PAT,
    PROMOTE,
    SEC,
    SEC_TOO,
    TABLE,
    Functions,
)
from tests.proposal_world import gateway_check
from tests.read_scope_world import World
from tests.test_api import event
from tests.test_proposals_wire import fix_the_clock


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Functions:
    return Functions(monkeypatch)


# --- PROP-1: an acknowledgement is of denials that were counted ---------------------------------------------


def test_prop_1_an_acknowledgement_given_on_a_clean_check_does_not_let_an_approval_pass_on_denials(world):
    # The check counts 12 decisions that were allowed and none that would have been denied.
    proposal_id = world.made(SEC, "policy_mode", change=PROMOTE, acknowledge_denies=True)
    state = world.state(proposal_id)
    assert state.made.check["verdict"] == "clean" and state.made.check["totals"]["deny"] == 0
    # Nothing was there to acknowledge, so nothing is recorded as acknowledged.
    assert state.made.check["acknowledged"] is False and state.made.acknowledged is False
    # Later the window holds denials nobody was shown. A second person's approval is refused.
    world.reader.checks = [gateway_check(verdict="would_deny", allow=10, deny=5000, no_policy=700)]
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 403 and "PRO-05-N" in body["detail"], body
    assert "now counts 5700 decision(s)" in body["detail"]
    assert "reject it, and propose the change again with the acknowledgement" in body["detail"]
    assert world.status(proposal_id) == "proposed" and world.items("VERDICT#") == []
    # The way the contract names is open: reject, and propose again with the denials in view.
    assert world.decide("reject", PAT, proposal_id)[0] == 200
    again = world.made(SEC, "policy_mode", change=PROMOTE, acknowledge_denies=True)
    assert world.state(again).made.check == {**world.state(again).made.check, "acknowledged": True}
    code, body = world.decide("approve", PAT, again)
    assert code == 200 and body["descriptor"]["promotion_check"]["acknowledged"] is True, body
    assert body["descriptor"]["promotion_check"]["totals"]["deny"] == 5000


def test_prop_1_twins_a_clean_check_is_approved_and_says_that_nothing_was_acknowledged(world):
    proposal_id = world.made(SEC, "policy_mode", change=PROMOTE, acknowledge_denies=True)
    code, body = world.decide("approve", SEC_TOO, proposal_id)
    assert code == 200, body
    check = body["descriptor"]["promotion_check"]
    assert (check["verdict"], check["acknowledged"]) == ("clean", False)
    assert world.state(proposal_id).decision.check["acknowledged"] is False
    # The flag is still taken with any promotion: a client may always send it.
    assert world.propose(SEC, "policy_mode", change=PROMOTE, agent="quiet-agent", acknowledge_denies=True)[0] == 201


def test_prop_1_a_proposal_stored_before_the_fix_with_a_clean_check_and_the_flag_is_not_acknowledged(world):
    proposal_id = world.made(SEC, "policy_mode", change=PROMOTE)
    serial = proposal_id.rsplit(".", 1)[-1]
    item = world.dynamo.items[("PROPOSAL-REQUESTS#ws1/travel-agent", f"MADE#{serial}")]
    stored = json.loads(item["check"]["S"])
    assert (stored["verdict"], stored["acknowledged"]) == ("clean", False)
    # As the code the review read stored it: clean, and acknowledged.
    item["check"] = {"S": proposals.canonical({**stored, "acknowledged": True})}
    assert world.state(proposal_id).made.acknowledged is False
    world.reader.checks = [gateway_check(verdict="would_deny", allow=10, deny=3)]
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 403 and "now counts 3 decision(s)" in body["detail"], body
    # Twin: one stored with a check that counted denials, and the flag, is still approved on more of them.
    counted = world.made(SEC, "policy_mode", change=PROMOTE, agent="quiet-agent", acknowledge_denies=True)
    assert world.state(counted).made.acknowledged is True
    world.reader.checks = [gateway_check(verdict="would_deny", allow=10, deny=9)]
    assert world.decide("approve", PAT, counted)[0] == 200


def test_prop_1_the_summary_keeps_an_acknowledgement_only_beside_denials():
    def kept(verdict: str, acknowledged: bool = True, **counts: Any) -> bool:
        return proposals.check_summary([gateway_check(verdict=verdict, **counts)], acknowledged)["acknowledged"]

    assert kept("would_deny", deny=1) is True
    assert kept("would_deny", acknowledged=False, deny=1) is False
    for verdict in ("clean", "no_traffic", "not_readable"):
        assert kept(verdict) is False, verdict
    # The acknowledgement is not part of what the hash identifies: the same counts, the same hash.
    one = proposals.check_summary([gateway_check(verdict="would_deny", deny=2)], True)
    two = proposals.check_summary([gateway_check(verdict="would_deny", deny=2)], False)
    assert one["check_sha256"] == two["check_sha256"] and one["acknowledged"] != two["acknowledged"]


# --- PROP-2: the proposals that wait are counted over more than the list shows ------------------------------


def waiting(world: Functions, ids: list[str]) -> list[str]:
    return [proposal_id for proposal_id in ids if world.status(proposal_id) == "proposed"]


@pytest.fixture
def ticking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every time the functions read is a second after the one before: proposals sort in the order they are made."""
    fix_the_clock(monkeypatch)


@pytest.mark.usefixtures("ticking")
def test_prop_2_the_cap_of_ten_is_not_passed_by_withdrawing_and_proposing_again(world):
    ids = [world.made(DEV) for _ in range(10)]
    code, body = world.propose(DEV)
    assert code == 403 and "PRO-06-N" in body["detail"] and "already has 10 proposals" in body["detail"], body
    # The proposer takes the newest back and proposes again, 91 times: the Workstream then holds 101
    # proposals, and the oldest of the nine that never left is no longer among its newest hundred.
    for _ in range(91):
        assert world.withdraw(DEV, ids[-1])[0] == 200
        ids.append(world.made(DEV))
    assert len(ids) == 101 and len(waiting(world, ids)) == 10 and world.status(ids[0]) == "proposed"
    newest, _ = proposal_store.list_states(world.dynamo, TABLE, "ws1", "travel-agent")
    assert len(newest) == 100 and ids[0] not in {state.made.proposal_id for state in newest}
    # Ten wait, wherever they are in the Workstream's history: an eleventh is refused as before.
    for _ in range(3):
        code, body = world.propose(DEV)
        assert code == 403 and "already has 10 proposals" in body["detail"], body
    assert len(waiting(world, ids)) == 10
    # Twin: with one of them decided there is room for one more, and for no more than one.
    assert world.decide("approve", ANN, ids[0])[0] == 200
    ids.append(world.made(DEV))
    assert world.propose(DEV)[0] == 403 and len(waiting(world, ids)) == 10


@pytest.mark.usefixtures("ticking")
def test_prop_2_a_waiting_change_of_the_policy_mode_is_counted_and_listed_behind_a_hundred_newer_proposals(world):
    first = world.made(SEC, "policy_mode", change=PROMOTE)
    code, body = world.propose(SEC_TOO, "policy_mode", change=PROMOTE)
    assert code == 403 and "a change of the policy mode of this Workstream already waits" in body["detail"], body
    # A developer of the same tenant makes a hundred proposals and takes each back: 200 requests, all allowed.
    for _ in range(100):
        assert world.withdraw(DEV, world.made(DEV))[0] == 200
    # The first proposal is no longer among the newest hundred. It still waits, so a second is still refused.
    newest, _ = proposal_store.list_states(world.dynamo, TABLE, "ws1", "travel-agent")
    assert len(newest) == 100 and first not in {state.made.proposal_id for state in newest}
    code, body = world.propose(SEC_TOO, "policy_mode", change=PROMOTE)
    assert code == 403 and "PRO-06-N" in body["detail"] and "already waits for a decision" in body["detail"], body
    # And a list still shows it: the hundred newest, and the older one that waits.
    shown, cut = proposal_store.list_shown(world.dynamo, TABLE, "ws1", "travel-agent")
    assert [state.made.proposal_id for state in shown] == [*(s.made.proposal_id for s in newest), first]
    assert shown[-1].status == "proposed" and cut is False
    # Twin: once it is decided, the next change of the policy mode is taken, and the list holds the newest alone.
    assert world.decide("approve", PAT, first)[0] == 200
    assert world.propose(SEC_TOO, "policy_mode", change=PROMOTE)[0] == 201
    shown, _ = proposal_store.list_shown(world.dynamo, TABLE, "ws1", "travel-agent")
    assert len(shown) == 100 and first not in {state.made.proposal_id for state in shown}


def test_prop_2_a_workstream_with_more_proposals_than_are_counted_takes_no_further_one(world, monkeypatch):
    monkeypatch.setattr(proposals, "COUNT_LIMIT", 5)
    for _ in range(6):
        # Each is settled at once: none waits. The sixth is still counted over a whole read of five.
        assert world.withdraw(DEV, world.made(DEV))[0] == 200
    before = dict(world.dynamo.items)
    code, body = world.propose(DEV)
    assert (code, body["detail"]) == (403, proposals.TOO_MANY_TO_COUNT), body
    assert "PRO-06-N" in body["detail"] and body["action"] == "proposal_create" and body["request_id"]
    # Refused before anything of the proposal was recorded: the refusal itself is on record, once.
    added = [key for key in world.dynamo.items if key not in before]
    assert sorted(sk.split("#", 1)[0] for _, sk in added) == ["ONCE", "OTHER"]
    assert world.propose(DEV)[0] == 403 and len(world.dynamo.items) == len(before) + 2
    # A list of such a Workstream says that a proposal that waits may be missing from it.
    assert proposal_store.list_shown(world.dynamo, TABLE, "ws1", "travel-agent")[1] is True
    # Twins: another Workstream of the tenant is counted and takes a proposal, and so does this one
    # when it holds no more than are read.
    assert world.propose(DEV, agent="quiet-agent")[0] == 201
    assert proposal_store.list_shown(world.dynamo, TABLE, "ws1", "quiet-agent")[1] is False
    monkeypatch.setattr(proposals, "COUNT_LIMIT", 6)
    assert world.propose(DEV)[0] == 201


def test_prop_2_the_rule_refuses_a_count_that_is_not_whole():
    refusal = proposals.open_refusal(proposals.KIND_TOOL_SUBSCRIPTION, [], counted=False)
    assert (refusal.status, refusal.reason) == (403, proposals.TOO_MANY_TO_COUNT)
    assert "more than 1000 proposals" in proposals.TOO_MANY_TO_COUNT
    # Twins: a whole count with room is taken, and the two refusals of a whole count are what they were.
    assert proposals.open_refusal(proposals.KIND_TOOL_SUBSCRIPTION, ["tool_subscription"] * 9) is None
    assert proposals.open_refusal(proposals.KIND_TOOL_SUBSCRIPTION, ["tool_subscription"] * 10).reason == (
        proposals.TOO_MANY_OPEN
    )
    assert proposals.open_refusal(proposals.KIND_POLICY_MODE, ["policy_mode"]).reason == (
        proposals.MODE_ALREADY_PROPOSED
    )
    assert proposals.COUNT_LIMIT > proposals.LIST_LIMIT >= proposals.MAX_OPEN


# --- PROP-3 and W5R-07: the size of the list has a bound ------------------------------------------------------

WS1, WS2 = w.PROPOSALS["ws1"], w.PROPOSALS["ws2"]
LARGE = ("descriptor", "check", "decision_check")


@pytest.fixture
def fleet(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def listed(fleet: World, claims: dict[str, str], query: str = "") -> tuple[list[dict[str, Any]], dict[str, str]]:
    status, body, headers = fleet.call("/proposals", claims, query)
    assert status == 200, (status, body)
    return json.loads(body), headers


def test_prop_3_a_row_of_the_list_holds_neither_the_descriptor_nor_the_checks(fleet):
    rows, _ = listed(fleet, w.SECURITY)
    assert len(rows) == 8 and {row[name] for row in rows for name in (*LARGE, "events")} == {None}
    # Twin: the proposal's own read holds all three, and the download the descriptor.
    status, approved = fleet.get(f"/proposals/{WS1['approved']}", w.SECURITY)
    assert status == 200 and all(approved[name] for name in LARGE)
    assert fleet.call(f"/proposals/{WS1['approved']}/descriptor", w.SECURITY)[0] == 200
    # A row is the proposal without them: every other field is the one the proposal's own read gives.
    row = next(row for row in rows if row["proposal_id"] == WS1["approved"])
    rest = [name for name in approved if name not in (*LARGE, "events")]
    assert {name: row[name] for name in rest} == {name: approved[name] for name in rest}
    assert len(json.dumps(row)) < len(json.dumps(approved["descriptor"]))


def largest_state(reason: str) -> proposals.State:
    """An approved proposal as large as the API takes one: 20 tools to add, 20 to remove, two reasons of 500."""
    add = [f"a{n:02d}{'x' * 60}" for n in range(20)]
    remove = [f"r{n:02d}{'x' * 60}" for n in range(20)]
    assert {len(tool) for tool in (*add, *remove)} == {63}
    made = proposals.Made(
        proposal_id=f"{'t' * 128}.{'a' * 128}.20261130T101500Z-0123456789ab",
        tenant_id="t" * 128,
        agent_id="a" * 128,
        kind=proposals.KIND_TOOL_SUBSCRIPTION,
        change={"add": add, "remove": remove},
        reason=reason,
        proposed_by="subject-1",
        proposed_by_label=f"{'p' * 64}@{'d' * 250}.example",
        proposed_by_role="developer",
        proposed_at="2026-11-30T10:15:00.000001Z",
        request_id="00000000-0000-4000-8000-000000000001",
    )
    by = {"at": "2026-11-30T10:16:00.000001Z", "request_id": "00000000-0000-4000-8000-000000000002"}
    descriptor = proposals.descriptor(
        made,
        environments=["nonprod", "prod"],
        approved_by_role="approver",
        approved_at=by["at"],
        approval_reason=reason,
        approval_request_id=by["request_id"],
    )
    verdict = proposals.Verdict(
        decision="approve",
        reason=reason,
        actor_subject="subject-2",
        actor_label=f"{'q' * 64}@{'d' * 250}.example",
        actor_role="approver",
        descriptor=descriptor,
        **by,
    )
    return proposals.State(made, None, verdict, True)


def test_prop_3_the_largest_answer_of_the_list_is_under_what_a_function_may_answer():
    """6 MB is the most a function may answer. The rows are counted at their largest, in the bytes that are sent."""
    reason = "\U0001f600" * proposals.REASON_MAX  # 500 characters of four bytes each
    state = largest_state(reason)
    row = proposal_mapper.row(state, "somebody").model_dump_json().encode("utf-8")
    whole = proposal_mapper.proposal(state, "somebody").model_dump_json().encode("utf-8")
    # The descriptor repeats the change and both reasons: with it a row is more than twice the size.
    assert len(whole) > 2 * len(row) and len(row) < 9_000
    assert proposals.LIST_TOTAL * len(row) < 5_000_000 < 6_000_000
    # What the review measured: a hundred such proposals of one Workstream, with their descriptors, were
    # over 0.8 MB, so seven Workstreams passed the limit. Without them, the whole answer has a bound.
    assert 100 * len(whole) > 800_000 and proposals.LIST_TOTAL == 500


def test_w5r_07_the_list_holds_a_bounded_number_of_rows_keeps_the_ones_that_wait_and_says_that_it_was_cut(
    fleet, monkeypatch
):
    whole, headers = listed(fleet, w.SECURITY)
    assert len(whole) == 8 and "x-portal-list-truncated" not in headers
    monkeypatch.setattr(proposals, "LIST_TOTAL", 5)
    rows, headers = listed(fleet, w.SECURITY)
    assert len(rows) == 5 and headers["x-portal-list-truncated"] == "true"
    # Both proposals that wait are kept, though they are the oldest: a person has to act on them.
    ids = [row["proposal_id"] for row in rows]
    assert {WS1["waiting"], WS2["waiting"]} <= set(ids)
    # The settled ones that are kept are the newest, and the rows are still newest first.
    settled = [row for row in whole if row["status"] != "proposed"]
    assert [row for row in rows if row["status"] != "proposed"] == settled[:3]
    assert rows == sorted(rows, key=lambda row: (row["proposed_at"], row["proposal_id"]), reverse=True)
    # Twins: a filter gets the caller under the bound, and a caller whose list is short is told nothing.
    for query, count in (("status=proposed", 2), ("tenant_id=ws1", 4), ("tenant_id=ws2&status=approved", 1)):
        rows, headers = listed(fleet, w.SECURITY, query)
        assert len(rows) == count and "x-portal-list-truncated" not in headers, query
    rows, headers = listed(fleet, w.DEV1)
    assert len(rows) == 4 and "x-portal-list-truncated" not in headers


def test_w5r_07_a_workstream_with_more_proposals_than_are_read_says_that_the_list_was_cut(fleet, monkeypatch):
    monkeypatch.setattr(proposals, "COUNT_LIMIT", 3)
    rows, headers = listed(fleet, w.DEV1)
    # Three of the four were read. The fourth, which waits, was not: the answer says that it was cut.
    assert [row["proposal_id"] for row in rows] == [WS1["withdrawn"], WS1["rejected"], WS1["approved"]]
    assert headers["x-portal-list-truncated"] == "true"
    # Twin: read whole, the same list holds the fourth and says nothing.
    monkeypatch.setattr(proposals, "COUNT_LIMIT", 4)
    rows, headers = listed(fleet, w.DEV1)
    assert len(rows) == 4 and "x-portal-list-truncated" not in headers


def test_w5r_07_a_script_of_another_origin_may_read_the_header(fleet):
    request = event("/proposals", "GET", w.DEV1)
    request["headers"]["origin"] = "https://portal.example.com"
    response = fleet.handler(request, None)
    exposed = {k.lower(): v for k, v in response["headers"].items()}["access-control-expose-headers"]
    assert "x-portal-list-truncated" in exposed.lower() and "x-portal-read-scope" in exposed.lower()
    assert proposal_mapper.LIST_TRUNCATED_HEADER == "X-Portal-List-Truncated"


# --- PROP-4 and W5R-03, the API's side: what a client offers a Workstream by ---------------------------------

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"
RULE_ID = re.compile(r"\((PRO|REL)-0[0-9]-N\)")


def test_prop_4_the_tenants_the_profile_names_are_the_ones_the_proposer_function_takes_a_proposal_for(world):
    """``registration_tenants`` of ``/users/me`` is what a form filters its Workstreams by: the two must agree."""
    settings = load_settings(BASE_ENV)
    workstreams = sorted({(cell["tenantId"], cell["agentId"]) for cell in CELLS})
    assert {tenant for tenant, _ in workstreams} == {"ws1", "ws2"}
    callers = [
        (DEV, "developer", ("devs",), "tool_subscription"),
        (DEV2, "developer", ("devs2",), "tool_subscription"),
        (SEC, "security", ("sec",), "policy_mode"),
        (PAT, "platform", ("platform-admins",), "tool_subscription"),
    ]
    offered: dict[str, set[str]] = {}
    for claims, role, groups, kind in callers:
        named = _registration_tenants(role, groups, settings)
        acts_for = {tenant for tenant, _ in workstreams if "*" in named or tenant in named}
        offered[claims["sub"]] = acts_for
        for tenant, agent in workstreams:
            code, body = world.propose(claims, kind, tenant=tenant, agent=agent)
            if tenant in acts_for:
                # Past the tenant: taken, or refused by a rule about the Workstream, never as "not found".
                assert code != 404, (claims["sub"], tenant, agent, body)
            else:
                # The whole answer, and the same as for a Workstream that is not configured at all.
                assert (code, body) == NO_WORKSTREAM == world.propose(claims, kind, agent="no-such-agent")
    assert offered == {"dev-1": {"ws1"}, "dev-2": {"ws2"}, "sec-1": {"ws1", "ws2"}, "pat-1": {"ws1", "ws2"}}
    # The 404 is about the Workstream, and nothing of such a request is on record.
    assert NO_WORKSTREAM == (404, {"detail": "Workstream not found"})
    assert not [e for e in world.events() if e["actor_subject"] == "dev-2" and e["tenant_id"] == "ws1"]


def test_w5r_03_a_caller_who_reads_the_fleet_and_acts_for_one_tenant_is_told_which(fleet):
    """The security persona: it reads every Workstream, and proposes for the tenants its groups hold."""
    status, me = fleet.get("/users/me", w.SECURITY)
    assert status == 200 and (me["can_propose"], me["read_scope"]["mode"]) == (True, "fleet")
    assert me["registration_tenants"] == ["ws1"]
    # What it reads is wider than what it acts for: a form that lists what is read offers too much.
    read = {(cell["tenant_id"], cell["agent_id"]) for cell in fleet.get("/fleet/health", w.SECURITY)[1]["cells"]}
    assert {tenant for tenant, _ in read} == {"ws1", "hub9", "ws2"}
    # Twins: the platform role acts for every tenant, and a developer for its own.
    assert fleet.get("/users/me", w.PLATFORM)[1]["registration_tenants"] == ["*"]
    assert fleet.get("/users/me", w.DEV2)[1]["registration_tenants"] == ["ws2"]


# --- W5R-05, the API's side: a refusal says which rule it is, and which rules are about the caller ---------


def refusals_of(folder: str, prefix: str) -> dict[str, tuple[int, str]]:
    found = {}
    for path in sorted((FIXTURES / folder).glob(f"{prefix}*.json")):
        answer = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(answer["body"].get("detail"), str):
            found[path.name.removeprefix(prefix).removesuffix(".json")] = (answer["status"], answer["body"]["detail"])
    return found


def rule_of(detail: str) -> str | None:
    found = RULE_ID.search(detail)
    return found.group(0)[1:7] if found else None


def test_w5r_05_every_403_names_its_rule_and_the_rules_about_the_caller_are_listed():
    assert proposals.AUTHORITY_RULES == {"PRO-01", "PRO-02", "PRO-03", "PRO-07"}
    assert release.AUTHORITY_RULES == {"REL-01", "REL-03"}
    sent = refusals_of("wire-proposals", "proposal-refusal.")
    forbidden = {name: rule_of(detail) for name, (status, detail) in sent.items() if status == 403}
    # Every 403 of the two functions ends with the id of its rule: a client words it by that id.
    assert None not in forbidden.values() and len(forbidden) >= 8, forbidden
    about_the_caller = {name for name, rule in forbidden.items() if rule in proposals.AUTHORITY_RULES}
    assert about_the_caller == {"role", "role-of-the-kind", "own-proposal", "not-the-proposer"}
    # The others are about the Workstream, the proposal or what is deployed: the caller holds the authority.
    about_the_state = {name: rule for name, rule in forbidden.items() if name not in about_the_caller}
    assert about_the_state == {
        "tool-not-approved": "PRO-04",
        "no-traffic": "PRO-05",
        "would-deny": "PRO-05",
        "too-many": "PRO-06",
        "mode-already-proposed": "PRO-06",
    }
    released = refusals_of("wire-release", "release-refusal.")
    forbidden = {name: rule_of(detail) for name, (status, detail) in released.items() if status == 403}
    assert {name for name, rule in forbidden.items() if rule in release.AUTHORITY_RULES} == {"role", "proposer"}
    # The gate, and a pipeline that takes its production approval only with a release receipt: whoever asks.
    assert {name: rule for name, rule in forbidden.items() if rule not in release.AUTHORITY_RULES} == {
        "gate-failed": "REL-04",
        "not-attested": "REL-04",
        "receipt": "REL-05",
    }


def test_w5r_05_the_refusal_for_denials_says_what_the_proposer_does_and_not_only_a_field_name(world):
    world.reader.checks = [gateway_check(verdict="would_deny", allow=40, deny=3)]
    code, body = world.propose(SEC, "policy_mode", change=PROMOTE)
    assert code == 403 and body["detail"] == (
        "the promotion check counted 3 decision(s) that would have been denied (ws1-tools); the proposal goes on "
        "all the same only when its proposer acknowledges them, with acknowledge_denies in the request (PRO-05-N)"
    )
    # Twin: with the acknowledgement the same proposal is taken.
    assert world.propose(SEC, "policy_mode", change=PROMOTE, acknowledge_denies=True)[0] == 201


# --- W5R-06, the API's side: whose a Tool Gateway is, on the row a client reads ------------------------------


def test_w5r_06_a_gateway_row_names_the_workstream_by_the_two_tags_the_functions_decide_by(fleet, monkeypatch):
    # A gateway of the Workstream ws1/alpha-agent beside the fleet's own, which carry another agent-id.
    arn = w._arn(w.PLACE_ONE, "gateway", "alpha-tools-cccccccccc")
    own = w.gateway(arn, "ws1", w.E1_ARN, "Gateway of the Workstream", ("tool-echo",))
    own["tags"] = {"tenant-id": "ws1", "agent-id": "alpha-agent", "environment": "nonprod"}
    fleet.one.gateways.append(own)
    fleet.service.cache.clear()
    rows = {row["id"]: row for row in fleet.get("/mcp-servers", w.DEV1)[1]}
    named = {server_id: (row["tenant_id"], row["agent_id"]) for server_id, row in rows.items() if not row["reference"]}
    assert named == {"alpha-tools-cccccccccc": ("ws1", "alpha-agent"), w.G1_ID: ("ws1", "ws1-tools")}
    # A gateway of another tenant that is shown as a reference names neither.
    assert (rows[w.HUB_ID]["reference"], rows[w.HUB_ID]["tenant_id"], rows[w.HUB_ID]["agent_id"]) == (True, None, None)
    # The functions take the gateways of a Workstream to be those whose two tags name it. A client that
    # filters the rows by tenant_id and agent_id picks the same ones, and by the tenant alone it does not.
    monkeypatch.setattr(agentcore, "list_gateways", lambda client, strict=False: client.gateways)
    cells = [{**w.CELL_WS1, "proposalChecks": True}]
    env = {**fleet.env, "PORTAL_ACTION_ROLE": "proposer", "PORTAL_CELLS": json.dumps(cells)}
    env["PORTAL_GROUP_TENANT_MAP"] = json.dumps(w.TENANT_MAP)
    settings = load_action_settings(env)
    registry = FakeClient()
    reader = proposal_checks.Reader(settings, fleet.clients, registry)
    workstream = proposals.workstream_named(settings.cells, "ws1", "alpha-agent")
    decided_by = {entry.server.id for entry in reader.gateways(workstream)}
    by_both = {i for i, (tenant, agent) in named.items() if (tenant, agent) == ("ws1", "alpha-agent")}
    by_tenant = {i for i, (tenant, _) in named.items() if tenant == "ws1"}
    assert decided_by == by_both == {"alpha-tools-cccccccccc"} and by_tenant == decided_by | {w.G1_ID}


# --- W5R-09, the API's side: what the answers hold that a client's types have to name -------------------------


def test_w5r_09_the_fields_and_words_of_the_proposal_answers(fleet):
    assert {"withdrawn_at", "withdrawal_reason", "decision_check", "check", "descriptor"} <= set(Proposal.model_fields)
    assert {"action", "outcome", "tenant_id", "agent_id", "kind", "note"} <= set(ProposalCreated.model_fields)
    assert {"action", "outcome", "proposal_id", "reason", "note", "descriptor"} <= set(ProposalDecision.model_fields)
    # A proposal is one of four things, and an approval answers "approved": "descriptor" is no status.
    assert proposals.STATUSES == ("proposed", "approved", "rejected", "withdrawn")
    assert set(proposals.DECIDED_STATUS.values()) == {"approved", "rejected"}
    withdrawn = fleet.get(f"/proposals/{WS1['withdrawn']}", w.DEV1)[1]
    assert withdrawn["withdrawn_at"] and withdrawn["withdrawal_reason"] == "The policies of ws1 were fixed."
    approved = fleet.get(f"/proposals/{WS1['approved']}", w.DEV1)[1]
    # The stored check names each gateway it counted, and its verdict is one of four words.
    for check in (approved["check"], approved["decision_check"]):
        assert check["verdict"] in ("clean", "would_deny", "no_traffic", "not_readable")
        assert [g["gateway_name"] for g in check["gateways"]] == ["ws1-tools"] and "acknowledged" in check
    # The third read exists, and a deployment that takes no proposals answers with a sentence of its own,
    # which is not the framework's answer for a route that is not served.
    assert fleet.call(f"/proposals/{WS1['approved']}/descriptor", w.DEV1)[0] == 200
    assert proposal_mapper.NOT_ACTIVE == "Change proposals are not switched on in this deployment."
    assert fleet.get("/no-such-route", w.DEV1) == (404, {"detail": "Not Found"})


def test_w5r_09_the_profile_names_the_portal_role_under_portal_role(fleet):
    status, me = fleet.get("/users/me", w.FINOPS)
    assert status == 200 and (me["portal_role"], me["can_read_fleet_cost"]) == ("finops", True)
    # ``role`` is the console's word for the same person, and never a portal role.
    assert me["role"] in ("admin", "operator", "viewer") and me["role"] != me["portal_role"]
    assert fleet.get("/users/me", w.DEV1)[1]["can_read_fleet_cost"] is False


_ = (DEV_TOO, ANN2)
