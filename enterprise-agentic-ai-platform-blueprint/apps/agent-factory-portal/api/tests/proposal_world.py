# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Change proposals for the tests: what the two functions read, and proposals made by the functions themselves.

``FakeReader`` stands in for what the proposal functions read to check a
change (``portal_api/actions/proposal_checks.py``): a test sets what the
Platform Registry and the Workstream's Tool Gateways say.

``seed`` gives a Workstream four proposals, one in each status, by running
the real proposer and change approver code over a table fake: what the read
API then serves is what the functions store. Every time and id of the seed
is fixed, so two fleets built in one run hold the same proposals and their
answers can be compared, and the proposals' ids are known before any fleet
is built. The seed is dated in January 2026: release approval looks back 30
days for approved proposals, and must not find these.
"""

from __future__ import annotations

import datetime as dt
import itertools
from typing import Any

import pytest

from portal_api import proposals
from portal_api.actions import audit_writer, proposal_checks, proposal_flow
from portal_api.actions.proposal_flow import ProposalService
from portal_api.config import load_action_settings
from portal_api.identity.provider import Principal
from portal_api.models.proposals import PolicyModeInput, ProposalReasonInput, ToolSubscriptionInput

# The four proposals of a seeded Workstream, by what became of them: the minute each was made, and its serial.
SEEDED = {
    "waiting": ("2026-01-15T10:01:00", "20260115T100100Z-0000000000a1"),
    "approved": ("2026-01-15T10:02:00", "20260115T100200Z-0000000000a2"),
    "rejected": ("2026-01-15T10:03:00", "20260115T100300Z-0000000000a3"),
    "withdrawn": ("2026-01-15T10:04:00", "20260115T100400Z-0000000000a4"),
}
# A window of seven days that ends on the seed's day, as the promotion check makes one.
WINDOW = {"from": "2026-01-08T11:00:00Z", "to": "2026-01-15T11:00:00Z", "days": 7}


def seeded_id(tenant: str, agent: str, which: str) -> str:
    """The id of one of a seeded Workstream's proposals."""
    return proposals.proposal_id(tenant, agent, SEEDED[which][1])


def person(subject: str, group: str, role: str, label: str | None = None) -> Principal:
    """A caller as the functions know one: a subject, the groups, the role, and what is recorded beside the subject."""
    return Principal(subject, None, None, (group,), role, recorded_as=label)


def gateway_check(
    name: str = "ws1-tools",
    environment: str | None = "nonprod",
    verdict: str = "clean",
    allow: int = 12,
    deny: int = 0,
    no_policy: int = 0,
) -> dict[str, Any]:
    """The promotion check of one gateway, as ``Reader.promotion_checks`` hands it to the rules."""
    read = verdict != "not_readable"
    totals = {"allow": allow, "deny": deny, "no_determining_policy": no_policy, "mismatch_errors": 0}
    return {
        "gateway_id": f"{name}-0000000000",
        "gateway_name": name,
        "environment": environment,
        "verdict": verdict,
        "totals": totals if read else None,
        "window": dict(WINDOW),
        "check_sha256": ("c0" * 32) if read else None,
        "warnings": [] if read else ["The decision metrics could not be read (AccessDenied)."],
    }


class FakeReader:
    """What the proposal functions read to check a change, as a test sets it. Every read is recorded."""

    def __init__(self) -> None:
        self.approved = frozenset({"tool-echo", "tool-hidden"})
        self.served = frozenset({"tool-echo"})
        # The Tool Gateways of the Workstream: name, environment and policy mode of each.
        self.found = [proposals.GatewayMode("ws1-tools", "nonprod", "log_only")]
        self.checks = [gateway_check()]
        self.not_granted: list[str] | None = None  # the environments whose cell lets the functions read nothing
        self.fail: proposal_checks.ReadFailed | None = None
        self.calls: list[str] = []

    def _enter(self, name: str) -> None:
        self.calls.append(name)
        if self.fail is not None:
            raise self.fail

    def approved_tool_ids(self) -> frozenset[str]:
        self._enter("approved_tool_ids")
        return self.approved

    def gateways(self, workstream: Any, *, with_tools: bool = False) -> list[proposals.GatewayMode]:
        if self.not_granted:
            raise proposal_checks.NotGranted(self.not_granted)
        self._enter("gateways:tools" if with_tools else "gateways")
        return list(self.found)

    def modes(self, gateways: list[proposals.GatewayMode]) -> list[proposals.GatewayMode]:
        return gateways

    def served_tool_ids(self, gateways: list[Any]) -> frozenset[str]:
        return self.served

    def promotion_checks(self, gateways: list[Any], now: dt.datetime) -> list[dict[str, Any]]:
        self._enter("promotion_checks")
        return [dict(check) for check in self.checks]


class Clock:
    """The functions' clock and ids for a seed: each time is a microsecond after the one before."""

    def __init__(self, patch: pytest.MonkeyPatch, tenant: str) -> None:
        self.at = dt.datetime(2026, 1, 15, 10, 0, tzinfo=dt.UTC)
        self.random = "0" * 12
        events, requests = itertools.count(1), itertools.count(1)
        patch.setattr(audit_writer, "now_stamp", self.now)
        patch.setattr(audit_writer, "new_event_id", lambda: f"seeded-event-{tenant}-{next(events):04d}")
        patch.setattr(audit_writer, "new_request_id", lambda: f"seeded-request-{tenant}-{next(requests):04d}")
        patch.setattr(proposal_flow, "_random_hex", lambda: self.random)
        patch.setattr(proposal_flow, "_now", lambda: self.at)

    def now(self) -> str:
        self.at += dt.timedelta(microseconds=1)
        return self.at.isoformat(timespec="microseconds").replace("+00:00", "Z")

    def making(self, which: str) -> None:
        """Set the clock to the minute a seeded proposal is made in, and its serial's random part."""
        minute, serial = SEEDED[which]
        self.at = dt.datetime.fromisoformat(minute).replace(tzinfo=dt.UTC)
        self.random = serial.rsplit("-", 1)[1]


def seed(monkeypatch: pytest.MonkeyPatch, env: dict[str, str], dynamo: Any, tenant: str, agent: str) -> dict[str, str]:
    """Four proposals for one Workstream, made and settled by the functions' own code. Returns their ids.

    ``waiting``: a tool subscription asked for, which its proposer then tried
    to approve (refused, and on record once). ``approved``: a promotion to
    ``ENFORCE`` whose check counted denials, acknowledged, approved by a
    second person, with its descriptor. ``rejected``: a tool to drop.
    ``withdrawn``: a return to ``LOG_ONLY``, taken back by its proposer. The
    people are of the platform role, which may propose and decide both
    kinds for every tenant.
    """
    proposer = person(f"proposer-of-{tenant}", "admins", "platform", f"proposer-of-{tenant}@example.com")
    decider = person(f"decider-of-{tenant}", "admins", "platform", f"decider-of-{tenant}@example.com")
    reader = FakeReader()
    reader.found = [proposals.GatewayMode(f"{tenant}-tools", "nonprod", "log_only")]
    reader.checks = [gateway_check(f"{tenant}-tools", verdict="would_deny", allow=40, deny=2, no_policy=1)]

    def function(part: str, who: Principal) -> ProposalService:
        settings = load_action_settings({**env, "PORTAL_ACTION_ROLE": part})
        return ProposalService(settings, dynamo, who, reader)

    def tools(add: list[str], remove: list[str], why: str) -> ToolSubscriptionInput:
        change = {"add": add, "remove": remove}
        return ToolSubscriptionInput(
            tenant_id=tenant, agent_id=agent, kind="tool_subscription", change=change, reason=why
        )

    def mode(start: str, to: str, why: str, acknowledge: bool = False) -> PolicyModeInput:
        return PolicyModeInput(
            tenant_id=tenant,
            agent_id=agent,
            kind="policy_mode",
            change={"from": start, "to": to},
            reason=why,
            acknowledge_denies=acknowledge,
        )

    def reason(text: str) -> ProposalReasonInput:
        return ProposalReasonInput(reason=text)

    ids: dict[str, str] = {}
    with monkeypatch.context() as patch:
        clock = Clock(patch, tenant)
        clock.making("waiting")
        asked = tools(["tool-hidden"], [], f"The agents of {tenant} need the second tool.")
        ids["waiting"] = function("proposer", proposer).create(asked).proposal_id
        with pytest.raises(Exception, match="PRO-03-N"):
            function("change-approver", proposer).decide("approve", ids["waiting"], reason("Approving my own."))

        clock.making("approved")
        promoted = mode("LOG_ONLY", "ENFORCE", f"Enforce the policies of {tenant} after the trial.", True)
        ids["approved"] = function("proposer", proposer).create(promoted).proposal_id
        function("change-approver", decider).decide(
            "approve", ids["approved"], reason(f"The denials of {tenant} are the test calls.")
        )

        clock.making("rejected")
        dropped = tools([], ["tool-echo"], f"The agents of {tenant} no longer call the first tool.")
        ids["rejected"] = function("proposer", proposer).create(dropped).proposal_id
        function("change-approver", decider).decide(
            "reject", ids["rejected"], reason(f"An agent of {tenant} still calls it.")
        )

        clock.making("withdrawn")
        reader.found = [proposals.GatewayMode(f"{tenant}-tools", "nonprod", "enforce")]
        back = mode("ENFORCE", "LOG_ONLY", f"Return {tenant} to logging while the policies are reworked.")
        ids["withdrawn"] = function("proposer", proposer).create(back).proposal_id
        function("proposer", proposer).withdraw(ids["withdrawn"], reason(f"The policies of {tenant} were fixed."))
    assert ids == {which: seeded_id(tenant, agent, which) for which in SEEDED}
    return ids
