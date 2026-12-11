# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What release approval answers, as files the front end can read.

``tests/fixtures/wire-release/*.json`` are answers of the application itself:
``GET /agents/{id}/evals/runs`` of the read API in every state a screen has
to draw, and the answers of the release approval function to a decision,
taken and refused. They are checked in so that the front end writes its
fixtures from what the API sends, and not from a description of it. They are
in a folder of their own: ``tests/fixtures/wire`` is copied by a script of
the front end that knows its files by name.

A file of the read API holds the answer's body. A file of the function
holds ``{"status": <HTTP status>, "body": <the answer's body>}``, because the
status is part of what a screen reads.

This test holds each file equal to the answer. After a deliberate change of
an answer, write them again and review the difference::

    PORTAL_WRITE_WIRE_FIXTURES=1 .venv/bin/python -m pytest tests/test_release_wire.py

Nothing is replaced in an answer. The pipelines' own times are the stand-in's
(30 November 2026), the proposal and the earlier decision are dated the day
before, the moment the answers are asked for is fixed, and the ids the
function makes are numbered. No file holds the token of an approval: the
stand-in makes a new one in every run, and the files do not change.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

import pytest

from portal_api import release
from portal_api import service as service_module
from portal_api.actions import audit_writer, release_flow
from portal_api.mappers import release as release_mapper
from portal_api.models.release import ReleaseApproval, ReleaseDecisionResult
from portal_api.models.wire import EvalRuns
from tests import read_scope_world as w
from tests.fakes import client_error
from tests.read_scope_world import World
from tests.release_fakes import ASSETS_HOLD, CANARY_START, HAND_OFF, other_approvals
from tests.test_release_read import (
    ALPHA,
    APPROVER_TOO,
    BETA,
    PIPELINE_WS1,
    PIPELINE_WS2,
    PROPOSER,
    Decider,
    answer_directly,
    reconfigure,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wire-release"
ASKED = dt.datetime(2026, 11, 30, 10, 0, tzinfo=dt.UTC)
SEEDED = "2026-11-29T10:00:00.000000Z"
READ_AT = "2026-11-30T09:59:00.000000Z"
OMEGA = f"/agents/{w.REC_OMEGA}/evals/runs"
# An account of neither tenant's cells: where the pipelines of this file deploy what is not production.
ELSEWHERE = "555555555555"
# The execution this file starts in a pipeline it puts in the place of the fleet's own.
STARTED = "cccccccc-3333-4333-8333-ccccccccccc3"
# The review of the production Tool Gateway's change set, which follows the production approval in the
# pipeline of a generated agent.
GATEWAY_REVIEW = "AgenticAI-ws1-alpha-agent-prod-ToolGateway.ProdToolGatewayPlanReview"


class Fleet:
    """Builds the fleet with release approval on, and every clock and id of an answer fixed."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(w, "RELEASE_SEEDED_AT", SEEDED)
        monkeypatch.setattr(service_module, "_now", lambda: ASKED)
        monkeypatch.setattr(service_module, "now_precise", lambda: READ_AT)
        monkeypatch.setattr(release_flow, "_now", lambda: ASKED)

    def __call__(self, **options: Any) -> tuple[World, Decider]:
        requests, events, ticks = itertools.count(1), itertools.count(1), itertools.count(1)
        patch = self.monkeypatch.setattr
        patch(audit_writer, "new_request_id", lambda: f"00000000-0000-4000-8000-{next(requests):012d}")
        patch(audit_writer, "new_event_id", lambda: f"eeeeeeee-0000-4000-8000-{next(events):012d}")
        patch(
            audit_writer,
            "now_stamp",
            lambda: (
                (ASKED + dt.timedelta(seconds=next(ticks))).isoformat(timespec="microseconds").replace("+00:00", "Z")
            ),
        )
        # No cell grants the posture reads here: what an agent's risk says then does not move with the day.
        world = World(self.monkeypatch, release=True, granted=(), **options)
        return world, Decider(world, self.monkeypatch)


@pytest.fixture
def fleet(monkeypatch: pytest.MonkeyPatch) -> Fleet:
    return Fleet(monkeypatch)


def _gate(world: World, status: str) -> None:
    runs = world.pipelines.pipelines[PIPELINE_WS1].runs
    next(run for run in reversed(runs) if run.action == "EvaluationGate").status = status


def _no_gate(world: World) -> None:
    """The blueprint's Workload pipeline of a Workstream with a Tool Gateway, which has no evaluation gate.

    For ws1, whose one configured cell is its nonproduction cell: the
    portal does not know which account is production, and says nothing of
    what the roles stage deployed there.
    """
    world.pipelines.add_blueprint(
        PIPELINE_WS1, "ws1", "alpha-agent", gateway=True, nonprod_account=w.PLACE_ONE, prod_account=ELSEWHERE
    )
    world.pipelines.start(PIPELINE_WS1, "cccccccc-3333-4333-8333-ccccccccccc3")


def _tool_gateway(world: World) -> None:
    """The same pipeline for ws2, whose configured cell is its production cell: the roles stage is named."""
    world.pipelines.add_blueprint(
        PIPELINE_WS2, "ws2", "beta-agent", gateway=True, nonprod_account=ELSEWHERE, prod_account=w.PLACE_TWO
    )
    world.pipelines.start(PIPELINE_WS2, "ffffffff-5555-4555-8555-fffffffffff5")


def _generated(world: World) -> tuple[tuple[str, str], ...]:
    """The blueprint's Workload pipeline of a generated agent, for ws1.

    It has an evaluation gate, and beside its production approval five
    manual approvals the portal does not decide. Returns those five as
    (stage, action), in the pipeline's order.
    """
    pipeline = world.pipelines.add_blueprint(
        PIPELINE_WS1,
        "ws1",
        "alpha-agent",
        gateway=True,
        evaluation=True,
        nonprod_account=w.PLACE_ONE,
        prod_account=ELSEWHERE,
    )
    return other_approvals(pipeline.stages)


def answers_of(fleet: Fleet) -> dict[str, Any]:
    """Each file's content: file name to what the application sent."""
    found: dict[str, Any] = {}

    def read(name: str, world: World, path: str, claims: dict[str, str]) -> dict[str, Any]:
        status, body = world.get(path, claims)
        assert status == 200, (name, status, body)
        found[name] = body
        return body

    def decide(name: str, status: int, answer: tuple[int, Any]) -> Any:
        assert answer[0] == status, (name, answer)
        found[name] = {"status": answer[0], "body": answer[1]}
        return answer[1]

    # --- the approval waits: what each kind of caller is shown, and what each decision answers ---
    world, function = fleet()
    shown = read("evals-runs.waiting.approver.json", world, ALPHA, w.APPROVER1)
    read("evals-runs.waiting.developer.json", world, ALPHA, w.DEV1)
    read("evals-runs.waiting.other-tenant.json", world, BETA, w.SECURITY)
    proposer = read("evals-runs.waiting.proposer.json", world, ALPHA, PROPOSER)
    decide("release-refusal.role.json", 403, function.decide("approve", w.DEV1, shown))
    # The security person of this fleet decides for ws1 and does not hold ws2.
    theirs = world.get(BETA, w.SECURITY)[1]
    decide("release-refusal.not-found.json", 404, function.decide("approve", w.SECURITY, theirs))
    decide("release-refusal.proposer.json", 403, function.decide("approve", PROPOSER, proposer))
    stale = "dddddddd-4444-4444-8444-ddddddddddd4"
    decide(
        "release-refusal.another-execution.json",
        409,
        function.decide("approve", w.APPROVER1, shown, execution_id=stale),
    )
    decide("release-refusal.validation.json", 422, function.decide("approve", w.APPROVER1, shown, reason="ok"))
    decide("release-decision.approved.json", 200, function.decide("approve", w.APPROVER1, shown))
    read("evals-runs.decided.json", world, ALPHA, w.APPROVER1)
    decide("release-refusal.nothing-waits.json", 409, function.decide("approve", APPROVER_TOO, shown))

    world, function = fleet()
    shown = world.get(ALPHA, w.APPROVER1)[1]
    decide("release-decision.rejected.json", 200, function.decide("reject", w.APPROVER1, shown))

    # --- the evaluation gate ---
    world, function = fleet()
    _gate(world, "Failed")
    shown = read("evals-runs.waiting.gate-failed.json", world, ALPHA, w.APPROVER1)
    decide("release-refusal.gate-failed.json", 403, function.decide("approve", w.APPROVER1, shown))

    world, function = fleet()
    _no_gate(world)
    shown = read("evals-runs.waiting.no-gate.json", world, ALPHA, w.APPROVER1)
    decide("release-refusal.not-attested.json", 403, function.decide("approve", w.APPROVER1, shown))
    decide(
        "release-decision.attested.json",
        200,
        function.decide("approve", w.APPROVER1, shown, evidence_attested=True),
    )

    world, _ = fleet()
    world.pipelines.fail["list_action_executions"] = client_error("ThrottlingException")
    read("evals-runs.waiting.gate-not-read.json", world, ALPHA, w.APPROVER1)

    # --- a pipeline that takes its production approval only with a release receipt ---
    world, function = fleet()
    world.pipelines.with_managed_canary(PIPELINE_WS1)
    shown = read("evals-runs.waiting.receipt.json", world, ALPHA, w.APPROVER1)
    decide("release-refusal.receipt.json", 403, function.decide("approve", w.APPROVER1, shown))

    world, function = fleet()
    world.pipelines.fail["get_pipeline"] = client_error("AccessDeniedException")
    shown = read("evals-runs.waiting.receipt-not-read.json", world, ALPHA, w.APPROVER1)
    decide("release-refusal.receipt-not-read.json", 502, function.decide("approve", w.APPROVER1, shown))

    # The declaration was read, and the settings of the step are not a list of variables: a
    # reference the pipeline resolves when it runs, which says nothing of what it will hold.
    world, function = fleet()
    unreadable = {"ProjectName": "CanaryDeployProject", "EnvironmentVariables": "#{Build.CanaryEnvironment}"}
    world.pipelines.describe(PIPELINE_WS1, "Prod", CANARY_START, configuration=unreadable)
    shown = read("evals-runs.waiting.receipt-not-told.json", world, ALPHA, w.APPROVER1)
    decide("release-refusal.receipt-not-told.json", 409, function.decide("approve", w.APPROVER1, shown))

    # --- what the execution deployed before the approval, where the pipeline did ---
    world, _ = fleet()
    _tool_gateway(world)
    read("evals-runs.waiting.tool-gateway.json", world, BETA, w.PLATFORM)

    # --- the answer to the pipeline fails ---
    world, function = fleet()
    shown = world.get(ALPHA, w.APPROVER1)[1]
    world.pipelines.fail["put_approval_result"] = client_error("InvalidApprovalTokenException")
    decide("release-refusal.answered-meanwhile.json", 409, function.decide("approve", w.APPROVER1, shown))
    world.pipelines.fail["put_approval_result"] = client_error("AccessDeniedException")
    decide("release-refusal.pipeline-refused.json", 502, function.decide("approve", w.APPROVER1, shown))
    world.pipelines.fail["put_approval_result"] = client_error("InternalFailure")
    decide("release-refusal.not-known.json", 502, function.decide("approve", w.APPROVER1, shown))

    world, function = fleet()
    shown = world.get(ALPHA, w.APPROVER1)[1]
    world.dynamo.fail_query = True
    decide("release-refusal.trail-not-read.json", 503, function.decide("approve", w.APPROVER1, shown))

    # --- nothing to decide ---
    world, _ = fleet()
    answer_directly(world)
    read("evals-runs.none.json", world, ALPHA, w.APPROVER1)

    world, _ = fleet()
    world.pipelines.add(PIPELINE_WS1, parallel=True)
    world.pipelines.start(PIPELINE_WS1, "cccccccc-3333-4333-8333-ccccccccccc3")
    read("evals-runs.not-decidable.json", world, ALPHA, w.APPROVER1)

    # --- the pipeline is paused at a manual approval the portal does not decide ---
    # After the production approval was given through the portal, the execution stops at the next review.
    world, function = fleet()
    steps = _generated(world)
    assert ("Prod", GATEWAY_REVIEW) in steps and len(steps) == 5
    world.pipelines.start(PIPELINE_WS1, STARTED)
    shown = world.get(ALPHA, w.APPROVER1)[1]
    assert function.decide("approve", w.APPROVER1, shown)[0] == 200
    world.pipelines.move_on(PIPELINE_WS1, STARTED, "Prod", GATEWAY_REVIEW)
    read("evals-runs.paused-elsewhere.json", world, ALPHA, w.APPROVER1)
    # A second approver whose page still shows the approval decides it: refused, and told where the pipeline is.
    decide("release-refusal.paused-elsewhere.json", 409, function.decide("approve", APPROVER_TOO, shown))

    # Two executions, each paused before the stage of the production approval, as a developer is shown them.
    world, _ = fleet()
    _generated(world)
    world.pipelines.pause_at(PIPELINE_WS1, "RegistryRoles", HAND_OFF, w.RELEASE_WAITING["ws1"])
    world.pipelines.pause_at(PIPELINE_WS1, "Assets", ASSETS_HOLD, STARTED)
    world.service.cache.clear()
    read("evals-runs.paused-elsewhere.two-steps.json", world, ALPHA, w.DEV1)

    world, _ = fleet()
    world.pipelines.fail["get_pipeline_state"] = client_error("AccessDeniedException")
    read("evals-runs.not-readable.json", world, ALPHA, w.APPROVER1)

    world, _ = fleet()
    read("evals-runs.no-pipeline.json", world, OMEGA, w.APPROVER1)
    reconfigure(world, release_approval=False)
    read("evals-runs.not-active.json", world, ALPHA, w.APPROVER1)
    return found


def rendered(answer: Any) -> str:
    return json.dumps(answer, indent=2) + "\n"


def rule_id(said: str) -> str | None:
    """The id of the rule a sentence names, for example REL-03-N, or ``None``."""
    found = re.search(r"\bREL-[0-9]{2}-[A-Z]\b", said)
    return found.group(0) if found else None


@pytest.fixture
def answers(fleet: Fleet) -> dict[str, Any]:
    return answers_of(fleet)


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
    reads = {name: body for name, body in answers.items() if name.startswith("evals-runs.")}
    decisions = {name: answer for name, answer in answers.items() if name.startswith("release-decision.")}
    refusals = {name: answer for name, answer in answers.items() if name.startswith("release-refusal.")}
    assert (len(reads), len(decisions), len(refusals)) == (19, 3, 16)
    # Every answer of the read has every field of its model, null where there is nothing.
    for name, body in reads.items():
        assert set(body) == set(EvalRuns.model_fields), name
        assert set(body["release_approval"]) == set(ReleaseApproval.model_fields), name
        waiting = body["release_approval"]["state"] == "waiting"
        assert (body["pending_approval"] is not None) is waiting and (body["release_evidence"] is not None) is waiting
    # Every state is in a file.
    assert {body["release_approval"]["state"] for body in reads.values()} == {
        "not_active",
        "no_pipeline",
        "not_readable",
        "none",
        "not_decidable",
        "paused_elsewhere",
        "waiting",
    }
    for name in ("not-active", "no-pipeline", "not-readable", "not-decidable", "paused-elsewhere"):
        assert reads[f"evals-runs.{name}.json"]["release_approval"]["detail"], name
    assert reads["evals-runs.not-readable.json"]["release_approval"]["error_code"] == "AccessDeniedException"
    # A pause at a step the portal does not decide: where it is, in the pipeline's order, and nothing to
    # decide. No other file names one.
    paused = {name: body["release_approval"] for name, body in reads.items() if body["release_approval"]["paused_at"]}
    assert sorted(paused) == ["evals-runs.paused-elsewhere.json", "evals-runs.paused-elsewhere.two-steps.json"]
    for name, body in reads.items():
        view = body["release_approval"]
        assert (view["state"] == "paused_elsewhere") is (name in paused) and view["paused_more"] == 0, name
    for name, view in paused.items():
        assert view["detail"].startswith("The pipeline is paused at the manual approval "), name
        assert (view["can_approve"], view["can_reject"]) == (False, False), name
        assert view["approve_refusal"] is None and view["reject_refusal"] is None, name
        assert view["attestation_required"] is False and view["error_code"] is None, name
    assert paused["evals-runs.paused-elsewhere.json"]["paused_at"] == [
        {"stage": "Prod", "action": GATEWAY_REVIEW, "execution_id": STARTED, "since": None}
    ]
    assert paused["evals-runs.paused-elsewhere.two-steps.json"]["paused_at"] == [
        {"stage": "Assets", "action": ASSETS_HOLD, "execution_id": STARTED, "since": None},
        {"stage": "RegistryRoles", "action": HAND_OFF, "execution_id": w.RELEASE_WAITING["ws1"], "since": None},
    ]
    assert (
        "Those steps are not the production approval" in paused["evals-runs.paused-elsewhere.two-steps.json"]["detail"]
    )
    # The approval that was given through the portal before the pause is listed beside it.
    given = reads["evals-runs.paused-elsewhere.json"]["release_decisions"][0]
    assert (given["phase"], given["outcome"], given["execution_id"]) == ("result", "allowed", STARTED)
    # What a caller may do, in each form: both, neither, a rejection alone.
    offered = {
        name.removeprefix("evals-runs.waiting.").removesuffix(".json"): (
            body["release_approval"]["can_approve"],
            body["release_approval"]["can_reject"],
        )
        for name, body in reads.items()
        if ".waiting." in name
    }
    assert offered == {
        "approver": (True, True),
        "developer": (False, False),
        "other-tenant": (False, False),
        "proposer": (False, True),
        "gate-failed": (False, True),
        "no-gate": (True, True),
        "gate-not-read": (False, True),
        "tool-gateway": (True, True),
        "receipt": (False, True),
        "receipt-not-read": (False, True),
        "receipt-not-told": (False, True),
    }
    refused = {
        name: body["release_approval"]["approve_refusal"]
        for name, body in reads.items()
        if body["release_approval"]["approve_refusal"]
    }
    assert {rule_id(reason) for reason in refused.values()} == {"REL-01-N", "REL-03-N", "REL-04-N", "REL-05-N"}
    # A pipeline that takes its production approval only with a release receipt: the approval waits
    # and is shown with the evidence every other file of the approver holds, and no approval is
    # offered. The same when that is not known: the declaration could not be read, which the
    # answer says with the code, or it was read and does not tell.
    plain = reads["evals-runs.waiting.approver.json"]
    not_read = release_flow.DECLARATION_NOT_READ.format(code="AccessDeniedException")
    # name: what the read says of an approval, and what the function answers to one.
    receipts = {
        "receipt": (release.RECEIPT_REQUIRED, release.RECEIPT_REQUIRED),
        "receipt-not-read": (release.RECEIPT_NOT_KNOWN, not_read),
        "receipt-not-told": (release.RECEIPT_NOT_KNOWN, release.RECEIPT_NOT_KNOWN),
    }
    for name, (hint, answered) in receipts.items():
        body = reads[f"evals-runs.waiting.{name}.json"]
        assert body["release_approval"] == {
            **plain["release_approval"],
            "can_approve": False,
            "approve_refusal": hint,
        }, name
        assert body["pending_approval"] == plain["pending_approval"], name
        assert body["release_evidence"] == plain["release_evidence"], name
        assert refusals[f"release-refusal.{name}.json"]["body"]["detail"] == answered, name
    assert reads["evals-runs.waiting.receipt.json"]["warnings"] == []
    assert reads["evals-runs.waiting.receipt-not-told.json"]["warnings"] == []
    assert reads["evals-runs.waiting.receipt-not-read.json"]["warnings"] == [
        release_mapper.DECLARATION_NOT_READ.format(code="AccessDeniedException")
    ]
    # The function's own read failed in the same way: it decided nothing, and says what it could not read.
    assert "AccessDeniedException" in not_read and not_read.endswith("A rejection can still be taken.")
    assert rule_id(not_read) is None
    assert "console" not in (release.RECEIPT_REQUIRED + release.RECEIPT_NOT_KNOWN).lower()
    assert reads["evals-runs.waiting.no-gate.json"]["release_approval"]["attestation_required"] is True
    # Since when the approval waits: a time in every file but the one whose action executions were not read,
    # which holds null and says why.
    since = {name: body["pending_approval"]["waiting_since"] for name, body in reads.items() if ".waiting." in name}
    assert [name for name, at in since.items() if at is None] == ["evals-runs.waiting.gate-not-read.json"]
    unread = reads["evals-runs.waiting.gate-not-read.json"]
    assert unread["warnings"] == [
        release_mapper.GATE_NOT_READ.format(code="ThrottlingException"),
        release_mapper.WAITING_NOT_READ.format(code="ThrottlingException"),
    ]
    for name, body in reads.items():
        if ".waiting." in name:
            assert body["release_evidence"]["waiting_since"] == since[name], name
    # What the execution deployed before the approval, in each of its three forms: sentences, an
    # empty list, and null for what cannot be told. The name of the approval action decides none.
    before = {
        name.removeprefix("evals-runs.waiting.").removesuffix(".json"): body["pending_approval"]["deployed_before"]
        for name, body in reads.items()
        if ".waiting." in name
    }
    assert set(before) == set(offered)
    assert before["approver"] == before["developer"] == before["proposer"] == before["other-tenant"] == []
    assert before["gate-failed"] == [] and before["gate-not-read"] is None and before["no-gate"] is None
    gateway = reads["evals-runs.waiting.tool-gateway.json"]["pending_approval"]
    assert (gateway["action"], reads["evals-runs.waiting.no-gate.json"]["pending_approval"]["action"]) == (
        "ProdGatewayApproval",
        "ProdGatewayApproval",
    )
    assert before["tool-gateway"] == [
        "In stage RegistryRoles, the deployment action AgenticAI-ws2-beta-agent-prod-RegistryRoles.Deploy succeeded "
        "in the account of the Workstream's production cell: AWS CloudFormation stack "
        "AgenticAI-ws2-beta-agent-prod-RegistryRoles."
    ]
    # The evidence is the same document for the approver, the developer and the proposer.
    evidence = reads["evals-runs.waiting.approver.json"]["release_evidence"]
    for other in ("developer", "proposer"):
        assert reads[f"evals-runs.waiting.{other}.json"]["release_evidence"] == evidence
    assert evidence["evidence_sha256"] == release.evidence_sha256(evidence)
    # After a decision: nothing waits, and the decision is listed with the request the answer named.
    decided, approved = reads["evals-runs.decided.json"], decisions["release-decision.approved.json"]["body"]
    assert decided["release_approval"]["state"] == "none"
    result = decided["release_decisions"][0]
    assert (result["phase"], result["outcome"], result["request_id"]) == ("result", "allowed", approved["request_id"])
    assert result["evidence_sha256"] == approved["evidence_sha256"] == evidence["evidence_sha256"]

    # A decision that was taken has every field of its model.
    for name, answer in decisions.items():
        assert answer["status"] == 200 and set(answer["body"]) == set(ReleaseDecisionResult.model_fields), name
    assert [decisions[f"release-decision.{name}.json"]["body"]["decision"] for name in ("approved", "rejected")] == [
        "Approved",
        "Rejected",
    ]
    assert approved["summary"].startswith(f"Agent Factory Portal request {approved['request_id']}; role approver; ")
    # Every refusal: its status, and its rule where a rule refused.
    statuses = {
        name.removeprefix("release-refusal.").removesuffix(".json"): a["status"] for name, a in refusals.items()
    }
    assert statuses == {
        "role": 403,
        "not-found": 404,
        "proposer": 403,
        "another-execution": 409,
        "nothing-waits": 409,
        "paused-elsewhere": 409,
        "gate-failed": 403,
        "not-attested": 403,
        "receipt": 403,
        "receipt-not-read": 502,
        "receipt-not-told": 409,
        "answered-meanwhile": 409,
        "pipeline-refused": 502,
        "not-known": 502,
        "trail-not-read": 503,
        "validation": 422,
    }
    rules = {
        name.removeprefix("release-refusal.").removesuffix(".json"): rule_id(str(answer["body"]["detail"]))
        for name, answer in refusals.items()
    }
    assert {name: rule for name, rule in rules.items() if rule} == {
        "role": "REL-01-N",
        "another-execution": "REL-02-N",
        "nothing-waits": "REL-02-N",
        "paused-elsewhere": "REL-02-N",
        "answered-meanwhile": "REL-02-N",
        "proposer": "REL-03-N",
        "gate-failed": "REL-04-N",
        "not-attested": "REL-04-N",
        "receipt": "REL-05-N",
        "receipt-not-told": "REL-05-N",
    }
    # While the pipeline is paused elsewhere the refusal is the one for "nothing waits", and adds where.
    nothing = refusals["release-refusal.nothing-waits.json"]["body"]["detail"]
    where = refusals["release-refusal.paused-elsewhere.json"]["body"]["detail"]
    assert nothing == release.NOTHING_WAITS and where == release.nothing_waits((release.Pause("Prod", GATEWAY_REVIEW),))
    assert where.startswith(nothing.removesuffix(" (REL-02-N)")) and GATEWAY_REVIEW in where
    # A cell of another tenant is answered with nothing but "not found".
    assert refusals["release-refusal.not-found.json"]["body"] == {"detail": "Agent not found"}
    # Every other refusal of a request that was understood names the action and a request id.
    for name, answer in refusals.items():
        if answer["status"] in (403, 409, 502):
            assert set(answer["body"]) == {"detail", "action", "request_id"}, name
    assert isinstance(refusals["release-refusal.validation.json"]["body"]["detail"], list)


def test_no_file_holds_a_token_an_account_id_or_a_dash_that_is_not_a_hyphen(answers, fleet):
    text = "\n".join(rendered(answer) for answer in answers.values())
    assert w.PLACE_ONE not in text and w.PLACE_TWO not in text and w.PLATFORM_ACCOUNT not in text
    assert ELSEWHERE not in text and not re.search(r"(?<![0-9a-f-])[0-9]{12}(?![0-9a-f-])", text)
    assert "\u2014" not in text and "\u2013" not in text and '"token"' not in text
    # Every id in the files is one this test fixed: a token is random, and none of them is.
    fixed = (
        *w.RELEASE_WAITING.values(),
        *w.RELEASE_EARLIER.values(),
        "cccccccc-3333-4333-8333-ccccccccccc3",
        "dddddddd-4444-4444-8444-ddddddddddd4",
        "ffffffff-5555-4555-8555-fffffffffff5",
    )
    for found in set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text)):
        assert found in fixed or found.startswith(("00000000-0000-4000-8000-", "eeeeeeee-0000-4000-8000-")), found
    assert uuid.UUID(fixed[0])  # they are of the form the pipeline service uses
