# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Release approval, the pure part: the rules REL-01 to REL-04, what a pipeline's state says, and what a release reads.

Every refusal has its positive twin beside it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from portal_api import authorities, release
from portal_api.actions import audit_writer
from portal_api.actions import release as release_calls
from portal_api.aws import audit as audit_reader
from portal_api.aws import pipeline_state, pipelines
from portal_api.config import RELEASE_APPROVER_ROLE, ConfigError, load_settings
from portal_api.models.portal import AuditEvent
from portal_api.models.release import ReleaseDecisionInput
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION
from tests.fakes import FakeDynamo
from tests.release_fakes import FakeCodePipeline, workload_stages

TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
EXECUTION = "0a1b2c3d-0000-4000-8000-00000000000a"
OTHER_EXECUTION = "0a1b2c3d-0000-4000-8000-00000000000b"
APPROVAL_RUN = "0a1b2c3d-0000-4000-8000-0000000000aa"  # the action execution of an approval that waits
GATE_OK = release.GateRun(found=True, status="Succeeded")


def decide(**overrides: Any) -> release.ReleaseDecision:
    """One approval that every rule lets through, with whatever a test changes."""
    values: dict[str, Any] = {
        "action": "approve",
        "role": "approver",
        "principal_id": "ann-1",
        "pipeline_tenants": {"ws1"},
        "held_tenants": ("ws1",),
        "holds_all_tenants": False,
        "waiting_execution_id": EXECUTION,
        "reviewed_execution_id": EXECUTION,
        "approved_proposers": frozenset(),
        "has_gate": True,
        "gate": GATE_OK,
        "evidence_attested": False,
    }
    values.update(overrides)
    return release.evaluate(**values)


# --- REL-01: the role, and the tenants of the pipeline ---------------------------------------------------


@pytest.mark.parametrize(
    ("role", "may"),
    [
        ("approver", True),
        ("security", True),
        ("platform", True),
        ("sre", False),
        ("finops", False),
        ("developer", False),
        ("readonly", False),
    ],
)
def test_which_role_may_decide_a_release(role, may):
    for action in release.ACTIONS:
        decision = decide(role=role, action=action)
        assert decision.allowed is may
        if not may:
            assert decision.status == 403 and "REL-01-N" in decision.reason and f"'{role}'" in decision.reason
    assert (role in authorities.RELEASE_APPROVER_ROLES) is may
    # The roles are those that decide a registration, not those that release a contained Runtime.
    assert authorities.RELEASE_APPROVER_ROLES == authorities.APPROVER_ROLES != authorities.RELEASE_ROLES


def test_the_caller_holds_every_tenant_of_the_pipeline():
    refused = decide(held_tenants=("ws2",))
    assert (refused.allowed, refused.status) == (False, 403) and "REL-01-N" in refused.reason
    assert decide(held_tenants=("ws1", "ws2")).allowed  # twin: the tenant is among those held
    # A pipeline that cells of two tenants name: one of the two is not enough, both are.
    shared = {"ws1", "ws2"}
    assert "REL-01-N" in decide(pipeline_tenants=shared, held_tenants=("ws1",)).reason
    assert "REL-01-N" in decide(pipeline_tenants=shared, held_tenants=("ws2",)).reason
    assert decide(pipeline_tenants=shared, held_tenants=("ws2", "ws1")).allowed
    # platform holds every tenant, and no other role does by its role alone.
    assert decide(role="platform", pipeline_tenants=shared, held_tenants=(), holds_all_tenants=True).allowed
    assert not decide(role="security", pipeline_tenants=shared, held_tenants=()).allowed
    # A pipeline no cell names has no tenant: that is a mistake, and it is refused for everybody.
    nobody = decide(role="platform", pipeline_tenants=frozenset(), holds_all_tenants=True)
    assert not nobody.allowed and "fail closed" in nobody.reason
    # The refusal names no tenant and no pipeline.
    assert "ws1" not in refused.reason and "ws2" not in refused.reason


def test_the_rules_fail_closed_on_what_they_do_not_know():
    assert not decide(action="override").allowed and "unknown action" in decide(action="override").reason
    assert not decide(principal_id="").allowed and not decide(role="").allowed
    assert decide().allowed  # twin


# --- REL-02: an approval waits, and it is the one that was reviewed --------------------------------------


def test_a_decision_is_about_the_execution_that_was_reviewed():
    for action in release.ACTIONS:
        nothing = decide(action=action, waiting_execution_id=None)
        assert (nothing.allowed, nothing.status, nothing.reason) == (False, 409, release.NOTHING_WAITS)
        another = decide(action=action, reviewed_execution_id=OTHER_EXECUTION)
        assert (another.allowed, another.status, another.reason) == (False, 409, release.ANOTHER_EXECUTION)
        cannot = decide(action=action, waiting_execution_id=None, undecidable=True)
        assert (cannot.allowed, cannot.status, cannot.reason) == (False, 409, release.NOT_DECIDABLE)
        assert not decide(action=action, reviewed_execution_id="").allowed
        assert decide(action=action).allowed  # twin: the execution that waits is the one that was reviewed
    for reason in (release.NOTHING_WAITS, release.ANOTHER_EXECUTION, release.NOT_DECIDABLE, release.ANSWERED_MEANWHILE):
        assert "REL-02-N" in reason
    # Neither execution id is in a refusal: one of them is the caller's own words.
    assert EXECUTION not in decide(reviewed_execution_id=OTHER_EXECUTION).reason
    assert OTHER_EXECUTION not in decide(reviewed_execution_id=OTHER_EXECUTION).reason


# --- REL-03: the proposer of an approved change does not approve its release ------------------------------


def test_the_proposer_of_an_approved_change_cannot_approve_and_may_reject():
    refused = decide(approved_proposers=frozenset({"ann-1", "someone-else"}))
    assert (refused.allowed, refused.status, refused.reason) == (False, 403, release.PROPOSER_REFUSED)
    assert "REL-03-N" in refused.reason and "30 days" in refused.reason
    # Twins: the same person rejects, and another person approves.
    assert decide(action="reject", approved_proposers=frozenset({"ann-1"})).allowed
    assert decide(principal_id="ann-3", approved_proposers=frozenset({"ann-1"})).allowed
    # The platform role does not bypass it.
    platform = {"role": "platform", "holds_all_tenants": True, "held_tenants": ()}
    assert not decide(principal_id="pat-1", approved_proposers=frozenset({"pat-1"}), **platform).allowed
    assert decide(principal_id="pat-1", approved_proposers=frozenset({"ann-1"}), **platform).allowed


def test_who_proposed_must_be_known_before_an_approval_is_taken():
    unknown = decide(approved_proposers=None)
    assert (unknown.allowed, unknown.status, unknown.reason) == (False, 409, release.PROPOSERS_NOT_KNOWN)
    assert "REL-03-N" in unknown.reason
    # Twins: nobody proposed anything, and a rejection needs none of it.
    assert decide(approved_proposers=frozenset()).allowed
    assert decide(action="reject", approved_proposers=None).allowed


# --- REL-04: the evaluation gate of the execution, or the attestation ------------------------------------


@pytest.mark.parametrize("status", ["Failed", "InProgress", "Abandoned", None])
def test_an_approval_needs_the_evaluation_gate_of_the_execution_to_have_succeeded(status):
    refused = decide(gate=release.GateRun(found=True, status=status))
    assert (refused.allowed, refused.status) == (False, 403) and "REL-04-N" in refused.reason
    assert (status or "not known") in refused.reason
    # An attestation never stands in for a gate that did not succeed.
    assert not decide(gate=release.GateRun(found=True, status=status), evidence_attested=True).allowed
    # Twins: the same execution can be rejected, and with the gate succeeded it can be approved.
    assert decide(action="reject", gate=release.GateRun(found=True, status=status)).allowed
    assert decide(gate=GATE_OK).allowed


def test_a_gate_that_did_not_run_or_was_not_read_stops_an_approval():
    absent = decide(gate=release.GateRun(found=False))
    assert (absent.allowed, absent.status, absent.reason) == (False, 403, release.GATE_DID_NOT_RUN)
    for not_read in (None, release.GateRun(found=True, status="Succeeded", complete=False)):
        refused = decide(gate=not_read)
        assert (refused.allowed, refused.status, refused.reason) == (False, 409, release.GATE_NOT_READ)
        assert decide(action="reject", gate=not_read).allowed  # twin
    assert not release.GateRun(found=True, status="Succeeded", complete=False).succeeded
    assert GATE_OK.succeeded and not release.GateRun(found=False).succeeded


def test_a_pipeline_without_a_gate_is_approved_only_with_the_attestation():
    refused = decide(has_gate=False, gate=None)
    assert (refused.allowed, refused.status, refused.reason) == (False, 403, release.NOT_ATTESTED)
    assert "REL-04-N" in refused.reason and "evidence_attested" in refused.reason
    attested = decide(has_gate=False, gate=None, evidence_attested=True)  # twin
    assert attested.allowed and "evidence attested" in attested.reason and "REL-04-P" in attested.reason
    # A rejection needs no attestation.
    assert decide(action="reject", has_gate=False, gate=None).allowed


# --- the order of the rules, and what an allowed decision records ----------------------------------------


def test_the_rules_are_applied_in_their_order_and_the_first_that_fails_decides():
    everything_wrong = {
        "role": "developer",
        "held_tenants": ("ws2",),
        "waiting_execution_id": None,
        "approved_proposers": frozenset({"ann-1"}),
        "gate": release.GateRun(found=True, status="Failed"),
    }
    assert "REL-01-N" in decide(**everything_wrong).reason and "role" in decide(**everything_wrong).reason
    everything_wrong["role"] = "approver"
    assert decide(**everything_wrong).reason == release.TENANT_REFUSED
    everything_wrong["held_tenants"] = ("ws1",)
    assert "REL-02-N" in decide(**everything_wrong).reason
    everything_wrong["waiting_execution_id"] = EXECUTION
    assert "REL-03-N" in decide(**everything_wrong).reason
    everything_wrong["approved_proposers"] = frozenset()
    assert "REL-04-N" in decide(**everything_wrong).reason
    everything_wrong["gate"] = GATE_OK
    assert decide(**everything_wrong).allowed


def test_an_allowed_decision_names_each_rule_that_held():
    approved = decide().reason
    for rule in ("REL-01-P", "REL-02-P", "REL-03-P", "REL-04-P"):
        assert rule in approved
    assert approved.startswith("approval of the production release") and "evaluation gate" in approved
    rejected = decide(action="reject").reason
    assert rejected.startswith("rejection of the production release")
    assert "REL-01-P" in rejected and "REL-02-P" in rejected and "REL-03" not in rejected and "REL-04" not in rejected
    # No refusal and no allowed reason carries a dash that is not a hyphen.
    texts = [value for name, value in vars(release).items() if name.isupper() and isinstance(value, str)]
    assert len(texts) > 12 and all(
        "\u2014" not in said and "\u2013" not in said for said in (*texts, approved, rejected)
    )


# --- what a pipeline's state says ------------------------------------------------------------------------


def state_of(pipeline: FakeCodePipeline, name: str = "p") -> dict[str, Any]:
    return pipeline.get_pipeline_state(name=name)


def test_an_approval_that_waits_is_read_from_the_state_without_its_token():
    service = FakeCodePipeline()
    service.add("p")
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True)  # nothing ran yet
    execution = service.start("p")
    state = state_of(service)
    found = release.approval_state(state)
    # The state holds no time for an approval that still waits (measured on a deployed pipeline):
    # what it names is the approval's own action execution, by which its start is found.
    assert found.waiting == release.Waiting("Prod", "ProdApproval", execution, None, service.approval("p").run_id)
    assert (found.undecidable, found.has_gate) == (False, True)
    token = service.approval("p").token
    assert token and release.approval_token(state, found.waiting) == token
    # Nothing that is kept or shown of the state holds the token.
    assert token not in repr(found) and token not in json.dumps(found.waiting.__dict__)
    # The other production approval name is read the same way.
    service.add("g", workload_stages("ProdGatewayApproval", gate=False))
    service.start("g")
    gateway = release.approval_state(state_of(service, "g"))
    assert (gateway.waiting.action, gateway.has_gate) == ("ProdGatewayApproval", False)


def test_an_approval_that_is_answered_no_longer_waits():
    service = FakeCodePipeline()
    service.add("p")
    service.start("p")
    token = service.approval("p").token
    service.put_approval_result(
        pipelineName="p",
        stageName="Prod",
        actionName="ProdApproval",
        result={"status": "Approved", "summary": "ok"},
        token=token,
    )
    assert release.approval_state(state_of(service)).waiting is None


def test_only_the_production_approval_counts():
    """An approval that waits in another stage, or under another name, is not the one the portal decides."""
    stages = (("RegistryRoles", ("GatewayPermissionReady",)), ("Prod", ("EvaluationGate", "ProdApproval")))
    service = FakeCodePipeline()
    service.add("p", stages)
    service.pipelines["p"].executions.append(_execution("e-1", "RegistryRoles"))
    service.run("p", "e-1", "RegistryRoles", "GatewayPermissionReady", "InProgress")
    assert service.pipelines["p"].runs[-1].token  # it does wait, with a token
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, False, True)
    # A manual approval of another name in the production stage.
    service.add("q", (("Prod", ("SecurityReview",)),))
    service.pipelines["q"].executions.append(_execution("e-2", "Prod"))
    service.run("q", "e-2", "Prod", "SecurityReviewApproval", "InProgress")
    assert release.approval_state(state_of(service, "q")).waiting is None
    # And a stage of another name that holds an action of the right one.
    service.add("r", (("Staging", ("ProdApproval",)),))
    service.pipelines["r"].executions.append(_execution("e-3", "Staging"))
    service.run("r", "e-3", "Staging", "ProdApproval", "InProgress")
    assert release.approval_state(state_of(service, "r")).waiting is None


def _execution(execution_id: str, stage: str) -> Any:
    from tests.release_fakes import T0, Execution

    return Execution(execution_id, "InProgress", T0, "rev", "summary", stage)


def test_an_approval_that_cannot_be_decided_here_is_said_and_not_taken_for_none():
    # A pipeline that runs its executions in parallel: an approval is in progress, and no token is given.
    service = FakeCodePipeline()
    service.add("p", parallel=True)
    service.start("p")
    assert release.approval_state(state_of(service)) == release.ApprovalState(None, True, True)
    # Two production approvals in progress at once.
    service.add("two", (("Prod", ("ProdGatewayApproval", "ProdApproval")),))
    service.start("two")
    assert release.approval_state(state_of(service, "two")) == release.ApprovalState(None, True, False)
    # A token that is not one, and a stage that names no execution.
    service.add("odd")
    service.start("odd")
    state = state_of(service, "odd")
    prod = next(stage for stage in state["stageStates"] if stage["stageName"] == "Prod")
    approval = next(action for action in prod["actionStates"] if action["actionName"] == "ProdApproval")
    for broken in ("not-a-token", "", None, 7):
        approval["latestExecution"]["token"] = broken
        assert release.approval_state(state) == release.ApprovalState(None, True, True), broken
    approval["latestExecution"]["token"] = str(uuid.uuid4())
    assert release.approval_state(state).waiting is not None  # twin
    del prod["latestExecution"]
    assert release.approval_state(state) == release.ApprovalState(None, True, True)


def test_a_state_of_any_shape_is_read_without_an_error():
    for state in (
        {},
        None,
        [],
        {"stageStates": None},
        {"stageStates": "Prod"},
        {"stageStates": ["x", {"stageName": "Prod", "actionStates": [None, 3]}]},
        {"stageStates": [{"stageName": "Prod", "latestExecution": "e", "actionStates": "ProdApproval"}]},
        {
            "stageStates": [
                {"stageName": "Prod", "actionStates": [{"actionName": "ProdApproval", "latestExecution": 1}]}
            ]
        },
    ):
        assert release.approval_state(state) == release.ApprovalState(None, False, False), state
    # An approval that is in progress in a stage whose own execution is not said: it cannot be decided here.
    odd = {"stageStates": [{"stageName": "Prod", "latestExecution": "e", "actionStates": [_waiting_action()]}]}
    assert release.approval_state(odd) == release.ApprovalState(None, True, False)
    gate_elsewhere = {"stageStates": [{"stageName": "Nonprod", "actionStates": [{"actionName": "EvaluationGate"}]}]}
    assert release.approval_state(gate_elsewhere).has_gate is True
    assert release.GATE_ACTION == pipelines.EVALUATION_GATE_ACTION


def _waiting_action() -> dict[str, Any]:
    return {"actionName": "ProdApproval", "latestExecution": {"status": "InProgress", "token": str(uuid.uuid4())}}


def test_the_token_is_handed_out_only_for_the_approval_that_was_read():
    service = FakeCodePipeline()
    service.add("p")
    execution = service.start("p")
    state = state_of(service)
    waiting = release.approval_state(state).waiting
    for other in (
        release.Waiting("Prod", "ProdGatewayApproval", execution, None),
        release.Waiting("Prod", "ProdApproval", OTHER_EXECUTION, None),
        release.Waiting("Build", "ProdApproval", execution, None),
    ):
        assert release.approval_token(state, other) is None
    assert release.approval_token(state, waiting) == service.approval("p").token


# --- the two reads of a pipeline -------------------------------------------------------------------------


def test_the_reader_drops_the_token_and_the_decider_keeps_it():
    service = FakeCodePipeline()
    service.add("p")
    service.start("p")
    token = service.approval("p").token
    assert token not in repr(pipeline_state.read(service, "p"))
    found, handed = pipeline_state.read_for_decision(service, "p")
    assert found == pipeline_state.read(service, "p") and handed == token
    service.add("idle")
    assert pipeline_state.read_for_decision(service, "idle") == (release.ApprovalState(None, False, True), None)


@pytest.mark.parametrize("newest_first", [False, True])
def test_the_newest_run_of_the_gate_in_the_execution_counts(newest_first):
    service = FakeCodePipeline()
    service.newest_actions_first = newest_first
    service.page_size = 2  # the runs come in several pages
    service.add("p")
    execution = service.start("p", gate="Failed", gate_summary="regression pass rate 40 %")
    failed = pipeline_state.gate_run(service, "p", execution)
    assert (failed.found, failed.status, failed.summary, failed.succeeded) == (
        True,
        "Failed",
        "regression pass rate 40 %",
        False,
    )
    # The stage is retried: the gate runs again in the same execution, and that run counts.
    service.run("p", execution, "Prod", "EvaluationGate", "Succeeded", summary="regression pass rate 99 %")
    again = pipeline_state.gate_run(service, "p", execution)
    assert (again.status, again.summary, again.succeeded) == ("Succeeded", "regression pass rate 99 %", True)
    assert again.started_at > failed.started_at
    # Another execution's gate is not this one's.
    other = service.start("p", gate=None)
    assert pipeline_state.gate_run(service, "p", other) == release.GateRun(found=False)
    asked = [arguments for operation, arguments in service.calls if operation == "list_action_executions"]
    assert {call["filter"]["pipelineExecutionId"] for call in asked} == {execution, other}
    assert all(call["PaginationConfig"] == {"MaxItems": pipeline_state.MAX_ACTION_EXECUTIONS} for call in asked)


def test_a_list_of_actions_that_was_cut_is_not_taken_for_the_whole(monkeypatch):
    service = FakeCodePipeline()
    service.add("p")
    execution = service.start("p")
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 3)  # the gate is the fifth run of the execution
    cut = pipeline_state.gate_run(service, "p", execution)
    assert (cut.found, cut.complete, cut.succeeded) == (False, False, False)
    assert release.gate_refusal(has_gate=True, gate=cut, evidence_attested=True).reason == release.GATE_NOT_READ
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 1000)
    assert pipeline_state.gate_run(service, "p", execution).succeeded  # twin


# --- the three requests, against the model of the pinned SDK ---------------------------------------------


def _sdk_client() -> Any:
    return boto3.client("codepipeline", region_name=REGION, aws_access_key_id="test", aws_secret_access_key="test")


def _state_as_the_sdk_returns_it(token: str) -> dict[str, Any]:
    return {
        "pipelineName": "p",
        "pipelineVersion": 3,
        "created": NOW,
        "updated": NOW,
        "stageStates": [
            {
                "stageName": "Source",
                "latestExecution": {"pipelineExecutionId": EXECUTION, "status": "Succeeded"},
                "actionStates": [{"actionName": "Source", "latestExecution": {"status": "Succeeded"}}],
            },
            {
                "stageName": "Prod",
                "inboundTransitionState": {"enabled": True},
                "latestExecution": {"pipelineExecutionId": EXECUTION, "status": "InProgress"},
                "actionStates": [
                    {
                        "actionName": "EvaluationGate",
                        "latestExecution": {
                            "actionExecutionId": str(uuid.uuid4()),
                            "status": "Succeeded",
                            "lastStatusChange": NOW,
                            "externalExecutionId": "build:1",
                        },
                    },
                    {
                        # As measured on a deployed pipeline: an approval that waits holds no lastStatusChange.
                        "actionName": "ProdApproval",
                        "latestExecution": {"actionExecutionId": APPROVAL_RUN, "status": "InProgress", "token": token},
                    },
                    {"actionName": "CanaryDeploy"},
                ],
            },
        ],
    }


def test_the_state_of_a_pipeline_is_asked_for_and_read_as_the_pinned_sdk_models_it():
    """The stubber refuses a request or an answer that is not of the service model."""
    client, token = _sdk_client(), str(uuid.uuid4())
    with Stubber(client) as stubber:
        stubber.add_response("get_pipeline_state", _state_as_the_sdk_returns_it(token), {"name": "p"})
        found = pipeline_state.read(client, "p")
        stubber.add_response("get_pipeline_state", _state_as_the_sdk_returns_it(token), {"name": "p"})
        again, handed = pipeline_state.read_for_decision(client, "p")
        stubber.assert_no_pending_responses()
    assert (
        found
        == again
        == release.ApprovalState(release.Waiting("Prod", "ProdApproval", EXECUTION, None, APPROVAL_RUN), False, True)
    )
    assert handed == token and token not in repr(found)
    # The token is of the form the model gives it, which is the one the rules take.
    pattern = client.meta.service_model.shape_for("ApprovalToken").metadata["pattern"]
    assert re.fullmatch(pattern, token) and release._TOKEN.pattern == pattern
    assert client.meta.service_model.shape_for("PipelineExecutionId").metadata["pattern"] == pattern
    assert release.EXECUTION_ID_PATTERN == f"^{pattern}$"


def test_the_actions_of_an_execution_are_asked_for_and_paged_as_the_pinned_sdk_models_them(monkeypatch):
    client = _sdk_client()

    def action(name: str, status: str, minute: int, summary: str | None = None) -> dict[str, Any]:
        return {
            "pipelineExecutionId": EXECUTION,
            "actionExecutionId": str(uuid.uuid4()),
            "pipelineVersion": 3,
            "stageName": "Prod",
            "actionName": name,
            "startTime": NOW + dt.timedelta(minutes=minute),
            "lastUpdateTime": NOW + dt.timedelta(minutes=minute + 1),
            "status": status,
            "output": {"executionResult": {"externalExecutionSummary": summary} if summary else {}},
        }

    asked = {"pipelineName": "p", "filter": {"pipelineExecutionId": EXECUTION}}
    first = {"actionExecutionDetails": [action("EvaluationGate", "Failed", 0, "40 %")], "nextToken": "more"}
    second = {
        "actionExecutionDetails": [action("Synth", "Succeeded", 1), action("EvaluationGate", "Succeeded", 5, "99 %")]
    }
    with Stubber(client) as stubber:
        stubber.add_response("list_action_executions", first, asked)
        stubber.add_response("list_action_executions", second, {**asked, "nextToken": "more"})
        gate = pipeline_state.gate_run(client, "p", EXECUTION)
        stubber.assert_no_pending_responses()
    assert (gate.found, gate.status, gate.summary, gate.complete) == (True, "Succeeded", "99 %", True)
    assert (gate.started_at, gate.finished_at) == ("2026-11-30T12:05:00Z", "2026-11-30T12:06:00Z")
    # A list that the limit cut short says so: the SDK's page iterator holds a token to go on with.
    monkeypatch.setattr(pipeline_state, "MAX_ACTION_EXECUTIONS", 1)
    with Stubber(client) as stubber:
        stubber.add_response("list_action_executions", second, asked)
        cut = pipeline_state.gate_run(client, "p", EXECUTION)
    assert (cut.found, cut.complete) == (False, False)


def test_the_answer_to_an_approval_is_sent_as_the_pinned_sdk_models_it():
    client, token = _sdk_client(), str(uuid.uuid4())
    summary = release.approval_summary("req-1", "approver", "Reviewed the evidence.")
    sent = {
        "pipelineName": "p",
        "stageName": "Prod",
        "actionName": "ProdApproval",
        "result": {"status": "Approved", "summary": summary},
        "token": token,
    }
    with Stubber(client) as stubber:
        stubber.add_response("put_approval_result", {"approvedAt": NOW}, sent)
        assert release_calls.put_approval_result(client, "p", "Prod", "ProdApproval", token, "Approved", summary) == NOW
        stubber.add_client_error("put_approval_result", "InvalidApprovalTokenException", http_status_code=400)
        with pytest.raises(ClientError) as refused:
            release_calls.put_approval_result(client, "p", "Prod", "ProdApproval", token, "Rejected", summary)
        stubber.assert_no_pending_responses()
    assert not release_calls.may_have_been_applied(refused.value)
    model = client.meta.service_model
    # The two answers, the length of the summary, and the errors the function tells apart.
    assert set(model.shape_for("ApprovalStatus").enum) == set(release.PIPELINE_STATUS.values())
    assert model.shape_for("ApprovalSummary").metadata["max"] == release.SUMMARY_MAX
    errors = {shape.name for shape in model.operation_model("PutApprovalResult").error_shapes}
    assert release_calls.ANSWERED_CODES | release_calls.NOT_THERE_CODES <= errors
    assert release.IN_PROGRESS in model.shape_for("ActionExecutionStatus").enum
    assert release.GATE_SUCCEEDED in model.shape_for("ActionExecutionStatus").enum


# --- the cells a pipeline belongs to ---------------------------------------------------------------------


def cells(*entries: tuple[str, str, str, str | None]) -> Any:
    raw = [
        {
            "tenantId": tenant,
            "agentId": agent,
            "environment": environment,
            "accountId": CELL_ACCOUNT if tenant == "ws1" else OTHER_ACCOUNT,
            "region": REGION,
            "readerRoleArn": f"arn:aws:iam::{CELL_ACCOUNT if tenant == 'ws1' else OTHER_ACCOUNT}:role/reader",
            **({"pipelineName": pipeline} if pipeline else {}),
        }
        for tenant, agent, environment, pipeline in entries
    ]
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(raw)}).cells


def test_whose_a_pipeline_is_comes_from_the_cells_that_name_it():
    configured = cells(
        ("ws1", "travel-agent", "nonprod", "one"),
        ("ws1", "travel-agent", "prod", "one"),
        ("ws2", "claims-agent", "prod", "two"),
        ("ws2", "quiet-agent", "nonprod", None),
        ("ws1", "shared-a", "nonprod", "shared"),
        ("ws2", "shared-b", "nonprod", "shared"),
    )
    assert release.pipeline_tenants(configured, "one") == {"ws1"}
    assert release.pipeline_tenants(configured, "shared") == {"ws1", "ws2"}
    assert release.pipeline_tenants(configured, "nobody's") == frozenset() == release.pipeline_tenants(configured, None)
    # The two cells of one Workstream are one Workstream.
    assert release.pipeline_workstreams(configured, "one") == (("ws1", "travel-agent"),)
    assert release.pipeline_workstreams(configured, "shared") == (("ws1", "shared-a"), ("ws2", "shared-b"))
    assert release.pipeline_workstreams(configured, None) == ()
    assert release.cell_named(configured, "ws1", "travel-agent", "prod").environment == "prod"
    for missing in (
        ("ws2", "travel-agent", "prod"),
        ("ws1", "travel-agent", "staging"),
        ("ws1", "Travel-Agent", "prod"),
    ):
        assert release.cell_named(configured, *missing) is None


# --- what the pipeline is told, and the hash of what a person was shown -----------------------------------


def test_the_summary_names_the_request_and_the_role_and_never_a_person():
    summary = release.approval_summary("req-1", "approver", "Reviewed  the evidence.\nLooks\tfine.")
    assert summary == "Agent Factory Portal request req-1; role approver; Reviewed the evidence. Looks fine."
    long = release.approval_summary(str(uuid.uuid4()), "platform", "x" * 500)
    assert long.endswith("; " + "x" * release.SUMMARY_REASON_MAX) and len(long) <= release.SUMMARY_MAX == 512
    assert len(release.approval_summary("r" * 600, "platform", "y" * 500)) == 512  # never more than the service takes


def test_the_hash_of_the_evidence_is_of_its_facts_and_of_nothing_else():
    evidence = {"agent_id": "a", "risk_reasons": ["X", "Y"], "contained": None, "evidence_sha256": "ignored"}
    found = release.evidence_sha256(evidence)
    canonical = '{"agent_id":"a","contained":null,"risk_reasons":["X","Y"]}'
    assert found == hashlib.sha256(canonical.encode()).hexdigest() and re.fullmatch(r"[0-9a-f]{64}", found)
    assert release.evidence_sha256(dict(reversed(evidence.items()))) == found  # the order of the keys is not a fact
    assert release.evidence_sha256({**evidence, "evidence_sha256": ""}) == found
    assert release.evidence_sha256({**evidence, "contained": True}) != found
    assert release.evidence_sha256({**evidence, "risk_reasons": ["Y", "X"]}) != found


# --- the request body -------------------------------------------------------------------------------------

BODY = {
    "tenant_id": "ws1",
    "environment": "nonprod",
    "execution_id": EXECUTION,
    "reason": "Reviewed the evidence.",
    "evidence_sha256": "ab" * 32,
}


@pytest.mark.parametrize(
    "change",
    [
        {"reason": "too short"},
        {"reason": " " * 30},
        {"reason": "x" * 501},
        {"execution_id": "exec-1"},
        {"execution_id": EXECUTION.upper()},
        {"evidence_sha256": "ab" * 31},
        {"evidence_sha256": "AB" * 32},
        {"environment": "staging"},
        {"tenant_id": "ws1/other"},
        {"tenant_id": ""},
        {"evidence_attested": "perhaps"},
        {"pipeline_name": "another-pipeline"},
        {"action": "ProdApproval"},
        {"token": str(uuid.uuid4())},
    ],
)
def test_a_body_that_is_not_a_decision_is_refused(change):
    with pytest.raises(ValueError):
        ReleaseDecisionInput(**{**BODY, **change})
    assert ReleaseDecisionInput(**BODY).evidence_attested is False  # twin


def test_a_body_names_a_cell_and_never_a_pipeline_a_stage_or_an_action():
    assert set(ReleaseDecisionInput.model_fields) == {
        "tenant_id",
        "environment",
        "execution_id",
        "reason",
        "evidence_sha256",
        "evidence_attested",
    }
    assert ReleaseDecisionInput(**{**BODY, "reason": "  Reviewed the evidence.  "}).reason == "Reviewed the evidence."
    assert (release.REASON_MIN, release.REASON_MAX) == (10, 500)


# --- the proposals a release reads ------------------------------------------------------------------------

NOW = dt.datetime(2026, 11, 30, 12, 0, tzinfo=dt.UTC)


def stamp(days_ago: float, seconds: int = 0) -> str:
    at = NOW - dt.timedelta(days=days_ago) + dt.timedelta(seconds=seconds)
    return at.isoformat(timespec="microseconds").replace("+00:00", "Z")


def proposal_event(
    proposal: str,
    proposer: str | None,
    days_ago: float,
    *,
    phase: str = "result",
    outcome: str = "allowed",
    action: str = audit_reader.PROPOSAL_APPROVE,
    request: str | None = None,
    seconds: int = 0,
) -> AuditEvent:
    return AuditEvent(
        event_id=str(uuid.uuid4()),
        request_id=request or f"request-{proposal}",
        at=stamp(days_ago, seconds),
        phase=phase,
        action=action,
        outcome=outcome,
        reason="A second person approved the change.",
        actor_subject="decider-1",
        actor_label="decider-1",
        actor_role="approver",
        tenant_id="ws1",
        agent_id="travel-agent",
        proposal_id=proposal,
        proposed_by=proposer,
    )


def seed(dynamo: FakeDynamo, *events: AuditEvent, tenant: str = "ws1", agent: str = "travel-agent") -> None:
    for event in events:
        audit_writer.put_event(dynamo, TABLE, audit_reader.proposals_key(tenant, agent), event)


def test_the_keys_of_the_two_histories_are_of_the_workstream():
    assert audit_reader.release_key("ws1", "travel-agent") == "RELEASE#ws1/travel-agent"
    assert audit_reader.proposals_key("ws1", "travel-agent") == "PROPOSALS#ws1/travel-agent"
    assert audit_reader.PROPOSAL_APPROVE == "proposal_approve"
    # What an event of either history carries beyond the common fields is read back.
    for name in ("pipeline_name", "execution_id", "approval_action", "evidence_sha256", "evidence_attested"):
        assert name in audit_reader._FIELDS and name in AuditEvent.model_fields
    assert {"proposal_id", "proposed_by"} <= set(audit_reader._FIELDS)


def test_which_events_say_that_a_proposal_was_approved():
    events = [
        proposal_event("p-result", "dev-1", 1),
        proposal_event("p-intent-only", "dev-2", 2, phase="intent"),
        # The approval failed: its intent was allowed, and its result says that it was not taken.
        proposal_event("p-failed", "dev-3", 3, outcome="failed", request="r-failed", seconds=5),
        proposal_event("p-failed", "dev-3", 3, phase="intent", request="r-failed"),
        proposal_event("p-denied", "dev-4", 4, outcome="denied"),
        proposal_event("p-rejected", "dev-5", 5, action="proposal_reject"),
        proposal_event("p-made", "dev-6", 6, action="proposal_create"),
        # An approval that was taken: its intent does not count a second time.
        proposal_event("p-both", "dev-7", 7, request="r-both", seconds=5),
        proposal_event("p-both", "dev-7", 7, phase="intent", request="r-both"),
    ]
    found = audit_reader.approved_proposals(events)
    assert [(event.proposal_id, event.phase) for event in found] == [
        ("p-result", "result"),
        ("p-intent-only", "intent"),
        ("p-both", "result"),
    ]


def test_the_approvals_of_the_window_are_read_and_nothing_older():
    dynamo = FakeDynamo()
    seed(
        dynamo,
        proposal_event("p-new", "dev-1", 2),
        proposal_event("p-edge", "dev-2", 29.9),
        proposal_event("p-old", "dev-3", 31),
        proposal_event("p-older", "dev-4", 200),
    )
    seed(dynamo, proposal_event("p-other", "dev-9", 1), agent="other-agent")
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert [event.proposal_id for event in found.events] == ["p-new", "p-edge"]
    assert found.settled and found.proposers == {"dev-1", "dev-2"}
    assert dynamo.queried == ["PROPOSALS#ws1/travel-agent"]
    # A Workstream with no proposal at all: nobody, and that is known.
    nothing = audit_reader.read_approved_proposals(dynamo, TABLE, "ws2", "claims-agent", since)
    assert (nothing.events, nothing.settled, nothing.proposers) == ([], True, frozenset())


def test_the_read_stops_once_it_is_past_the_window():
    dynamo = FakeDynamo()
    seed(dynamo, *(proposal_event(f"p-{n}", f"dev-{n}", 40 + n) for n in range(450)))
    seed(dynamo, proposal_event("p-new", "dev-new", 1))
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert found.settled and found.proposers == {"dev-new"}
    # One page of the newest events was enough: the 450 older ones were not followed to their end.
    assert dynamo.pages_read == 1 and dynamo.items_read == audit_reader.PAGE_SIZE


def test_a_history_that_does_not_say_who_proposed_is_not_taken_for_nobody():
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    # An approval that names no proposer.
    dynamo = FakeDynamo()
    seed(dynamo, proposal_event("p-anonymous", None, 1), proposal_event("p-named", "dev-1", 2))
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert not found.settled and found.proposers == {"dev-1"}
    # More events inside the window than a decision reads.
    crowded = FakeDynamo()
    more = audit_reader.MAX_DECISION_EVENTS + 50
    seed(crowded, *(proposal_event(f"p-{n}", f"dev-{n}", 1, seconds=n) for n in range(more)))
    found = audit_reader.read_approved_proposals(crowded, TABLE, "ws1", "travel-agent", since)
    assert not found.settled and crowded.items_read == audit_reader.MAX_DECISION_EVENTS
    # Twin: a history whose events of the window were all read, with an older one behind them.
    roomy = FakeDynamo()
    seed(roomy, *(proposal_event(f"p-{n}", f"dev-{n}", 1, seconds=n) for n in range(30)))
    seed(roomy, proposal_event("p-old", "dev-old", 45))
    found = audit_reader.read_approved_proposals(roomy, TABLE, "ws1", "travel-agent", since)
    assert found.settled and len(found.proposers) == 30


def test_an_approval_whose_time_cannot_be_read_counts_as_inside_the_window():
    dynamo = FakeDynamo()
    event = proposal_event("p-odd", "dev-odd", 1).model_copy(update={"at": "not-a-time"})
    seed(dynamo, event)
    since = NOW - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
    found = audit_reader.read_approved_proposals(dynamo, TABLE, "ws1", "travel-agent", since)
    assert found.proposers == {"dev-odd"}


# --- the setting that switches the feature on ----------------------------------------------------------------


def test_the_feature_is_on_only_when_the_deployment_says_true():
    assert load_settings(BASE_ENV).release_approval is False
    for off in ("", "  ", "false"):
        assert load_settings({**BASE_ENV, "PORTAL_RELEASE_APPROVAL": off}).release_approval is False
    assert load_settings({**BASE_ENV, "PORTAL_RELEASE_APPROVAL": "true"}).release_approval is True
    for wrong in ("True", "1", "yes", "on", "TRUE", "enabled"):
        with pytest.raises(ConfigError, match="PORTAL_RELEASE_APPROVAL must be true or false, or not set"):
            load_settings({**BASE_ENV, "PORTAL_RELEASE_APPROVAL": wrong})


# --- what the other areas were told ----------------------------------------------------------------------

BLUEPRINT = Path(__file__).resolve().parents[4]
CONSTRUCTS = BLUEPRINT / "packages" / "agent-factory-portal" / "src"


def test_the_names_agree_with_the_stack_that_deploys_the_function():
    """The stage, the two actions, the function's part and the variable, as the infrastructure package writes them.

    Skipped in a copy of the API without the blueprint around it.
    """
    actions, api = CONSTRUCTS / "portal-actions-construct.ts", CONSTRUCTS / "portal-api-construct.ts"
    if not actions.is_file() or not api.is_file():
        pytest.skip("the infrastructure package is not beside this copy of the API")
    source = actions.read_text(encoding="utf-8")
    if "PORTAL_RELEASE_APPROVAL_STAGE" not in source:
        pytest.skip("the infrastructure package has no release approval yet")

    def constant(text: str, name: str) -> str:
        return re.search(rf"export const {name}(?:: [^=]+)? = (.+?);", text, re.S).group(1)

    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVAL_STAGE")) == release.APPROVAL_STAGE
    assert tuple(json.loads(constant(source, "PORTAL_RELEASE_APPROVAL_ACTIONS"))) == release.APPROVAL_ACTIONS
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_ACTION_ROLE")) == RELEASE_APPROVER_ROLE
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_HANDLER")) == "release_approver_handler.handler"
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_FILE")) == "release_approver_handler.py"
    assert (Path(__file__).resolve().parents[1] / "release_approver_handler.py").is_file()
    # The partitions its role may write and read are the ones the code writes and reads.
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_AUDIT_KEYS")) == ["RELEASE#*"]
    assert audit_reader.release_key("t", "a").startswith("RELEASE#")
    assert audit_reader.proposals_key("t", "a").startswith("PROPOSALS#")
    assert json.loads(constant(source, "PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS")) == ["PROPOSALS#*"]
    # The two figures the contract documents state about how the function is deployed.
    settings = api.read_text(encoding="utf-8")
    budget = constant(source, "PORTAL_RELEASE_ROUTE_THROTTLE")
    if not budget.startswith("{"):
        budget = constant(settings, budget)  # it is another budget of the stack, by name
    rate, burst = (int(re.search(rf"{name}: ([0-9]+)", budget).group(1)) for name in ("rateLimit", "burstLimit"))
    concurrency = int(constant(source, "PORTAL_RELEASE_APPROVER_CONCURRENCY"))
    api_root = Path(__file__).resolve().parents[1]
    for document in ("RELEASE_CONTRACT.md", "README.md"):
        said = " ".join((api_root / document).read_text(encoding="utf-8").split())
        assert f"{rate} requests per second, burst {burst}" in said, (document, rate, burst)
    assert concurrency == 2 and "at most two requests side by side" in " ".join(
        (api_root / "RELEASE_CONTRACT.md").read_text(encoding="utf-8").split()
    )
    # What the read function is told while the feature is on.
    from portal_api import config

    assert json.loads(constant(settings, "PORTAL_RELEASE_APPROVAL_VARIABLE")) == "PORTAL_RELEASE_APPROVAL"
    assert json.loads(constant(settings, "PORTAL_FEATURE_ON")) == config.FEATURE_ON == "true"
    assert "PORTAL_RELEASE_APPROVAL" in config._CONFIG_KEYS
