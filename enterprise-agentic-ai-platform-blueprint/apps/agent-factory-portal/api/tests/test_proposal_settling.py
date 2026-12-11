# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A proposal is settled once: by one decision or by its withdrawal, never by both, whatever arrives together.

Two functions settle a proposal, each in a partition the other cannot
write, so no single write can say "first". Each claims, then looks for the
other's claim (``portal_api/proposals.State``). These tests let something
else happen at a chosen moment of a request: another request of the real
functions, or the item another request would have written.

1. A withdrawal and a decision that arrive together.
2. Two decisions that arrive together.
3. A write that the SDK sent twice, and a write whose outcome is not known.
4. A withdrawal that arrives while an approval is being checked.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from portal_api import proposals
from portal_api.actions import audit_writer
from portal_api.aws import audit as audit_reader
from tests.fakes import FakeDynamo, client_error
from tests.proposal_functions import ANN, DEV, PAT, SEC, TABLE, Functions
from tests.proposal_world import FakeReader

NOW = "2026-11-30T12:00:00.000000Z"


class Interleaved(FakeDynamo):
    """An audit table in which something else happens at a chosen moment of a request.

    ``before`` and ``after``: a sort-key prefix to what happens once, right
    before or right after the next item under that prefix is written.
    ``twice``: the prefixes whose next write goes through and is then
    answered as the second try of a write the SDK sent again is: refused by
    the condition.
    """

    def __init__(self) -> None:
        super().__init__()
        self.before: dict[str, Callable[[], Any]] = {}
        self.after: dict[str, Callable[[], Any]] = {}
        self.twice: set[str] = set()

    def put_item(self, TableName: str, Item: dict, ConditionExpression: str, **expression: Any) -> dict[str, Any]:  # noqa: N803
        prefix = Item["sk"]["S"].split("#", 1)[0] + "#"
        if prefix in self.before:
            self.before.pop(prefix)()
        answer = super().put_item(TableName, Item, ConditionExpression, **expression)
        if prefix in self.twice:
            self.twice.discard(prefix)
            raise client_error("ConditionalCheckFailedException", "PutItem")
        if prefix in self.after:
            self.after.pop(prefix)()
        return answer


def elsewhere(request: Callable[[], Any]) -> Any:
    """Make another request of the functions while one is under way: in a thread and an event loop of its own."""

    def run() -> Any:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return request()
        finally:
            loop.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(run).result()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> Functions:
    functions = Functions(monkeypatch)
    functions.dynamo = Interleaved()
    return functions


def serial_of(proposal_id: str) -> str:
    return proposals.parse_proposal_id(proposal_id).serial


def claim_withdrawal(world: Functions, proposal_id: str) -> None:
    """Write the claim a withdrawal of the proposer function would write, and nothing else of it."""
    claim = proposals.Withdrawal(
        NOW, "Taken back at that very moment.", "request-of-the-withdrawal", "dev-1", "dev-1", "developer"
    )
    key = audit_reader.state_sort_key(audit_reader.WITHDRAWN_PREFIX, serial_of(proposal_id))
    partition = audit_reader.proposal_requests_key("ws1", "travel-agent")
    assert audit_writer.put_once(world.dynamo, TABLE, partition, key, claim.fields(proposal_id))


def claim_decision(world: Functions, proposal_id: str, confirmed: bool = False) -> None:
    """Write the claim a decision of the change approver function would write, with or without its confirmation."""
    descriptor = {"proposal_id": proposal_id, "sha256": "ab" * 32}
    claim = proposals.Verdict(
        "approve",
        NOW,
        "Approved at that very moment.",
        "request-of-the-decision",
        "ann-1",
        "ann-1",
        "approver",
        descriptor,
    )
    partition = audit_reader.proposals_key("ws1", "travel-agent")
    key = audit_reader.state_sort_key(audit_reader.VERDICT_PREFIX, serial_of(proposal_id))
    assert audit_writer.put_once(world.dynamo, TABLE, partition, key, claim.fields(proposal_id, "dev-1"))
    if confirmed:
        confirm(world, proposal_id)


def confirm(world: Functions, proposal_id: str) -> None:
    key = audit_reader.state_sort_key(audit_reader.STANDS_PREFIX, serial_of(proposal_id))
    fields = proposals.stands_fields(proposal_id, NOW, "request-of-the-decision")
    assert audit_writer.put_once(world.dynamo, TABLE, audit_reader.proposals_key("ws1", "travel-agent"), key, fields)


def approved_proposers(world: Functions) -> frozenset[str]:
    """Whose proposals release approval takes for approved, in the last 30 days."""
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=30)
    return audit_reader.read_approved_proposals(world.dynamo, TABLE, "ws1", "travel-agent", since).proposers


def results(world: Functions, action: str) -> list[tuple[str, str]]:
    """The outcome and the status after of every result event of one action, oldest first."""
    found = [e for e in world.events() if e["action"] == action and e["phase"] == "result"]
    return [(e["outcome"], e.get("status_after", "")) for e in found]


# --- 1. a withdrawal and a decision that arrive together ----------------------------------------------------


def test_a_withdrawal_that_is_recorded_while_a_decision_is_being_taken_stands_and_the_decision_does_not(world):
    proposal_id = world.made(DEV)
    answers: dict[str, Any] = {}
    # The decision has read the proposal and written its intent. Then the whole withdrawal happens.
    world.dynamo.after["EVENT#"] = lambda: answers.update(
        withdrawal=elsewhere(lambda: world.withdraw(DEV, proposal_id))
    )
    code, body = world.decide("approve", ANN, proposal_id)
    assert answers["withdrawal"][0] == 200 and answers["withdrawal"][1]["status"] == "withdrawn"
    # The decision claimed after the withdrawal, saw its claim at the last look, and does not stand.
    assert code == 409 and body["action"] == "proposal_approve" and body["request_id"], body
    assert body["detail"] == (
        "the proposal was withdrawn at the same moment, so this decision does not stand and nothing was decided; "
        "read the proposal again"
    )
    assert "descriptor" not in body
    state = world.state(proposal_id)
    assert state.status == "withdrawn" and state.descriptor is None and state.decision is None
    assert len(world.items("VERDICT#")) == 1 and world.items("STANDS#") == []  # claimed, and never confirmed
    assert results(world, "proposal_approve") == [("failed", "")]
    assert results(world, "proposal_withdraw") == [("allowed", "withdrawn")]
    # Release approval takes no approval from it: its result says that it failed.
    assert approved_proposers(world) == frozenset()
    # Settled for good: nobody decides it afterwards.
    assert world.decide("approve", PAT, proposal_id)[0] == 409 and world.status(proposal_id) == "withdrawn"


def test_a_decision_that_is_recorded_while_a_withdrawal_is_being_taken_stands_and_the_withdrawal_does_not(world):
    proposal_id = world.made(DEV)
    answers: dict[str, Any] = {}
    # The withdrawal has read the proposal and written its intent. Then the whole decision happens.
    world.dynamo.after["EVENT#"] = lambda: answers.update(
        decision=elsewhere(lambda: world.decide("approve", ANN, proposal_id))
    )
    code, body = world.withdraw(DEV, proposal_id)
    assert answers["decision"][0] == 200 and answers["decision"][1]["descriptor"]["proposal_id"] == proposal_id
    assert code == 409 and body["action"] == "proposal_withdraw", body
    assert body["detail"] == (
        "the proposal was decided at the same moment, so it was not withdrawn; read the proposal again"
    )
    state = world.state(proposal_id)
    assert state.status == "approved" and state.descriptor == answers["decision"][1]["descriptor"]
    assert len(world.items("WITHDRAWN#")) == 1 and len(world.items("STANDS#")) == 1
    assert results(world, "proposal_withdraw") == [("failed", "")]
    assert results(world, "proposal_approve") == [("allowed", "approved")]
    assert approved_proposers(world) == frozenset({"dev-1"})


def test_two_claims_at_the_same_moment_leave_the_proposal_withdrawn_and_neither_request_is_told_that_it_stands(world):
    # The decision's side: a withdrawal is claimed right after the decision's own claim.
    first = world.made(DEV)
    world.dynamo.after["VERDICT#"] = lambda: claim_withdrawal(world, first)
    code, body = world.decide("approve", ANN, first)
    assert code == 409 and "withdrawn at the same moment" in body["detail"], body
    assert world.status(first) == "withdrawn" and world.items("STANDS#") == []
    assert world.state(first).descriptor is None

    # The withdrawal's side: a decision is claimed right after the withdrawal's own claim, and not confirmed yet.
    second = world.made(DEV)
    world.dynamo.after["WITHDRAWN#"] = lambda: claim_decision(world, second)
    code, body = world.withdraw(DEV, second)
    assert code == 409 and body["detail"] == (
        "a decision on this proposal was being recorded at the same moment, so the withdrawal was not confirmed; "
        "read the proposal again: its status says what became of it"
    )
    # Both claims are there and no decision was confirmed: nobody was told that a decision stands.
    state = world.state(second)
    assert state.status == "withdrawn" and state.descriptor is None and state.verdict is not None
    # Twin: had that decision made its last look before the withdrawal's claim, its confirmation
    # follows, and the proposal is what the decision says.
    confirm(world, second)
    assert world.status(second) == "approved" and world.state(second).descriptor["proposal_id"] == second

    # A decision that was confirmed before the withdrawal looked: the withdrawal is told so.
    third = world.made(DEV)
    world.dynamo.after["WITHDRAWN#"] = lambda: claim_decision(world, third, confirmed=True)
    code, body = world.withdraw(DEV, third)
    assert code == 409 and "decided at the same moment, so it was not withdrawn" in body["detail"], body
    assert world.status(third) == "approved"


def test_a_request_that_arrives_after_the_other_is_settled_is_refused_before_it_claims_anything(world):
    """The twin of the three above: one after the other, the second finds the proposal settled."""
    withdrawn = world.made(DEV)
    assert world.withdraw(DEV, withdrawn)[0] == 200
    assert world.decide("approve", ANN, withdrawn)[0] == 409 and world.items("VERDICT#") == []
    decided = world.made(DEV)
    assert world.decide("reject", ANN, decided)[0] == 200
    assert world.withdraw(DEV, decided)[0] == 409 and len(world.items("WITHDRAWN#")) == 1
    assert [world.status(each) for each in (withdrawn, decided)] == ["withdrawn", "rejected"]


# --- 2. two decisions that arrive together --------------------------------------------------------------------


def test_of_two_decisions_at_the_same_moment_the_first_claim_stands(world):
    proposal_id = world.made(DEV)
    answers: dict[str, Any] = {}
    # The approval has read the proposal and written its intent. Then a whole rejection happens.
    world.dynamo.after["EVENT#"] = lambda: answers.update(
        rejection=elsewhere(lambda: world.decide("reject", SEC, proposal_id))
    )
    code, body = world.decide("approve", ANN, proposal_id)
    assert answers["rejection"][0] == 200 and answers["rejection"][1]["status"] == "rejected"
    assert code == 409 and body["detail"] == (
        "another decision on this proposal was recorded first; nothing was decided by this request; read the "
        "proposal again"
    )
    state = world.state(proposal_id)
    assert state.status == "rejected" and state.descriptor is None and state.decision.actor_subject == "sec-1"
    (claim,) = world.items("VERDICT#")
    assert claim["decision"] == "reject" and claim["request_id"] == answers["rejection"][1]["request_id"]
    assert results(world, "proposal_approve") == [("failed", "")]
    # The approval that did not stand is no approval for release approval.
    assert approved_proposers(world) == frozenset()


# --- 3. a write that was sent twice, and a write whose outcome is not known -----------------------------------


@pytest.mark.parametrize("item", ["MADE#", "VERDICT#", "WITHDRAWN#", "STANDS#"])
def test_a_write_the_sdk_sent_twice_is_this_requests_own(world, item):
    """The first try went through and its answer was lost; the second is refused by the condition."""
    if item == "MADE#":
        world.dynamo.twice.add(item)
        code, body = world.propose(DEV)
        assert code == 201 and world.status(body["proposal_id"]) == "proposed", body
        return
    proposal_id = world.made(DEV)
    world.dynamo.twice.add(item)
    if item == "WITHDRAWN#":
        code, body = world.withdraw(DEV, proposal_id)
        assert code == 200 and world.status(proposal_id) == "withdrawn", body
    else:
        code, body = world.decide("approve", ANN, proposal_id)
        assert code == 200 and body["descriptor"] and world.status(proposal_id) == "approved", body
        assert len(world.items("STANDS#")) == 1
    assert world.dynamo.twice == set() and body["audit_complete"] is True


def test_a_decision_whose_claim_is_not_answered_is_said_to_be_not_known(world):
    proposal_id = world.made(DEV)
    world.dynamo.fail_put_numbers = {world.dynamo._puts + 2}  # the intent is written, the claim is not answered
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 502 and body["action"] == "proposal_approve" and body["request_id"], body
    assert body["detail"].startswith("It is not known whether the decision was recorded (")
    assert "the proposal's status says what was recorded" in body["detail"] and "descriptor" not in body
    # The intent stands without a result. Release approval takes it for an approval that may have been taken.
    assert world.trail("PROPOSALS#") == [("proposal_approve", "intent", "allowed")]
    assert approved_proposers(world) == frozenset({"dev-1"})
    # Twin: the claim was in fact not written, and the next decision is taken.
    assert world.status(proposal_id) == "proposed"
    assert world.decide("reject", SEC, proposal_id)[0] == 200


def test_a_decision_that_cannot_be_confirmed_is_said_so_and_the_proposal_says_what_became_of_it(world):
    # The confirmation cannot be written.
    proposal_id = world.made(DEV)
    world.dynamo.fail_put_numbers = {world.dynamo._puts + 3}
    code, body = world.decide("approve", ANN, proposal_id)
    assert code == 502 and body["detail"].startswith("The decision was recorded and could not be confirmed ("), body
    assert "its status says whether the decision stands" in body["detail"] and "descriptor" not in body
    # Its claim is there and nothing contests it: the proposal is approved, with its descriptor.
    state = world.state(proposal_id)
    assert state.status == "approved" and state.stands is False and state.descriptor["proposal_id"] == proposal_id
    assert approved_proposers(world) == frozenset({"dev-1"})
    # The last look cannot be made.
    other = world.made(DEV)

    def break_reads() -> None:
        world.dynamo.fail_query = True

    world.dynamo.after["VERDICT#"] = break_reads
    code, body = world.decide("reject", ANN, other)
    assert code == 502 and "could not be confirmed (InternalServerError)" in body["detail"], body
    world.dynamo.fail_query = False
    assert world.status(other) == "rejected" and world.items("STANDS#") == []


def test_a_withdrawal_whose_outcome_is_not_known_is_said_so(world):
    proposal_id = world.made(DEV)
    world.dynamo.fail_put_numbers = {world.dynamo._puts + 2}
    code, body = world.withdraw(DEV, proposal_id)
    assert code == 502 and body["detail"].startswith("It is not known whether the withdrawal was recorded ("), body
    assert world.status(proposal_id) == "proposed"

    def break_reads() -> None:
        world.dynamo.fail_query = True

    world.dynamo.after["WITHDRAWN#"] = break_reads
    code, body = world.withdraw(DEV, proposal_id)
    assert code == 502 and body["detail"].startswith("The withdrawal was recorded and could not be confirmed ("), body
    world.dynamo.fail_query = False
    # Its claim is there and no decision was claimed: the proposal is withdrawn.
    assert world.status(proposal_id) == "withdrawn"
    assert world.decide("approve", ANN, proposal_id)[0] == 409


# --- 4. a withdrawal that arrives while an approval is being checked ------------------------------------------


class SlowReader(FakeReader):
    """A reader whose read of the gateways takes long enough for something else to happen."""

    def __init__(self) -> None:
        super().__init__()
        self.meanwhile: Callable[[], Any] | None = None

    def gateways(self, workstream: Any, *, with_tools: bool = False) -> Any:
        found = super().gateways(workstream, with_tools=with_tools)
        if self.meanwhile is not None:
            happen, self.meanwhile = self.meanwhile, None
            happen()
        return found


def test_an_approval_reads_the_proposal_again_after_its_checks_and_before_it_writes_anything(world):
    world.reader = SlowReader()
    proposal_id = world.made(SEC, "policy_mode")
    world.reader.meanwhile = lambda: elsewhere(lambda: world.withdraw(SEC, proposal_id))
    code, body = world.decide("approve", PAT, proposal_id)
    assert code == 409 and body["detail"] == (
        "this proposal is withdrawn; only a proposal that waits for a decision can be approved"
    )
    # Nothing of a decision was written: no intent, no claim.
    assert not [e for e in world.events("PROPOSALS#") if e["phase"] == "intent"]
    assert world.items("VERDICT#") == [] and world.status(proposal_id) == "withdrawn"
    # Twin: without anything in between, the same approval is taken.
    other = world.made(SEC, "policy_mode")
    assert world.decide("approve", PAT, other)[0] == 200
