# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Release approval: the production approval of a Workload pipeline, and who may answer it. Pure, no AWS call.

A Workload pipeline stops before production at a manual approval. With
release approval switched on, a person answers it in the portal, with a
reason and beside the evidence of the release, and a function with a role of
its own hands the pipeline that answer. This module holds what the two sides
share: the read API, which shows the approval that waits and says what the
caller may do about it, and the release approval function, which decides.

What is decided is named by configuration and never by the caller:

- the pipeline is the one the agent's cell names (``pipelineName``);
- the stage and the approval action are the ones the Workload pipeline gives
  its production approval: stage ``Prod``, action ``ProdGatewayApproval`` (a
  Workstream with a Tool Gateway) or ``ProdApproval`` (without one). The
  function's role can answer those two actions and no other.

The rules, in the order they are applied. The first that fails decides.

- REL-01: the caller's role is ``approver``, ``security`` or ``platform``,
  and the caller holds the tenant of every cell that names the pipeline.
  ``platform`` holds every tenant. Usually one tenant: a pipeline that cells
  of two tenants name can be decided only by someone who holds both.
- REL-02: a production approval waits, and it is for the execution the caller
  reviewed. A decision is about what was shown, never about whatever waits
  when the request arrives.
- REL-03 (approve only): the caller did not propose a change that was
  approved for the pipeline's Workstream in the last 30 days. Whoever
  proposed a change does not also approve the release that may carry it. The
  ``platform`` role does not bypass it. Anyone who may decide may reject.
- REL-04 (approve only): the ``EvaluationGate`` action of that execution
  succeeded. A pipeline that has no such action can be approved only when the
  caller states that the evidence was reviewed (``evidence_attested``).

``access_refusal`` holds REL-01. A caller it refuses has no part in the
release: nothing is read of the pipeline for such a caller and nothing is
written into its history. ``evaluate`` applies all four.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from portal_api.authorities import RELEASE_APPROVER_ROLES
from portal_api.config import Cell
from portal_api.mappers.common import iso

# The production approval of a Workload pipeline (``pipelines/workload-pipeline-stack.ts``). The
# stack names the same stage and the same two actions in the one statement that lets the release
# approval function answer an approval: keep the two alike.
APPROVAL_STAGE = "Prod"
APPROVAL_ACTIONS = ("ProdGatewayApproval", "ProdApproval")
# The action whose result an approval rests on.
GATE_ACTION = "EvaluationGate"
GATE_SUCCEEDED = "Succeeded"
# What the pipeline service calls an action that is running: an approval that waits is one.
IN_PROGRESS = "InProgress"

ACTIONS = ("approve", "reject")
# The answer the pipeline is given for each, in the two words AWS CodePipeline takes.
PIPELINE_STATUS = {"approve": "Approved", "reject": "Rejected"}
# What the audit trail calls each. Not "approve" and "reject" (a registration's decisions), and
# not "release" (the release of a contained Runtime).
EVENT_ACTION = {"approve": "release_approve", "reject": "release_reject"}

# For how long the proposer of an approved change may not approve a release of its Workstream.
PROPOSER_WINDOW_DAYS = 30
REASON_MIN, REASON_MAX = 10, 500
# The summary the pipeline is given holds at most this much of the person's reason. The pipeline
# service takes 512 characters in all.
SUMMARY_REASON_MAX = 300
SUMMARY_MAX = 512

# A pipeline execution id, and the token of an approval, as the pipeline service writes them.
# ASCII only and applied with ``fullmatch``.
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
EXECUTION_ID_PATTERN = rf"^{_UUID}$"
_TOKEN = re.compile(_UUID, re.ASCII)

ROLE_REFUSED = (
    "a release decision requires the approver, security or platform role; principal holds '{role}' (REL-01-N)"
)
TENANT_REFUSED = (
    "a release decision needs the tenant of the agent's cell, and of every other cell that uses the same "
    "pipeline; the principal does not hold them all (REL-01-N)"
)
NOTHING_WAITS = "no production approval of this agent's pipeline waits for a decision (REL-02-N)"
ANOTHER_EXECUTION = (
    "the production approval that waits is for another execution than the one that was reviewed; "
    "read the release evidence again (REL-02-N)"
)
NOT_DECIDABLE = (
    "a production approval of this agent's pipeline is in progress and cannot be decided here: the pipeline "
    "gives no token for it, or more than one waits; decide it in the AWS CodePipeline console (REL-02-N)"
)
# The pipeline said so when it was handed the decision: somebody answered first, or it expired.
ANSWERED_MEANWHILE = (
    "the production approval was answered or has expired since it was read ({code}); nothing was decided by "
    "this request; read the release evidence again (REL-02-N)"
)
PROPOSER_REFUSED = (
    f"the proposer of a change that was approved for this Workstream in the last {PROPOSER_WINDOW_DAYS} days "
    "cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)"
)
PROPOSERS_NOT_KNOWN = (
    f"who proposed the changes that were approved for this Workstream in the last {PROPOSER_WINDOW_DAYS} days "
    "could not be established, so no approval can be taken; a rejection can (REL-03-N)"
)
GATE_NOT_READ = (
    "the evaluation gate of this execution could not be read, so no approval can be taken; a rejection can (REL-04-N)"
)
GATE_DID_NOT_RUN = (
    "the evaluation gate did not run in this execution; an approval needs it to have succeeded (REL-04-N)"
)
GATE_NOT_SUCCEEDED = (
    "the evaluation gate of this execution is {status}; an approval needs it to have succeeded (REL-04-N)"
)
NOT_ATTESTED = (
    "this pipeline has no evaluation gate, so an approval needs evidence_attested: the person states that "
    "the evidence was reviewed (REL-04-N)"
)


@dataclass(frozen=True)
class Waiting:
    """A production approval that waits for an answer. It holds no token."""

    stage: str
    action: str
    execution_id: str
    waiting_since: str | None  # when the approval began to wait, ISO-8601 in UTC


@dataclass(frozen=True)
class ApprovalState:
    """What a pipeline's state says about its production approval."""

    waiting: Waiting | None
    # An approval of one of the two names is in progress and cannot be decided through the
    # portal: the state holds no token for it or names no execution, or more than one waits.
    undecidable: bool = False
    # The pipeline has an action named ``EvaluationGate``, whether it has run or not.
    has_gate: bool = False


@dataclass(frozen=True)
class GateRun:
    """The newest run of the ``EvaluationGate`` action in one execution, as far as it was read."""

    found: bool  # the action ran, or is running, in that execution
    status: str | None = None  # the pipeline service's own word: InProgress | Succeeded | Failed | Abandoned
    summary: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    # False when the actions of the execution were not read to their end: the newest run is then not known.
    complete: bool = True

    @property
    def succeeded(self) -> bool:
        return self.complete and self.found and self.status == GATE_SUCCEEDED


def _part(value: Any) -> Mapping[str, Any]:
    """A part of the state as a mapping. Anything else reads as a part that holds nothing."""
    return value if isinstance(value, Mapping) else {}


def _parts(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, (list, tuple)) else []


def _in_progress_approvals(state: Mapping[str, Any]) -> list[tuple[str, str, Any, Mapping[str, Any]]]:
    """Every approval of the two names that is in progress: (stage, action, the stage's execution, the action's run)."""
    found = []
    for stage in _parts(_part(state).get("stageStates")):
        if stage.get("stageName") != APPROVAL_STAGE:
            continue
        execution = _part(stage.get("latestExecution")).get("pipelineExecutionId")
        for action in _parts(stage.get("actionStates")):
            latest = _part(action.get("latestExecution"))
            if action.get("actionName") in APPROVAL_ACTIONS and latest.get("status") == IN_PROGRESS:
                found.append((APPROVAL_STAGE, str(action["actionName"]), execution, latest))
    return found


def _token_of(run: Mapping[str, Any]) -> str | None:
    token = run.get("token")
    return token if isinstance(token, str) and _TOKEN.fullmatch(token) else None


def approval_state(state: Mapping[str, Any]) -> ApprovalState:
    """What the answer of ``GetPipelineState`` says about the production approval. Nothing of the token is kept.

    An approval waits when the pipeline has one in-progress action of the two
    names in the stage ``Prod``, the stage names the execution it is for, and
    the action holds a token (the pipeline service asks for it with the
    answer). An approval that is in progress without those cannot be decided
    through the portal, and neither can two at once: which one a decision
    would be for is not the caller's to say. A pipeline that runs its
    executions in parallel gives no token in its state (AWS CodePipeline API
    reference, ``PutApprovalResult``).
    """
    has_gate = any(
        action.get("actionName") == GATE_ACTION
        for stage in _parts(_part(state).get("stageStates"))
        for action in _parts(stage.get("actionStates"))
    )
    running = _in_progress_approvals(state)
    if not running:
        return ApprovalState(None, False, has_gate)
    stage, action, execution, run = running[0]
    if len(running) > 1 or not isinstance(execution, str) or not execution or _token_of(run) is None:
        return ApprovalState(None, True, has_gate)
    return ApprovalState(Waiting(stage, action, execution, iso(run.get("lastStatusChange"))), False, has_gate)


def approval_token(state: Mapping[str, Any], waiting: Waiting) -> str | None:
    """The token of the approval that waits, from the same answer ``approval_state`` read it from.

    Only the release approval function asks for it, in the request that
    decides, and hands it to the pipeline service and to nothing else: it is
    in no answer, no log line and no audit event.
    """
    for stage, action, execution, run in _in_progress_approvals(state):
        if (stage, action, execution) == (waiting.stage, waiting.action, waiting.execution_id):
            return _token_of(run)
    return None


# --- the cells a pipeline belongs to --------------------------------------------------------------


def cell_named(cells: Iterable[Cell], tenant_id: str, agent_id: str, environment: str) -> Cell | None:
    """The configured cell with this tenant, agent id and environment, or ``None``."""
    for cell in cells:
        if (cell.tenant_id, cell.agent_id, cell.environment) == (tenant_id, agent_id, environment):
            return cell
    return None


def pipeline_tenants(cells: Iterable[Cell], pipeline_name: str | None) -> frozenset[str]:
    """The tenants of every configured cell that names this pipeline. Empty for no pipeline."""
    if not pipeline_name:
        return frozenset()
    return frozenset(cell.tenant_id for cell in cells if cell.pipeline_name == pipeline_name)


def pipeline_workstreams(cells: Iterable[Cell], pipeline_name: str | None) -> tuple[tuple[str, str], ...]:
    """The Workstreams this pipeline releases: the (tenant, agent id) of every cell that names it, each once."""
    if not pipeline_name:
        return ()
    return tuple(sorted({(cell.tenant_id, cell.agent_id) for cell in cells if cell.pipeline_name == pipeline_name}))


# --- the rules ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseDecision:
    allowed: bool
    reason: str
    # The HTTP status of a refusal: 403, or 409 when the state of the pipeline is what refuses.
    status: int = 200


def _deny(status: int, reason: str) -> ReleaseDecision:
    return ReleaseDecision(False, reason, status)


def role_refusal(*, action: str, role: str, principal_id: str) -> ReleaseDecision | None:
    """The refusal for a caller whose role may not decide a release, or ``None``. Needs nothing looked up."""
    if action not in ACTIONS:
        return _deny(403, f"unknown action '{action}' - fail closed")
    if not principal_id or not role:
        return _deny(403, "missing or incomplete principal - fail closed")
    if role not in RELEASE_APPROVER_ROLES:
        return _deny(403, ROLE_REFUSED.format(role=role))
    return None


def tenant_refusal(
    *, pipeline_tenants: Iterable[str], held_tenants: Iterable[str], holds_all_tenants: bool
) -> ReleaseDecision | None:
    """The refusal for a caller who does not hold every tenant of the pipeline, or ``None``.

    A pipeline with no tenant at all is one no configured cell names: only
    a mistake reaches here with it, and it is refused.
    """
    wanted = set(pipeline_tenants)
    if not wanted:
        return _deny(403, "the tenant of the agent's pipeline cannot be determined - fail closed (REL-01-N)")
    if not holds_all_tenants and not wanted <= set(held_tenants):
        return _deny(403, TENANT_REFUSED)
    return None


def access_refusal(
    *,
    action: str,
    role: str,
    principal_id: str,
    pipeline_tenants: Iterable[str],
    held_tenants: Iterable[str],
    holds_all_tenants: bool,
) -> ReleaseDecision | None:
    """REL-01: the refusal for a caller who has no part in the releases of this pipeline, or ``None``."""
    return role_refusal(action=action, role=role, principal_id=principal_id) or tenant_refusal(
        pipeline_tenants=pipeline_tenants, held_tenants=held_tenants, holds_all_tenants=holds_all_tenants
    )


def pending_refusal(
    *, waiting_execution_id: str | None, undecidable: bool, reviewed_execution_id: str
) -> ReleaseDecision | None:
    """REL-02: an approval waits, it can be decided here, and it is for the execution the caller reviewed."""
    if waiting_execution_id is None:
        return _deny(409, NOT_DECIDABLE if undecidable else NOTHING_WAITS)
    if not reviewed_execution_id or reviewed_execution_id != waiting_execution_id:
        return _deny(409, ANOTHER_EXECUTION)
    return None


def proposer_refusal(*, principal_id: str, approved_proposers: Iterable[str] | None) -> ReleaseDecision | None:
    """REL-03, for an approval: the caller is not the proposer of a change approved in the window.

    ``approved_proposers`` are the subjects of those proposers, or ``None``
    when they could not be established: then no approval is taken.
    """
    if approved_proposers is None:
        return _deny(409, PROPOSERS_NOT_KNOWN)
    if principal_id in set(approved_proposers):
        return _deny(403, PROPOSER_REFUSED)
    return None


def gate_refusal(*, has_gate: bool, gate: GateRun | None, evidence_attested: bool) -> ReleaseDecision | None:
    """REL-04, for an approval: the evaluation gate of the execution succeeded, or the evidence is attested.

    ``gate`` is the newest run of the gate in the execution, or ``None``
    when it was not read. The attestation counts only for a pipeline that
    has no such action: it never stands in for a gate that did not succeed.
    """
    if not has_gate:
        return None if evidence_attested else _deny(403, NOT_ATTESTED)
    if gate is None or not gate.complete:
        return _deny(409, GATE_NOT_READ)
    if not gate.found:
        return _deny(403, GATE_DID_NOT_RUN)
    if gate.status != GATE_SUCCEEDED:
        return _deny(403, GATE_NOT_SUCCEEDED.format(status=gate.status or "not known"))
    return None


def allow_reason(action: str, has_gate: bool) -> str:
    """What is recorded for a decision that is allowed: each rule that held, by its id."""
    held = (
        "by a person who holds the role and the pipeline's tenants (REL-01-P), for the execution that waits (REL-02-P)"
    )
    if action != "approve":
        return f"rejection of the production release {held}"
    gate = (
        "with the evaluation gate of that execution succeeded (REL-04-P)"
        if has_gate
        else "with the evidence attested, the pipeline having no evaluation gate (REL-04-P)"
    )
    return (
        f"approval of the production release {held}, who proposed no change that was approved for the "
        f"Workstream in the last {PROPOSER_WINDOW_DAYS} days (REL-03-P), {gate}"
    )


def evaluate(
    *,
    action: str,
    role: str,
    principal_id: str,
    pipeline_tenants: Iterable[str],
    held_tenants: Iterable[str],
    holds_all_tenants: bool,
    waiting_execution_id: str | None,
    reviewed_execution_id: str,
    undecidable: bool = False,
    approved_proposers: Iterable[str] | None = None,
    has_gate: bool = False,
    gate: GateRun | None = None,
    evidence_attested: bool = False,
) -> ReleaseDecision:
    """Decide one release decision request. Fails closed on anything unexpected.

    The four rules in their order. The last two are asked only of an
    approval: anyone who may decide may reject.
    """
    refusal = access_refusal(
        action=action,
        role=role,
        principal_id=principal_id,
        pipeline_tenants=pipeline_tenants,
        held_tenants=held_tenants,
        holds_all_tenants=holds_all_tenants,
    ) or pending_refusal(
        waiting_execution_id=waiting_execution_id,
        undecidable=undecidable,
        reviewed_execution_id=reviewed_execution_id,
    )
    if refusal is None and action == "approve":
        refusal = proposer_refusal(principal_id=principal_id, approved_proposers=approved_proposers) or gate_refusal(
            has_gate=has_gate, gate=gate, evidence_attested=evidence_attested
        )
    return refusal or ReleaseDecision(True, allow_reason(action, has_gate))


# --- what the pipeline is told, and the hash of what a person was shown ----------------------------------


def approval_summary(request_id: str, role: str, reason: str) -> str:
    """The summary the pipeline is given with a decision: the portal's request, the role, the reason.

    It names no person. The person is in the portal's audit trail, under the
    same request id, and the pipeline's own record names the function's
    role. The reason is put on one line and cut to ``SUMMARY_REASON_MAX``.
    """
    one_line = " ".join(reason.split())[:SUMMARY_REASON_MAX]
    return f"Agent Factory Portal request {request_id}; role {role}; {one_line}"[:SUMMARY_MAX]


def evidence_sha256(document: Mapping[str, Any]) -> str:
    """SHA-256 of the release evidence as canonical JSON (sorted keys, no white space), without the hash itself.

    Equal for two people who were shown the same evidence, and different as
    soon as one fact differs. It identifies what a person decided on; the
    release approval function stores it and does not work it out again.
    """
    body = {key: value for key, value in document.items() if key != "evidence_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
