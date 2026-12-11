# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Models of release approval: what the read API shows of a production approval, and a decision on it.

The read models are part of ``EvalRuns`` (``GET /agents/{id}/evals/runs``).
The request and the answer of a decision are those of the release approval
function (``POST /agents/{agent_id}/release/approve`` and ``/reject``).
Nothing here holds the token of an approval: it never leaves the function
that answers the pipeline.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from portal_api.release import EXECUTION_ID_PATTERN, REASON_MAX, REASON_MIN


class ReleaseCell(BaseModel):
    """The Workstream cell whose pipeline holds the approval: what a decision names.

    ``agent_id`` is the Workstream's agent id as the cell's configuration
    has it. It is not the id of a registration, and not the ``id`` of an
    agent in ``/agents``.
    """

    tenant_id: str
    agent_id: str
    environment: str


class PendingApproval(BaseModel):
    """A production approval of the agent's Workload pipeline that waits for an answer."""

    execution_id: str  # the pipeline execution that waits; a decision names it
    stage: str  # the pipeline's stage, for example Prod
    action: str  # its manual approval action, for example ProdApproval
    # When the approval began to wait: the start of its action execution. Null when that could
    # not be read; ``warnings`` of the answer then says why.
    waiting_since: str | None = None
    pipeline_name: str
    # What a decision is addressed to: POST /agents/{cell.agent_id}/release/approve or /reject,
    # with cell.tenant_id and cell.environment in the body.
    cell: ReleaseCell
    # What this execution deployed before the approval and a rejection, or an approval nobody
    # answers, does not take back: one sentence for each deployment action that succeeded in the
    # account of the Workstream's production cell, or in the pipeline's own account. Empty: no
    # deployment action of the execution succeeded there before the approval. Null: it cannot be
    # told. The same for every caller.
    deployed_before: list[str] | None = None


class ReleaseGate(BaseModel):
    """The ``EvaluationGate`` action of the execution that waits."""

    in_pipeline: bool  # the pipeline has an action of that name
    # False when the pipeline has one and its runs in this execution could not be read to their end.
    read: bool = True
    # The pipeline service's word for its newest run in this execution: Succeeded, Failed,
    # InProgress or Abandoned. Null when it did not run in it, or was not read.
    status: str | None = None
    summary: str | None = None  # at most 500 characters
    started_at: str | None = None
    finished_at: str | None = None


class ReleaseRegistration(BaseModel):
    """What the agent's registration says, as the inventory holds it."""

    registered: bool
    status: str | None = None  # the registry's own status; null without a registration
    lifecycle_state: str
    review_by: str | None = None  # the effective review date, YYYY-MM-DD
    last_reviewed_at: str | None = None


class ReleaseProposal(BaseModel):
    """A change proposal of the Workstream that was approved."""

    proposal_id: str | None = None
    approved_at: str


class ReleaseEvidence(BaseModel):
    """What stands beside a release decision. The same document for every person who reads the agent.

    It is made of what the portal already reads: the execution and its
    evaluation gate, the agent's registration, risk and containment, and the
    changes that were approved for the Workstream. ``not_included`` names
    what a person may want to look at as well and this document does not
    hold. Nothing in it depends on who asks, so two people who are shown
    the same evidence are shown the same ``evidence_sha256``.
    """

    agent_id: str  # the agent the evidence was read for: its id in /agents
    agent_name: str
    cell: ReleaseCell
    pipeline_name: str
    execution_id: str
    stage: str
    action: str
    waiting_since: str | None = None
    # The revision the execution releases. Null when the execution is not among the newest ten
    # the portal lists.
    source_revision: str | None = None
    source_summary: str | None = None  # at most 500 characters
    evaluation_gate: ReleaseGate
    registration: ReleaseRegistration
    risk_level: str
    risk_reasons: list[str] = Field(default_factory=list)  # the codes of the reasons
    contained: bool | None = None  # null: not known
    # The proposals of this Workstream that were approved in the last ``proposals_window_days``
    # days, newest first. Empty and ``proposals_read`` false when that could not be read.
    approved_proposals: list[ReleaseProposal] = Field(default_factory=list)
    proposals_read: bool = True
    proposals_window_days: int
    not_included: list[str] = Field(default_factory=list)
    # SHA-256 of this document as canonical JSON, without this field. A decision sends it back.
    evidence_sha256: str = ""


class ReleasePause(BaseModel):
    """A manual approval of the agent's Workload pipeline that waits and is not its production approval.

    The portal decides none of these: each is answered in the pipeline.
    The stage and the action are the pipeline's own names, as its state
    gives them. Nothing here holds the token of the approval.
    """

    stage: str  # the pipeline's stage
    action: str  # its manual approval action, as the pipeline names it
    # The execution the stage holds. Null when the pipeline's state names none.
    execution_id: str | None = None
    # Since when it waits, when the pipeline's state says so. It usually does not, and no other
    # request is made for it. Null is "not known", never "just now".
    since: str | None = None


ReleaseApprovalState = Literal[
    "not_active", "no_pipeline", "not_readable", "none", "not_decidable", "paused_elsewhere", "waiting"
]


class ReleaseApproval(BaseModel):
    """Whether a production approval of the agent's pipeline waits, and what the caller may do about it.

    ``not_active``: release approval is not switched on in this deployment;
    nothing was read of the pipeline's state. ``no_pipeline``: the agent
    belongs to no configured cell, or its cell names no pipeline.
    ``not_readable``: the state could not be read, and ``error_code`` holds
    the error code. ``none``: no production approval waits, and the pipeline
    is paused at no other manual approval that its state shows.
    ``not_decidable``: one is in progress and cannot be decided through the
    portal. ``paused_elsewhere``: no production approval waits, and the
    pipeline is paused at a manual approval that is not its production
    approval; ``paused_at`` says where. Nothing can be decided then,
    because such a step is answered in the pipeline. ``waiting``: a
    production approval waits; ``pending_approval`` and
    ``release_evidence`` describe it. It wins over a pause elsewhere.

    ``can_approve`` and ``can_reject`` say what the release approval function
    would decide for this caller on what was read here, rule by rule. They
    are an aid for the page: the function reads the pipeline again and
    decides itself.
    """

    state: ReleaseApprovalState = "not_active"
    detail: str | None = None  # a sentence for every state but none and waiting
    error_code: str | None = None  # with not_readable
    can_approve: bool = False
    can_reject: bool = False
    # Why not, as the function would say it, with the rule's id (REL-01-N, REL-03-N, REL-04-N and,
    # for a pipeline that takes its approval only with a release receipt, REL-05-N).
    # Null when the decision is open to the caller, and when nothing waits.
    approve_refusal: str | None = None
    reject_refusal: str | None = None
    # True when an approval needs evidence_attested: the pipeline has no EvaluationGate action.
    attestation_required: bool = False
    # With paused_elsewhere: the manual approvals at which the pipeline waits, in the pipeline's
    # order of stages, at most 20. Empty in every other state, also while a production approval
    # waits beside one. The same for every caller who reads the agent.
    paused_at: list[ReleasePause] = Field(default_factory=list)
    # How many more wait than paused_at lists.
    paused_more: int = 0


class ReleaseDecisionInput(BaseModel):
    """Request body of a release decision (approve and reject)."""

    model_config = {"extra": "forbid"}

    # The cell whose pipeline is decided on, with the agent id of the path: as pending_approval.cell has them.
    tenant_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    environment: Literal["nonprod", "prod"]
    # The execution the caller reviewed. The decision is refused (409) when another one waits.
    execution_id: str = Field(pattern=EXECUTION_ID_PATTERN)
    reason: str = Field(min_length=REASON_MIN, max_length=REASON_MAX)
    # The hash of the release evidence the caller was shown (release_evidence.evidence_sha256).
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    # The caller states that the evidence was reviewed. An approval of a pipeline that has no
    # evaluation gate needs it.
    evidence_attested: bool = False

    @field_validator("reason")
    @classmethod
    def _a_reason_is_more_than_blanks(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < REASON_MIN:
            raise ValueError(f"the reason needs at least {REASON_MIN} characters that are not blanks")
        return stripped


class ReleaseDecisionResult(BaseModel):
    """The answer to a release decision that the pipeline accepted."""

    action: str  # release_approve | release_reject, as the audit trail calls it
    decision: str  # what the pipeline was told: Approved | Rejected
    outcome: str = "allowed"
    reason: str  # the person's reason
    request_id: str
    tenant_id: str
    agent_id: str  # the Workstream's agent id
    environment: str
    pipeline_name: str
    approval_action: str  # the approval that was answered, as <stage>/<action>
    execution_id: str
    decided_at: str | None = None  # when the pipeline service took the answer
    # The summary the pipeline was given. It names the request and the role, never the person.
    summary: str
    evidence_sha256: str
    # False when the decision was taken but its result event could not be written. The intent
    # event, written before the pipeline was told, records it.
    audit_complete: bool = True
