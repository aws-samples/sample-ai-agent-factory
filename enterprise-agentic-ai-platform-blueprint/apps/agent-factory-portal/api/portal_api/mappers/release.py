# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Release evidence: Workload pipeline executions as the console's evaluation-run shape.

And, with release approval, the production approval of the pipeline that
waits and the evidence that stands beside a decision on it.
"""

from __future__ import annotations

import re
from typing import Any

from portal_api import release
from portal_api.config import Cell
from portal_api.mappers.agents import AgentEntry
from portal_api.mappers.common import EPOCH_ISO, iso, text
from portal_api.models.portal import AuditEvent, MyAgentPipeline
from portal_api.models.release import (
    PendingApproval,
    ReleaseCell,
    ReleaseEvidence,
    ReleaseGate,
    ReleasePause,
    ReleaseProposal,
    ReleaseRegistration,
)
from portal_api.models.wire import EvalGate, EvalRun, EvalRuns, PipelineEvidence

_GATE_STATUS = {"Succeeded": "passed", "Failed": "failed", "InProgress": "running", "Abandoned": "error"}


def run_status(pipeline_status: str, gate_status: str | None) -> str:
    """running | passed | failed | error.

    The EvaluationGate action decides when it ran. When it did not, an
    execution still in progress is ``running`` and anything else is ``error``:
    the gate was never reached, so there is no verdict to report.
    """
    if gate_status is not None:
        return _GATE_STATUS.get(gate_status, "error")
    return "running" if pipeline_status in ("InProgress", "Stopping") else "error"


def eval_run(agent_id: str, stage: str, pipeline_name: str, item: dict[str, Any]) -> EvalRun:
    execution = item["execution"]
    gate = item.get("gate")
    pipeline_status = str(execution.get("status") or "Unknown")
    gate_status = text(gate.get("status")) if gate else None
    status = run_status(pipeline_status, gate_status)
    revisions = execution.get("sourceRevisions") or []
    revision = revisions[0] if revisions else {}
    gate_output = ((gate or {}).get("output") or {}).get("executionResult") or {}
    terminal = pipeline_status not in ("InProgress", "Stopping")

    if gate_status is None:
        reasons = [f"The evaluation gate did not run in this execution (pipeline status {pipeline_status})."]
    else:
        reasons = [f"Evaluation gate {gate_status}."]
        summary = text(gate_output.get("externalExecutionSummary"))
        if summary:
            reasons.append(summary[:500])

    return EvalRun(
        run_id=str(execution["pipelineExecutionId"]),
        agent_id=agent_id,
        stage=stage,
        git_sha=text(revision.get("revisionId")),
        started_at=iso(execution.get("startTime")) or EPOCH_ISO,
        finished_at=iso(execution.get("lastUpdateTime")) if terminal else None,
        status=status,
        gate=None if status == "running" else EvalGate(passed=status == "passed", reasons=reasons),
        pipeline=PipelineEvidence(
            pipeline_name=pipeline_name,
            execution_id=str(execution["pipelineExecutionId"]),
            status=pipeline_status,
            source_revision=text(revision.get("revisionId")),
            source_summary=text(revision.get("revisionSummary")),
            trigger_type=text((execution.get("trigger") or {}).get("triggerType")),
            evaluation_gate_status=gate_status,
            evaluation_gate_summary=(text(gate_output.get("externalExecutionSummary")) or "")[:500] or None,
            evaluation_gate_started_at=iso((gate or {}).get("startTime")),
            evaluation_gate_finished_at=iso((gate or {}).get("lastUpdateTime")),
        ),
    )


def eval_runs(agent_id: str, stage: str, pipeline_name: str, items: list[dict[str, Any]]) -> EvalRuns:
    runs = [eval_run(agent_id, stage, pipeline_name, item) for item in items]
    runs.sort(key=lambda r: r.started_at, reverse=True)
    current = runs[0] if runs else None
    return EvalRuns(runs=runs, current_build_tag=current.git_sha if current else None, current_run=current)


# A revision summary is a commit message, or whatever the source provider put there: the service
# allows 2,048 characters. A row of "my agents" carries its beginning.
MAX_SOURCE_SUMMARY = 200


def latest_execution(pipeline_name: str, item: dict[str, Any] | None) -> MyAgentPipeline:
    """A pipeline's newest execution, as ``aws.pipelines.latest_execution`` returns it, for a row of "my agents".

    ``None`` is a pipeline with no execution.
    """
    if item is None:
        return MyAgentPipeline(state="no_executions", pipeline_name=pipeline_name)
    execution, gate = item["execution"], item.get("gate")
    revisions = execution.get("sourceRevisions") or []
    revision = revisions[0] if revisions else {}
    summary = text(revision.get("revisionSummary"))
    return MyAgentPipeline(
        state="ok",
        pipeline_name=pipeline_name,
        execution_id=str(execution["pipelineExecutionId"]),
        status=text(execution.get("status")),
        evaluation_gate_status=text(gate.get("status")) if gate else None,
        started_at=iso(execution.get("startTime")),
        source_revision=text(revision.get("revisionId")),
        source_summary=summary[:MAX_SOURCE_SUMMARY] if summary else None,
    )


# --- release approval ------------------------------------------------------------------------------

NO_CELL = "This agent does not belong to a configured cell, so it has no pipeline."
NO_PIPELINE = "No pipeline name is configured for this agent's cell."
NOT_ACTIVE = (
    "Release approval is not switched on in this deployment. The state of the pipeline's production approval "
    "is not read here, and a decision on it is taken in the AWS CodePipeline console."
)
NOT_READABLE = (
    "The state of the pipeline could not be read ({code}), so it is not known whether a production approval waits."
)
NOT_DECIDABLE = (
    "A production approval of this pipeline is in progress and cannot be decided here: the pipeline gives no "
    "token for it, or more than one waits. Decide it in the AWS CodePipeline console."
)
# The pipeline stands still at a manual approval that is not its production approval. Said of one
# such step and of several. ``where`` names them (``release.paused_where``).
PAUSED_ELSEWHERE = (
    "The pipeline is paused at {where}. That step is not the production approval: it is answered in the "
    "pipeline, in AWS CodePipeline, and not in the portal. No production approval waits."
)
PAUSED_ELSEWHERE_MANY = (
    "The pipeline is paused at {where}. Those steps are not the production approval: they are answered in the "
    "pipeline, in AWS CodePipeline, and not in the portal. No production approval waits."
)
GATE_NOT_READ = "The evaluation gate of the execution that waits could not be read ({code})."
# Why ``waiting_since`` is null. The state of a pipeline holds no time for an approval that still
# waits: the time is the start of the approval's action execution, which is read with the others
# of its execution.
WAITING_NOT_READ = (
    "When this approval began to wait, and what the execution deployed before it, is not known: the action "
    "executions of the execution could not be read ({code})."
)
WAITING_NOT_LISTED = (
    "When this approval began to wait, and what the execution deployed before it, is not known: the pipeline's "
    "list of the execution's action executions does not hold the approval that waits, or does not say when it "
    "started."
)
# Why no approval is offered to anybody who may decide while the declaration could not be read.
DECLARATION_NOT_READ = (
    "Whether this pipeline takes its production approval only with a release receipt is not known: the "
    "declaration of the pipeline could not be read ({code}). No approval is offered while that is so. A rejection "
    "can be taken."
)
PROPOSALS_NOT_READ = (
    "The proposals that were approved for this Workstream could not be read, so the release evidence does "
    "not list them and an approval would be refused."
)
MAX_SOURCE_SUMMARY_IN_EVIDENCE = 500
# What a person may want to look at beside the evidence, and where it is. The evidence does not hold it.
NOT_INCLUDED = (
    "The tools and the policy mode of the Workstream's Tool Gateways in nonproduction and in production, and "
    "how they differ. Each gateway is shown under Tool Gateways.",
    "The pre-promotion check of a Tool Gateway whose policy engine only logs. It is a read of the gateway.",
    "The agent's security posture, its data access and its billed cost. Each is a read of its own.",
    "What the release changes beyond the revision and its summary. That is in the repository.",
)


def release_cell(cell: Cell) -> ReleaseCell:
    return ReleaseCell(tenant_id=cell.tenant_id, agent_id=cell.agent_id, environment=cell.environment)


# --- what the execution that waits deployed before its approval -------------------------------------

# One sentence for each deployment action. Each is read after "this execution has already done
# the following, which a rejection does not take back". It says that the action succeeded, which
# is what was read, and never that it changed something: a deployment that found nothing to
# change succeeds as well.
DEPLOYED_STACK = "In stage {stage}, the deployment action {action} succeeded {where}: AWS CloudFormation stack {stack}."
DEPLOYED_OTHER = "In stage {stage}, the deployment action {action} ({provider}) succeeded {where}."
IN_PRODUCTION = "in the account of the Workstream's production cell"
IN_SHARED = "in the account that holds the Workstream's production cell and its nonproduction cell"
IN_PIPELINE_ACCOUNT = "in the pipeline's own account, because the action names no role of another account"
DEPLOYED_MORE = (
    "{count} more deployment actions of this execution succeeded in those accounts before the approval and "
    "are not listed here."
)
MAX_DEPLOYED_BEFORE = 20
MAX_NAME = 128
_NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9._@:/+=-]", re.ASCII)


def _named(value: str | None, otherwise: str) -> str:
    """A name the pipeline service gave, as plain text: its letters, digits and marks, and no more than ``MAX_NAME``."""
    return _NOT_IN_A_NAME.sub("", value or "")[:MAX_NAME] or otherwise


def deployed_before(
    deployments: tuple[release.ActionRun, ...] | None, production: frozenset[str], nonproduction: frozenset[str]
) -> list[str] | None:
    """What the execution that waits deployed before its approval, where a rejection would leave it, as sentences.

    ``deployments`` are the deployment actions of the execution that
    succeeded before the approval (``release.deployments_before``), or
    ``None`` when that could not be told. ``production`` and
    ``nonproduction`` are the accounts of the Workstream's production and
    nonproduction cells, as the portal's configuration has them.

    The answer names the deployments that ran in an account of the
    Workstream's production cell, and those that ran in the pipeline's own
    account, which the portal cannot place. A deployment in any other
    account is not listed: it is not in production.

    - A list of sentences: one for each such deployment, oldest first, at
      most ``MAX_DEPLOYED_BEFORE`` and then one that says how many more.
    - An empty list: no deployment action of the execution succeeded before
      the approval in such an account. It says nothing of what a build
      action did (``release.deployments_before``).
    - ``None``: it cannot be told. The action executions were not read, or
      not to their end, or do not hold the approval; or deployments
      preceded the approval and the portal does not know which account is
      production (no production cell of the Workstream is configured), or
      cannot read the account of one of them.

    Nothing here depends on who asks, and no sentence holds an account id.
    """
    if deployments is None:
        return None
    if not deployments:
        return []
    if not production or any(run.account is None and not run.own_role for run in deployments):
        return None
    sentences: list[str] = []
    for run in deployments:
        if run.account is None:
            where = IN_PIPELINE_ACCOUNT
        elif run.account in production:
            where = IN_SHARED if run.account in nonproduction else IN_PRODUCTION
        else:
            continue
        said = {"stage": _named(run.stage, "not named"), "action": _named(run.action, "not named"), "where": where}
        if run.provider == "CloudFormation" and run.stack:
            sentences.append(DEPLOYED_STACK.format(stack=run.stack, **said))
        else:
            sentences.append(DEPLOYED_OTHER.format(provider=_named(run.provider, "provider not named"), **said))
    # The same action can have succeeded twice in one execution (a stage that was retried): said once.
    sentences = list(dict.fromkeys(sentences))
    if len(sentences) > MAX_DEPLOYED_BEFORE:
        more = len(sentences) - MAX_DEPLOYED_BEFORE
        sentences = [*sentences[:MAX_DEPLOYED_BEFORE], DEPLOYED_MORE.format(count=more)]
    return sentences


def pending_approval(waiting: release.Waiting, cell: Cell, deployed: list[str] | None = None) -> PendingApproval:
    """The approval that waits, with the cell a decision on it names. It holds no token: ``waiting`` has none.

    ``deployed`` is what the execution deployed before the approval
    (``deployed_before``): ``None`` when that cannot be told.
    """
    return PendingApproval(
        execution_id=waiting.execution_id,
        stage=waiting.stage,
        action=waiting.action,
        waiting_since=waiting.waiting_since,
        pipeline_name=str(cell.pipeline_name),
        cell=release_cell(cell),
        deployed_before=deployed,
    )


def paused_elsewhere(state: release.ApprovalState) -> str:
    """The sentence for a pipeline that is paused at a manual approval the portal does not decide."""
    where, count = release.paused_where(state.pauses, state.pauses_more)
    return (PAUSED_ELSEWHERE if count == 1 else PAUSED_ELSEWHERE_MANY).format(where=where)


def release_pauses(state: release.ApprovalState) -> list[ReleasePause]:
    """The manual approvals at which the pipeline waits, as the answer lists them. None holds a token."""
    return [
        ReleasePause(stage=pause.stage, action=pause.action, execution_id=pause.execution_id, since=pause.since)
        for pause in state.pauses
    ]


def release_gate(has_gate: bool, gate: release.GateRun | None) -> ReleaseGate:
    """The evaluation gate of the execution that waits, as the evidence states it.

    ``gate`` is ``None`` when the pipeline has no such action, and when its
    runs in the execution could not be read.
    """
    if not has_gate:
        return ReleaseGate(in_pipeline=False)
    if gate is None or not gate.complete:
        return ReleaseGate(in_pipeline=True, read=False)
    return ReleaseGate(
        in_pipeline=True,
        status=gate.status if gate.found else None,
        summary=gate.summary,
        started_at=gate.started_at,
        finished_at=gate.finished_at,
    )


def release_evidence(
    *,
    entry: AgentEntry,
    cell: Cell,
    waiting: release.Waiting,
    has_gate: bool,
    gate: release.GateRun | None,
    run: EvalRun | None,
    approved: list[AuditEvent] | None,
) -> ReleaseEvidence:
    """What stands beside a decision on the approval that waits, with its hash.

    ``run`` is the row of the execution among those the portal lists, or
    ``None`` when it is not among them. ``approved`` are the approvals of
    the Workstream's proposals in the window, or ``None`` when they could
    not be read. Nothing here depends on who asks.
    """
    agent = entry.agent
    source = run.pipeline if run is not None else None
    summary = source.source_summary if source is not None else None
    evidence = ReleaseEvidence(
        agent_id=agent.id,
        agent_name=agent.name,
        cell=release_cell(cell),
        pipeline_name=str(cell.pipeline_name),
        execution_id=waiting.execution_id,
        stage=waiting.stage,
        action=waiting.action,
        waiting_since=waiting.waiting_since,
        source_revision=source.source_revision if source is not None else None,
        source_summary=summary[:MAX_SOURCE_SUMMARY_IN_EVIDENCE] if summary else None,
        evaluation_gate=release_gate(has_gate, gate),
        registration=ReleaseRegistration(
            registered=entry.record is not None,
            status=agent.registry_status,
            lifecycle_state=agent.lifecycle_state,
            review_by=agent.review_by,
            last_reviewed_at=agent.last_reviewed_at,
        ),
        risk_level=agent.risk.level,
        risk_reasons=[reason.code for reason in agent.risk.reasons],
        contained=agent.flags.contained,
        approved_proposals=[
            ReleaseProposal(proposal_id=event.proposal_id, approved_at=event.at) for event in approved or []
        ],
        proposals_read=approved is not None,
        proposals_window_days=release.PROPOSER_WINDOW_DAYS,
        not_included=list(NOT_INCLUDED),
    )
    evidence.evidence_sha256 = release.evidence_sha256(evidence.model_dump(mode="json"))
    return evidence
