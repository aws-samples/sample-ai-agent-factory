# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What change proposals answer, as files the front end can read.

``tests/fixtures/wire-proposals/*.json`` are answers of the application
itself: the two reads of the read API for a proposal in every status, and
the answers of the proposer function and the change approver function to a
request that is taken and to one that is refused. They are checked in so
that the front end writes its fixtures from what the API sends, and not
from a description of it. They are in a folder of their own:
``tests/fixtures/wire`` is copied by a script of the front end that knows
its files by name.

A file whose name begins with ``proposals.`` or ``proposal.`` holds the body
of a read that was answered with 200. Every other file holds
``{"status": <HTTP status>, "body": <the answer's body>}``, because the
status is part of what a screen reads: ``proposal-read.`` for a read, or the
download of a descriptor, that was not answered with 200,
``proposal-created.``, ``proposal-decision.`` and ``proposal-refusal.`` for
the two functions. The download itself is not a file here: what it serves is
the ``descriptor`` of ``proposal.approved.promotion.json``, as indented JSON.

This test holds each file equal to the answer. After a deliberate change of
an answer, write them again and review the difference::

    PORTAL_WRITE_WIRE_FIXTURES=1 .venv/bin/python -m pytest tests/test_proposals_wire.py

Nothing is replaced in an answer. The seeded proposals are dated 15 January
2026, the requests of this file 30 November 2026, and every id the
functions make is numbered.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import os
import re
from pathlib import Path
from typing import Any

import pytest

from portal_api import proposals
from portal_api.actions import audit_writer, proposal_checks, proposal_flow
from portal_api.models.proposals import Proposal, ProposalCreated, ProposalDecision
from tests import read_scope_world as w
from tests.conftest import CELL_ACCOUNT, OTHER_ACCOUNT
from tests.proposal_functions import (
    ANN,
    ANN2,
    DEMOTE,
    DEV,
    DEV_TOO,
    PAT,
    PROD_ACCOUNT,
    PROMOTE,
    SEC,
    VIEW,
    Functions,
)
from tests.proposal_world import gateway_check
from tests.read_scope_world import World
from tests.test_proposals_read import PROPOSER_WS1

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wire-proposals"
ASKED = dt.datetime(2026, 11, 30, 10, 0, tzinfo=dt.UTC)
WS1 = w.PROPOSALS["ws1"]


def fix_the_clock(patch: pytest.MonkeyPatch) -> None:
    """Every time and id the functions make from here on is fixed: the answers do not change from run to run."""
    requests, events, ticks, serials = itertools.count(1), itertools.count(1), itertools.count(1), itertools.count(1)
    patch.setattr(audit_writer, "new_request_id", lambda: f"00000000-0000-4000-8000-{next(requests):012d}")
    patch.setattr(audit_writer, "new_event_id", lambda: f"eeeeeeee-0000-4000-8000-{next(events):012d}")
    patch.setattr(
        audit_writer,
        "now_stamp",
        lambda: (ASKED + dt.timedelta(seconds=next(ticks))).isoformat(timespec="microseconds").replace("+00:00", "Z"),
    )
    patch.setattr(proposal_flow, "_random_hex", lambda: f"{next(serials):012x}")
    patch.setattr(proposal_flow, "_now", lambda: ASKED)


def answers_of(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Each file's content: file name to what the application sent."""
    found: dict[str, Any] = {}

    def read(name: str, world: World, path: str, claims: dict[str, str], query: str = "") -> Any:
        status, body = world.get(path, claims, query)
        assert status == 200, (name, status, body)
        found[name] = body
        return body

    def answered(name: str, status: int, answer: tuple[int, Any]) -> Any:
        assert answer[0] == status, (name, answer)
        found[name] = {"status": answer[0], "body": answer[1]}
        return answer[1]

    # --- the reads, on the fleet's seeded proposals: one of each status -------------------------------
    fleet = World(monkeypatch)
    read("proposals.list.json", fleet, "/proposals", w.DEV1)
    read("proposals.list.none.json", fleet, "/proposals", w.READER0)
    read("proposal.waiting.json", fleet, f"/proposals/{WS1['waiting']}", w.APPROVER1)
    read("proposal.waiting.proposer.json", fleet, f"/proposals/{WS1['waiting']}", PROPOSER_WS1)
    read("proposal.approved.promotion.json", fleet, f"/proposals/{WS1['approved']}", w.DEV1)
    read("proposal.rejected.json", fleet, f"/proposals/{WS1['rejected']}", w.DEV1)
    read("proposal.withdrawn.json", fleet, f"/proposals/{WS1['withdrawn']}", w.DEV1)
    answered("proposal-read.not-found.json", 404, fleet.get(f"/proposals/{w.PROPOSALS['ws2']['waiting']}", w.DEV1))
    answered("proposal-read.not-active.json", 404, World(monkeypatch, proposals=False).get("/proposals", w.DEV1))
    # The download of the descriptor, for a proposal the caller reads that is not approved.
    answered("proposal-read.no-descriptor.json", 404, fleet.get(f"/proposals/{WS1['waiting']}/descriptor", w.DEV1))

    # --- the two functions --------------------------------------------------------------------------------
    fix_the_clock(monkeypatch)
    world = Functions(monkeypatch)
    answered("proposal-refusal.role.json", 403, world.propose(VIEW))
    answered("proposal-refusal.role-of-the-kind.json", 403, world.propose(DEV, "policy_mode"))
    answered("proposal-refusal.workstream-not-found.json", 404, world.propose(DEV, agent="no-such-agent"))
    answered("proposal-refusal.validation.json", 422, world.propose(DEV, reason="too short"))
    refused = world.propose(DEV, change={"add": ["tool-new"], "remove": []})
    answered("proposal-refusal.tool-not-approved.json", 403, refused)

    # A tool subscription: asked for, refused to its proposer, approved by a second person.
    created = answered("proposal-created.tools.json", 201, world.propose(DEV))
    tools = created["proposal_id"]
    answered("proposal-refusal.not-the-proposer.json", 403, world.withdraw(DEV_TOO, tools))
    answered("proposal-refusal.not-found.json", 404, world.decide("approve", ANN2, tools))
    answered("proposal-decision.approved.json", 200, world.decide("approve", ANN, tools))
    answered("proposal-refusal.settled.json", 409, world.decide("reject", SEC, tools))
    rejected = world.made(DEV)
    answered("proposal-decision.rejected.json", 200, world.decide("reject", ANN, rejected))
    withdrawn = world.made(DEV)
    answered("proposal-decision.withdrawn.json", 200, world.withdraw(DEV, withdrawn))

    # A promotion: the check, the acknowledgement, and the person who made it.
    world.reader.checks = [gateway_check(verdict="no_traffic", allow=0)]
    answered("proposal-refusal.no-traffic.json", 403, world.propose(SEC, "policy_mode", PROMOTE))
    world.reader.checks = [gateway_check(verdict="would_deny", allow=40, deny=2, no_policy=1)]
    answered("proposal-refusal.would-deny.json", 403, world.propose(SEC, "policy_mode", PROMOTE))
    created = answered(
        "proposal-created.promotion.json", 201, world.propose(PAT, "policy_mode", PROMOTE, acknowledge_denies=True)
    )
    promotion = created["proposal_id"]
    answered("proposal-refusal.own-proposal.json", 403, world.decide("approve", PAT, promotion))
    answered("proposal-refusal.mode-already-proposed.json", 403, world.propose(SEC, "policy_mode", PROMOTE))
    answered("proposal-decision.approved.promotion.json", 200, world.decide("approve", SEC, promotion))
    answered("proposal-refusal.mode-differs.json", 409, world.propose(SEC, "policy_mode", DEMOTE))

    # What cannot be checked, and what cannot be recorded.
    world.reader.not_granted = ["prod"]
    answered("proposal-refusal.not-granted.json", 409, world.propose(SEC, "policy_mode", PROMOTE))
    world.reader.not_granted = None
    world.reader.fail = proposal_checks.ReadFailed("The Tool Gateways of the Workstream could not be read", "Throttled")
    answered("proposal-refusal.read-failed.json", 502, world.propose(SEC, "policy_mode", PROMOTE))
    world.reader.fail = None
    for _ in range(proposals.MAX_OPEN):
        world.made(DEV)
    answered("proposal-refusal.too-many.json", 403, world.propose(DEV))
    world.dynamo.fail_query = True
    answered("proposal-refusal.trail-not-read.json", 503, world.propose(DEV, agent="quiet-agent"))
    return found


def rendered(answer: Any) -> str:
    return json.dumps(answer, indent=2) + "\n"


def rule_id(said: str) -> str | None:
    """The id of the rule a sentence names, for example PRO-03-N, or ``None``."""
    found = re.search(r"\bPRO-[0-9]{2}-[A-Z]\b", said)
    return found.group(0) if found else None


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    return answers_of(monkeypatch)


def test_each_file_is_what_the_application_answers(answers):
    if os.environ.get("PORTAL_WRITE_WIRE_FIXTURES") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, answer in answers.items():
            (FIXTURES / name).write_text(rendered(answer), encoding="utf-8")
    assert sorted(path.name for path in FIXTURES.glob("*.json")) == sorted(answers)
    for name, answer in answers.items():
        assert (FIXTURES / name).read_text(encoding="utf-8") == rendered(answer), (
            f"{name} is not what the API answers now. If the change is meant, write the files again "
            "(see the top of this file) and tell the front end."
        )


def test_the_files_show_the_states_a_screen_has_to_draw(answers):
    reads = {name: body for name, body in answers.items() if name.startswith(("proposals.", "proposal."))}
    functions = {name: answer for name, answer in answers.items() if name not in reads}
    created = {name: a for name, a in functions.items() if name.startswith("proposal-created.")}
    decisions = {name: a for name, a in functions.items() if name.startswith("proposal-decision.")}
    refusals = {name: a for name, a in functions.items() if name.startswith("proposal-refusal.")}
    not_read = {name: a for name, a in functions.items() if name.startswith("proposal-read.")}
    assert (len(reads), len(created), len(decisions), len(refusals), len(not_read)) == (7, 2, 4, 17, 3)
    # Every proposal of a read has every field of its model, null where there is nothing.
    single = {name: body for name, body in reads.items() if name.startswith("proposal.")}
    for body in [*single.values(), *reads["proposals.list.json"]]:
        assert set(body) == set(Proposal.model_fields)
    assert reads["proposals.list.none.json"] == []
    # Every status is in a file, in the list and on a page of its own.
    assert sorted(p["status"] for p in reads["proposals.list.json"]) == sorted(proposals.STATUSES)
    assert {body["status"] for body in single.values()} == set(proposals.STATUSES)
    assert {body["kind"] for body in single.values()} == set(proposals.KINDS)
    # A row of the list carries no history, and the page of a proposal does.
    assert {p["events"] for p in reads["proposals.list.json"]} == {None}
    assert all(body["events"] for body in single.values())
    # The proposer is told so, and a second person is not.
    assert reads["proposal.waiting.proposer.json"]["proposed_by_me"] is True
    assert reads["proposal.waiting.json"]["proposed_by_me"] is False
    # A descriptor exists for an approved proposal and for no other.
    for name, body in single.items():
        assert (body["descriptor"] is not None) is (body["status"] == "approved"), name
        assert (body["decided_at"] is not None) is (body["status"] in ("approved", "rejected")), name
        assert (body["withdrawn_at"] is not None) is (body["status"] == "withdrawn"), name
    promotion = reads["proposal.approved.promotion.json"]
    assert promotion["check"]["acknowledged"] is True and promotion["check"]["verdict"] == "would_deny"
    assert promotion["decision_check"]["check_sha256"] == promotion["descriptor"]["promotion_check"]["check_sha256"]

    # A request that was taken has every field of its model.
    for name, answer in created.items():
        assert answer["status"] == 201 and set(answer["body"]) == set(ProposalCreated.model_fields), name
        assert answer["body"]["status"] == "proposed"
        # It says what a proposal is, and where the pipeline takes this kind of value from today.
        note, key = answer["body"]["note"], proposals.CONTEXT_KEY[answer["body"]["kind"]]
        assert "Nothing that is deployed was changed" in note and "only when it is merged" in note and key in note
    for name, answer in decisions.items():
        assert answer["status"] == 200 and set(answer["body"]) == set(ProposalDecision.model_fields), name
    said = {name.removeprefix("proposal-decision.").removesuffix(".json"): a["body"] for name, a in decisions.items()}
    assert {name: body["status"] for name, body in said.items()} == {
        "approved": "approved",
        "approved.promotion": "approved",
        "rejected": "rejected",
        "withdrawn": "withdrawn",
    }
    # An approval hands out the descriptor and says what it does not do. Nothing else does.
    for name, body in said.items():
        approved = body["status"] == "approved"
        assert (body["descriptor"] is not None) is approved and (body["note"] is not None) is approved, name
    for body in (said["approved"], said["approved.promotion"]):
        descriptor = body["descriptor"]
        assert descriptor["sha256"] == proposals.canonical_sha256(descriptor, without="sha256")
        assert descriptor["approved"]["request_id"] == body["request_id"]
        assert "It changes nothing by itself." in descriptor["effect"]
        assert "only when it is merged" in body["note"] and "has run with the new value" in body["note"]
        # The note names the context key the descriptor names, for the kind that was approved.
        assert descriptor["applies_to"]["context_key"] in body["note"]
        assert descriptor["applies_to"]["context_key"] == proposals.CONTEXT_KEY[descriptor["kind"]]
    assert said["approved.promotion"]["descriptor"]["promotion_check"]["acknowledged"] is True

    # Every refusal: its status, and its rule where a rule refused.
    statuses = {
        name.removeprefix("proposal-refusal.").removesuffix(".json"): a["status"] for name, a in refusals.items()
    }
    assert statuses == {
        "role": 403,
        "role-of-the-kind": 403,
        "workstream-not-found": 404,
        "validation": 422,
        "tool-not-approved": 403,
        "not-the-proposer": 403,
        "not-found": 404,
        "settled": 409,
        "no-traffic": 403,
        "would-deny": 403,
        "own-proposal": 403,
        "mode-already-proposed": 403,
        "mode-differs": 409,
        "not-granted": 409,
        "read-failed": 502,
        "too-many": 403,
        "trail-not-read": 503,
    }
    rules = {
        name.removeprefix("proposal-refusal.").removesuffix(".json"): rule_id(str(answer["body"]["detail"]))
        for name, answer in refusals.items()
    }
    assert {name: rule for name, rule in rules.items() if rule} == {
        "role": "PRO-01-N",
        "role-of-the-kind": "PRO-01-N",
        "own-proposal": "PRO-03-N",
        "tool-not-approved": "PRO-04-N",
        "no-traffic": "PRO-05-N",
        "would-deny": "PRO-05-N",
        "too-many": "PRO-06-N",
        "mode-already-proposed": "PRO-06-N",
        "not-the-proposer": "PRO-07-N",
        "mode-differs": "PRO-08-N",
        "not-granted": "PRO-08-N",
    }
    # What does not exist, and what is of another tenant, is answered with nothing but "not found".
    assert refusals["proposal-refusal.not-found.json"]["body"] == {"detail": "Proposal not found"}
    assert refusals["proposal-refusal.workstream-not-found.json"]["body"] == {"detail": "Workstream not found"}
    assert not_read["proposal-read.not-found.json"] == {"status": 404, "body": {"detail": "Proposal not found"}}
    assert not_read["proposal-read.not-active.json"]["body"] == {
        "detail": "Change proposals are not switched on in this deployment."
    }
    # A proposal that is not approved has no file to download, and the answer says so in its own words.
    assert not_read["proposal-read.no-descriptor.json"] == {
        "status": 404,
        "body": {"detail": "This proposal has no change descriptor: only an approved proposal has one."},
    }
    # Every other refusal of a request that was understood names the action and a request id.
    for name, answer in refusals.items():
        if answer["status"] in (403, 409, 502):
            assert set(answer["body"]) == {"detail", "action", "request_id"}, name
    assert isinstance(refusals["proposal-refusal.validation.json"]["body"]["detail"], list)


def test_no_file_holds_an_account_id_a_made_up_time_or_a_dash_that_is_not_a_hyphen(answers):
    text = "\n".join(rendered(answer) for answer in answers.values())
    # No account id: every run of twelve digits is the number at the end of an id this test fixed.
    numbered = re.sub(r"-4000-8000-[0-9]{12}|Z-[0-9a-f]{12}", "", text)
    assert not re.search(r"[0-9]{12}", numbered)
    for account in (w.PLACE_ONE, w.PLACE_TWO, w.PLATFORM_ACCOUNT, CELL_ACCOUNT, OTHER_ACCOUNT, PROD_ACCOUNT):
        assert account not in text
    assert "—" not in text and "–" not in text
    # Every id in the files is one the seed or this test fixed.
    for found in set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)):
        assert found.startswith(("00000000-0000-4000-8000-", "eeeeeeee-0000-4000-8000-")), found
    for found in set(re.findall(rf"[a-z0-9-]+\.[a-z0-9-]+\.{proposals.SERIAL_PATTERN}", text)):
        assert found.startswith(("ws1.alpha-agent.20260115T10", "ws1.travel-agent.20261130T10")), found
    # A descriptor names no person: the labels of the people are on the proposal, never in its file.
    for name, answer in answers.items():
        for holder in answer if isinstance(answer, list) else [answer, answer.get("body") or {}]:
            descriptor = holder.get("descriptor") if isinstance(holder, dict) else None
            if descriptor:
                assert "@" not in json.dumps(descriptor), name
