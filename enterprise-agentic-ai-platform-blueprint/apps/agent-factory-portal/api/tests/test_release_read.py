# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Release approval in the read API: the approval that waits, the evidence beside it, and what a caller may do.

``GET /agents/{id}/evals/runs`` on the three-tenant fleet with release
approval switched on (``tests/read_scope_world.py``, ``release=True``), and
the read together with the release approval function over the same pipeline
service and audit table. The last part runs the properties of the read scope
over the same fleet.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from typing import Any

import pytest
from mangum import Mangum

from portal_api import release
from portal_api.actions import app as actions_app
from portal_api.config import get_action_settings, load_action_settings
from portal_api.mappers import release as release_mapper
from portal_api.models.release import ReleaseApproval, ReleaseEvidence
from tests import read_scope_world as w
from tests.fakes import client_error
from tests.read_scope_world import World, all_urls
from tests.release_fakes import workload_stages
from tests.test_api import event
from tests.test_read_scope_routes import (
    CROSS_WORDS,
    NOBODYS_WORDS,
    WS1_WORDS,
    WS2_WORDS,
    _answers,
    _everything,
    _present,
    _without_account_counts,
)

ALPHA, BETA = f"/agents/{w.REC_ALPHA}/evals/runs", f"/agents/{w.REC_BETA}/evals/runs"
PIPELINE_WS1, PIPELINE_WS2 = w.release_pipeline("ws1", "alpha-agent"), w.release_pipeline("ws2", "beta-agent")
# A second approver of ws1, and the person who proposed the change that was approved for it.
APPROVER_TOO = {"sub": "sub-appr1-second", "cognito:groups": "[appr1]"}
PROPOSER = {"sub": "proposer-of-ws1", "cognito:groups": "[appr1]"}
READS = {"get_pipeline_state", "list_action_executions", "list_pipeline_executions"}
NOTHING = {"can_approve": False, "can_reject": False, "approve_refusal": None, "reject_refusal": None}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch, release=True)


def runs(world: World, claims: dict[str, str] = w.APPROVER1, path: str = ALPHA) -> dict[str, Any]:
    status, body = world.get(path, claims)
    assert status == 200, (status, body)
    return body


def reconfigure(world: World, **changes: Any) -> None:
    """The same fleet with other settings of the read function."""
    world.settings = dataclasses.replace(world.settings, **changes)
    world.service.settings = world.settings
    world.service.cache.clear()


def answer_directly(world: World, pipeline: str = PIPELINE_WS1, status: str = "Approved") -> None:
    """Somebody answers the approval in the pipeline's own console."""
    world.pipelines.put_approval_result(
        pipelineName=pipeline,
        stageName="Prod",
        actionName="ProdApproval",
        result={"status": status, "summary": "Decided in the console."},
        token=world.pipelines.approval(pipeline).token,
    )


class Decider:
    """The release approval function over the fleet's pipeline service and audit table."""

    def __init__(self, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PORTAL_ACTION_ROLE", "release-approver")
        settings = load_action_settings({**world.env, "PORTAL_ACTION_ROLE": "release-approver"})
        application = actions_app.create_action_app("release-approver")
        application.dependency_overrides[get_action_settings] = lambda: settings
        application.dependency_overrides[actions_app.pipeline_client] = lambda: world.pipelines
        application.dependency_overrides[actions_app.approval_client] = lambda: world.pipelines
        application.dependency_overrides[actions_app.dynamodb_client] = lambda: world.dynamo
        self.handler = Mangum(application, lifespan="off")

    def decide(self, action: str, claims: dict[str, str], shown: dict[str, Any], **changes: Any) -> tuple[int, Any]:
        """Send a decision made of what the read API showed, as the page does."""
        pending, evidence = shown["pending_approval"], shown["release_evidence"]
        body = {
            "tenant_id": pending["cell"]["tenant_id"],
            "environment": pending["cell"]["environment"],
            "execution_id": pending["execution_id"],
            "reason": "Reviewed the evidence with the owners.",
            "evidence_sha256": evidence["evidence_sha256"],
            **changes,
        }
        request = event(f"/agents/{pending['cell']['agent_id']}/release/{action}", "POST", claims)
        request["body"] = json.dumps(body)
        request["headers"]["content-type"] = "application/json"
        response = self.handler(request, None)
        return response["statusCode"], json.loads(response["body"])


# --- the states of the answer -----------------------------------------------------------------------------


def test_the_approval_that_waits_is_shown_with_the_cell_a_decision_names(world):
    body = runs(world)
    assert body["pending_approval"] == {
        "execution_id": w.RELEASE_WAITING["ws1"],
        "stage": "Prod",
        "action": "ProdApproval",
        "waiting_since": body["pending_approval"]["waiting_since"],
        "pipeline_name": PIPELINE_WS1,
        "cell": {"tenant_id": "ws1", "agent_id": "alpha-agent", "environment": "nonprod"},
        # No deployment action of this execution succeeded before the approval.
        "deployed_before": [],
    }
    # Since when it waits: the start of the approval's own action execution.
    started = world.pipelines.approval(PIPELINE_WS1).started
    assert body["pending_approval"]["waiting_since"] == started.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert body["pending_approval"]["waiting_since"].startswith("2026-11-30T09:")
    assert body["release_approval"] == {
        "state": "waiting",
        "detail": None,
        "error_code": None,
        "can_approve": True,
        "can_reject": True,
        "approve_refusal": None,
        "reject_refusal": None,
        "attestation_required": False,
    }
    # The executions are listed as before, and the one that waits is among them.
    assert [run["run_id"] for run in body["runs"]] == [w.RELEASE_WAITING["ws1"], w.RELEASE_EARLIER["ws1"]]
    assert body["warnings"] == []


def test_the_evidence_holds_what_the_portal_reads_about_the_release(world):
    evidence = runs(world)["release_evidence"]
    assert set(evidence) == set(ReleaseEvidence.model_fields)
    assert {name: evidence[name] for name in ("agent_id", "agent_name", "pipeline_name", "execution_id")} == {
        "agent_id": w.REC_ALPHA,
        "agent_name": "alpha-agent",
        "pipeline_name": PIPELINE_WS1,
        "execution_id": w.RELEASE_WAITING["ws1"],
    }
    assert evidence["cell"] == {"tenant_id": "ws1", "agent_id": "alpha-agent", "environment": "nonprod"}
    assert (evidence["stage"], evidence["action"]) == ("Prod", "ProdApproval")
    assert (evidence["source_revision"], evidence["source_summary"]) == (
        "0123456789abcdef" * 2 + "01234567",
        "Change of alpha-agent",
    )
    gate = evidence["evaluation_gate"]
    assert (gate["in_pipeline"], gate["read"], gate["status"], gate["summary"]) == (
        True,
        True,
        "Succeeded",
        "regression pass rate 100 %",
    )
    assert evidence["registration"] == {
        "registered": True,
        "status": "APPROVED",
        "lifecycle_state": "approved",
        "review_by": "2099-12-31",
        "last_reviewed_at": None,
    }
    assert evidence["risk_level"] in ("low", "medium", "high", "critical") and isinstance(
        evidence["risk_reasons"], list
    )
    assert evidence["approved_proposals"] == [{"proposal_id": "proposal-ws1-0001", "approved_at": w.RELEASE_SEEDED_AT}]
    assert (evidence["proposals_read"], evidence["proposals_window_days"]) == (True, 30)
    assert evidence["not_included"] == list(release_mapper.NOT_INCLUDED) and len(evidence["not_included"]) == 4
    # No person is named in it: not who proposed, and not who approved the proposal.
    text = json.dumps(evidence)
    assert "proposer-of-ws1" not in text and "decider-of-ws1" not in text


def test_two_people_who_are_shown_the_same_evidence_are_shown_the_same_hash(world):
    shown = {
        name: runs(world, claims)["release_evidence"]
        for name, claims in (
            ("approver", w.APPROVER1),
            ("developer", w.DEV1),
            ("readonly", w.READER1),
            ("security", w.SECURITY),
            ("platform", w.PLATFORM),
            ("auditor", w.AUDITOR),
        )
    }
    assert all(evidence == shown["approver"] for evidence in shown.values())
    evidence = shown["approver"]
    # The hash is of the document as it was sent, without the hash: anyone can work it out again.
    facts = {key: value for key, value in evidence.items() if key != "evidence_sha256"}
    canonical = json.dumps(facts, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert evidence["evidence_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    assert evidence["evidence_sha256"] == release.evidence_sha256(evidence)
    # It is the evidence of this agent: the other tenant's agent has another.
    other = runs(world, w.PLATFORM, BETA)["release_evidence"]
    assert other["evidence_sha256"] != evidence["evidence_sha256"] and other["agent_id"] == w.REC_BETA


def test_the_hash_changes_with_a_fact_and_with_nothing_else(monkeypatch):
    first = runs(World(monkeypatch, release=True))["release_evidence"]
    again = runs(World(monkeypatch, release=True))["release_evidence"]
    assert first == again
    # The same release with its evaluation gate failed.
    other = World(monkeypatch, release=True)
    other.pipelines.approval(PIPELINE_WS1)  # the approval still waits
    gate = next(run for run in other.pipelines.pipelines[PIPELINE_WS1].runs[::-1] if run.action == "EvaluationGate")
    gate.status = "Failed"
    changed = runs(other)["release_evidence"]
    assert changed["evaluation_gate"]["status"] == "Failed" and changed["evidence_sha256"] != first["evidence_sha256"]
    assert {k for k in first if first[k] != changed[k]} == {"evaluation_gate", "evidence_sha256"}


def test_without_the_feature_nothing_is_read_of_a_pipelines_state_and_the_answer_says_so(world):
    reconfigure(world, release_approval=False)
    body = runs(world)
    assert body["release_approval"] == {
        "state": "not_active",
        "detail": release_mapper.NOT_ACTIVE,
        "error_code": None,
        "attestation_required": False,
        **NOTHING,
    }
    assert (body["pending_approval"], body["release_evidence"], body["release_decisions"]) == (None, None, [])
    assert [run["run_id"] for run in body["runs"]] == [w.RELEASE_WAITING["ws1"], w.RELEASE_EARLIER["ws1"]]
    # The read role holds no GetPipelineState then, and none was asked for. Nothing of the two histories either.
    assert "get_pipeline_state" not in world.pipelines.operations()
    assert not [key for key in world.dynamo.queried if key.startswith(("RELEASE#", "PROPOSALS#"))]
    assert world.get("/users/me", w.APPROVER1)[1]["can_approve_release"] is False
    # Twin: switched on, the same agent shows its approval.
    reconfigure(world, release_approval=True)
    assert runs(world)["release_approval"]["state"] == "waiting"
    assert world.get("/users/me", w.APPROVER1)[1]["can_approve_release"] is True


def test_a_deployment_that_says_nothing_has_the_feature_off(monkeypatch):
    world = World(monkeypatch)
    assert world.settings.release_approval is False
    body = runs(world)
    assert body["release_approval"]["state"] == "not_active" and body["pending_approval"] is None
    assert world.get("/users/me", w.PLATFORM)[1]["can_approve_release"] is False


def test_an_agent_with_no_pipeline_says_which_part_is_missing(world):
    # A registration of ws1 whose tenant, agent and environment are those of no cell.
    body = runs(world, path=f"/agents/{w.REC_OMEGA}/evals/runs")
    assert (body["release_approval"]["state"], body["release_approval"]["detail"]) == (
        "no_pipeline",
        release_mapper.NO_CELL,
    )
    # A cell that names no pipeline.
    cells = tuple(
        dataclasses.replace(cell, pipeline_name=None) if cell.tenant_id == "ws1" else cell
        for cell in world.settings.cells
    )
    reconfigure(world, cells=cells)
    before = world.pipelines.operations().count("get_pipeline_state")
    body = runs(world)
    assert (body["release_approval"]["state"], body["release_approval"]["detail"]) == (
        "no_pipeline",
        release_mapper.NO_PIPELINE,
    )
    assert body["pending_approval"] is None and world.pipelines.operations().count("get_pipeline_state") == before
    assert {**body["release_approval"], **NOTHING} == body["release_approval"]


def test_a_state_that_cannot_be_read_is_said_with_its_error_code_and_is_not_kept(world, caplog):
    world.pipelines.fail["get_pipeline_state"] = client_error("AccessDeniedException")
    status, body = world.get(ALPHA, w.APPROVER1)
    assert status == 200
    assert body["release_approval"] == {
        "state": "not_readable",
        "detail": release_mapper.NOT_READABLE.format(code="AccessDeniedException"),
        "error_code": "AccessDeniedException",
        "attestation_required": False,
        **NOTHING,
    }
    assert body["pending_approval"] is None and body["release_evidence"] is None
    assert len(body["runs"]) == 2  # the executions are read with another action, and are still listed
    assert "simulated" not in json.dumps(body)  # the error code, and nothing else of the error
    # The failure is not kept: the next request asks the pipeline again.
    del world.pipelines.fail["get_pipeline_state"]
    assert runs(world)["release_approval"]["state"] == "waiting"


def test_an_approval_that_was_answered_no_longer_waits(world):
    answer_directly(world)
    body = runs(world)
    assert body["release_approval"] == {
        "state": "none",
        "detail": None,
        "error_code": None,
        "attestation_required": False,
        **NOTHING,
    }
    assert body["pending_approval"] is None and body["release_evidence"] is None


def test_an_approval_that_cannot_be_decided_here_is_said_and_not_shown_as_none(world):
    world.pipelines.add(PIPELINE_WS1, parallel=True)
    world.pipelines.start(PIPELINE_WS1)
    body = runs(world)
    assert (body["release_approval"]["state"], body["release_approval"]["detail"]) == (
        "not_decidable",
        release_mapper.NOT_DECIDABLE,
    )
    assert body["pending_approval"] is None and {**body["release_approval"], **NOTHING} == body["release_approval"]
    assert "AWS CodePipeline console" in body["release_approval"]["detail"]


# --- what the caller may do about it ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("claims", "role"),
    [(w.DEV1, "developer"), (w.READER1, "readonly"), (w.SRE, "sre"), (w.FINOPS, "finops"), (w.AUDITOR, "readonly")],
    ids=["developer", "readonly", "sre", "finops", "auditor"],
)
def test_a_role_that_may_not_decide_is_shown_the_approval_and_told_why_it_cannot(world, claims, role):
    view = runs(world, claims)["release_approval"]
    refusal = release.ROLE_REFUSED.format(role=role)
    assert view["state"] == "waiting" and (view["can_approve"], view["can_reject"]) == (False, False)
    assert view["approve_refusal"] == view["reject_refusal"] == refusal and "REL-01-N" in refusal
    assert world.get("/users/me", claims)[1]["can_approve_release"] is False


@pytest.mark.parametrize("claims", [w.APPROVER1, w.SECURITY, w.PLATFORM], ids=["approver", "security", "platform"])
def test_the_three_roles_that_decide_are_offered_both_decisions(world, claims):
    view = runs(world, claims)["release_approval"]
    assert (view["can_approve"], view["can_reject"], view["approve_refusal"], view["reject_refusal"]) == (
        True,
        True,
        None,
        None,
    )
    assert world.get("/users/me", claims)[1]["can_approve_release"] is True


def test_a_decider_who_does_not_hold_the_pipelines_tenant_reads_the_approval_and_cannot_decide_it(world):
    """The security role reads the fleet and, in this fleet, holds ws1 alone."""
    view = runs(world, w.SECURITY, BETA)["release_approval"]
    assert view["state"] == "waiting" and (view["can_approve"], view["can_reject"]) == (False, False)
    assert view["approve_refusal"] == view["reject_refusal"] == release.TENANT_REFUSED
    assert "ws2" not in view["approve_refusal"]
    # Twin: the platform role holds every tenant.
    assert runs(world, w.PLATFORM, BETA)["release_approval"]["can_approve"] is True


def test_the_proposer_of_an_approved_change_is_told_before_trying(world):
    view = runs(world, PROPOSER)["release_approval"]
    assert (view["can_approve"], view["approve_refusal"]) == (False, release.PROPOSER_REFUSED)
    assert (view["can_reject"], view["reject_refusal"]) == (True, None)
    # Twin: a second approver of the same tenant is offered the approval.
    assert runs(world, APPROVER_TOO)["release_approval"]["can_approve"] is True


def test_an_execution_whose_gate_failed_can_be_rejected_and_not_approved(world):
    gate = next(run for run in world.pipelines.pipelines[PIPELINE_WS1].runs[::-1] if run.action == "EvaluationGate")
    gate.status = "Failed"
    view = runs(world)["release_approval"]
    assert (view["can_approve"], view["approve_refusal"]) == (False, release.GATE_NOT_SUCCEEDED.format(status="Failed"))
    assert (view["can_reject"], view["reject_refusal"], view["attestation_required"]) == (True, None, False)


def test_a_pipeline_without_a_gate_asks_for_the_attestation(world):
    world.pipelines.add(PIPELINE_WS1, workload_stages("ProdGatewayApproval", gate=False))
    execution = world.pipelines.start(PIPELINE_WS1)
    body = runs(world)
    assert body["pending_approval"]["action"] == "ProdGatewayApproval"
    assert body["pending_approval"]["execution_id"] == execution
    view = body["release_approval"]
    assert (view["attestation_required"], view["can_approve"], view["can_reject"]) == (True, True, True)
    assert body["release_evidence"]["evaluation_gate"] == {
        "in_pipeline": False,
        "read": True,
        "status": None,
        "summary": None,
        "started_at": None,
        "finished_at": None,
    }
    # A pipeline that has no gate is asked for the action executions of the execution that waits all
    # the same, once: they say when the approval began to wait. Nothing of them is taken for a gate.
    asked = [a for o, a in world.pipelines.calls if o == "list_action_executions" and "PaginationConfig" in a]
    assert [call["filter"] for call in asked] == [{"pipelineExecutionId": execution}]
    assert body["pending_approval"]["waiting_since"] is not None and body["warnings"] == []


def test_a_gate_that_cannot_be_read_stops_the_approval_and_is_asked_for_again(world):
    world.pipelines.fail["list_action_executions"] = client_error("ThrottlingException")
    body = runs(world)
    view, gate = body["release_approval"], body["release_evidence"]["evaluation_gate"]
    assert (gate["in_pipeline"], gate["read"], gate["status"]) == (True, False, None)
    assert (view["can_approve"], view["approve_refusal"]) == (False, release.GATE_NOT_READ)
    assert (view["can_reject"], view["reject_refusal"]) == (True, None)
    assert release_mapper.GATE_NOT_READ.format(code="ThrottlingException") in body["warnings"]
    # What was read with a gap is not kept: the next request reads the pipeline again.
    del world.pipelines.fail["list_action_executions"]
    again = runs(world)
    assert again["release_evidence"]["evaluation_gate"]["status"] == "Succeeded"
    assert again["release_approval"]["can_approve"] is True and again["warnings"] == []


def test_proposals_that_cannot_be_read_stop_the_approval_and_are_not_taken_for_none(world):
    world.dynamo.fail_query = True
    world.service.cache.clear()
    body = runs(world)
    view, evidence = body["release_approval"], body["release_evidence"]
    assert view["state"] == "waiting"
    assert (view["can_approve"], view["approve_refusal"]) == (False, release.PROPOSERS_NOT_KNOWN)
    assert (view["can_reject"], view["reject_refusal"]) == (True, None)
    assert (evidence["approved_proposals"], evidence["proposals_read"]) == ([], False)
    assert release_mapper.PROPOSALS_NOT_READ in body["warnings"]
    assert any("release decisions of this Workstream could not be read" in said for said in body["warnings"])
    assert body["release_decisions"] == []
    # Twin: read, the proposal is listed and the approval is open.
    world.dynamo.fail_query = False
    world.service.cache.clear()
    again = runs(world)
    assert again["release_evidence"]["proposals_read"] is True and again["release_approval"]["can_approve"] is True


def test_the_hint_is_what_the_function_decides(world, monkeypatch):
    """Each caller the read API refuses a decision is refused it by the function, and each it offers one takes it."""
    decider = Decider(world, monkeypatch)
    for claims, wanted in (
        (w.DEV1, 403),
        (PROPOSER, 403),
        (APPROVER_TOO, 200),
    ):
        shown = runs(world, claims)
        offered = shown["release_approval"]["can_approve"]
        status, answer = decider.decide("approve", claims, shown)
        assert status == wanted and offered is (wanted == 200), (claims, answer)
        if not offered:
            assert answer["detail"] == shown["release_approval"]["approve_refusal"]


# --- the token of an approval ---------------------------------------------------------------------------


def test_the_token_of_an_approval_is_in_no_answer_nothing_that_is_kept_and_no_log_line(world, caplog):
    caplog.set_level("DEBUG")
    tokens = world.pipelines.tokens()
    assert len(tokens) == 4  # two approvals wait, and two earlier ones were left unanswered
    said = []
    for claims in (w.PLATFORM, w.SECURITY, w.APPROVER1, w.DEV1, w.DEV2):
        for _, path, query in all_urls():
            said.append(world.call(path, claims, query)[1])
    kept = repr(world.service.cache._entries)
    text = "\n".join([*said, kept, caplog.text])
    assert world.pipelines.operations().count("get_pipeline_state") == 2 and "release-approval" in kept
    for token in tokens:
        assert token not in text
    # Twin: the pipeline service did hand the read function the tokens of the two approvals that wait.
    states = [world.pipelines.get_pipeline_state(name=name) for name in (PIPELINE_WS1, PIPELINE_WS2)]
    assert sum(token in json.dumps(states, default=str) for token in tokens) == 2


# --- how fresh the answer is, and what the read costs -----------------------------------------------------


def test_the_state_of_a_pipeline_is_read_once_and_kept_for_every_caller(world):
    for claims in (w.APPROVER1, w.DEV1, w.PLATFORM, w.APPROVER1):
        assert runs(world, claims)["release_approval"]["state"] == "waiting"
    assert world.pipelines.operations().count("get_pipeline_state") == 1
    # The read API writes nothing to a pipeline, and asks it nothing but its three reads.
    assert set(world.pipelines.operations()) == READS
    # Kept means that an answer in the console shows after the cache's lifetime, not at once.
    answer_directly(world)
    assert runs(world)["release_approval"]["state"] == "waiting"
    world.service.cache.clear()
    assert runs(world)["release_approval"]["state"] == "none"


def test_a_decision_taken_in_the_portal_shows_on_the_next_read(world, monkeypatch):
    decider = Decider(world, monkeypatch)
    shown = runs(world)
    assert world.pipelines.operations().count("get_pipeline_state") == 1
    status, answer = decider.decide("approve", w.APPROVER1, shown)
    assert status == 200, answer
    assert world.pipelines.approval(PIPELINE_WS1).summary == answer["summary"]
    # The decision on record is newer than what was kept of the pipeline, so the pipeline is read again.
    after = runs(world, w.DEV1)
    assert after["release_approval"]["state"] == "none" and after["pending_approval"] is None
    result, intent = after["release_decisions"][:2]
    assert (result["phase"], result["action"], result["outcome"]) == ("result", "release_approve", "allowed")
    assert result["request_id"] == intent["request_id"] == answer["request_id"]
    assert result["evidence_sha256"] == shown["release_evidence"]["evidence_sha256"]
    assert (result["actor_subject"], result["status_after"]) == ("sub-appr1", "Approved")
    assert result["execution_id"] == shown["pending_approval"]["execution_id"]
    # Once: the read function asked the pipeline twice, the deciding function once, and no more after that.
    assert world.pipelines.operations().count("get_pipeline_state") == 3
    for _ in range(3):
        assert runs(world)["release_approval"]["state"] == "none"
    assert world.pipelines.operations().count("get_pipeline_state") == 3


def test_a_refusal_on_record_makes_the_pipeline_be_read_again_once_and_no_more(world, monkeypatch):
    decider = Decider(world, monkeypatch)
    shown = runs(world, PROPOSER)
    for _ in range(4):
        assert decider.decide("approve", PROPOSER, shown)[0] == 403
    before = world.pipelines.operations().count("get_pipeline_state")
    for _ in range(3):
        body = runs(world, PROPOSER)
        assert body["release_approval"]["state"] == "waiting"
    assert world.pipelines.operations().count("get_pipeline_state") == before + 1
    # The refusal is on record once, and the person who was refused reads it.
    denied = [row for row in body["release_decisions"] if row["outcome"] == "denied"]
    assert len(denied) == 1 and denied[0]["reason"] == release.PROPOSER_REFUSED


def test_the_release_decisions_listed_are_the_newest_of_the_agents_workstream(world):
    body = runs(world)
    (earlier,) = body["release_decisions"]
    assert (earlier["action"], earlier["outcome"], earlier["execution_id"]) == (
        "release_approve",
        "allowed",
        w.RELEASE_EARLIER["ws1"],
    )
    assert (earlier["tenant_id"], earlier["agent_id"], earlier["pipeline_name"]) == ("ws1", "alpha-agent", PIPELINE_WS1)
    assert body["release_decisions_truncated"] is False
    assert "RELEASE#ws1/alpha-agent" in world.dynamo.queried and "RELEASE#ws2/beta-agent" not in world.dynamo.queried


def test_the_evidence_document_is_what_it_was(world):
    """The evidence document reads the executions for itself. It asks the pipeline for no state."""
    status, document = world.get(f"/agents/{w.REC_ALPHA}/evidence", w.SECURITY)
    assert status == 200 and document["release"]["execution_id"] == w.RELEASE_WAITING["ws1"]
    assert not [name for name in document if "approval" in name]
    assert "get_pipeline_state" not in world.pipelines.operations()


def test_every_answer_has_every_field_of_its_model(world):
    for path, claims in ((ALPHA, w.APPROVER1), (ALPHA, w.DEV1), (f"/agents/{w.REC_OMEGA}/evals/runs", w.DEV1)):
        body = runs(world, claims, path)
        assert set(body["release_approval"]) == set(ReleaseApproval.model_fields)
        for name in ("pending_approval", "release_evidence", "release_decisions", "release_decisions_truncated"):
            assert name in body


# --- the read scope ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("hidden", [w.REC_BETA, w.GAMMA_ID, w.ROGUE_ID, w.UNTAGGED_ID, w.REC_CROSS])
def test_the_release_of_an_agent_the_caller_does_not_read_answers_as_one_that_does_not_exist(world, hidden):
    unknown = world.call(f"/agents/{w.UNKNOWN_RECORD}/evals/runs", w.APPROVER1)[:2]
    assert unknown[0] == 404
    for claims in (w.DEV1, w.APPROVER1, w.READER1, w.READER0):
        assert world.call(f"/agents/{hidden}/evals/runs", claims)[:2] == unknown
    # Nothing was read of the other tenant's pipeline or histories for them.
    asked = [
        arguments.get("name") for operation, arguments in world.pipelines.calls if operation == "get_pipeline_state"
    ]
    assert PIPELINE_WS2 not in asked
    assert not [key for key in world.dynamo.queried if key.endswith(("ws2/beta-agent", "hub9/hub-tools"))]
    # Twin: whoever reads the agent is answered.
    assert world.get(f"/agents/{w.REC_BETA}/evals/runs", w.DEV2)[1]["release_approval"]["state"] == "waiting"


@pytest.mark.parametrize(
    ("claims", "visible"),
    [
        (w.DEV1, {"parts": ("ws1",), "hub": "altered"}),
        (w.APPROVER1, {"parts": ("ws1",), "hub": "altered"}),
        (w.READER1, {"parts": ("ws1",), "hub": "altered"}),
        (w.DEV2, {"parts": ("ws2",), "hub": None}),
        (w.READER0, {"parts": (), "hub": None}),
    ],
    ids=["developer-ws1", "approver-ws1", "readonly-ws1", "developer-ws2", "readonly-no-tenant"],
)
def test_what_a_scoped_caller_receives_does_not_depend_on_what_it_may_not_read(monkeypatch, claims, visible):
    """The property of ``test_read_scope_routes``, on every route, with release approval switched on."""
    whole = _answers(World(monkeypatch, release=True), claims)
    reduced = _answers(World(monkeypatch, release=True, **visible), claims)
    assert whole.keys() == reduced.keys() and len(whole) > 60
    for key in whole:
        assert whole[key] == reduced[key], key
    if claims in (w.DEV1, w.APPROVER1, w.READER1):
        assert whole[(ALPHA, "")][1]["release_approval"]["state"] == "waiting"  # not the equality of two empty answers
    # Twin: a fleet reader does notice the difference.
    fleet = _answers(World(monkeypatch, release=True), w.SECURITY)
    assert fleet != _answers(World(monkeypatch, release=True, **visible), w.SECURITY)


@pytest.mark.parametrize(
    ("claims", "tenant", "path"), [(w.DEV1, "ws1", ALPHA), (w.DEV2, "ws2", BETA)], ids=["ws1", "ws2"]
)
def test_a_scoped_answer_equals_the_answer_of_a_fleet_that_holds_only_the_callers_tenants(
    monkeypatch, claims, tenant, path
):
    scoped = _answers(World(monkeypatch, release=True, foreign_link=False, cross=False), claims)
    alone = World(
        monkeypatch,
        release=True,
        parts=(tenant,),
        tenants=(tenant,),
        hub=None,
        foreign_link=False,
        cross=False,
        read_scope="fleet",
    )
    unscoped = _answers(alone, claims)
    for key in scoped:
        status, body = unscoped[key]
        assert scoped[key] == (status, _without_account_counts(body)), key
    assert scoped[(path, "")][1]["pending_approval"]["execution_id"] == w.RELEASE_WAITING[tenant]


@pytest.mark.parametrize("claims", [w.DEV1, w.APPROVER1, w.READER1], ids=["developer", "approver", "readonly"])
def test_nothing_of_another_tenants_release_reaches_a_caller_of_ws1_on_any_route(monkeypatch, claims):
    text = _everything(World(monkeypatch, release=True, cross=False), claims)
    theirs = (PIPELINE_WS2, w.RELEASE_WAITING["ws2"], w.RELEASE_EARLIER["ws2"], "proposal-ws2-0001", "releaser-of-ws2")
    assert _present(text, WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS + theirs) == []
    # Its own release is there: the canary is not passing on an empty answer.
    mine = (PIPELINE_WS1, w.RELEASE_WAITING["ws1"], "proposal-ws1-0001", "releaser-of-ws1")
    assert _present(text, mine) == list(mine)


def test_nothing_of_another_tenants_release_reaches_a_caller_of_ws2_and_everything_reaches_a_fleet_reader(world):
    text = _everything(world, w.DEV2)
    theirs = (PIPELINE_WS1, w.RELEASE_WAITING["ws1"], "proposal-ws1-0001", "releaser-of-ws1")
    assert _present(text, WS1_WORDS + NOBODYS_WORDS + CROSS_WORDS + theirs) == []
    mine = (PIPELINE_WS2, w.RELEASE_WAITING["ws2"], "proposal-ws2-0001", "releaser-of-ws2")
    assert _present(text, mine) == list(mine)
    # Twin: a fleet reader is shown both releases.
    fleet = _everything(world, w.SECURITY)
    assert _present(fleet, theirs + mine) == list(theirs + mine)
    # The pipeline of the third tenant, which no agent belongs to, is shown to nobody and never asked.
    assert w.release_pipeline("hub9", "hub-tools") not in fleet
    asked = {
        arguments.get("name") for operation, arguments in world.pipelines.calls if operation == "get_pipeline_state"
    }
    assert asked == {PIPELINE_WS1, PIPELINE_WS2}
