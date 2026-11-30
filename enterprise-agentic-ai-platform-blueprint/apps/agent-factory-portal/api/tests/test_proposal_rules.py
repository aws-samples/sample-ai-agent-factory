# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Change proposals, the pure part: who may do what, the rules, the state of a proposal, and the descriptor.

Every refusal has its positive twin, in the same test or right beside it.

1. Who proposes and who decides (PRO-01, PRO-02, PRO-03, PRO-07).
2. The rules about what is deployed (PRO-04, PRO-05, PRO-06, PRO-08).
3. A proposal's id, the Workstreams, and the request bodies.
4. What a proposal is, read from its four items.
5. The change descriptor, and where the pipeline takes each value from.
6. The configuration, and what the other areas were told.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from portal_api import authorities, proposals
from portal_api.actions import proposal_flow
from portal_api.aws import audit as audit_reader
from portal_api.config import (
    ACTION_ROLES,
    CHANGE_APPROVER_ROLE,
    PROPOSER_ROLE,
    ConfigError,
    load_action_settings,
    load_settings,
)
from portal_api.models.proposals import PolicyModeInput, ProposalInput, ProposalReasonInput, ToolSubscriptionInput
from portal_api.proposals import (
    APPROVE,
    APPROVED,
    CREATE,
    ENFORCE,
    KIND_POLICY_MODE,
    KIND_TOOL_SUBSCRIPTION,
    LOG_ONLY,
    PROPOSED,
    REJECT,
    REJECTED,
    WITHDRAW,
    WITHDRAWN,
    GatewayMode,
    Made,
    State,
    Verdict,
    Withdrawal,
)
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION
from tests.proposal_world import gateway_check

ROOT = Path(__file__).resolve().parent.parent
BLUEPRINT = ROOT.parents[2]
ROLES = ("readonly", "developer", "finops", "approver", "sre", "security", "platform")
SERIAL = "20261130T101500Z-0123456789ab"
PROPOSAL_ID = f"ws1.travel-agent.{SERIAL}"

# --- 1. who proposes and who decides --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "propose", "decide"),
    [
        (KIND_POLICY_MODE, {"security", "platform"}, {"security", "platform"}),
        (KIND_TOOL_SUBSCRIPTION, {"developer", "platform"}, {"approver", "security", "platform"}),
    ],
)
def test_each_kind_is_proposed_and_decided_by_the_roles_of_the_design(kind, propose, decide):
    for role in ROLES:
        refused = proposals.kind_refusal(CREATE, kind, role)
        assert (refused is None) is (role in propose), (kind, role)
        assert proposals.kind_refusal(WITHDRAW, kind, role) == refused  # a withdrawal is the proposer's too
        if refused is not None:
            assert refused.status == 403 and "PRO-01-N" in refused.reason and f"'{role}'" in refused.reason
        for action in (APPROVE, REJECT):
            refused = proposals.kind_refusal(action, kind, role)
            assert (refused is None) is (role in decide), (kind, action, role)
            if refused is not None:
                assert refused.status == 403 and "PRO-01-N" in refused.reason
    assert (
        proposals.kind_refusal(CREATE, "something", "platform").status == 403
    )  # fails closed on a kind it does not know


def test_a_role_that_may_do_nothing_of_the_kind_is_refused_before_anything_is_looked_up():
    for role in ROLES:
        proposes = role in ("developer", "security", "platform")
        decides = role in ("approver", "security", "platform")
        for action in (CREATE, WITHDRAW):
            assert (proposals.role_refusal(action, role, "subject-1") is None) is proposes, (action, role)
        for action in (APPROVE, REJECT):
            assert (proposals.role_refusal(action, role, "subject-1") is None) is decides, (action, role)
    refused = proposals.role_refusal(APPROVE, "developer", "subject-1")
    assert refused.status == 403 and refused.reason == (
        "a decision on a proposal needs the approver, platform or security role; principal holds 'developer' (PRO-01-N)"
    )
    assert proposals.role_refusal(CREATE, "approver", "subject-1").reason == (
        "a proposal needs the developer, platform or security role; principal holds 'approver' (PRO-01-N)"
    )
    # Fail closed on what it does not know.
    assert proposals.role_refusal("publish", "platform", "subject-1").status == 403
    assert proposals.role_refusal(CREATE, "platform", "").status == 403
    assert proposals.role_refusal(CREATE, "", "subject-1").status == 403


def test_the_lists_of_roles_are_the_ones_the_front_end_reads_from_the_source():
    """The web's own test reads these four lines of ``authorities.py`` with this pattern."""
    source = (ROOT / "portal_api" / "authorities.py").read_text()

    def roles_of(name: str) -> list[str]:
        found = re.search(rf"^{name} = frozenset\(\{{([^}}]*)\}}\)", source, re.M)
        assert found is not None, name
        return sorted(re.findall(r'"([a-z_]+)"', found.group(1)))

    assert roles_of("PROPOSE_POLICY_MODE_ROLES") == ["platform", "security"]
    assert roles_of("PROPOSE_TOOL_SUBSCRIPTION_ROLES") == ["developer", "platform"]
    assert roles_of("DECIDE_POLICY_MODE_ROLES") == ["platform", "security"]
    assert roles_of("DECIDE_TOOL_SUBSCRIPTION_ROLES") == ["approver", "platform", "security"]
    assert proposals.PROPOSE_ROLES[KIND_POLICY_MODE] is authorities.PROPOSE_POLICY_MODE_ROLES
    assert proposals.DECIDE_ROLES[KIND_TOOL_SUBSCRIPTION] is authorities.DECIDE_TOOL_SUBSCRIPTION_ROLES


def test_the_caller_holds_the_tenant_of_the_workstream():
    assert proposals.tenant_refusal("ws1", ("ws1", "ws2"), False) is None
    assert proposals.tenant_refusal("ws1", (), True) is None  # platform holds every tenant
    refused = proposals.tenant_refusal("ws1", ("ws2",), False)
    assert refused.status == 403 and "PRO-02-N" in refused.reason
    assert proposals.tenant_refusal("", ("ws1",), True).status == 403  # no tenant: fail closed
    # A part in a proposal: the role for the action and the kind, and the tenant.
    part = {"tenant_id": "ws1", "held_tenants": ("ws1",), "all_tenants": False}
    assert proposals.has_part(CREATE, KIND_TOOL_SUBSCRIPTION, "developer", **part)
    assert not proposals.has_part(CREATE, KIND_POLICY_MODE, "developer", **part)
    assert not proposals.has_part(APPROVE, KIND_TOOL_SUBSCRIPTION, "developer", **part)
    assert proposals.has_part(APPROVE, KIND_TOOL_SUBSCRIPTION, "approver", **part)
    assert not proposals.has_part(APPROVE, KIND_TOOL_SUBSCRIPTION, "approver", "ws1", ("ws2",), False)


def test_the_person_who_made_a_proposal_does_not_decide_it_and_only_that_person_takes_it_back():
    refused = proposals.own_refusal("sub-1", "sub-1")
    assert refused.status == 403 and "PRO-03-N" in refused.reason
    assert proposals.own_refusal("sub-2", "sub-1") is None
    assert proposals.own_refusal("sub-2", "").status == 403  # who proposed is not known: nobody decides
    assert proposals.proposer_refusal("sub-1", "sub-1") is None
    refused = proposals.proposer_refusal("sub-2", "sub-1")
    assert refused.status == 403 and "PRO-07-N" in refused.reason
    assert proposals.proposer_refusal("sub-2", "").status == 403


@pytest.mark.parametrize("status", [APPROVED, REJECTED, WITHDRAWN])
def test_a_proposal_that_is_settled_is_decided_and_withdrawn_no_more(status):
    for action, verb in ((APPROVE, "approved"), (REJECT, "rejected"), (WITHDRAW, "withdrawn")):
        refused = proposals.status_refusal(action, status)
        assert refused.status == 409
        assert refused.reason == f"this proposal is {status}; only a proposal that waits for a decision can be {verb}"
        assert proposals.status_refusal(action, PROPOSED) is None


# --- 2. the rules about what is deployed ------------------------------------------------------------------


def test_a_tool_to_add_is_an_approved_record_and_a_tool_to_remove_is_served_now():
    approved, served = {"tool-echo", "tool-ping"}, {"tool-echo"}
    assert proposals.tools_refusal(["tool-ping"], ["tool-echo"], approved, served) is None
    refused = proposals.tools_refusal(["tool-ping", "tool-new", "tool-also"], [], approved, served)
    assert refused.status == 403 and "PRO-04-N" in refused.reason
    assert "tool-also, tool-new" in refused.reason and "tool-ping" not in refused.reason
    refused = proposals.tools_refusal([], ["tool-ping"], approved, served)
    assert refused.status == 403 and "PRO-04-N" in refused.reason and "nothing to remove: tool-ping" in refused.reason
    # A list that names nothing needs nothing of its source.
    assert proposals.tools_refusal([], ["tool-echo"], set(), served) is None
    assert proposals.tools_refusal(["tool-echo"], [], approved, set()) is None


def summary(*checks: dict[str, Any], acknowledged: bool = False) -> dict[str, Any]:
    return proposals.check_summary(list(checks), acknowledged)


def test_a_promotion_passes_on_a_clean_check_and_on_denials_only_when_they_are_acknowledged():
    clean = summary(gateway_check(verdict="clean"))
    assert proposals.promotion_refusal(clean, False, CREATE) is None
    assert proposals.promotion_refusal(clean, False, APPROVE) is None
    denying = summary(gateway_check(verdict="would_deny", deny=2, no_policy=1))
    refused = proposals.promotion_refusal(denying, False, CREATE)
    assert refused.status == 403 and "PRO-05-N" in refused.reason
    assert "counted 3 decision(s) that would have been denied (ws1-tools)" in refused.reason
    assert "acknowledge_denies" in refused.reason
    # Twin: the same check with the proposer's acknowledgement.
    assert proposals.promotion_refusal(denying, True, CREATE) is None
    assert proposals.promotion_refusal(denying, True, APPROVE) is None
    # When the proposal is approved the acknowledgement is the proposal's, and the sentence says what to do.
    refused = proposals.promotion_refusal(denying, False, APPROVE)
    assert refused.status == 403 and "reject it, and propose the change again" in refused.reason


@pytest.mark.parametrize(
    ("verdict", "said"), [("no_traffic", "found no decision"), ("not_readable", "could not be read")]
)
def test_a_check_that_says_nothing_stops_a_promotion_whatever_is_acknowledged(verdict, said):
    quiet = summary(gateway_check(verdict=verdict))
    for acknowledged in (False, True):
        for action, verb in ((CREATE, "made"), (APPROVE, "approved")):
            refused = proposals.promotion_refusal(quiet, acknowledged, action)
            assert refused.status == 403 and "PRO-05-N" in refused.reason and said in refused.reason
            assert f"cannot be {verb}" in refused.reason
    # A word the rules do not know, and no check at all, say nothing either.
    assert proposals.promotion_refusal(summary(gateway_check(verdict="not_applicable")), True, CREATE).status == 403
    assert proposals.promotion_refusal(summary(), True, CREATE).status == 403
    assert proposals.promotion_refusal({}, True, CREATE).status == 403


def test_the_check_of_a_workstream_is_as_weak_as_the_check_of_its_weakest_gateway():
    nonprod, prod = gateway_check("np-tools", "nonprod"), gateway_check("prod-tools", "prod", allow=5)
    both = summary(nonprod, prod)
    assert both["verdict"] == "clean" and both["totals"]["allow"] == 17
    assert proposals.promotion_refusal(both, False, CREATE) is None
    quiet = summary(nonprod, gateway_check("prod-tools", "prod", verdict="no_traffic", allow=0))
    assert quiet["verdict"] == "no_traffic"
    refused = proposals.promotion_refusal(quiet, True, CREATE)
    assert "prod-tools" in refused.reason and "np-tools" not in refused.reason
    unread = summary(nonprod, gateway_check("prod-tools", "prod", verdict="not_readable"))
    assert unread["verdict"] == "not_readable" and unread["totals"] is None  # a total one gateway lacks is not known
    assert proposals.promotion_refusal(unread, True, APPROVE).status == 403
    denying = summary(nonprod, gateway_check("prod-tools", "prod", verdict="would_deny", deny=4))
    assert denying["verdict"] == "would_deny" and denying["totals"]["deny"] == 4
    assert "4 decision(s)" in proposals.promotion_refusal(denying, False, CREATE).reason


def test_the_summary_of_a_check_holds_the_counts_and_a_hash_of_what_was_counted():
    check = gateway_check(verdict="would_deny", allow=40, deny=2, no_policy=1)
    one, same = summary(check, acknowledged=True), summary(dict(check), acknowledged=False)
    assert one["verdict"] == "would_deny" and one["acknowledged"] is True and same["acknowledged"] is False
    assert one["totals"] == {"allow": 40, "deny": 2, "no_determining_policy": 1, "mismatch_errors": 0}
    assert one["window"] == {"from": "2026-01-08T11:00:00Z", "to": "2026-01-15T11:00:00Z", "days": 7}
    assert one["gateways"][0]["gateway_name"] == "ws1-tools" and one["gateways"][0]["environment"] == "nonprod"
    # The hash is of what was counted: the acknowledgement is the proposer's, and changes nothing of it.
    assert re.fullmatch(r"[0-9a-f]{64}", one["check_sha256"]) and one["check_sha256"] == same["check_sha256"]
    body = {key: value for key, value in one.items() if key not in ("check_sha256", "acknowledged")}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert one["check_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    # Twin: one count more is another check.
    assert (
        summary(gateway_check(verdict="would_deny", allow=40, deny=3, no_policy=1))["check_sha256"]
        != one["check_sha256"]
    )
    # A count one metric does not give is not known for the whole, and is never taken for zero.
    partial = dict(check, totals={**check["totals"], "mismatch_errors": None})
    assert summary(partial)["totals"]["mismatch_errors"] is None and summary(partial)["totals"]["allow"] == 40


def test_a_workstream_holds_ten_proposals_that_wait_and_one_change_of_mode_among_them():
    tools, mode = KIND_TOOL_SUBSCRIPTION, KIND_POLICY_MODE
    assert proposals.MAX_OPEN == 10
    assert proposals.open_refusal(tools, [tools] * 9) is None
    refused = proposals.open_refusal(tools, [tools] * 10)
    assert refused.status == 403 and "PRO-06-N" in refused.reason and "10 proposals" in refused.reason
    assert proposals.open_refusal(mode, [tools] * 9) is None
    refused = proposals.open_refusal(mode, [tools, mode])
    assert refused.status == 403 and "PRO-06-N" in refused.reason and "already waits" in refused.reason
    # Twin: a change of tool subscriptions is not held to one, and a mode that waits does not stop it.
    assert proposals.open_refusal(tools, [tools, mode, tools]) is None
    assert proposals.open_refusal(mode, []) is None


def test_a_change_of_mode_starts_from_the_mode_every_gateway_of_the_workstream_is_in():
    logging = [GatewayMode("np-tools", "nonprod", "log_only"), GatewayMode("prod-tools", "prod", "log_only")]
    assert proposals.mode_refusal(LOG_ONLY, logging) is None
    refused = proposals.mode_refusal(ENFORCE, logging)
    assert refused.status == 409 and "PRO-08-N" in refused.reason and "starts from ENFORCE" in refused.reason
    assert "np-tools (nonprod): LOG_ONLY; prod-tools (prod): LOG_ONLY" in refused.reason
    # One gateway in another mode is enough, and only that one is named.
    mixed = [logging[0], GatewayMode("prod-tools", "prod", "enforce")]
    refused = proposals.mode_refusal(LOG_ONLY, mixed)
    assert refused.status == 409 and "prod-tools (prod): ENFORCE" in refused.reason and "np-tools" not in refused.reason
    assert proposals.mode_refusal(ENFORCE, [GatewayMode("prod-tools", None, "enforce")]) is None
    # A gateway with no policy engine, or whose mode is not known, is in neither mode.
    for mode, said in (("none", "no policy engine"), ("unknown", "not known"), ("something", "something")):
        refused = proposals.mode_refusal(LOG_ONLY, [GatewayMode("np-tools", "nonprod", mode)])
        assert refused.status == 409 and f"np-tools (nonprod): {said}" in refused.reason
    # No gateway at all: the mode is not known, which is not the same as the mode asked for.
    refused = proposals.mode_refusal(LOG_ONLY, [])
    assert refused.status == 409 and "PRO-08-N" in refused.reason and "tenant-id and agent-id tags" in refused.reason


def test_what_is_recorded_for_an_allowed_action_names_the_rules_that_held():
    assert proposals.allow_reason(CREATE, KIND_TOOL_SUBSCRIPTION, ["PRO-01-P", "PRO-04-P"]) == (
        "proposal of a change of tool subscriptions; held: PRO-01-P, PRO-04-P"
    )
    assert proposals.allow_reason(APPROVE, KIND_POLICY_MODE, ["PRO-03-P"]).startswith(
        "approval of a change of the policy mode by a second person"
    )
    assert "by the person who made it" in proposals.allow_reason(WITHDRAW, KIND_POLICY_MODE, ["PRO-07-P"])
    assert proposals.allow_reason(REJECT, KIND_TOOL_SUBSCRIPTION, []).startswith("rejection of")


# --- 3. ids, Workstreams and the request bodies -----------------------------------------------------------


def test_a_proposals_id_names_its_workstream_and_its_serial_sorts_by_the_time_it_was_made():
    serial = proposals.new_serial("2026-11-30T10:15:00.123456Z", "0123456789abcdef0123")
    assert serial == SERIAL
    assert proposals.proposal_id("ws1", "travel-agent", serial) == PROPOSAL_ID
    assert proposals.parse_proposal_id(PROPOSAL_ID) == proposals.ProposalRef("ws1", "travel-agent", SERIAL)
    later = proposals.new_serial("2026-11-30T10:15:01.000000Z", "0" * 12)
    assert later > serial  # a later second sorts later, whatever the random part
    with pytest.raises(ValueError, match="serial"):
        proposals.new_serial("not a time", "0" * 12)
    with pytest.raises(ValueError, match="serial"):
        proposals.new_serial("2026-11-30T10:15:00.123456Z", "XYZ")


@pytest.mark.parametrize(
    "value",
    [
        "no-such-proposal",
        "",
        None,
        7,
        f"ws1.travel-agent.{SERIAL}.more",
        f"ws1.{SERIAL}",
        f"ws1/x.travel-agent.{SERIAL}",
        f"ws1.travel-agent.{SERIAL}\n",
        f"ws1.travel-agent.{SERIAL.upper()}",
        "ws1.travel-agent.20261130T101500Z-0123456789a",
        f".travel-agent.{SERIAL}",
        "ws1.travel-agent.٢٠٢٦١١٣٠T101500Z-0123456789ab",
    ],
)
def test_anything_that_is_not_a_proposals_id_names_no_proposal(value):
    assert proposals.parse_proposal_id(value) is None


def cells(*entries: tuple[str, str, str, str]) -> Any:
    raw = [
        {
            "tenantId": tenant,
            "agentId": agent,
            "environment": environment,
            "accountId": account,
            "region": REGION,
            "readerRoleArn": f"arn:aws:iam::{account}:role/agenticai-portal-reader",
        }
        for tenant, agent, environment, account in entries
    ]
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(raw)}).cells


def test_a_workstream_is_a_tenant_and_an_agent_id_with_every_cell_that_carries_them():
    configured = cells(
        ("ws2", "claims-agent", "prod", OTHER_ACCOUNT),
        ("ws1", "travel-agent", "prod", OTHER_ACCOUNT),
        ("ws1", "travel-agent", "nonprod", CELL_ACCOUNT),
        ("ws1", "other-agent", "nonprod", CELL_ACCOUNT),
    )
    found = proposals.workstreams(configured)
    assert [(w.tenant_id, w.agent_id, w.environments) for w in found] == [
        ("ws1", "other-agent", ["nonprod"]),
        ("ws1", "travel-agent", ["nonprod", "prod"]),
        ("ws2", "claims-agent", ["prod"]),
    ]
    named = proposals.workstream_named(configured, "ws1", "travel-agent")
    assert named is not None and len(named.cells) == 2 and named == found[1]
    # Twin: a tenant and an agent id that no cell carries together is no Workstream.
    assert proposals.workstream_named(configured, "ws2", "travel-agent") is None
    assert proposals.workstream_named(configured, "ws1", "Travel-agent") is None


BODY = TypeAdapter(ProposalInput)
MODE_BODY = {
    "tenant_id": "ws1",
    "agent_id": "travel-agent",
    "kind": "policy_mode",
    "change": {"from": "LOG_ONLY", "to": "ENFORCE"},
    "reason": "The trial ended without a denial.",
}
TOOL_BODY = {
    "tenant_id": "ws1",
    "agent_id": "travel-agent",
    "kind": "tool_subscription",
    "change": {"add": ["tool-ping", "tool-echo", "tool-ping"], "remove": []},
    "reason": "  The agents need the second tool.  ",
}


def test_a_body_is_read_as_the_kind_it_names_and_holds_the_change_as_a_proposal_stores_it():
    mode = BODY.validate_python({**MODE_BODY, "acknowledge_denies": True})
    assert isinstance(mode, PolicyModeInput) and mode.acknowledge_denies is True
    assert mode.change.stored() == {"from": "LOG_ONLY", "to": "ENFORCE"}
    back = BODY.validate_python({**MODE_BODY, "change": {"from": "ENFORCE", "to": "LOG_ONLY"}})
    assert back.change.stored() == {"from": "ENFORCE", "to": "LOG_ONLY"} and back.acknowledge_denies is False
    tools = BODY.validate_python(TOOL_BODY)
    assert isinstance(tools, ToolSubscriptionInput)
    # Each tool once, in order, and the reason without the blanks around it.
    assert tools.change.stored() == {"add": ["tool-echo", "tool-ping"], "remove": []}
    assert tools.reason == "The agents need the second tool."
    assert BODY.validate_python({**TOOL_BODY, "acknowledge_denies": False}).acknowledge_denies is False
    for change in (mode.change.stored(), tools.change.stored()):
        kind = KIND_POLICY_MODE if "from" in change else KIND_TOOL_SUBSCRIPTION
        assert proposals.valid_change(kind, change)
    assert proposals.is_promotion(KIND_POLICY_MODE, mode.change.stored())
    assert not proposals.is_promotion(KIND_POLICY_MODE, back.change.stored())
    assert not proposals.is_promotion(KIND_TOOL_SUBSCRIPTION, tools.change.stored())


@pytest.mark.parametrize(
    ("body", "where"),
    [
        ({**MODE_BODY, "reason": "too short"}, "reason"),
        ({**MODE_BODY, "reason": " " * 20}, "reason"),
        ({**MODE_BODY, "reason": "x" * 501}, "reason"),
        ({**MODE_BODY, "kind": "something else"}, None),
        ({key: value for key, value in MODE_BODY.items() if key != "kind"}, None),
        ({**MODE_BODY, "note": "something more"}, "note"),
        ({**MODE_BODY, "tenant_id": "ws 1"}, "tenant_id"),
        ({**MODE_BODY, "agent_id": "../x"}, "agent_id"),
        ({**MODE_BODY, "change": {"from": "LOG_ONLY", "to": "LOG_ONLY"}}, "to"),
        ({**MODE_BODY, "change": {"from": "OFF", "to": "LOG_ONLY"}}, "from"),
        ({**MODE_BODY, "change": {"from": "LOG_ONLY", "to": "OFF"}}, "to"),
        ({**MODE_BODY, "change": {"from": "LOG_ONLY"}}, "to"),
        ({**MODE_BODY, "change": {"from": "LOG_ONLY", "to": "ENFORCE", "add": []}}, "add"),
        ({**MODE_BODY, "change": {"add": ["tool-echo"], "remove": []}}, "from"),
        # The acknowledgement belongs to a promotion, and to nothing else.
        (
            {**MODE_BODY, "change": {"from": "ENFORCE", "to": "LOG_ONLY"}, "acknowledge_denies": True},
            "acknowledge_denies",
        ),
        ({**TOOL_BODY, "acknowledge_denies": True}, "acknowledge_denies"),
        ({**TOOL_BODY, "change": {"add": [], "remove": []}}, "remove"),
        ({**TOOL_BODY, "change": {"add": ["tool-echo"], "remove": ["tool-echo"]}}, "remove"),
        ({**TOOL_BODY, "change": {"add": ["Tool Echo"], "remove": []}}, "add"),
        ({**TOOL_BODY, "change": {"add": ["tool-echo"]}}, "remove"),
        ({**TOOL_BODY, "change": {"add": [f"tool-{n}" for n in range(21)], "remove": []}}, "add"),
        ({**TOOL_BODY, "change": {"from": "LOG_ONLY", "to": "ENFORCE"}}, "add"),
        ({**TOOL_BODY, "change": "tool-echo"}, "change"),
    ],
)
def test_a_body_that_is_not_a_proposal_is_refused_and_says_which_field(body, where):
    with pytest.raises(ValidationError) as refused:
        BODY.validate_python(body)
    # The front end ties a refusal to the field of its form by the names in ``loc``.
    named = {str(part) for error in refused.value.errors() for part in error["loc"]}
    if where is not None:
        assert where in named, (where, named)


def test_a_decision_and_a_withdrawal_carry_a_reason_and_nothing_else():
    assert ProposalReasonInput(reason="  Reviewed with the owners.  ").reason == "Reviewed with the owners."
    for body in (
        {"reason": "short"},
        {"reason": "x" * 501},
        {},
        {"reason": "Long enough a reason.", "status": "approved"},
    ):
        with pytest.raises(ValidationError):
            ProposalReasonInput(**body)
    assert (proposals.REASON_MIN, proposals.REASON_MAX, proposals.MAX_TOOL_IDS) == (10, 500, 20)
    # A tool id is written as the agent governance schema writes one.
    schema = json.loads((ROOT / "schemas" / "agent-governance-1.0.json").read_text())
    assert schema["properties"]["subscribedToolIds"]["items"]["pattern"] == proposals.TOOL_ID_PATTERN


# --- 4. what a proposal is, read from its four items ------------------------------------------------------


def made(**changes: Any) -> Made:
    values: dict[str, Any] = {
        "proposal_id": PROPOSAL_ID,
        "tenant_id": "ws1",
        "agent_id": "travel-agent",
        "kind": KIND_TOOL_SUBSCRIPTION,
        "change": {"add": ["tool-ping"], "remove": []},
        "reason": "The agents need the second tool.",
        "proposed_by": "dev-1",
        "proposed_by_label": "dev@example.com",
        "proposed_by_role": "developer",
        "proposed_at": "2026-11-30T10:15:00.000001Z",
        "request_id": "request-1",
    }
    return Made(**{**values, **changes})


def actor(**changes: Any) -> dict[str, Any]:
    values = {
        "at": "2026-11-30T11:00:00.000001Z",
        "reason": "Reviewed with the owners.",
        "request_id": "request-2",
        "actor_subject": "ann-1",
        "actor_label": "ann@example.com",
        "actor_role": "approver",
    }
    return {**values, **changes}


DESCRIPTOR = {"proposal_id": PROPOSAL_ID, "sha256": "ab" * 32}
APPROVAL = Verdict(decision=APPROVE, descriptor=DESCRIPTOR, **actor())
REJECTION = Verdict(decision=REJECT, **actor())
TAKEN_BACK = Withdrawal(**actor(actor_subject="dev-1", actor_role="developer"))


@pytest.mark.parametrize(
    ("withdrawal", "verdict", "stands", "status"),
    [
        (None, None, False, PROPOSED),
        (TAKEN_BACK, None, False, WITHDRAWN),
        (None, APPROVAL, True, APPROVED),
        (None, REJECTION, True, REJECTED),
        # A decision whose confirmation is missing and that nothing contests decides.
        (None, APPROVAL, False, APPROVED),
        (None, REJECTION, False, REJECTED),
        # Both were claimed. The decision was confirmed: it had the claim first, and stands.
        (TAKEN_BACK, APPROVAL, True, APPROVED),
        (TAKEN_BACK, REJECTION, True, REJECTED),
        # Both were claimed and the decision was never confirmed: nobody was told that it stands.
        (TAKEN_BACK, APPROVAL, False, WITHDRAWN),
        (TAKEN_BACK, REJECTION, False, WITHDRAWN),
    ],
)
def test_what_a_proposal_is_follows_from_its_four_items(withdrawal, verdict, stands, status):
    state = State(made(), withdrawal, verdict, stands)
    assert state.status == status
    # A decision is shown only when it settled the proposal, and a descriptor only for an approval that did.
    assert state.decision is (verdict if status in (APPROVED, REJECTED) else None)
    assert state.descriptor == (DESCRIPTOR if status == APPROVED else None)


def test_each_item_is_read_back_as_it_was_written_and_an_incomplete_one_is_not_one():
    counted = {"verdict": "would_deny", "acknowledged": True}
    proposal = made(kind=KIND_POLICY_MODE, change={"from": "LOG_ONLY", "to": "ENFORCE"}, check=counted)
    fields = {name: value for name, value in proposal.fields().items() if value is not None}
    assert fields["kind"] == "made" and fields["proposal_kind"] == KIND_POLICY_MODE
    assert all(isinstance(value, str) for value in fields.values())
    assert Made.of(fields) == proposal and Made.of(fields).acknowledged is True
    # An acknowledgement is of denials that were counted: beside any other verdict a stored one is not one.
    for verdict in ("clean", "no_traffic", "not_readable", None):
        assert made(check={"verdict": verdict, "acknowledged": True}).acknowledged is False, verdict
    assert made(check={"verdict": "would_deny", "acknowledged": False}).acknowledged is False
    assert Made.of(made().fields()).acknowledged is False and made().fields()["check"] is None
    for broken in (
        {"proposal_id": "no-such-proposal"},
        {"proposal_id": f"ws2.travel-agent.{SERIAL}"},  # its id names another Workstream than it says
        {"proposal_kind": "something"},
        {"change": "not json"},
        {"change": json.dumps({"add": ["tool-echo"]})},  # a change of tool subscriptions holds both lists
        {"change": json.dumps({"from": "OFF", "to": "ENFORCE"})},
        {"reason": ""},
        {"proposed_by": ""},
        {"proposed_at": ""},
        {"request_id": ""},
    ):
        assert Made.of({**fields, **broken}) is None, broken
    assert Made.of({}) is None

    verdict = Verdict(decision=APPROVE, descriptor=DESCRIPTOR, check={"verdict": "clean"}, **actor())
    stored = {k: v for k, v in verdict.fields(PROPOSAL_ID, "dev-1").items() if v is not None}
    assert stored["kind"] == "verdict" and stored["proposed_by"] == "dev-1" and stored["proposal_id"] == PROPOSAL_ID
    assert Verdict.of(stored) == verdict
    # A descriptor is read back with its fields in the order it was built in: whoever reads the
    # proposal later is handed the file the approval handed out, line for line. Its hash does not
    # depend on that order.
    document = proposals.descriptor(made(), **APPROVED_BY)
    kept = Verdict.of(Verdict(decision=APPROVE, descriptor=document, **actor()).fields(PROPOSAL_ID, "dev-1"))
    assert json.dumps(kept.descriptor, indent=2) == json.dumps(document, indent=2)
    assert list(document) != sorted(document) and list(kept.descriptor) == list(document)
    assert proposals.canonical_sha256(kept.descriptor, without="sha256") == document["sha256"]
    assert proposals.as_built({"b": 1, "a": "é"}) == '{"b":1,"a":"\\u00e9"}'
    rejected = {k: v for k, v in REJECTION.fields(PROPOSAL_ID, "dev-1").items() if v is not None}
    assert "descriptor" not in rejected and Verdict.of(rejected) == REJECTION
    # An approval is its descriptor: without one the item is not a complete approval.
    assert Verdict.of({k: v for k, v in stored.items() if k != "descriptor"}) is None
    assert Verdict.of({**stored, "descriptor": "not json"}) is None
    assert Verdict.of({**stored, "decision": "publish"}) is None
    assert Verdict.of({**stored, "actor_subject": ""}) is None
    # A rejection carries no descriptor, whatever its item holds.
    assert Verdict.of({**rejected, "descriptor": json.dumps(DESCRIPTOR)}).descriptor is None

    taken = {k: v for k, v in TAKEN_BACK.fields(PROPOSAL_ID).items() if v is not None}
    assert taken["kind"] == "withdrawn" and Withdrawal.of(taken) == TAKEN_BACK
    assert Withdrawal.of({**taken, "at": ""}) is None
    assert proposals.stands_fields(PROPOSAL_ID, "2026-11-30T11:00:00.000002Z", "request-2") == {
        "kind": "stands",
        "proposal_id": PROPOSAL_ID,
        "at": "2026-11-30T11:00:00.000002Z",
        "request_id": "request-2",
    }


def test_the_stored_change_is_one_of_the_two_forms():
    assert proposals.valid_change(KIND_POLICY_MODE, {"from": LOG_ONLY, "to": ENFORCE})
    assert proposals.valid_change(KIND_POLICY_MODE, {"from": ENFORCE, "to": LOG_ONLY})
    assert proposals.valid_change(KIND_TOOL_SUBSCRIPTION, {"add": [], "remove": ["tool-echo"]})
    for kind, change in (
        (KIND_POLICY_MODE, {"from": LOG_ONLY, "to": LOG_ONLY}),
        (KIND_POLICY_MODE, {"from": LOG_ONLY, "to": ENFORCE, "add": []}),
        (KIND_POLICY_MODE, {"add": [], "remove": []}),
        (KIND_TOOL_SUBSCRIPTION, {"add": ["tool-echo"]}),
        (KIND_TOOL_SUBSCRIPTION, {"add": [7], "remove": []}),
        (KIND_TOOL_SUBSCRIPTION, {"add": "tool-echo", "remove": []}),
        (KIND_TOOL_SUBSCRIPTION, ["tool-echo"]),
        ("something", {"from": LOG_ONLY, "to": ENFORCE}),
    ):
        assert not proposals.valid_change(kind, change), (kind, change)
    assert proposals.tool_ids({"add": ["a", 7, "b"]}, "add") == ["a", "b"] and proposals.tool_ids({}, "remove") == []


# --- 5. the change descriptor ------------------------------------------------------------------------------

APPROVED_BY = {
    "environments": ["nonprod", "prod"],
    "approved_by_role": "approver",
    "approved_at": "2026-11-30T11:00:00.000001Z",
    "approval_reason": "Reviewed with the owners.",
    "approval_request_id": "request-2",
}
# A relative path of plain segments, as the front end takes one from a descriptor.
SAFE_PATH = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")


def test_the_descriptor_of_a_tool_subscription_says_what_to_change_and_who_agreed_by_role():
    document = proposals.descriptor(made(change={"add": ["tool-ping"], "remove": ["tool-echo"]}), **APPROVED_BY)
    assert document["schema_version"] == "agenticai.portal-change-descriptor/1.0"
    assert (document["proposal_id"], document["kind"]) == (PROPOSAL_ID, KIND_TOOL_SUBSCRIPTION)
    assert (document["tenant_id"], document["agent_id"]) == ("ws1", "travel-agent")
    assert document["environments"] == ["nonprod", "prod"]
    assert document["change"] == {"add": ["tool-ping"], "remove": ["tool-echo"]}
    assert document["applies_to"] == {
        "context_key": "agenticai/gaRegistryExpectedToolIds",
        "expected_current_value": proposals.CURRENT_LIST,
        "new_value": proposals.NEW_LIST,
        "add": ["tool-ping"],
        "remove": ["tool-echo"],
    }
    assert document["proposed"] == {
        "by_role": "developer",
        "at": "2026-11-30T10:15:00.000001Z",
        "reason": "The agents need the second tool.",
        "request_id": "request-1",
    }
    assert document["approved"] == {
        "by_role": "approver",
        "at": "2026-11-30T11:00:00.000001Z",
        "reason": "Reviewed with the owners.",
        "request_id": "request-2",
    }
    assert document["checked"] == [proposals.ADD_CHECKED, proposals.REMOVE_CHECKED]
    assert "promotion_check" not in document
    assert "which the portal cannot read" in proposals.CURRENT_LIST and "taken out" in proposals.NEW_LIST
    # It says only what was checked: nothing about tools to remove when the change removes none, and
    # nothing about tools to add when it adds none.
    only_add = proposals.descriptor(made(change={"add": ["tool-ping"], "remove": []}), **APPROVED_BY)
    only_remove = proposals.descriptor(made(change={"add": [], "remove": ["tool-echo"]}), **APPROVED_BY)
    assert only_add["checked"] == [proposals.ADD_CHECKED] and "APPROVED record" in proposals.ADD_CHECKED
    assert only_remove["checked"] == [proposals.REMOVE_CHECKED] and "was served by" in proposals.REMOVE_CHECKED
    # Where it goes in the repository: a plain relative path, of the Workstream and the proposal's serial.
    assert document["path"] == f"changes/ws1/travel-agent/{SERIAL}.json"
    assert SAFE_PATH.fullmatch(document["path"]) and len(document["path"]) <= 240
    assert not {".", ".."} & set(document["path"].split("/"))


def test_the_descriptor_of_a_promotion_holds_the_counts_of_the_check_and_names_no_gateway():
    check = summary(gateway_check(verdict="would_deny", allow=40, deny=2, no_policy=1), acknowledged=True)
    promotion = made(kind=KIND_POLICY_MODE, change={"from": "LOG_ONLY", "to": "ENFORCE"}, check=check)
    document = proposals.descriptor(promotion, check=check, **APPROVED_BY)
    assert document["applies_to"] == {
        "context_key": "agenticai/gatewayPolicyEngineMode",
        "expected_current_value": "LOG_ONLY",
        "new_value": "ENFORCE",
    }
    assert document["promotion_check"] == {
        "verdict": "would_deny",
        "totals": {"allow": 40, "deny": 2, "no_determining_policy": 1, "mismatch_errors": 0},
        "window": {"from": "2026-01-08T11:00:00Z", "to": "2026-01-15T11:00:00Z", "days": 7},
        "check_sha256": check["check_sha256"],
        "acknowledged": True,
    }
    assert document["checked"] == [proposals.MODE_CHECKED, proposals.PROMOTION_CHECKED]
    assert "promotion_check" in proposals.PROMOTION_CHECKED
    # The hash ties the counts to the check the portal holds; the gateways themselves are not in the file.
    text = json.dumps(document)
    assert "ws1-tools" not in text and "gateway_id" not in text
    # Twin: a return to logging needs no check, and its descriptor holds none.
    back = made(kind=KIND_POLICY_MODE, change={"from": "ENFORCE", "to": "LOG_ONLY"})
    document = proposals.descriptor(back, **APPROVED_BY)
    assert "promotion_check" not in document and document["checked"] == [proposals.MODE_CHECKED]
    assert document["applies_to"]["new_value"] == "LOG_ONLY"


@pytest.mark.parametrize("kind", [KIND_POLICY_MODE, KIND_TOOL_SUBSCRIPTION])
def test_every_descriptor_says_that_it_changes_nothing_until_it_is_merged_and_the_pipeline_has_run(kind):
    change = {"from": "LOG_ONLY", "to": "ENFORCE"} if kind == KIND_POLICY_MODE else {"add": ["tool-ping"], "remove": []}
    document = proposals.descriptor(made(kind=kind, change=change), **APPROVED_BY)
    assert document["effect"] == proposals.EFFECT
    assert "It changes nothing by itself." in document["effect"]
    assert (
        "only when it is merged in the repository and the Workload pipeline of the Workstream has run"
        in (document["effect"])
    )
    where = " ".join(document["where_the_pipeline_takes_the_value"])
    assert proposals.CONTEXT_KEY[kind] in where and document["applies_to"]["context_key"] in where
    assert "bin/agentic-ai-platform.ts" in where and "pipelines/workload-pipeline-stack.ts" in where
    assert "No file of the repository sets it, so merging this file changes no run of the pipeline." in where
    assert "The person who operates the pipeline deploys the Workload pipeline stack again" in where
    assert where.endswith("when the pipeline has then run.")
    # Plain text: no dash that is not a hyphen, anywhere in the document.
    text = json.dumps(document, ensure_ascii=False)
    assert "—" not in text and "–" not in text


def test_a_descriptor_names_no_person_and_its_hash_is_of_the_document_without_the_hash():
    proposal = made(proposed_by="subject-of-dev", proposed_by_label="dev.person@example.com")
    document = proposals.descriptor(proposal, **APPROVED_BY)
    text = json.dumps(document, sort_keys=True)
    assert "subject-of-dev" not in text and "dev.person" not in text and "@" not in text
    assert set(document["proposed"]) == set(document["approved"]) == {"by_role", "at", "reason", "request_id"}
    # As whoever merges the file works it out: sorted keys, no white space, ASCII only.
    body = {key: value for key, value in document.items() if key != "sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert document["sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    # Twin: another approval of the same proposal is another document.
    other = proposals.descriptor(proposal, **{**APPROVED_BY, "approval_request_id": "request-3"})
    assert other["sha256"] != document["sha256"]
    assert proposals.descriptor(proposal, **APPROVED_BY) == document  # and the same one is the same


def test_a_descriptor_is_a_file_with_the_name_its_path_ends_in_and_its_fields_in_the_order_they_were_built():
    proposal = made(reason="Les agents de l'équipe ont besoin de l'outil.")
    document = proposals.descriptor(proposal, **APPROVED_BY)
    text = proposals.descriptor_file(document)
    # Indented by two, a final newline, nothing escaped that JSON does not ask for: the text a
    # browser writes with JSON.stringify(document, null, 2) and a newline.
    assert text.startswith('{\n  "schema_version": "agenticai.portal-change-descriptor/1.0",\n  "proposal_id": ')
    assert text.endswith(f'  "sha256": "{document["sha256"]}"\n}}\n') and "l'équipe" in text
    assert json.loads(text) == document and list(json.loads(text)) == list(document)
    assert '"remove": []' in text and "\\u" not in text
    # Its name is the last segment of the path the descriptor names, and has one form.
    name = proposals.descriptor_file_name(SERIAL)
    assert name == f"{SERIAL}.json" and document["path"].endswith(f"/{name}")
    assert re.fullmatch(rf"{proposals.SERIAL_PATTERN}\.json", name)
    # The hash is of the document and not of the file: it holds whatever the indentation.
    assert proposals.canonical_sha256(json.loads(text), without="sha256") == document["sha256"]


SOURCES = {
    "bin": BLUEPRINT / "bin" / "agentic-ai-platform.ts",
    "pipeline": BLUEPRINT / "pipelines" / "workload-pipeline-stack.ts",
    "synth": BLUEPRINT / "pipelines" / "synth-commands.ts",
    "ignore": BLUEPRINT / ".gitignore",
    "cdk": BLUEPRINT / "cdk.json",
}


def test_where_the_pipeline_takes_each_value_from_is_what_the_blueprint_does_today():
    """The sentences of every descriptor, held to the blueprint's own sources.

    When the Workload pipeline is changed to read either value from a file
    of the repository, this test fails, and the sentences (and the front
    end's) must change with it. Skipped in a copy of the API without the
    blueprint around it.
    """
    if not all(path.is_file() for path in SOURCES.values()):
        pytest.skip("the blueprint is not around this copy of the API")
    bin_source, pipeline, synth, ignore, cdk = (path.read_text(encoding="utf-8") for path in SOURCES.values())
    flat = " ".join(bin_source.split())
    # The entry point reads both values from CDK context, and the mode is OFF when it is not set.
    assert 'gatewayPolicyEngineModeContext( "agenticai/gatewayPolicyEngineMode", )' in flat
    assert 'stringArrayContext( "agenticai/gaRegistryExpectedToolIds", )' in flat
    reader = bin_source.split("function gatewayPolicyEngineModeContext(", 1)[1].split("\n}\n", 1)[0]
    assert "app.node.tryGetContext(key)" in reader and 'if (raw === undefined) return "OFF";' in reader
    assert '"OFF" && raw !== "LOG_ONLY" && raw !== "ENFORCE"' in reader
    # The pipeline stack writes both into the context of its own Synth step: one value for both stages.
    assert 'derived["agenticai/gatewayPolicyEngineMode"] = props.policyEngine.mode;' in pipeline
    assert 'derived["agenticai/gaRegistryExpectedToolIds"] = JSON.stringify(' in pipeline
    assert "`--context ${key}=${shellQuote(context[key])}`" in synth and "npx cdk synth --context stage=" in synth
    # Each tool id is written into the resolver's command.
    assert ".map((toolId) => `--expected-tool-id ${shellQuote(toolId)}`)" in pipeline
    assert "pipelines/resolve_ga_registry_context.py" in pipeline
    # And no file of the repository sets either: cdk.json, which is under version control, names
    # neither, the context file is not under version control, and nothing reads an access file.
    assert "cdk.context.json" in ignore.splitlines()
    committed = json.loads(cdk).get("context", {})
    assert committed and not set(proposals.CONTEXT_KEY.values()) & set(committed)
    for source in (bin_source, pipeline):
        assert "workstreamAccessFile" not in source and "expected-tool-ids-file" not in source
        assert "access.json" not in source
    for kind, key in proposals.CONTEXT_KEY.items():
        said = " ".join(proposals.PIPELINE_SOURCE[kind])
        assert f'"{key}"' in bin_source and key in said
        assert "No file of the repository sets it" in said and "bin/agentic-ai-platform.ts reads it" in said
    assert "pipelines/resolve_ga_registry_context.py as --expected-tool-id arguments" in " ".join(
        proposals.PIPELINE_SOURCE[KIND_TOOL_SUBSCRIPTION]
    )
    assert "OFF when it is not set" in proposals.PIPELINE_SOURCE[KIND_POLICY_MODE][0]
    # The two notes of the functions' answers say the same of the same key, and no more.
    for note in (proposal_flow.CREATED_NOTE, proposal_flow.APPROVED_NOTE):
        assert note.count("{key}") == 1 and note.count("{") == 1
        assert "from the CDK context value {key} that its stack was deployed with, not from a file" in note
        assert "only when it is merged in the repository and the Workload pipeline of the Workstream has run" in note
        for kind, key in proposals.CONTEXT_KEY.items():
            assert key in proposal_flow._note(note, kind)


# The front end offers a link to the repository host's new-file page with the path and the descriptor
# in its address, and only for an address of at most this many characters
# (``MAX_PULL_REQUEST_URL_LENGTH`` in ``web/src/onboarding/intake.ts``).
LINK_LIMIT = 6000
REPOSITORY = "https://github.com/example-organization/agent-factory-changes"
WORDS = (
    "The agents of this Workstream need the change because the review of the last quarter said so and the "
    "owners of the tools agreed in the meeting of the platform group. "
)
LONGEST_REASON = (WORDS * 4)[: proposals.REASON_MAX]
LARGE_CHECK = {
    "verdict": "would_deny",
    "totals": {"allow": 123456789, "deny": 123456, "no_determining_policy": 123456, "mismatch_errors": 123456},
    "window": {"from": "2026-11-23T11:00:00Z", "to": "2026-11-30T11:00:00Z", "days": 7},
    "check_sha256": "ab" * 32,
    "acknowledged": True,
}


def as_the_browser_encodes(value: str) -> str:
    """``encodeURIComponent``: everything but letters, digits and ``- _ . ! ~ * ' ( )`` is escaped."""
    return urllib.parse.quote(value, safe="-_.!~*'()")


def link_length(document: dict[str, Any], repository: str = REPOSITORY, branch: str = "main") -> int:
    """How long the front end's link for a descriptor is: the file is the document as indented JSON."""
    content = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    address = f"{repository}/new/{branch}?filename={as_the_browser_encodes(document['path'])}"
    return len(f"{address}&value={as_the_browser_encodes(content)}")


def approved(proposal: Made, reason: str, check: dict[str, Any] | None = None) -> dict[str, Any]:
    by = {**APPROVED_BY, "approval_reason": reason, "approval_request_id": "00000000-0000-4000-8000-000000000002"}
    return proposals.descriptor(proposal, check=check, **by)


def tools_named(count: int, length: int) -> list[str]:
    return sorted(f"tool-{number:02d}-".ljust(length, "x") for number in range(count))


def test_a_descriptor_fits_the_link_the_front_end_offers_whatever_the_two_people_wrote():
    """What the portal itself says in a descriptor leaves room for two reasons of the longest length."""
    request_id = "00000000-0000-4000-8000-000000000001"
    assert len(LONGEST_REASON) == proposals.REASON_MAX == 500
    promotion = made(
        kind=KIND_POLICY_MODE,
        change={"from": "LOG_ONLY", "to": "ENFORCE"},
        reason=LONGEST_REASON,
        request_id=request_id,
        check=LARGE_CHECK,
    )
    back = made(
        kind=KIND_POLICY_MODE,
        change={"from": "ENFORCE", "to": "LOG_ONLY"},
        reason=LONGEST_REASON,
        request_id=request_id,
    )
    few = made(change={"add": tools_named(5, 30), "remove": []}, reason=LONGEST_REASON, request_id=request_id)
    lengths = {
        "promotion": link_length(approved(promotion, LONGEST_REASON, LARGE_CHECK)),
        "back to logging": link_length(approved(back, LONGEST_REASON)),
        "five tools": link_length(approved(few, LONGEST_REASON)),
    }
    assert all(length <= LINK_LIMIT - 300 for length in lengths.values()), lengths
    # With reasons of an ordinary length, half of the address is still free.
    usual = "The owners of the tools agreed in the review of the last quarter."
    usual_promotion = made(
        kind=KIND_POLICY_MODE, change={"from": "LOG_ONLY", "to": "ENFORCE"}, reason=usual, check=LARGE_CHECK
    )
    assert link_length(approved(usual_promotion, usual, LARGE_CHECK)) <= 4500
    assert link_length(approved(made(reason=usual), usual)) <= 4000
    # Twin: a descriptor has no length of its own. One with the longest list of the longest tool ids is
    # complete and is too long for a link: the page then offers the download, and says why.
    many = made(change={"add": tools_named(proposals.MAX_TOOL_IDS, 63), "remove": []}, reason=LONGEST_REASON)
    document = approved(many, LONGEST_REASON)
    assert link_length(document) > LINK_LIMIT and document["change"]["add"] == tools_named(20, 63)
    assert document["sha256"] == proposals.canonical_sha256(document, without="sha256")


def test_the_length_the_descriptor_is_held_to_is_the_front_ends():
    """Skipped in a copy of the API without the front end beside it."""
    intake = ROOT.parent / "web" / "src" / "onboarding" / "intake.ts"
    if not intake.is_file():
        pytest.skip("the front end is not beside this copy of the API")
    source = intake.read_text(encoding="utf-8")
    assert f"export const MAX_PULL_REQUEST_URL_LENGTH = {LINK_LIMIT};" in source
    # The address is built as link_length builds it.
    assert "/new/${branch}?filename=${encodeURIComponent(path)}&value=${encodeURIComponent(content)}" in source


# --- 6. the configuration, and what the other areas were told ---------------------------------------------


def test_change_proposals_are_off_unless_the_deployment_says_true():
    assert load_settings(BASE_ENV).change_proposals is False
    assert load_settings({**BASE_ENV, "PORTAL_CHANGE_PROPOSALS": "true"}).change_proposals is True
    for off in ("", "false", "  "):
        assert load_settings({**BASE_ENV, "PORTAL_CHANGE_PROPOSALS": off}).change_proposals is False
    for wrong in ("True", "1", "yes", "on", "enabled"):
        with pytest.raises(ConfigError, match="PORTAL_CHANGE_PROPOSALS must be true or false, or not set"):
            load_settings({**BASE_ENV, "PORTAL_CHANGE_PROPOSALS": wrong})


def test_a_cell_says_whether_its_account_lets_the_proposal_functions_read_it():
    raw = json.loads(BASE_ENV["PORTAL_CELLS"])
    assert [cell.proposal_checks for cell in load_settings(BASE_ENV).cells] == [False, False]
    granted = [{**raw[0], "proposalChecks": True}, raw[1]]
    for load, more in ((load_settings, {}), (load_action_settings, {"PORTAL_ACTION_ROLE": "proposer"})):
        settings = load({**BASE_ENV, **more, "PORTAL_CELLS": json.dumps(granted)})
        assert [cell.proposal_checks for cell in settings.cells] == [True, False]
    for wrong in ("true", 1, "yes"):
        with pytest.raises(ConfigError, match="proposalChecks must be true or false"):
            load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps([{**raw[0], "proposalChecks": wrong}])})


def test_the_two_functions_are_two_parts_and_their_settings_are_the_action_functions_own():
    assert (PROPOSER_ROLE, CHANGE_APPROVER_ROLE) == ("proposer", "change-approver")
    assert {PROPOSER_ROLE, CHANGE_APPROVER_ROLE} <= set(ACTION_ROLES)
    for part in (PROPOSER_ROLE, CHANGE_APPROVER_ROLE):
        settings = load_action_settings({**BASE_ENV, "PORTAL_ACTION_ROLE": part})
        assert settings.action_role == part and settings.registry_id == BASE_ENV["PORTAL_REGISTRY_ID"]
        for name in ("PORTAL_REGISTRY_ID", "PORTAL_AUDIT_TABLE", "PORTAL_CELLS", "PORTAL_GROUP_TENANT_MAP"):
            with pytest.raises(ConfigError, match=name):
                load_action_settings({k: v for k, v in {**BASE_ENV, "PORTAL_ACTION_ROLE": part}.items() if k != name})
    for wrong in ("proposals", "change_approver", "approver-change"):
        with pytest.raises(ConfigError, match="proposer or change-approver"):
            load_action_settings({**BASE_ENV, "PORTAL_ACTION_ROLE": wrong})


def test_the_names_of_the_audit_trail_are_the_ones_release_approval_reads():
    assert proposals.EVENT_ACTION == {
        "create": "proposal_create",
        "withdraw": "proposal_withdraw",
        "approve": "proposal_approve",
        "reject": "proposal_reject",
    }
    # Release approval finds the approval of a proposal under this action, in this partition.
    assert proposals.EVENT_ACTION[APPROVE] == audit_reader.PROPOSAL_APPROVE
    assert audit_reader.proposals_key("ws1", "travel-agent") == "PROPOSALS#ws1/travel-agent"
    assert audit_reader.proposal_requests_key("ws1", "travel-agent") == "PROPOSAL-REQUESTS#ws1/travel-agent"
    # The four items of a proposal, none of which a read of a history returns.
    prefixes = (
        audit_reader.MADE_PREFIX,
        audit_reader.WITHDRAWN_PREFIX,
        audit_reader.VERDICT_PREFIX,
        audit_reader.STANDS_PREFIX,
    )
    assert prefixes == ("MADE#", "WITHDRAWN#", "VERDICT#", "STANDS#")
    for prefix in prefixes:
        key = audit_reader.state_sort_key(prefix, SERIAL)
        assert key == f"{prefix}{SERIAL}"
        assert not key.startswith((audit_reader.EVENT_PREFIX, audit_reader.OTHER_PREFIX, "ONCE#"))
        # No prefix begins another: a read under one never returns an item of another.
        assert not [other for other in prefixes if other != prefix and other.startswith(prefix.rstrip("#"))]


CONSTRUCTS = BLUEPRINT / "packages" / "agent-factory-portal" / "src"


def test_the_names_agree_with_the_stack_that_deploys_the_two_functions():
    """The parts, the entry points, the partitions and the routes, as the infrastructure package writes them.

    Skipped in a copy of the API without the blueprint around it, and where
    the infrastructure package has no change proposals.
    """
    actions, api = CONSTRUCTS / "portal-actions-construct.ts", CONSTRUCTS / "portal-api-construct.ts"
    if not actions.is_file() or not api.is_file():
        pytest.skip("the infrastructure package is not beside this copy of the API")
    source, settings = actions.read_text(encoding="utf-8"), api.read_text(encoding="utf-8")
    if "PORTAL_PROPOSER_HANDLER" not in source:
        pytest.skip("the infrastructure package has no change proposals yet")

    def constant(text: str, name: str) -> Any:
        written = re.search(rf"export const {name}(?:: [^=]+)? = (.+?);", text, re.S).group(1)
        return json.loads(re.sub(r",\s*\]", "]", written))  # a list may end with a comma there

    assert constant(source, "PORTAL_PROPOSER_ACTION_ROLE") == PROPOSER_ROLE
    assert constant(source, "PORTAL_CHANGE_APPROVER_ACTION_ROLE") == CHANGE_APPROVER_ROLE
    for name, entry in (("PORTAL_PROPOSER", "proposer_handler"), ("PORTAL_CHANGE_APPROVER", "change_approver_handler")):
        assert constant(source, f"{name}_HANDLER") == f"{entry}.handler"
        assert constant(source, f"{name}_FILE") == f"{entry}.py" and (ROOT / f"{entry}.py").is_file()
    # The partition each role may write is the one its half of the flow writes, and both read both.
    assert constant(source, "PORTAL_PROPOSER_AUDIT_KEYS") == ["PROPOSAL-REQUESTS#*"]
    assert constant(source, "PORTAL_CHANGE_APPROVER_AUDIT_KEYS") == ["PROPOSALS#*"]
    assert constant(source, "PORTAL_PROPOSAL_AUDIT_READ_KEYS") == ["PROPOSAL-REQUESTS#*", "PROPOSALS#*"]
    workstream = proposals.Workstream("ws1", "travel-agent", ())
    for action, prefix in ((CREATE, "PROPOSAL-REQUESTS#"), (WITHDRAW, "PROPOSAL-REQUESTS#"), (APPROVE, "PROPOSALS#")):
        assert proposal_flow.Target(action, workstream, KIND_POLICY_MODE).partition.startswith(prefix)
    assert proposal_flow.Target(REJECT, workstream, KIND_POLICY_MODE).partition.startswith("PROPOSALS#")
    # The routes, by the function that serves each.
    assert constant(source, "PORTAL_PROPOSER_ROUTES") == [
        "/api/v1/proposals",
        "/api/v1/proposals/{proposal_id}/withdraw",
    ]
    assert constant(source, "PORTAL_CHANGE_APPROVER_ROUTES") == [
        "/api/v1/proposals/{proposal_id}/approve",
        "/api/v1/proposals/{proposal_id}/reject",
    ]
    assert constant(source, "PORTAL_PROPOSAL_REGISTRY_ACTIONS") == [
        "agent-registry:ListRegistryRecords",
        "agent-registry:GetRegistryRecord",
    ]
    # What the read function is told, and what a cell says of the proposal checks.
    from portal_api import config

    assert constant(settings, "PORTAL_CHANGE_PROPOSALS_VARIABLE") == "PORTAL_CHANGE_PROPOSALS"
    assert "PORTAL_CHANGE_PROPOSALS" in config._CONFIG_KEYS
    assert "proposalChecks: proposalAccounts.has(c.accountId) ? true : undefined," in settings


# --- 7. the contract document ---------------------------------------------------------------------------------

CONTRACT = ROOT / "PROPOSALS_CONTRACT.md"


def said_in(path: Path) -> str:
    """A document as one line: a sentence is found whatever its line breaks are."""
    return " ".join(path.read_text(encoding="utf-8").split())


def roles_in(cell: str) -> set[str]:
    return set(re.findall(r"`([a-z]+)`", cell))


def test_the_contract_says_who_may_do_what_and_what_each_rule_refuses_with():
    text, said = CONTRACT.read_text(encoding="utf-8"), said_in(CONTRACT)
    table = [row.split("|") for row in text.splitlines() if row.startswith("|")]
    # Each row of a table by its first cell. The first row of that name stands: who may do what, and the rules.
    rows: dict[str, list[str]] = {}
    for cells in table:
        rows.setdefault(cells[1].strip(), [cell.strip() for cell in cells[2:-1]])
    # The four actions, by kind: the roles of the table are the lists the functions decide by.
    propose, approve = rows["propose"], rows["approve"]
    assert roles_in(propose[0]) == set(authorities.PROPOSE_POLICY_MODE_ROLES)
    assert roles_in(propose[1]) == set(authorities.PROPOSE_TOOL_SUBSCRIPTION_ROLES)
    assert roles_in(approve[0]) == set(authorities.DECIDE_POLICY_MODE_ROLES)
    assert roles_in(approve[1]) == set(authorities.DECIDE_TOOL_SUBSCRIPTION_ROLES)
    assert rows["withdraw"][:2] == ["the same", "the same"]
    assert rows["reject"][:2] == ["the same as approve", "the same as approve"]
    # Every rule has its row, and the row names the status the rule's refusal carries.
    refusals = {
        "PRO-01": proposals.role_refusal(CREATE, "readonly", "somebody"),
        "PRO-03": proposals.own_refusal("dev-1", "dev-1"),
        "PRO-04": proposals.tools_refusal(["tool-new"], [], [], []),
        "PRO-05": proposals.promotion_refusal(summary(gateway_check(verdict="no_traffic", allow=0)), False, CREATE),
        "PRO-06": proposals.open_refusal(KIND_POLICY_MODE, [KIND_POLICY_MODE]),
        "PRO-07": proposals.proposer_refusal("dev-2", "dev-1"),
        "PRO-08": proposals.mode_refusal(LOG_ONLY, []),
    }
    for rule, refusal in refusals.items():
        assert refusal is not None and f"({rule}-N)" in refusal.reason, rule
        assert f"{refusal.status} (`{rule}-N`)" in rows[rule][1], (rule, rows[rule][1])
    # PRO-02 answers as for what does not exist: 404, and no rule id in the answer.
    assert rows["PRO-02"][1].startswith("404") and "PRO-02-N" not in rows["PRO-02"][1]
    assert sorted(rule for rule in rows if rule.startswith("PRO-")) == [f"PRO-0{n}" for n in range(1, 9)]
    # The figures.
    assert proposals.MAX_OPEN == 10 and "has fewer than 10 proposals that wait" in said
    assert proposals.MAX_TOOL_IDS == 20 and "each list holds at most 20" in said
    assert proposals.LIST_LIMIT == 100 and "Of each Workstream the newest 100, and every older one that still" in said
    # The count of the ones that wait reads more than a list shows, and one answer of the list has a bound.
    assert proposals.COUNT_LIMIT == 1000 and "among the newest 1,000 of the Workstream" in said
    assert "A Workstream that holds more than 1,000 proposals takes no further one" in said
    assert proposals.LIST_TOTAL == 500 and "At most 500 rows in one answer" in said
    assert "`X-Portal-List-Truncated: true`" in said
    assert "among the newest 100 of the Workstream" not in said  # what PRO-06 counted before (PROP-2)
    assert (proposals.REASON_MIN, proposals.REASON_MAX) == (10, 500) and "10 to 500 characters" in said
    assert audit_reader.MAX_VIEW_EVENTS == 200 and "newest first, at most 200" in said
    assert f"`{proposals.TOOL_ID_PATTERN}`" in said
    # The words of the answers that carry no rule.
    for sentence in (
        proposal_flow.NOT_FOUND,
        proposal_flow.WORKSTREAM_NOT_FOUND,
        # The two notes, as they read for a change of the policy mode; the other key is named beside them.
        proposal_flow.CREATED_NOTE.format(key=proposals.CONTEXT_KEY[KIND_POLICY_MODE]),
        proposal_flow.APPROVED_NOTE.format(key=proposals.CONTEXT_KEY[KIND_POLICY_MODE]),
        f"both name `{proposals.CONTEXT_KEY[KIND_TOOL_SUBSCRIPTION]}` in its place",
        "Change proposals are not switched on in this deployment.",
        # The download, and what it answers for a proposal that is not approved.
        "### `GET /proposals/{proposal_id}/descriptor`",
        "This proposal has no change descriptor: only an approved proposal has one.",
        'Content-Disposition: attachment; filename="<serial>.json"',
    ):
        assert sentence in said, sentence
    # The statuses and the names of the audit trail.
    for word in (*proposals.STATUSES, *proposals.EVENT_ACTION.values()):
        assert f"`{word}`" in said, word
    for name in ("MADE#<serial>", "WITHDRAWN#<serial>", "VERDICT#<serial>", "STANDS#<serial>"):
        assert f"`{name}`" in said
    assert "`PROPOSAL-REQUESTS#<tenant>/<agent id>`" in said and "`PROPOSALS#<tenant>/<agent id>`" in said


def test_the_contract_shows_a_descriptor_as_the_code_builds_it():
    text, said = CONTRACT.read_text(encoding="utf-8"), said_in(CONTRACT)
    example = text.split("A descriptor, as the approval hands it out:", 1)[1]
    shown = json.loads(example.split("```json", 1)[1].split("```", 1)[0])
    proposal = made(
        proposal_id="ws1.travel-agent.20261130T100004Z-000000000001",
        reason="The agents of the team need this change.",
        proposed_at="2026-11-30T10:00:04.000000Z",
        request_id="00000000-0000-4000-8000-000000000005",
    )
    built = proposals.descriptor(
        proposal,
        environments=["nonprod", "prod"],
        approved_by_role="approver",
        approved_at="2026-11-30T10:00:09.000000Z",
        approval_reason="Reviewed with the owners of the Workstream.",
        approval_request_id="00000000-0000-4000-8000-000000000008",
    )
    assert shown.pop("sha256") == "<64 hexadecimal digits>" and len(built.pop("sha256")) == 64
    assert shown == built and list(shown) == list(built)
    # Every field of a descriptor, of either kind, has its row in the table of fields.
    check = summary(gateway_check(verdict="clean", allow=40))
    promotion = made(kind=KIND_POLICY_MODE, change={"from": "LOG_ONLY", "to": "ENFORCE"}, check=check)
    fields = text.split("## The change descriptor", 1)[1].split("\n- **It names no person.**", 1)[0]
    named = set(re.findall(r"`([a-z_0-9]+)`", " ".join(row.split("|")[1] for row in fields.splitlines() if "|" in row)))
    for document in (built, proposals.descriptor(promotion, check=check, **APPROVED_BY)):
        assert set(document) <= named | {"sha256"}, set(document) - named
    assert "`sha256`" in fields and proposals.DESCRIPTOR_SCHEMA in fields
    assert set(proposals.DESCRIPTOR_CHECK_FIELDS) <= set(re.findall(r"`([a-z_0-9]+)`", fields))
    # The sentences every descriptor carries are in the document word for word, for both kinds.
    assert proposals.EFFECT in said
    for kind in proposals.KINDS:
        for sentence in proposals.PIPELINE_SOURCE[kind]:
            assert sentence in said, sentence
    # And the lengths it states are the ones measured.
    request_id = "00000000-0000-4000-8000-000000000001"
    longest = {"reason": LONGEST_REASON, "request_id": request_id}
    promotion = made(kind=KIND_POLICY_MODE, change={"from": "LOG_ONLY", "to": "ENFORCE"}, check=LARGE_CHECK, **longest)
    few = made(change={"add": tools_named(5, 30), "remove": []}, **longest)
    assert f"({len(REPOSITORY)} characters)" in said and f"`{REPOSITORY}`" in said
    assert f"gives an address of {link_length(approved(promotion, LONGEST_REASON, LARGE_CHECK)):,} characters" in said
    assert f"two such reasons {link_length(approved(few, LONGEST_REASON)):,}" in said
    usual = "The owners of the tools agreed in the review of the last quarter."
    usual_promotion = made(
        kind=KIND_POLICY_MODE, change={"from": "LOG_ONLY", "to": "ENFORCE"}, reason=usual, check=LARGE_CHECK
    )
    assert abs(link_length(approved(usual_promotion, usual, LARGE_CHECK)) - 4400) < 50 and "about 4,400" in said
    assert f"of at most {LINK_LIMIT:,} characters" in said


def test_the_contract_lists_the_files_the_front_end_is_given():
    text = CONTRACT.read_text(encoding="utf-8")
    section = text.split("## Wire fixtures", 1)[1].split("\n## ", 1)[0]
    named = set(re.findall(r"`(proposals?[a-z.-]*\.json)`", section)) - {"proposal-refusal.*.json"}
    refusals = section.split("| `proposal-refusal.*.json` (", 1)[1]
    count = int(refusals.split(" files)", 1)[0])
    words = re.findall(r"`([a-z-]+)`", refusals.split("\n", 1)[0])
    named |= {f"proposal-refusal.{word}.json" for word in words}
    there = {path.name for path in (ROOT / "tests" / "fixtures" / "wire-proposals").glob("*.json")}
    assert named == there and count == len(words) == len({name for name in there if "-refusal." in name})


def test_the_contract_says_how_the_two_functions_are_deployed():
    """Held to the infrastructure package where it is beside the API. The names are held either way."""
    said = said_in(CONTRACT)
    assert "`proposer_handler.handler`" in said and "`change_approver_handler.handler`" in said
    assert f"| `{PROPOSER_ROLE}` |" in said and f"| `{CHANGE_APPROVER_ROLE}` |" in said
    for document in ("IAM_ACTIONS.md", "README.md", "ACTIONS_CONTRACT.md", "RELEASE_CONTRACT.md"):
        assert "PROPOSALS_CONTRACT.md" in (ROOT / document).read_text(encoding="utf-8"), document
    actions, api = CONSTRUCTS / "portal-actions-construct.ts", CONSTRUCTS / "portal-api-construct.ts"
    naming, stages = CONSTRUCTS / "naming.ts", BLUEPRINT / "apps" / "platform-account" / "lib"
    if not all(path.is_file() for path in (actions, api, naming)):
        pytest.skip("the infrastructure package is not beside this copy of the API")
    source = actions.read_text(encoding="utf-8")
    if "PORTAL_PROPOSER_HANDLER" not in source:
        pytest.skip("the infrastructure package has no change proposals yet")
    budget = re.search(r"export const PORTAL_PROPOSAL_ROUTE_THROTTLE: PortalRouteThrottle = ([^;]+);", source).group(1)
    if not budget.startswith("{"):
        budget = re.search(rf"export const {budget}: PortalRouteThrottle = ([^;]+);", api.read_text("utf-8")).group(1)
    rate, burst = (int(re.search(rf"{name}: ([0-9]+)", budget).group(1)) for name in ("rateLimit", "burstLimit"))
    assert f"{rate} requests per second, burst {burst}" in said
    concurrency = int(re.search(r"export const PORTAL_PROPOSAL_FUNCTION_CONCURRENCY = ([0-9]+);", source).group(1))
    assert concurrency == 2 and "each function runs at most two requests side by side" in said
    names = naming.read_text(encoding="utf-8")
    for role in ("AgenticAI-PortalProposer-", "AgenticAI-PortalChangeApprover-"):
        assert f"`{role}${{environment}}`" in names and f"`{role}<environment>`" in said
    switches = (stages / "agent-factory-portal-stages.ts").read_text(encoding="utf-8")
    for switch in ("agenticai/portalChangeProposals", "agenticai/portalProposalChecks"):
        assert f'"{switch}"' in switches and f"`{switch}=true`" in said
