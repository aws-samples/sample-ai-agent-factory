# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The release approval function through its Lambda handler, with a stand-in pipeline service and audit table.

Every refusal has its positive twin, in the same test or right beside it.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ReadTimeoutError
from fastapi.routing import iter_route_contexts
from mangum import Mangum

from portal_api import release
from portal_api.actions import app as actions_app
from portal_api.actions import audit_writer, release_flow
from portal_api.actions import release as release_calls
from portal_api.app import create_app
from portal_api.aws import audit as audit_reader
from portal_api.aws.session import BOTO_CONFIG
from portal_api.config import ConfigError, load_action_settings
from portal_api.models.portal import AuditEvent
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION
from tests.fakes import FakeDynamo, client_error
from tests.release_fakes import (
    FUNCTION_ROLE,
    HAND_OFF,
    FakeCodePipeline,
    blueprint_stages,
    other_approvals,
    workload_stages,
)
from tests.test_api import event
from tests.test_sweeper_role import LeadingKeys

ROOT = Path(__file__).resolve().parent.parent
TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
PROD_ACCOUNT = "555555555555"
PIPELINE_ONE = "agenticai-workload-ws1-travel-agent"  # an evaluation gate, and ProdApproval
PIPELINE_TWO = "agenticai-workload-ws2-claims-agent"  # no evaluation gate, and ProdGatewayApproval
PIPELINE_SHARED = "agenticai-workload-shared"  # named by a cell of ws1 and by a cell of ws2


def cell(tenant: str, agent: str, environment: str, account: str, pipeline: str | None = None) -> dict[str, Any]:
    return {
        "tenantId": tenant,
        "agentId": agent,
        "environment": environment,
        "accountId": account,
        "region": REGION,
        "readerRoleArn": f"arn:aws:iam::{account}:role/agenticai-portal-reader",
        "externalId": "portal-ext-id",
        **({"pipelineName": pipeline} if pipeline else {}),
    }


CELLS = [
    cell("ws1", "travel-agent", "nonprod", CELL_ACCOUNT, PIPELINE_ONE),
    cell("ws1", "travel-agent", "prod", PROD_ACCOUNT, PIPELINE_ONE),
    cell("ws2", "claims-agent", "prod", OTHER_ACCOUNT, PIPELINE_TWO),
    cell("ws2", "quiet-agent", "nonprod", OTHER_ACCOUNT),
    cell("ws1", "shared-a", "nonprod", CELL_ACCOUNT, PIPELINE_SHARED),
    cell("ws2", "shared-b", "nonprod", OTHER_ACCOUNT, PIPELINE_SHARED),
]
# The approvals the function's role may answer: the two names in the stage Prod of each pipeline a cell names.
ALLOWED = {
    f"{pipeline}/Prod/{action}"
    for pipeline in (PIPELINE_ONE, PIPELINE_TWO, PIPELINE_SHARED)
    for action in ("ProdGatewayApproval", "ProdApproval")
}

# approver, tenant ws1; recorded by the verified email
ANN = {"sub": "ann-1", "email": "ann@example.com", "email_verified": True, "cognito:groups": "[approvers]"}
ANN3 = {"sub": "ann-3", "cognito:groups": "[approvers]"}  # a second approver of ws1
ANN2 = {"sub": "ann-2", "cognito:groups": "[approvers2]"}  # approver, tenant ws2
SEC = {"sub": "sec-1", "cognito:groups": "[sec]"}  # security, tenants ws1 and ws2
PAT = {"sub": "pat-1", "cognito:groups": "[platform-admins]"}  # platform, every tenant
DEV = {"sub": "dev-1", "cognito:groups": "[devs]"}
SRE = {"sub": "sre-1", "cognito:groups": "[sre-team]"}
VIEW = {"sub": "view-1", "cognito:groups": "[viewers]"}

REASON = "Reviewed the evidence with the owners."
HASH = "ab" * 32
NOT_FOUND = (404, {"detail": "Agent not found"})


class World:
    """The release approval function over one pipeline service and one audit table."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, start: bool = True) -> None:
        monkeypatch.setenv("PORTAL_CELLS", json.dumps(CELLS))
        monkeypatch.setenv("PORTAL_ACTION_ROLE", "release-approver")
        self.pipelines = FakeCodePipeline()
        self.pipelines.add(PIPELINE_ONE)
        self.pipelines.add(PIPELINE_TWO, workload_stages("ProdGatewayApproval", gate=False))
        self.pipelines.add(PIPELINE_SHARED)
        self.pipelines.allowed = set(ALLOWED)
        self.dynamo: Any = FakeDynamo()
        self.application = actions_app.create_action_app("release-approver")
        self.application.dependency_overrides[actions_app.pipeline_client] = lambda: self.pipelines
        self.application.dependency_overrides[actions_app.approval_client] = lambda: self.pipelines
        self.application.dependency_overrides[actions_app.dynamodb_client] = lambda: self.dynamo
        self.handler = Mangum(self.application, lifespan="off")
        self.answers: list[str] = []  # every answer, as it was sent
        self.execution = self.pipelines.start(PIPELINE_ONE) if start else ""

    def post(
        self,
        action: str = "approve",
        claims: dict | None = ANN,
        agent: str = "travel-agent",
        body: Any = None,
        **changes: Any,
    ) -> tuple[int, Any]:
        if body is None:
            body = {
                "tenant_id": "ws1",
                "environment": "nonprod",
                "execution_id": self.execution,
                "reason": REASON,
                "evidence_sha256": HASH,
                **changes,
            }
        request = event(f"/agents/{agent}/release/{action}", "POST", claims)
        request["body"] = body if isinstance(body, str) else json.dumps(body)
        request["headers"]["content-type"] = "application/json"
        response = self.handler(request, None)
        self.answers.append(response["body"])
        return response["statusCode"], json.loads(response["body"])

    def trail(self) -> list[tuple[str, str, str]]:
        return [(e["action"], e["phase"], e["outcome"]) for e in self.dynamo.events()]

    def puts(self) -> list[dict[str, Any]]:
        """Every answer the function sent to the pipeline service."""
        return [arguments for operation, arguments in self.pipelines.calls if operation == "put_approval_result"]

    def waits(self, pipeline: str = PIPELINE_ONE) -> bool:
        return self.pipelines.approval(pipeline).status == "InProgress"

    def proposal(
        self,
        proposer: str | None,
        days_ago: float = 1,
        *,
        tenant: str = "ws1",
        agent: str = "travel-agent",
        phase: str = "result",
        outcome: str = "allowed",
        request: str | None = None,
    ) -> None:
        """Record the approval of a proposal that ``proposer`` made for a Workstream."""
        at = dt.datetime.now(dt.UTC) - dt.timedelta(days=days_ago, seconds=0 if phase == "result" else 5)
        approved = AuditEvent(
            event_id=str(uuid.uuid4()),
            request_id=request or str(uuid.uuid4()),
            at=at.isoformat(timespec="microseconds").replace("+00:00", "Z"),
            phase=phase,
            action=audit_reader.PROPOSAL_APPROVE,
            outcome=outcome,
            reason="A second person approved the change.",
            actor_subject="decider-1",
            actor_label="decider-1",
            actor_role="approver",
            tenant_id=tenant,
            agent_id=agent,
            proposal_id=f"proposal-{uuid.uuid4().hex[:8]}",
            proposed_by=proposer,
        )
        audit_writer.put_event(self.dynamo, TABLE, audit_reader.proposals_key(tenant, agent), approved)

    def releases(self) -> list[dict[str, str]]:
        """The events of the release histories, oldest first."""
        return [row for row in self.dynamo.events() if row["pk"].startswith("RELEASE#")]

    def stored(self) -> str:
        """Everything the audit table holds, as one text."""
        return json.dumps(list(self.dynamo.items.values()))


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def refusals_logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The refusals the function logged instead of writing them to the audit trail."""
    return [r.getMessage() for r in caplog.records if "not written to the audit trail" in r.getMessage()]


def marks(world: World) -> list[tuple[str, str]]:
    """What the refusals on record are filed under, in the order they were written: (execution, rule)."""
    once = [item for item in world.dynamo.items.values() if item.get("kind") == {"S": "once"}]
    return [(item["state"]["S"], item["rule"]["S"]) for item in once]


def at_a_pause(execution: str) -> str:
    """What a refusal is filed under while the pipeline is paused at a step that holds this execution."""
    return f"paused:{execution}"


# --- a decision that is taken -------------------------------------------------------------------------


def test_an_approver_of_the_tenant_approves_and_the_pipeline_is_told(world):
    code, body = world.post("approve")
    assert code == 200, body
    request_id = body["request_id"]
    summary = f"Agent Factory Portal request {request_id}; role approver; {REASON}"
    assert body == {
        "action": "release_approve",
        "decision": "Approved",
        "outcome": "allowed",
        "reason": REASON,
        "request_id": request_id,
        "tenant_id": "ws1",
        "agent_id": "travel-agent",
        "environment": "nonprod",
        "pipeline_name": PIPELINE_ONE,
        "approval_action": "Prod/ProdApproval",
        "execution_id": world.execution,
        "decided_at": body["decided_at"],
        "summary": summary,
        "evidence_sha256": HASH,
        "audit_complete": True,
    }
    assert body["decided_at"].startswith("2026-11-30T09:")  # when the pipeline service took the answer
    # The pipeline was told once, for the approval the configuration names, and records the function's role.
    assert world.puts() == [
        {
            "pipelineName": PIPELINE_ONE,
            "stageName": "Prod",
            "actionName": "ProdApproval",
            "result": {"status": "Approved", "summary": summary},
        }
    ]
    approval = world.pipelines.approval(PIPELINE_ONE)
    assert (approval.status, approval.summary, approval.updated_by) == ("Succeeded", summary, FUNCTION_ROLE)
    # The summary names the request and the role, never the person.
    assert "ann-1" not in summary and "ann@example.com" not in summary
    # What it read: the state, the declaration (an approval alone asks for it), the proposals of the
    # Workstream, the gate of the execution.
    assert world.pipelines.operations() == [
        "get_pipeline_state",
        "get_pipeline",
        "list_action_executions",
        "put_approval_result",
    ]
    assert world.pipelines.calls[1] == ("get_pipeline", {"name": PIPELINE_ONE})
    assert world.dynamo.queried == ["PROPOSALS#ws1/travel-agent"]
    assert world.dynamo.calls == ["query", "put_item", "put_item"]


def test_an_approval_is_recorded_before_and_after_the_pipeline_is_told(world):
    code, body = world.post("approve")
    assert code == 200
    intent, result = world.dynamo.events()
    common = {
        "pk": "RELEASE#ws1/travel-agent",
        "request_id": body["request_id"],
        "action": "release_approve",
        "outcome": "allowed",
        "actor_subject": "ann-1",
        "actor_label": "ann@example.com",
        "actor_role": "approver",
        "tenant_id": "ws1",
        "agent_id": "travel-agent",
        "pipeline_name": PIPELINE_ONE,
        "execution_id": world.execution,
        "approval_action": "Prod/ProdApproval",
        "status_before": "InProgress",
        "evidence_sha256": HASH,
    }
    for name, value in common.items():
        assert intent[name] == result[name] == value, name
    assert intent["phase"] == "intent" and intent["reason"] == release.allow_reason("approve", True)
    assert "status_after" not in intent
    assert (result["phase"], result["reason"], result["status_after"]) == ("result", REASON, "Approved")
    assert intent["sk"].startswith("EVENT#") and result["sk"].startswith("EVENT#") and intent["at"] < result["at"]
    # No attestation was given, and none is recorded.
    assert "evidence_attested" not in intent and "evidence_attested" not in result
    # Nothing but the two events was written: an allowed decision leaves no mark.
    assert len(world.dynamo.items) == 2


def test_a_rejection_fails_the_execution_and_is_recorded_like_an_approval(world):
    code, body = world.post("reject")
    assert code == 200, body
    assert (body["action"], body["decision"], body["outcome"]) == ("release_reject", "Rejected", "allowed")
    approval = world.pipelines.approval(PIPELINE_ONE)
    assert (approval.status, approval.updated_by) == ("Failed", FUNCTION_ROLE) and body[
        "request_id"
    ] in approval.summary
    assert world.pipelines.pipelines[PIPELINE_ONE].executions[-1].status == "Failed"
    assert world.trail() == [("release_reject", "intent", "allowed"), ("release_reject", "result", "allowed")]
    intent, result = world.dynamo.events()
    assert intent["reason"] == release.allow_reason("reject", True) and result["status_after"] == "Rejected"
    # A rejection reads neither the declaration, nor the proposals, nor the evaluation gate.
    assert world.pipelines.operations() == ["get_pipeline_state", "put_approval_result"]
    assert world.dynamo.calls == ["put_item", "put_item"]


def test_either_cell_of_the_workstream_names_its_pipeline_and_its_one_history(world):
    code, body = world.post("approve", environment="prod")
    assert code == 200 and (body["environment"], body["pipeline_name"]) == ("prod", PIPELINE_ONE)
    assert {row["pk"] for row in world.dynamo.events()} == {"RELEASE#ws1/travel-agent"}


# --- REL-01: the role ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("claims", "role"), [(DEV, "developer"), (SRE, "sre"), (VIEW, "readonly")])
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_a_role_that_may_not_decide_a_release_is_refused_before_anything_is_looked_up(
    world, caplog, claims, role, action
):
    code, body = world.post(action, claims=claims)
    assert code == 403 and body["detail"] == release.ROLE_REFUSED.format(role=role) and "REL-01-N" in body["detail"]
    assert body["action"] == f"release_{action}" and body["request_id"]
    # Nothing was read of the pipeline or of the audit trail, and nothing was written.
    assert world.pipelines.calls == [] and world.dynamo.calls == [] and world.waits()
    (logged,) = refusals_logged(caplog)
    assert body["request_id"] in logged and claims["sub"] in logged and "REL-01-N" in logged
    # The same answer for a cell that does not exist: the role is refused before the cell is looked at.
    nowhere = world.post(action, claims=claims, agent="no-such-agent")
    assert nowhere[0] == 403 and nowhere[1]["detail"] == body["detail"]


@pytest.mark.parametrize(("claims", "role"), [(ANN, "approver"), (SEC, "security"), (PAT, "platform")])
def test_the_three_roles_that_decide_a_registration_decide_a_release(world, claims, role):
    code, body = world.post("approve", claims=claims)
    assert code == 200 and f"; role {role}; " in body["summary"]
    assert world.dynamo.events()[-1]["actor_role"] == role


# --- REL-01: the tenant, and a cell that is not there ----------------------------------------------------


def test_a_decider_of_another_tenant_is_answered_as_for_a_cell_that_does_not_exist(world, caplog):
    unknown = world.post("approve", claims=ANN, agent="no-such-agent")
    assert unknown == NOT_FOUND
    for action in ("approve", "reject"):
        # ann-2 decides for ws2 and does not hold ws1.
        assert world.post(action, claims=ANN2) == unknown
    # Nothing was read of the pipeline, nothing was written, and the approval still waits.
    assert world.pipelines.calls == [] and world.dynamo.calls == [] and world.waits()
    logged = refusals_logged(caplog)
    assert len(logged) == 3 and all("answered 404" in line for line in logged)
    assert "REL-01-N" in logged[1] and "ann-2" in logged[1] and "cell=ws1/travel-agent/nonprod" in logged[1]
    # Twins: people who hold the tenant decide, whatever their role of the three.
    assert world.post("approve", claims=SEC)[0] == 200


@pytest.mark.parametrize(
    "named",
    [
        {"agent": "no-such-agent"},
        {"agent": "claims-agent"},  # a cell of ws2 has this agent id, not one of ws1
        {"tenant_id": "ws9"},
        {"environment": "prod", "agent": "shared-a"},  # the cell exists in nonprod only
        {"agent": "recAgent0001"},  # a registration's record id is not a cell's agent id
        {"agent": "travel_agent-AbCdEf1234"},  # neither is a Runtime's id
    ],
)
def test_a_cell_that_is_not_configured_is_not_found_whoever_asks(world, named):
    agent = named.pop("agent", "travel-agent")
    for claims in (ANN, PAT):
        assert world.post("approve", claims=claims, agent=agent, **named) == NOT_FOUND
    assert world.pipelines.calls == [] and world.dynamo.calls == [] and world.waits()


def test_a_cell_that_names_no_pipeline_has_no_release_to_decide(world):
    quiet = {"tenant_id": "ws2", "environment": "nonprod", "agent": "quiet-agent"}
    code, body = world.post("approve", claims=ANN2, **quiet)
    assert (code, body["detail"]) == (409, release_flow.NO_PIPELINE) and body["request_id"]
    # A person who does not hold that cell's tenant is told nothing about it.
    assert world.post("approve", claims=ANN, **quiet) == NOT_FOUND
    assert world.pipelines.calls == [] and world.dynamo.calls == []


def test_a_pipeline_that_cells_of_two_tenants_name_is_decided_by_someone_who_holds_both(world):
    execution = world.pipelines.start(PIPELINE_SHARED)
    via_ws1 = {"tenant_id": "ws1", "environment": "nonprod", "agent": "shared-a", "execution_id": execution}
    via_ws2 = {"tenant_id": "ws2", "environment": "nonprod", "agent": "shared-b", "execution_id": execution}
    # Each approver holds the tenant of the cell they name, and not the other tenant of the pipeline.
    assert world.post("approve", claims=ANN, **via_ws1) == NOT_FOUND
    assert world.post("approve", claims=ANN2, **via_ws2) == NOT_FOUND
    assert world.pipelines.calls == [] and world.waits(PIPELINE_SHARED)
    # The proposer rule reads the proposals of both Workstreams: here the caller proposed for the other one.
    world.proposal("sec-1", tenant="ws2", agent="shared-b")
    code, body = world.post("approve", claims=SEC, **via_ws1)
    assert code == 403 and "REL-03-N" in body["detail"]
    assert world.dynamo.queried == ["PROPOSALS#ws1/shared-a", "PROPOSALS#ws2/shared-b"]
    # Twin: the platform role holds every tenant, and proposed nothing.
    code, body = world.post("approve", claims=PAT, **via_ws1)
    assert code == 200 and body["pipeline_name"] == PIPELINE_SHARED
    # The decision is in the history of the Workstream whose cell was named.
    assert {row["pk"] for row in world.releases()} == {"RELEASE#ws1/shared-a"}


# --- REL-02: what waits is what was reviewed --------------------------------------------------------------


def test_a_decision_for_another_execution_than_the_one_that_waits_is_refused(world, caplog):
    made_up = [str(uuid.uuid4()) for _ in range(5)]
    for execution_id in made_up:
        code, body = world.post("approve", execution_id=execution_id)
        assert (code, body["detail"]) == (409, release.ANOTHER_EXECUTION) and "REL-02-N" in body["detail"]
        assert body["action"] == "release_approve" and body["request_id"]
    assert world.puts() == [] and world.waits()
    # Recorded once for this person, rule and execution that waits, however many ids were tried.
    (denied,) = world.dynamo.events()
    assert (denied["action"], denied["phase"], denied["outcome"]) == ("release_approve", "result", "denied")
    assert denied["execution_id"] == world.execution and denied["reason"] == release.ANOTHER_EXECUTION
    # None of the ids the caller made up is in the table: the history is not the caller's to write.
    assert not any(execution_id in world.stored() for execution_id in made_up)
    assert sum("already on record" in r.getMessage() for r in caplog.records) == 4
    # Twin: the execution that waits is decided.
    assert world.post("approve")[0] == 200


def test_a_refusal_while_a_production_approval_waits_is_on_record_once_for_that_execution(monkeypatch, caplog):
    """Once for the person, the decision, the rule and the execution that waits. The next execution: once more."""
    world = World(monkeypatch, start=False)
    first = world.execution = world.pipelines.start(PIPELINE_ONE, gate="Failed")
    for _ in range(2):
        code, body = world.post("approve", evidence_attested=True)
        assert code == 403 and "REL-04-N" in body["detail"]
    # A request that names another execution is refused by another rule, and filed under the one that waits.
    made_up = str(uuid.uuid4())
    for _ in range(2):
        assert world.post("approve", execution_id=made_up)[1]["detail"] == release.ANOTHER_EXECUTION
    assert marks(world) == [(first, "REL-04-N"), (first, "REL-02-N")]
    assert [row["execution_id"] for row in world.releases()] == [first, first] and made_up not in world.stored()
    assert sum("already on record" in r.getMessage() for r in caplog.records) == 2
    # The execution is rejected and the next one waits with the same gate: the same person is on record again.
    assert world.post("reject")[0] == 200
    second = world.execution = world.pipelines.start(PIPELINE_ONE, gate="Failed")
    assert second != first
    for _ in range(2):
        code, body = world.post("approve", evidence_attested=True)
        assert code == 403 and "REL-04-N" in body["detail"]
    assert marks(world) == [(first, "REL-04-N"), (first, "REL-02-N"), (second, "REL-04-N")]
    denied = [row for row in world.releases() if row["outcome"] == "denied"]
    assert [row["execution_id"] for row in denied] == [first, first, second]


def test_a_decision_that_was_taken_cannot_be_taken_again(world):
    assert world.post("approve")[0] == 200
    for action in ("approve", "reject"):
        code, body = world.post(action)
        assert (code, body["detail"]) == (409, release.NOTHING_WAITS)
        code, body = world.post(action, claims=SEC)
        assert (code, body["detail"]) == (409, release.NOTHING_WAITS)
    assert len(world.puts()) == 1 and world.pipelines.approval(PIPELINE_ONE).status == "Succeeded"
    # A refusal of each person and action is on record once.
    denied = [row for row in world.dynamo.events() if row["outcome"] == "denied"]
    assert sorted((row["actor_subject"], row["action"]) for row in denied) == [
        ("ann-1", "release_approve"),
        ("ann-1", "release_reject"),
        ("sec-1", "release_approve"),
        ("sec-1", "release_reject"),
    ]
    assert all("execution_id" not in row for row in denied)  # nothing waits, so no execution is named
    # The next execution that reaches the approval is decided: the mark of "nothing waits" does not stand in its way.
    world.execution = world.pipelines.start(PIPELINE_ONE)
    assert world.post("reject")[0] == 200


def test_nothing_is_decided_in_a_pipeline_whose_approval_does_not_wait(monkeypatch):
    world = World(monkeypatch, start=False)
    code, body = world.post("approve", execution_id=str(uuid.uuid4()))
    assert (code, body["detail"]) == (409, release.NOTHING_WAITS) and world.puts() == []


def test_an_approval_that_waits_in_another_stage_is_not_the_one_the_portal_answers(monkeypatch):
    from tests.release_fakes import T0, Execution

    world = World(monkeypatch, start=False)
    pipeline = world.pipelines.pipelines[PIPELINE_ONE]
    pipeline.executions.append(
        Execution("0d0d0d0d-0000-4000-8000-00000000000d", "InProgress", T0, "rev", "x", "RegistryRoles")
    )
    hand_off = world.pipelines.run(
        PIPELINE_ONE, "0d0d0d0d-0000-4000-8000-00000000000d", "RegistryRoles", "GatewayPermissionReady", "InProgress"
    )
    code, body = world.post("approve", execution_id="0d0d0d0d-0000-4000-8000-00000000000d")
    # Refused as when nothing waits, by the same rule, and told where the pipeline is paused instead.
    paused = release.Pause("RegistryRoles", "GatewayPermissionReady", "0d0d0d0d-0000-4000-8000-00000000000d")
    assert (code, body["detail"]) == (409, release.nothing_waits((paused,)))
    assert body["detail"] == (
        "no production approval of this agent's pipeline waits for a decision; the pipeline is paused at the manual "
        "approval GatewayPermissionReady in stage RegistryRoles, which is answered in the pipeline and not in the "
        "portal (REL-02-N)"
    )
    assert world.puts() == [] and hand_off.status == "InProgress" and hand_off.token


@pytest.mark.parametrize("kind", ["parallel", "two"])
def test_an_approval_the_pipeline_gives_no_token_for_cannot_be_decided_here(monkeypatch, kind):
    world = World(monkeypatch, start=False)
    if kind == "parallel":
        world.pipelines.add(PIPELINE_ONE, parallel=True)
    else:
        world.pipelines.add(PIPELINE_ONE, (("Prod", ("ProdGatewayApproval", "ProdApproval")),))
    execution = world.pipelines.start(PIPELINE_ONE)
    for action in ("approve", "reject"):
        code, body = world.post(action, execution_id=execution)
        assert (code, body["detail"]) == (409, release.NOT_DECIDABLE) and "AWS CodePipeline console" in body["detail"]
    assert world.puts() == []
    # Twin: the same pipeline as the blueprint builds it is decided.
    world.pipelines.add(PIPELINE_ONE)
    execution = world.pipelines.start(PIPELINE_ONE)
    assert world.post("approve", execution_id=execution)[0] == 200


# --- REL-02: the pipeline is paused at a manual approval the portal does not decide ----------------------

# The blueprint's Workload pipeline of a generated agent, and its manual approvals that are not the
# production approval, as (stage, action), in the pipeline's order.
GENERATED = blueprint_stages("ws1", "travel-agent", gateway=True, evaluation=True)
OTHER_APPROVALS = other_approvals(GENERATED)
BY_STEP = [action.rsplit(".", 1)[-1] for _stage, action in OTHER_APPROVALS]


def paused_world(monkeypatch: pytest.MonkeyPatch, stage: str, action: str) -> tuple[World, str]:
    """The function over the pipeline of a generated agent, with one execution paused at a manual approval."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    return world, world.pipelines.pause_at(PIPELINE_ONE, stage, action)


@pytest.mark.parametrize(("stage", "action"), OTHER_APPROVALS, ids=BY_STEP)
def test_a_decision_while_the_pipeline_is_paused_elsewhere_is_refused_and_told_where(
    monkeypatch, caplog, stage, action
):
    caplog.set_level("DEBUG")
    assert len(OTHER_APPROVALS) == 5
    world, execution = paused_world(monkeypatch, stage, action)
    said = release.nothing_waits((release.Pause(stage, action, execution),))
    assert f"the manual approval {action} in stage {stage}" in said and said.endswith("(REL-02-N)")
    for decision in ("approve", "reject"):
        code, body = world.post(decision, execution_id=execution)
        assert (code, body["detail"]) == (409, said)
        assert body["action"] == f"release_{decision}" and body["request_id"]
    # Nothing was sent to the pipeline, which the function asked for its state and for nothing else.
    assert world.puts() == [] and set(world.pipelines.operations()) == {"get_pipeline_state"}
    held = world.pipelines.waiting_at(PIPELINE_ONE, stage, action)
    assert held.status == "InProgress" and held.token
    # On record once for the person and each decision, by the rule. No execution is named: none waits to be decided.
    denied = world.releases()
    assert [(row["action"], row["outcome"], row["reason"]) for row in denied] == [
        ("release_approve", "denied", said),
        ("release_reject", "denied", said),
    ]
    assert all("execution_id" not in row and "approval_action" not in row for row in denied)
    assert world.post("approve", execution_id=execution)[0] == 409 and len(world.releases()) == 2
    # What makes the "once" hold is filed under the execution the step holds, as the pipeline names it.
    assert marks(world) == [(at_a_pause(execution), "REL-02-N"), (at_a_pause(execution), "REL-02-N")]
    # The token of the step the pipeline waits at is in no answer, no log line and nothing that is kept.
    everything = "\n".join([*world.answers, caplog.text, world.stored()])
    assert len(everything) > 1500 and held.token not in everything
    # Twin: the pipeline service did hand the function that token, in the state it read.
    assert held.token in json.dumps(world.pipelines.get_pipeline_state(name=PIPELINE_ONE), default=str)


def test_a_caller_with_no_part_in_the_release_learns_nothing_of_the_pause(monkeypatch, caplog):
    """REL-01 is decided before the pipeline is asked: the answer is that of a pipeline which is not paused."""
    stage, action = OTHER_APPROVALS[0]
    paused, execution = paused_world(monkeypatch, stage, action)
    idle = World(monkeypatch, start=False)
    for claims, status in ((DEV, 403), (SRE, 403), (VIEW, 403), (ANN2, 404)):
        for decision in ("approve", "reject"):
            code, body = paused.post(decision, claims=claims, execution_id=execution)
            twin = idle.post(decision, claims=claims, execution_id=execution)
            assert code == status == twin[0]
            assert {**body, "request_id": None} == {**twin[1], "request_id": None}
            assert not [word for word in ("paused", stage, action) if word in json.dumps(body)]
    # Nothing was read of the pipeline for them, nothing was written, and no log line of theirs names the step.
    assert paused.pipelines.calls == [] and paused.dynamo.calls == []
    assert len(refusals_logged(caplog)) == 16 and not [line for line in refusals_logged(caplog) if action in line]
    # Twin: a person who may decide the pipeline's releases is told where it is paused.
    code, body = paused.post("approve", execution_id=execution)
    assert code == 409 and f"the manual approval {action} in stage {stage}" in body["detail"]


def test_the_production_approval_is_decided_as_before_while_another_execution_is_paused_elsewhere(monkeypatch):
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    ahead = world.pipelines.start(PIPELINE_ONE)
    stage, action = OTHER_APPROVALS[0]
    behind = world.pipelines.pause_at(PIPELINE_ONE, stage, action)
    hold = world.pipelines.waiting_at(PIPELINE_ONE, stage, action)
    # The execution that is paused elsewhere is not the one that can be decided.
    code, body = world.post("approve", execution_id=behind)
    assert (code, body["detail"]) == (409, release.ANOTHER_EXECUTION)
    code, body = world.post("approve", execution_id=ahead)
    assert code == 200 and (body["approval_action"], body["execution_id"]) == ("Prod/ProdGatewayApproval", ahead)
    (sent,) = world.puts()
    assert (sent["stageName"], sent["actionName"]) == ("Prod", "ProdGatewayApproval")
    # The token that was sent was the production approval's. The hold still waits, with its own.
    assert hold.status == "InProgress" and hold.token and hold.token not in world.pipelines.spent
    # Now only the hold waits, and a decision is told so.
    code, body = world.post("approve", claims=ANN3, execution_id=ahead)
    assert (code, body["detail"]) == (409, release.nothing_waits((release.Pause(stage, action, behind),)))
    assert len(world.puts()) == 1


def test_after_the_production_approval_the_pipeline_stops_at_a_review_and_a_second_decision_is_told_so(monkeypatch):
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    world.execution = world.pipelines.start(PIPELINE_ONE)
    assert world.post("approve")[0] == 200
    # The pipeline goes on to the canary and stops at the review of the production Tool Gateway's change set.
    stage, action = OTHER_APPROVALS[3]
    assert (stage, action.rsplit(".", 1)[-1]) == ("Prod", "ProdToolGatewayPlanReview")
    review = world.pipelines.move_on(PIPELINE_ONE, world.execution, stage, action)
    ran = [run.action for run in world.pipelines.pipelines[PIPELINE_ONE].runs if run.stage == "Prod"]
    assert ran[-4:-1] == ["CanaryDeploy", "CanarySoak", "AgenticAI-ws1-travel-agent-prod-ToolGateway.Prepare"]
    # A second person, whose page still shows the approval, decides for the same execution.
    for decision, claims in (("reject", SEC), ("approve", ANN3)):
        code, body = world.post(decision, claims=claims)
        paused = release.Pause(stage, action, world.execution)
        assert (code, body["detail"]) == (409, release.nothing_waits((paused,)))
    assert len(world.puts()) == 1 and review.status == "InProgress" and review.token not in world.pipelines.spent
    # The role of the function is held to the two production approvals: this review is not among them.
    assert f"{PIPELINE_ONE}/{stage}/{action}" not in ALLOWED and len(ALLOWED) == 6


def test_a_refusal_is_recorded_under_its_rule_whatever_the_pipeline_calls_its_stages_and_actions(monkeypatch, caplog):
    """A stage or an action can be named like a rule. The refusal that names it is still one by REL-02."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, (("QA-01-X", ("REL-01-N",)), ("Prod", ("ProdApproval",))))
    world.pipelines.describe(PIPELINE_ONE, "QA-01-X", "REL-01-N", category="Approval", provider="Manual")
    execution = world.pipelines.pause_at(PIPELINE_ONE, "QA-01-X", "REL-01-N")
    for _ in range(2):
        code, body = world.post("approve", execution_id=execution)
        assert code == 409 and "the manual approval REL-01-N in stage QA-01-X" in body["detail"]
    # One person, one rule, one execution at the step: on record once, and filed under REL-02-N.
    (denied,) = world.releases()
    assert "REL-01-N in stage QA-01-X" in denied["reason"]
    assert marks(world) == [(at_a_pause(execution), "REL-02-N")]
    assert sum("already on record" in r.getMessage() for r in caplog.records) == 1
    # The step is answered in the pipeline. Nothing waits now, and the same person is refused by the same rule:
    # another state of the pipeline, on record once more, under the same rule and under no execution.
    held = world.pipelines.waiting_at(PIPELINE_ONE, "QA-01-X", "REL-01-N")
    held.status, held.token = "Succeeded", None
    for _ in range(2):
        code, body = world.post("approve", execution_id=execution)
        assert (code, body["detail"]) == (409, release.NOTHING_WAITS)
    assert [row["reason"] for row in world.releases()] == [denied["reason"], release.NOTHING_WAITS]
    assert marks(world) == [(at_a_pause(execution), "REL-02-N"), ("", "REL-02-N")]
    assert sum("already on record" in r.getMessage() for r in caplog.records) == 2


def _answered_in_the_pipeline(world: World, stage: str, action: str, execution: str) -> None:
    """The step was rejected in the pipeline, and the execution ended there."""
    held = world.pipelines.waiting_at(PIPELINE_ONE, stage, action)
    held.status, held.token = "Failed", None
    world.pipelines.finish(PIPELINE_ONE, execution, "Failed")


def test_a_refusal_at_a_pause_is_on_record_once_for_the_execution_the_step_holds(monkeypatch, caplog):
    """A pause of a later execution is on record again: a history that held only the first would hide it."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    stage, action = OTHER_APPROVALS[0]
    first = world.pipelines.pause_at(PIPELINE_ONE, stage, action)
    for _ in range(3):
        code, body = world.post("approve", execution_id=first)
        assert code == 409 and f"the manual approval {action} in stage {stage}" in body["detail"]
    # However often it is asked for: once for the person, the decision, the rule and that execution.
    assert len(world.releases()) == 1 and marks(world) == [(at_a_pause(first), "REL-02-N")]
    _answered_in_the_pipeline(world, stage, action, first)
    # A later execution, paused at another step, and the same person asks again.
    other_stage, other_action = OTHER_APPROVALS[-1]
    assert (other_stage, other_action) != (stage, action)
    second = world.pipelines.pause_at(PIPELINE_ONE, other_stage, other_action)
    assert second != first
    for _ in range(2):
        code, body = world.post("approve", execution_id=second)
        assert code == 409 and f"the manual approval {other_action} in stage {other_stage}" in body["detail"]
    earlier, later = world.releases()
    assert action in earlier["reason"] and other_action in later["reason"] and other_action not in earlier["reason"]
    assert marks(world) == [(at_a_pause(first), "REL-02-N"), (at_a_pause(second), "REL-02-N")]
    # The event names no execution, as before: none waited to be decided. The mark alone holds the id.
    assert "execution_id" not in earlier and "execution_id" not in later
    assert sum("already on record" in r.getMessage() for r in caplog.records) == 3
    # The same step, reached by a third execution: on record again, for that execution.
    _answered_in_the_pipeline(world, other_stage, other_action, second)
    third = world.pipelines.pause_at(PIPELINE_ONE, other_stage, other_action)
    assert world.post("approve", execution_id=third)[0] == 409
    assert marks(world)[-1] == (at_a_pause(third), "REL-02-N") and len(world.releases()) == 3


def test_a_refusal_at_a_pause_does_not_stand_for_one_while_the_same_execution_waits_at_its_approval(monkeypatch):
    """One execution stops at a step before Prod and then at its production approval: the history holds both."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    stage, action = OTHER_APPROVALS[0]
    execution = world.pipelines.pause_at(PIPELINE_ONE, stage, action)
    for decision in ("approve", "reject"):
        for _ in range(2):
            code, body = world.post(decision, execution_id=execution)
            assert code == 409 and f"the manual approval {action} in stage {stage}" in body["detail"]
    paused = [(at_a_pause(execution), "REL-02-N")] * 2
    assert marks(world) == paused and len(world.releases()) == 2
    # The step is answered in the pipeline, and the same execution goes on to its production approval.
    waits = world.pipelines.go_on_to_the_approval(PIPELINE_ONE, execution)
    assert (waits.stage, waits.action, waits.status) == ("Prod", "ProdGatewayApproval", "InProgress") and waits.token
    found = release.approval_state(world.pipelines.get_pipeline_state(name=PIPELINE_ONE))
    assert found.waiting.execution_id == execution and not found.pauses and not found.undecidable
    # The same person is refused by the same rule, for the same decisions: what was reviewed is another execution.
    for decision in ("approve", "reject"):
        for _ in range(2):
            code, body = world.post(decision, execution_id=str(uuid.uuid4()))
            assert (code, body["detail"]) == (409, release.ANOTHER_EXECUTION)
    assert marks(world) == [*paused, (execution, "REL-02-N"), (execution, "REL-02-N")]
    rows = world.releases()
    assert [(row["action"], row.get("execution_id")) for row in rows] == [
        ("release_approve", None),
        ("release_reject", None),
        ("release_approve", execution),
        ("release_reject", execution),
    ]
    assert [row["reason"] for row in rows[2:]] == [release.ANOTHER_EXECUTION] * 2
    # What a pause is filed under is no execution id, so nothing the pipeline names can be taken for it.
    assert release.PAUSED_RECORD == "paused:" and at_a_pause(execution) == release.PAUSED_RECORD + execution
    assert re.fullmatch(release.EXECUTION_ID_PATTERN, execution) and not re.fullmatch(
        release.EXECUTION_ID_PATTERN, at_a_pause(execution)
    )


def test_a_refusal_at_a_pause_is_on_record_after_an_earlier_refusal_while_nothing_waited(monkeypatch):
    """The first refusal a person gets while nothing waits does not stand for every pause that follows."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    code, body = world.post("approve", execution_id=str(uuid.uuid4()))
    assert (code, body["detail"]) == (409, release.NOTHING_WAITS)
    assert [row["reason"] for row in world.releases()] == [release.NOTHING_WAITS]
    assert marks(world) == [("", "REL-02-N")]
    stage, action = OTHER_APPROVALS[0]
    execution = world.pipelines.pause_at(PIPELINE_ONE, stage, action)
    code, body = world.post("approve", execution_id=execution)
    assert code == 409 and "paused at the manual approval" in body["detail"]
    reasons = [row["reason"] for row in world.releases()]
    assert reasons == [release.NOTHING_WAITS, body["detail"]] and action in reasons[1]
    assert marks(world) == [("", "REL-02-N"), (at_a_pause(execution), "REL-02-N")]
    # Twin: while nothing waits at all, it stays once for the person, the decision and the rule.
    _answered_in_the_pipeline(world, stage, action, execution)
    assert world.post("approve", execution_id=str(uuid.uuid4()))[1]["detail"] == release.NOTHING_WAITS
    assert len(world.releases()) == 2 and len(marks(world)) == 2


def test_an_execution_the_request_makes_up_adds_nothing_at_a_pause(monkeypatch, caplog):
    """The execution a refusal is filed under is the one the pipeline names for the step, never the request's."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    stage, action = OTHER_APPROVALS[0]
    execution = world.pipelines.pause_at(PIPELINE_ONE, stage, action)
    made_up = [str(uuid.uuid4()) for _ in range(5)]
    for execution_id in made_up:
        code, body = world.post("approve", execution_id=execution_id)
        assert code == 409 and f"the manual approval {action} in stage {stage}" in body["detail"]
    # One event and one mark, filed under the execution at the step, however many ids were tried.
    assert len(world.releases()) == 1 and marks(world) == [(at_a_pause(execution), "REL-02-N")]
    assert sum("already on record" in r.getMessage() for r in caplog.records) == 4
    # None of the ids the caller made up is in the table. The pipeline's own is, in the mark.
    assert not any(execution_id in world.stored() for execution_id in made_up) and execution in world.stored()
    # Twin: the id the pipeline names, sent by the same person, adds nothing either.
    assert world.post("approve", execution_id=execution)[0] == 409 and len(world.releases()) == 1


def test_a_pause_whose_stage_names_no_execution_is_on_record_as_when_nothing_waits(monkeypatch):
    """The state can list a step that waits in a stage for which it names no execution: none to file under."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    stage, action = OTHER_APPROVALS[0]
    world.pipelines.pause_at(PIPELINE_ONE, stage, action, "not-an-execution-id")
    code, body = world.post("approve", execution_id=str(uuid.uuid4()))
    assert code == 409 and f"the manual approval {action} in stage {stage}" in body["detail"]
    assert marks(world) == [("", "REL-02-N")] and "not-an-execution-id" not in world.stored()


def test_two_pauses_are_on_record_for_the_execution_of_the_first_step_the_state_lists(monkeypatch):
    """The state lists the steps in the order of the pipeline's stages, and the refusal is filed under the first."""
    world = World(monkeypatch, start=False)
    world.pipelines.add(PIPELINE_ONE, GENERATED)
    (stage, action), (later_stage, later_action) = OTHER_APPROVALS[:2]
    assert stage != later_stage
    # One execution stops at the later step. A second one, started after it, stops at the earlier step.
    ahead = world.pipelines.pause_at(PIPELINE_ONE, later_stage, later_action)
    behind = world.pipelines.pause_at(PIPELINE_ONE, stage, action)
    listed = release.approval_state(world.pipelines.get_pipeline_state(name=PIPELINE_ONE)).pauses
    assert [(pause.stage, pause.action, pause.execution_id) for pause in listed] == [
        (stage, action, behind),
        (later_stage, later_action, ahead),
    ]
    for execution_id in (ahead, behind, ahead):
        code, body = world.post("approve", execution_id=execution_id)
        assert code == 409 and action in body["detail"] and later_action in body["detail"]
    # One event, filed under the execution of the first step listed, whichever of the two the request named.
    assert len(world.releases()) == 1 and marks(world) == [(at_a_pause(behind), "REL-02-N")]
    # That step is answered in the pipeline. The other is the first one listed now: on record for its execution.
    _answered_in_the_pipeline(world, stage, action, behind)
    for _ in range(2):
        code, body = world.post("approve", execution_id=ahead)
        assert code == 409 and later_action in body["detail"] and action not in body["detail"]
    assert len(world.releases()) == 2
    assert marks(world) == [(at_a_pause(behind), "REL-02-N"), (at_a_pause(ahead), "REL-02-N")]


def test_a_production_approval_that_cannot_be_decided_is_on_record_as_it_is_without_a_pause(monkeypatch):
    """The production approval comes first: the refusal names no pause, and no pause says what it is filed under."""
    world = World(monkeypatch, start=False)
    stages = (
        ("Source", ("Source",)),
        ("RegistryRoles", (HAND_OFF,)),
        ("Prod", ("ProdGatewayApproval", "ProdApproval")),
    )
    world.pipelines.add(PIPELINE_ONE, stages)
    # One execution has both production approvals in progress. A later one stops at the hand-off.
    stuck = world.pipelines.start(PIPELINE_ONE)
    paused = world.pipelines.pause_at(PIPELINE_ONE, "RegistryRoles", HAND_OFF)
    found = release.approval_state(world.pipelines.get_pipeline_state(name=PIPELINE_ONE))
    assert found.waiting is None and found.undecidable and [pause.execution_id for pause in found.pauses] == [paused]
    for execution_id in (stuck, paused):
        code, body = world.post("approve", execution_id=execution_id)
        assert (code, body["detail"]) == (409, release.NOT_DECIDABLE)
    assert [row["reason"] for row in world.releases()] == [release.NOT_DECIDABLE]
    assert marks(world) == [("", "REL-02-N")] and world.puts() == []
    # Twin: both production approvals are answered in the pipeline, and the pause is what is left.
    for step in ("ProdGatewayApproval", "ProdApproval"):
        held = world.pipelines.waiting_at(PIPELINE_ONE, "Prod", step)
        held.status, held.token = "Succeeded", None
    world.pipelines.finish(PIPELINE_ONE, stuck)
    code, body = world.post("approve", execution_id=paused)
    assert code == 409 and f"the manual approval {HAND_OFF} in stage RegistryRoles" in body["detail"]
    assert marks(world) == [("", "REL-02-N"), (at_a_pause(paused), "REL-02-N")] and len(world.releases()) == 2


# --- REL-05: a pipeline that takes its production approval only with a release receipt -------------------


def test_an_approval_of_a_pipeline_with_the_managed_canary_is_refused_and_nothing_is_sent(world):
    world.pipelines.with_managed_canary(PIPELINE_ONE)
    code, body = world.post("approve")
    assert (code, body["detail"]) == (403, release.RECEIPT_REQUIRED) and body["detail"].endswith("(REL-05-N)")
    assert body["action"] == "release_approve" and body["request_id"]
    # Nothing was sent to the pipeline: the approval waits as it did, for the same execution, as the
    # same action execution, with the token it had.
    assert world.puts() == [] and world.waits()
    assert world.pipelines.operations() == ["get_pipeline_state", "get_pipeline"]
    # It is a refusal of a person who has a part in the release: on record, once.
    (denied,) = world.releases()
    assert (denied["action"], denied["phase"], denied["outcome"]) == ("release_approve", "result", "denied")
    assert (denied["reason"], denied["execution_id"]) == (release.RECEIPT_REQUIRED, world.execution)
    assert denied["request_id"] == body["request_id"] and denied["approval_action"] == "Prod/ProdApproval"
    assert world.post("approve")[0] == 403 and len(world.releases()) == 1
    # Everybody who may decide is told the same, whatever their role.
    for claims in (ANN3, SEC, PAT):
        code, said = world.post("approve", claims=claims)
        assert (code, said["detail"], said["action"]) == (403, release.RECEIPT_REQUIRED, "release_approve")
    # Once for each person: four people asked.
    assert [row["actor_subject"] for row in world.releases()] == ["ann-1", "ann-3", "sec-1", "pat-1"]
    assert world.puts() == [] and world.waits()
    # The token of the approval that still waits is in no answer and in nothing that was stored.
    token = world.pipelines.approval(PIPELINE_ONE).token
    assert token and token not in "\n".join([*world.answers, world.stored()])


def test_the_same_pipeline_without_the_canary_is_approved_and_one_with_it_is_rejected(monkeypatch):
    """The two twins of the refusal: what the marker changes, and what it leaves open."""
    plain = World(monkeypatch)
    assert plain.post("approve")[0] == 200 and len(plain.puts()) == 1
    canary = World(monkeypatch)
    canary.pipelines.with_managed_canary(PIPELINE_ONE)
    assert canary.post("approve")[0] == 403 and canary.puts() == []
    code, body = canary.post("reject")
    assert code == 200 and (body["decision"], body["outcome"]) == ("Rejected", "allowed")
    assert canary.puts()[0]["result"]["status"] == "Rejected" and not canary.waits()
    # The rejection asked nothing of the declaration: the one read of it was the refused approval's.
    assert canary.pipelines.operations().count("get_pipeline") == 1
    # The marker is the step of that name in the production stage. The same variable on the step that
    # follows it, or the step in another stage, marks nothing.
    elsewhere = World(monkeypatch)
    elsewhere.pipelines.with_managed_canary(PIPELINE_ONE, action="CanarySoak")
    assert elsewhere.post("approve")[0] == 200


@pytest.mark.parametrize(
    ("unread", "named"),
    [
        (client_error("AccessDeniedException"), "AccessDeniedException"),
        (client_error("ThrottlingException"), "ThrottlingException"),
        (ReadTimeoutError(endpoint_url="https://codepipeline.eu-west-1.amazonaws.com/"), "ReadTimeoutError"),
    ],
    ids=["denied", "throttled", "no-reply"],
)
def test_no_approval_is_taken_while_the_declaration_cannot_be_read_and_a_rejection_is(world, caplog, unread, named):
    world.pipelines.fail["get_pipeline"] = unread
    code, body = world.post("approve")
    # Like the state and the gate: a read that failed decides nothing, and the answer names what failed.
    assert (code, body["detail"]) == (502, release_flow.DECLARATION_NOT_READ.format(code=named))
    assert "A rejection can still be taken." in body["detail"] and body["action"] == "release_approve"
    assert world.puts() == [] and world.waits()
    assert world.pipelines.operations() == ["get_pipeline_state", "get_pipeline"]
    # It is no refusal by a rule: in the log with its reference, and not in the Workstream's history.
    assert world.releases() == [] and world.dynamo.calls == []
    assert len(refusals_logged(caplog)) == 1 and body["request_id"] in refusals_logged(caplog)[0]
    assert "The declaration of a pipeline could not be read" in caplog.text
    # Twin: the same pipeline, once its declaration is read, is approved.
    del world.pipelines.fail["get_pipeline"]
    assert world.post("approve", claims=ANN3)[0] == 200
    # And a rejection never asks: it is taken while the declaration still cannot be read.
    world.execution = world.pipelines.start(PIPELINE_ONE)
    world.pipelines.fail["get_pipeline"] = unread
    assert world.post("reject")[0] == 200
    assert world.pipelines.operations().count("get_pipeline") == 2


def test_a_declaration_that_was_read_and_does_not_tell_is_refused_by_the_rule_and_on_record(world, caplog):
    world.pipelines.pipelines[PIPELINE_ONE].declared = {"pipeline": {"name": PIPELINE_ONE, "stages": "none"}}
    code, body = world.post("approve")
    assert (code, body["detail"]) == (409, release.RECEIPT_NOT_KNOWN) and body["detail"].endswith("(REL-05-N)")
    assert world.puts() == [] and world.waits()
    # What was read is a fact about the pipeline, and the refusal is one of a person who has a part
    # in the release: on record once, as the refusal of a pipeline that is known to ask for a receipt is.
    (denied,) = world.releases()
    assert (denied["outcome"], denied["reason"], denied["execution_id"]) == (
        "denied",
        release.RECEIPT_NOT_KNOWN,
        world.execution,
    )
    assert denied["request_id"] == body["request_id"]
    assert world.post("approve")[0] == 409 and len(world.releases()) == 1
    assert refusals_logged(caplog) == [] and sum("already on record" in r.getMessage() for r in caplog.records) == 1
    # A rejection is open, and asks nothing of the declaration.
    asked = world.pipelines.operations().count("get_pipeline")
    assert world.post("reject")[0] == 200 and world.pipelines.operations().count("get_pipeline") == asked
    # Twin: the same pipeline with a declaration that tells is approved.
    world.execution = world.pipelines.start(PIPELINE_ONE)
    world.pipelines.pipelines[PIPELINE_ONE].declared = None
    assert world.post("approve", claims=ANN3)[0] == 200


def test_the_receipt_rule_comes_before_the_proposer_and_the_gate_and_after_who_has_a_part(monkeypatch, caplog):
    world = World(monkeypatch, start=False)
    world.pipelines.with_managed_canary(PIPELINE_ONE)
    world.execution = world.pipelines.start(PIPELINE_ONE, gate="Failed")
    world.proposal("ann-1")
    # The proposer of an approved change, on an execution whose gate failed: told what holds for
    # everybody. Neither the proposals nor the gate were read for it.
    code, body = world.post("approve")
    assert (code, body["detail"]) == (403, release.RECEIPT_REQUIRED)
    assert world.pipelines.operations() == ["get_pipeline_state", "get_pipeline"] and world.dynamo.queried == []
    # A role that may not decide is refused before anything is looked up, and learns nothing of it.
    code, body = world.post("approve", claims=DEV)
    assert code == 403 and "REL-01-N" in body["detail"] and "receipt" not in body["detail"]
    # A decider of another tenant is answered as for a cell that does not exist.
    assert world.post("approve", claims=ANN2) == NOT_FOUND
    # Another execution than the one that waits: the second rule, before the declaration is asked for.
    code, body = world.post("approve", claims=ANN3, execution_id=str(uuid.uuid4()))
    assert (code, body["detail"]) == (409, release.ANOTHER_EXECUTION)
    assert world.pipelines.operations().count("get_pipeline") == 1
    assert world.puts() == [] and world.waits()
    # Twin: without the marker the same requests meet the rules that follow, in their order.
    plain = World(monkeypatch, start=False)
    plain.execution = plain.pipelines.start(PIPELINE_ONE, gate="Failed")
    plain.proposal("ann-1")
    assert plain.post("approve")[1]["detail"] == release.PROPOSER_REFUSED
    assert "REL-04-N" in plain.post("approve", claims=ANN3)[1]["detail"]


def test_the_declaration_is_asked_for_only_when_a_production_approval_waits_for_what_was_reviewed(monkeypatch):
    world = World(monkeypatch, start=False)
    world.pipelines.with_managed_canary(PIPELINE_ONE)
    # Nothing waits: refused by the second rule, and the declaration was not asked for.
    code, body = world.post("approve", execution_id=str(uuid.uuid4()))
    assert (code, body["detail"]) == (409, release.NOTHING_WAITS)
    assert world.pipelines.operations() == ["get_pipeline_state"]


def test_an_approval_is_taken_when_the_state_and_the_declaration_are_of_one_version(world):
    """The version the deployed fixture pipeline named in both answers when it was read: 4."""
    pipeline = world.pipelines.pipelines[PIPELINE_ONE]
    pipeline.state_version = pipeline.declared_version = 4
    assert world.pipelines.get_pipeline_state(name=PIPELINE_ONE)["pipelineVersion"] == 4
    assert world.pipelines.get_pipeline(name=PIPELINE_ONE)["pipeline"]["version"] == 4
    code, body = world.post("approve")
    assert code == 200 and len(world.puts()) == 1, body


@pytest.mark.parametrize(
    ("of_the_state", "declared", "read_as", "canary"),
    [
        (7, 8, (7, 8), False),  # updated between the two reads
        (8, 7, (8, 7), False),
        (7, 8, (7, 8), True),  # and the later version declares the canary: still not known, not "needs a receipt"
        (None, 4, (None, 4), False),  # the state names no version
        (4, None, (4, None), False),  # the declaration names none
        (None, None, (None, None), False),
        ("4", 4, (None, 4), False),  # a text is no version, whatever it reads as
        (4, "4", (4, None), False),
        (True, 1, (None, 1), False),  # and neither is a truth value, which equals 1
        (1, True, (1, None), False),
    ],
    ids=[
        "later",
        "earlier",
        "later-canary",
        "no-state",
        "no-declared",
        "neither",
        "text",
        "text-declared",
        "true",
        "true-declared",
    ],
)
def test_no_approval_is_taken_when_the_declaration_is_not_of_the_version_whose_state_was_read(
    world, caplog, of_the_state, declared, read_as, canary
):
    """The token is of one version of the pipeline. What another version declares says nothing about it."""
    pipeline = world.pipelines.pipelines[PIPELINE_ONE]
    pipeline.state_version, pipeline.declared_version = of_the_state, declared
    if canary:
        world.pipelines.with_managed_canary(PIPELINE_ONE)
    code, body = world.post("approve")
    # The 409 of a declaration that does not tell: the same rule, the same sentence.
    assert (code, body["detail"]) == (409, release.RECEIPT_NOT_KNOWN) and body["detail"].endswith("(REL-05-N)")
    assert world.puts() == [] and world.waits()
    assert world.pipelines.operations() == ["get_pipeline_state", "get_pipeline"]
    # On record like that refusal, once, under the execution that waits. Neither read failed, so it is no 502.
    (denied,) = world.releases()
    assert (denied["outcome"], denied["reason"], denied["execution_id"]) == (
        "denied",
        release.RECEIPT_NOT_KNOWN,
        world.execution,
    )
    assert world.post("approve")[0] == 409 and len(world.releases()) == 1 and refusals_logged(caplog) == []
    # The function's log says which two versions it read.
    said = [r.getMessage() for r in caplog.records if "no approval is taken" in r.getMessage()]
    versions = f"of version {read_as[0]} and its declaration of version {read_as[1]}"
    assert said == [f"The state of a pipeline is {versions}: no approval is taken"] * 2
    # A rejection asks nothing of the declaration, and is taken.
    asked = world.pipelines.operations().count("get_pipeline")
    assert world.post("reject")[0] == 200 and world.pipelines.operations().count("get_pipeline") == asked
    # Twin: the next approval that waits, read when both answers name one version, is taken.
    world.execution = world.pipelines.start(PIPELINE_ONE)
    pipeline.state_version = pipeline.declared_version = 8
    if canary:
        assert world.post("approve", claims=ANN3)[1]["detail"] == release.RECEIPT_REQUIRED
    else:
        assert world.post("approve", claims=ANN3)[0] == 200


# --- REL-03: the proposer of an approved change -----------------------------------------------------------


def test_the_proposer_of_an_approved_change_is_refused_the_approval_and_another_person_approves(world):
    world.proposal("ann-1")
    code, body = world.post("approve")
    assert (code, body["detail"]) == (403, release.PROPOSER_REFUSED) and "REL-03-N" in body["detail"]
    assert world.puts() == [] and world.waits()
    # The gate was not read for a caller the rule before it refuses.
    assert world.pipelines.operations() == ["get_pipeline_state", "get_pipeline"]
    (denied,) = world.releases()
    assert (denied["outcome"], denied["actor_subject"], denied["execution_id"]) == ("denied", "ann-1", world.execution)
    # Repeated, it is not written again.
    assert world.post("approve")[0] == 403 and len(world.releases()) == 1
    # Twin: a second approver of the same tenant approves.
    assert world.post("approve", claims=ANN3)[0] == 200


def test_the_proposer_may_still_reject(world):
    world.proposal("ann-1")
    assert world.post("approve")[0] == 403
    code, body = world.post("reject")
    assert code == 200 and body["decision"] == "Rejected"


@pytest.mark.parametrize(
    ("seeded", "refused"),
    [
        ({"days_ago": 29}, True),
        ({"days_ago": 31}, False),  # outside the window
        ({"phase": "intent"}, True),  # an approval whose result is missing may have been taken
        ({"outcome": "denied"}, False),  # an approval that was refused was not taken
        ({"tenant": "ws2", "agent": "claims-agent"}, False),  # a change of another Workstream
    ],
)
def test_which_approved_changes_stop_their_proposer(world, seeded, refused):
    world.proposal("ann-1", **seeded)
    assert world.post("approve")[0] == (403 if refused else 200)


def test_an_approval_of_a_proposal_that_failed_does_not_stop_its_proposer(world):
    world.proposal("ann-1", phase="intent", request="r-1")
    world.proposal("ann-1", outcome="failed", request="r-1")
    assert world.post("approve")[0] == 200


def test_the_platform_role_does_not_bypass_the_proposer_rule(world):
    world.proposal("pat-1")
    code, body = world.post("approve", claims=PAT)
    assert code == 403 and "REL-03-N" in body["detail"]
    assert world.post("approve", claims=SEC)[0] == 200  # twin


def test_no_approval_is_taken_while_the_proposals_cannot_be_read(world):
    world.dynamo.fail_query = True
    code, body = world.post("approve")
    assert (code, body) == (503, {"detail": release_flow.TRAIL_NOT_READ})
    assert world.puts() == [] and world.waits() and world.dynamo.items == {}
    # Twin: a rejection reads no proposal, and is taken.
    assert world.post("reject")[0] == 200


def test_no_approval_is_taken_on_a_history_that_does_not_say_who_proposed(world, caplog):
    world.proposal(None)
    code, body = world.post("approve")
    assert (code, body["detail"]) == (409, release_flow.PROPOSERS_NOT_FOUND) and body["request_id"]
    assert world.puts() == [] and world.releases() == [] and len(refusals_logged(caplog)) == 1
    assert world.post("reject")[0] == 200  # twin


# --- REL-04: the evaluation gate, or the attestation -------------------------------------------------------


@pytest.mark.parametrize("gate", ["Failed", "InProgress", "Abandoned", None])
def test_an_approval_needs_the_gate_of_the_execution_and_a_rejection_does_not(monkeypatch, gate):
    world = World(monkeypatch, start=False)
    world.execution = world.pipelines.start(PIPELINE_ONE, gate=gate)
    # An attestation does not stand in for a gate that did not succeed.
    code, body = world.post("approve", evidence_attested=True)
    wanted = release.GATE_DID_NOT_RUN if gate is None else release.GATE_NOT_SUCCEEDED.format(status=gate)
    assert (code, body["detail"]) == (403, wanted) and "REL-04-N" in body["detail"]
    assert world.puts() == [] and world.waits()
    assert world.trail() == [("release_approve", "result", "denied")]
    # Twin: the same execution is rejected.
    assert world.post("reject")[0] == 200


@pytest.mark.parametrize("newest_first", [False, True])
def test_a_gate_that_succeeded_when_the_stage_was_retried_counts(monkeypatch, newest_first):
    world = World(monkeypatch, start=False)
    world.pipelines.newest_actions_first = newest_first
    world.execution = world.pipelines.start(PIPELINE_ONE, gate="Failed")
    assert world.post("approve")[0] == 403
    world.pipelines.run(PIPELINE_ONE, world.execution, "Prod", "EvaluationGate", "Succeeded")
    assert world.post("approve")[0] == 200


def test_no_approval_is_taken_on_a_gate_that_could_not_be_read(world, caplog):
    world.pipelines.fail["list_action_executions"] = client_error("AccessDeniedException")
    code, body = world.post("approve")
    assert (code, body["detail"]) == (502, release_flow.GATE_NOT_READ.format(code="AccessDeniedException"))
    assert world.puts() == [] and world.waits() and world.releases() == []
    assert len(refusals_logged(caplog)) == 1 and body["request_id"] in refusals_logged(caplog)[0]
    # Twin: a rejection does not read the gate.
    assert world.post("reject")[0] == 200


def test_a_pipeline_without_a_gate_is_approved_only_when_the_evidence_is_attested(world):
    execution = world.pipelines.start(PIPELINE_TWO)
    claims_agent = {"tenant_id": "ws2", "environment": "prod", "agent": "claims-agent", "execution_id": execution}
    code, body = world.post("approve", claims=ANN2, **claims_agent)
    assert (code, body["detail"]) == (403, release.NOT_ATTESTED) and "REL-04-N" in body["detail"]
    assert world.puts() == [] and world.waits(PIPELINE_TWO)
    # Twin: attested, the approval is taken, for the approval action this pipeline has.
    code, body = world.post("approve", claims=ANN2, evidence_attested=True, **claims_agent)
    assert code == 200 and body["approval_action"] == "Prod/ProdGatewayApproval"
    assert world.puts()[0]["actionName"] == "ProdGatewayApproval"
    intent, result = [row for row in world.releases() if row["outcome"] == "allowed"]
    assert intent["evidence_attested"] == result["evidence_attested"] == "True"
    assert intent["reason"] == release.allow_reason("approve", False)
    # A pipeline that has no gate is not asked for its runs.
    assert "list_action_executions" not in world.pipelines.operations()


def test_a_rejection_of_a_pipeline_without_a_gate_needs_no_attestation(world):
    execution = world.pipelines.start(PIPELINE_TWO)
    code, body = world.post(
        "reject", claims=ANN2, tenant_id="ws2", environment="prod", agent="claims-agent", execution_id=execution
    )
    assert code == 200 and body["decision"] == "Rejected"


# --- the pipeline's state cannot be read -------------------------------------------------------------------


def test_nothing_is_decided_when_the_state_of_the_pipeline_cannot_be_read(world, caplog):
    world.pipelines.fail["get_pipeline_state"] = client_error("AccessDeniedException")
    for action in ("approve", "reject"):
        code, body = world.post(action)
        assert (code, body["detail"]) == (502, release_flow.STATE_NOT_READ.format(code="AccessDeniedException"))
        assert body["action"] == f"release_{action}" and body["request_id"]
    assert world.puts() == [] and world.dynamo.calls == [] and len(refusals_logged(caplog)) == 2
    del world.pipelines.fail["get_pipeline_state"]
    assert world.post("approve")[0] == 200  # twin


# --- the answer to the pipeline fails ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "status", "said", "after"),
    [
        # Somebody answered between the read and the answer, or the approval expired.
        (client_error("InvalidApprovalTokenException"), 409, "REL-02-N", None),
        (client_error("ApprovalAlreadyCompletedException"), 409, "REL-02-N", None),
        # The pipeline was changed in between: the approval is not there, so it does not wait either.
        (client_error("ActionNotFoundException"), 409, "no longer has this approval", None),
        (client_error("StageNotFoundException"), 409, "no longer has this approval", None),
        (client_error("PipelineNotFoundException"), 409, "no longer has this approval", None),
        # A refusal: nothing was told, nothing was decided, and the approval still waits.
        (client_error("AccessDeniedException"), 502, "refused the decision (AccessDeniedException)", "InProgress"),
        (client_error("ThrottlingException"), 502, "refused the decision (ThrottlingException)", "InProgress"),
        (client_error("ValidationException"), 502, "refused the decision (ValidationException)", "InProgress"),
        # No reply that says so: it is not known.
        (client_error("InternalFailure"), 502, "It is not known whether the pipeline received", "unknown"),
        (ReadTimeoutError(endpoint_url="https://codepipeline.example"), 502, "It is not known whether", "unknown"),
    ],
    ids=[
        "answered",
        "completed",
        "action-gone",
        "stage-gone",
        "pipeline-gone",
        "denied",
        "throttled",
        "invalid",
        "server-error",
        "no-reply",
    ],
)
def test_an_answer_the_pipeline_did_not_take_is_recorded_as_what_it_is(world, failure, status, said, after):
    world.pipelines.fail["put_approval_result"] = failure
    code, body = world.post("approve")
    assert code == status and said in body["detail"], body
    assert body["action"] == "release_approve" and body["request_id"]
    # The answer was sent once, and the intent and what became of it are on record.
    assert len(world.puts()) == 1 and world.waits()
    intent, result = world.dynamo.events()
    assert (intent["phase"], intent["outcome"]) == ("intent", "allowed")
    assert (result["phase"], result["outcome"], result["reason"]) == ("result", "failed", body["detail"])
    assert intent["request_id"] == result["request_id"] == body["request_id"]
    assert result.get("status_after") == after and result["status_before"] == "InProgress"
    # What became of the approval, never what the pipeline was told: only a result that says
    # ``allowed`` names an answer the pipeline took (REL-WEB-3).
    assert result.get("status_after") not in ("Approved", "Rejected")
    # Twin: the pipeline takes the answer.
    del world.pipelines.fail["put_approval_result"]
    assert world.post("approve")[0] == 200
    taken = world.dynamo.events()[-1]
    assert (taken["outcome"], taken["status_after"]) == ("allowed", "Approved")


def test_an_answer_whose_reply_was_lost_is_not_known_and_the_pipeline_names_the_request(world):
    world.pipelines.lose_reply = True
    code, body = world.post("approve")
    assert code == 502 and body["detail"] == release_flow.NOT_KNOWN_WHETHER_SENT.format(code="ReadTimeoutError")
    result = world.dynamo.events()[-1]
    assert (result["outcome"], result["status_after"]) == ("failed", "unknown")
    # The pipeline did take it. Its approval is answered, and its summary names the request the person was told.
    approval = world.pipelines.approval(PIPELINE_ONE)
    assert approval.status == "Succeeded" and body["request_id"] in approval.summary
    assert len(world.puts()) == 1  # it was not sent a second time
    # Deciding again is refused: nothing waits any more.
    world.pipelines.lose_reply = False
    assert world.post("approve")[0] == 409


def test_which_failures_of_the_answer_leave_it_open_whether_it_was_taken():
    applied = release_calls.may_have_been_applied
    assert applied(ReadTimeoutError(endpoint_url="x")) and applied(ConnectionError()) and applied(TimeoutError())
    assert applied(client_error("InternalFailure")) and applied(client_error("ServiceUnavailableException"))
    for refused in ("AccessDeniedException", "ValidationException", "InvalidApprovalTokenException"):
        assert not applied(client_error(refused))
    # The answer is sent once, so "too many requests" is a refusal like any other.
    assert (
        not applied(client_error("ThrottlingException"))
        and client_error("ThrottlingException").response["ResponseMetadata"]["HTTPStatusCode"] == 429
    )
    no_status = client_error("Odd")
    del no_status.response["ResponseMetadata"]
    assert applied(no_status)


def test_the_answer_is_sent_through_a_client_that_sends_it_once():
    settings = load_action_settings({**BASE_ENV, "PORTAL_ACTION_ROLE": "release-approver"})
    actions_app._clients.clear()
    try:
        answers = actions_app.approval_client(settings)
        reads = actions_app.pipeline_client(settings)
        assert answers is not reads and answers is actions_app.approval_client(settings)
        assert answers.meta.config.retries == {"total_max_attempts": 1, "mode": "standard"}
        assert reads.meta.config.retries == BOTO_CONFIG.retries != answers.meta.config.retries
        assert answers.meta.region_name == reads.meta.region_name == settings.registry_region
        assert answers.meta.config.read_timeout == BOTO_CONFIG.read_timeout
    finally:
        actions_app._clients.clear()


# --- the audit trail cannot be written ----------------------------------------------------------------------


def test_nothing_is_sent_to_the_pipeline_when_the_intent_cannot_be_written(world):
    world.dynamo.fail_put_numbers = {1}
    code, body = world.post("reject")
    assert (code, body) == (503, {"detail": release_flow.TRAIL_NOT_WRITTEN})
    assert world.puts() == [] and world.waits() and world.dynamo.items == {}
    assert world.post("reject")[0] == 200  # twin: the trail is written, and the decision is sent


def test_a_decision_whose_result_cannot_be_written_stands_and_says_so(world):
    world.dynamo.fail_put_numbers = {2}
    code, body = world.post("approve")
    assert code == 200 and body["audit_complete"] is False
    assert world.pipelines.approval(PIPELINE_ONE).status == "Succeeded"
    assert world.trail() == [("release_approve", "intent", "allowed")]  # the intent records it


def test_a_refusal_whose_mark_cannot_be_written_is_not_written_either(world, caplog):
    world.dynamo.fail_put_numbers = {1}
    code, body = world.post("approve", execution_id=str(uuid.uuid4()))
    assert code == 409 and world.dynamo.items == {}
    assert any("logged, not written to the audit trail" in r.getMessage() for r in caplog.records)
    # Twin: with the table back, the same refusal is written once.
    assert world.post("approve", execution_id=str(uuid.uuid4()))[0] == 409 and len(world.releases()) == 1


def test_the_function_keeps_to_the_partitions_its_role_may_touch(world):
    """Approvals, refusals and a rejection under the leading keys of the role: write RELEASE#, read PROPOSALS#."""
    world.proposal("ann-1")
    world.dynamo = guarded = LeadingKeys(world.dynamo.items, write=("RELEASE#",), read=("PROPOSALS#",))
    assert world.post("approve")[0] == 403  # the proposer
    assert world.post("approve", execution_id=str(uuid.uuid4()), claims=ANN3)[0] == 409
    assert world.post("approve", claims=ANN3)[0] == 200
    world.execution = world.pipelines.start(PIPELINE_ONE)
    assert world.post("reject", claims=SEC)[0] == 200
    assert guarded.denied == []
    assert {pk.split("#", 1)[0] for pk, _ in guarded.items} == {"RELEASE", "PROPOSALS"}
    # Twin: a role that may write another function's partition and not this one is stopped at the intent.
    world.execution = world.pipelines.start(PIPELINE_ONE)
    world.dynamo = wrong = LeadingKeys(world.dynamo.items, write=("RECORD#", "CONTAINMENT#"), read=("PROPOSALS#",))
    assert world.post("reject", claims=SEC)[0] == 503
    assert wrong.denied == [("PutItem", "RELEASE#ws1/travel-agent")] and world.waits()


# --- the token of an approval -------------------------------------------------------------------------------


def test_the_token_of_an_approval_is_in_no_answer_no_log_line_and_no_audit_event(world, caplog):
    caplog.set_level("DEBUG")
    world.proposal("ann-1")
    assert world.post("approve")[0] == 403
    assert world.post("approve", claims=DEV)[0] == 403
    assert world.post("approve", claims=ANN2)[0] == 404
    assert world.post("approve", claims=ANN3, execution_id=str(uuid.uuid4()))[0] == 409
    world.pipelines.fail["put_approval_result"] = client_error("InternalFailure")
    assert world.post("approve", claims=ANN3)[0] == 502
    world.pipelines.fail["put_approval_result"] = client_error("InvalidApprovalTokenException")
    assert world.post("approve", claims=ANN3)[0] == 409
    del world.pipelines.fail["put_approval_result"]
    assert world.post("approve", claims=ANN3)[0] == 200
    world.execution = world.pipelines.start(PIPELINE_ONE)
    assert world.post("reject", claims=SEC)[0] == 200
    tokens = world.pipelines.tokens()
    assert len(tokens) == 2
    said = "\n".join([*world.answers, caplog.text, world.stored()])
    assert len(world.answers) == 8 and len(said) > 4000
    for token in tokens:
        assert token not in said
    # Twin: the function did hand the pipeline service a token it accepted, twice.
    assert world.pipelines.spent == tokens


# --- what is not a decision ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"reason": "short"},
        {"reason": ""},
        {"reason": "x" * 501},
        {"execution_id": "not-an-execution"},
        {"evidence_sha256": "zz"},
        {"environment": "staging"},
        {"pipeline_name": PIPELINE_TWO},
        {"stage": "RegistryRoles", "approval_action": "GatewayPermissionReady"},
        {"token": "0a1b2c3d-0000-4000-8000-00000000000a"},
    ],
)
def test_a_request_that_is_not_a_decision_is_refused_before_anything_is_read(world, change):
    code, body = world.post("approve", **change)
    assert code == 422 and isinstance(body["detail"], list)
    assert world.pipelines.calls == [] and world.dynamo.calls == [] and world.waits()


@pytest.mark.parametrize("missing", ["tenant_id", "environment", "execution_id", "reason", "evidence_sha256"])
def test_every_part_of_a_decision_is_asked_for(world, missing):
    body = {
        "tenant_id": "ws1",
        "environment": "nonprod",
        "execution_id": world.execution,
        "reason": REASON,
        "evidence_sha256": HASH,
    }
    del body[missing]
    assert world.post("approve", body=body)[0] == 422 and world.pipelines.calls == []
    assert world.post("approve", body="{not json")[0] == 422


def test_a_caller_without_a_token_or_a_role_is_refused(world):
    assert world.post("approve", claims=None) == (401, {"detail": "Not authenticated"})
    stranger = {"sub": "x", "cognito:groups": "[strangers]"}
    assert world.post("approve", claims=stranger) == (403, {"detail": "No portal role is assigned to this identity"})
    assert world.pipelines.calls == [] and world.dynamo.calls == []


def test_the_claims_in_the_event_carry_no_weight(world):
    """A caller who invokes the function directly writes the event. The token alone says who the caller is."""
    request = event("/agents/travel-agent/release/approve", "POST", DEV)
    request["requestContext"]["authorizer"] = {"jwt": {"claims": ANN, "scopes": []}, "lambda": {"subject": "ann-1"}}
    request["body"] = json.dumps(
        {
            "tenant_id": "ws1",
            "environment": "nonprod",
            "execution_id": world.execution,
            "reason": REASON,
            "evidence_sha256": HASH,
        }
    )
    request["headers"]["content-type"] = "application/json"
    response = world.handler(request, None)
    assert response["statusCode"] == 403 and "'developer'" in response["body"] and world.waits()


# --- the function serves its two routes and nothing else ------------------------------------------------------


def test_the_function_serves_its_two_routes_and_nothing_else(world):
    served = sorted((route.path, sorted(route.methods)) for route in iter_route_contexts(world.application.routes))
    assert served == [
        ("/api/v1/agents/{agent_id}/release/approve", ["POST"]),
        ("/api/v1/agents/{agent_id}/release/reject", ["POST"]),
    ]
    for method, path in (
        ("GET", "/agents/travel-agent/release/approve"),
        ("POST", "/agents/travel-agent/release/override"),
        ("POST", "/agents/travel-agent/containment/contain"),
        ("POST", "/registrations/rec000000001/approve"),
        ("GET", "/agents/travel-agent/evals/runs"),
        ("GET", "/users/me"),
    ):
        response = world.handler(event(path, method, PAT), None)
        assert (response["statusCode"], json.loads(response["body"])) == (404, {"detail": "Not found"}), path


@pytest.mark.parametrize("role_env", ["approver", "containment", "registrar", "release", None])
def test_a_function_that_is_wired_as_another_serves_nothing(world, monkeypatch, role_env):
    if role_env is None:
        monkeypatch.delenv("PORTAL_ACTION_ROLE")
    else:
        monkeypatch.setenv("PORTAL_ACTION_ROLE", role_env)
    assert world.post("approve", claims=PAT) == (404, {"detail": "Not found"})
    assert world.pipelines.calls == [] and world.waits()


@pytest.mark.parametrize("role", ["registrar", "approver", "containment"])
def test_no_other_action_function_serves_a_release_decision(monkeypatch, role):
    monkeypatch.setenv("PORTAL_ACTION_ROLE", role)
    handler = Mangum(actions_app.create_action_app(role), lifespan="off")
    for action in ("approve", "reject"):
        request = event(f"/agents/travel-agent/release/{action}", "POST", PAT)
        request["body"] = json.dumps({"reason": REASON})
        assert handler(request, None)["statusCode"] == 404


def test_the_read_api_serves_no_release_decision():
    handler = Mangum(create_app(), lifespan="off")
    for action in ("approve", "reject"):
        response = handler(event(f"/agents/travel-agent/release/{action}", "POST", PAT), None)
        assert response["statusCode"] == 405


def test_a_preflight_is_answered_for_post_alone(world):
    preflight = {"origin": "https://portal.example.com", "access-control-request-method": "POST"}
    response = world.handler(event("/agents/a/release/approve", "OPTIONS", None, headers=preflight), None)
    assert response["statusCode"] == 200
    assert response["headers"]["access-control-allow-methods"] == "POST"
    refused = world.handler(
        event(
            "/agents/a/release/approve", "OPTIONS", None, headers={**preflight, "access-control-request-method": "PUT"}
        ),
        None,
    )
    assert refused["statusCode"] == 400


# --- configuration, the entry point and the package -----------------------------------------------------------


def test_the_settings_of_the_release_approval_function():
    env = {**BASE_ENV, "PORTAL_ACTION_ROLE": "release-approver", "PORTAL_CELLS": json.dumps(CELLS)}
    settings = load_action_settings(env)
    assert settings.action_role == "release-approver"
    assert [c.pipeline_name for c in settings.cells] == [
        PIPELINE_ONE,
        PIPELINE_ONE,
        PIPELINE_TWO,
        None,
        PIPELINE_SHARED,
        PIPELINE_SHARED,
    ]
    for wrong in ("release", "release_approver", "releaser"):
        with pytest.raises(ConfigError, match="registrar, approver, containment, release-approver, proposer or"):
            load_action_settings({**env, "PORTAL_ACTION_ROLE": wrong})
    with pytest.raises(ConfigError, match="PORTAL_CELLS"):
        load_action_settings({k: v for k, v in env.items() if k != "PORTAL_CELLS"})
    # A pipeline name that could be a pattern is refused when the function starts.
    bad = [cell("ws1", "travel-agent", "nonprod", CELL_ACCOUNT, "agenticai-*")]
    with pytest.raises(ConfigError, match="pipelineName"):
        load_action_settings({**env, "PORTAL_CELLS": json.dumps(bad)})
    with pytest.raises(ValueError, match="release-approver"):
        actions_app.create_action_app("release")


def test_the_entry_point_loads_the_function_and_the_build_copies_it():
    script = (
        "import release_approver_handler as entry\n"
        "from fastapi.routing import iter_route_contexts\n"
        "paths = sorted(route.path for route in iter_route_contexts(entry.app.routes))\n"
        "wanted = ['/api/v1/agents/{agent_id}/release/' + decision for decision in ('approve', 'reject')]\n"
        "assert paths == wanted, paths\n"
        "assert callable(entry.handler)\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert result.returncode == 0 and result.stdout.strip() == "ok", result.stderr
    copied = next(line for line in (ROOT / "build.sh").read_text().splitlines() if line.startswith("cp handler.py"))
    assert "release_approver_handler.py" in copied.split()
    assert "MIT-0" in (ROOT / "release_approver_handler.py").read_text()
