# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Models of change proposals: what the read API shows of one, and the bodies and answers of the two functions.

``GET /proposals``, ``GET /proposals/{proposal_id}`` and the download
``GET /proposals/{proposal_id}/descriptor`` are the read API's.
``POST /proposals`` and ``POST /proposals/{proposal_id}/withdraw`` are the
proposer function's, and ``POST /proposals/{proposal_id}/approve`` and
``/reject`` the change approver function's.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, ValidationInfo, field_validator

from portal_api.models.portal import AuditEvent
from portal_api.proposals import ENFORCE, LOG_ONLY, MAX_TOOL_IDS, REASON_MAX, REASON_MIN, TOOL_ID_PATTERN

_SLUG = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
ToolId = Annotated[str, StringConstraints(pattern=TOOL_ID_PATTERN)]
Mode = Literal["LOG_ONLY", "ENFORCE"]


def _reason(value: str) -> str:
    stripped = value.strip()
    if len(stripped) < REASON_MIN:
        raise ValueError(f"the reason needs at least {REASON_MIN} characters that are not blanks")
    return stripped


class ModeChange(BaseModel):
    """A change of the policy mode: one of two, ``LOG_ONLY`` to ``ENFORCE`` or back."""

    model_config = {"extra": "forbid", "populate_by_name": True}

    # The mode every Tool Gateway of the Workstream is in now. The request is refused when the reader reports another.
    from_: Mode = Field(alias="from")
    to: Mode

    @field_validator("to")
    @classmethod
    def _to_is_the_other_mode(cls, value: str, info: ValidationInfo) -> str:
        if info.data.get("from_") == value:
            raise ValueError(f"a change of mode goes from {LOG_ONLY} to {ENFORCE} or from {ENFORCE} to {LOG_ONLY}")
        return value

    def stored(self) -> dict[str, Any]:
        """The change as a proposal holds it, and as its descriptor repeats it."""
        return {"from": self.from_, "to": self.to}


class ToolChange(BaseModel):
    """A change of tool subscriptions: tool ids to subscribe to, and tool ids to drop."""

    model_config = {"extra": "forbid"}

    add: list[ToolId] = Field(max_length=MAX_TOOL_IDS)
    remove: list[ToolId] = Field(max_length=MAX_TOOL_IDS)

    @field_validator("add")
    @classmethod
    def _each_tool_once(cls, value: list[str]) -> list[str]:
        return sorted(set(value))

    @field_validator("remove")
    @classmethod
    def _a_change_of_something(cls, value: list[str], info: ValidationInfo) -> list[str]:
        remove, add = sorted(set(value)), info.data.get("add")
        if add is None:
            return remove  # the list of tools to add is refused on its own account
        both = sorted(set(add) & set(remove))
        if both:
            raise ValueError(f"a tool cannot be added and removed in one proposal: {', '.join(both)}")
        if not add and not remove:
            raise ValueError("name at least one tool to add or to remove")
        return remove

    def stored(self) -> dict[str, Any]:
        return {"add": list(self.add), "remove": list(self.remove)}


class _ProposalInput(BaseModel):
    model_config = {"extra": "forbid"}

    # The Workstream the change is for: a tenant and an agent id of the cells' configuration.
    tenant_id: str = Field(pattern=_SLUG)
    agent_id: str = Field(pattern=_SLUG)
    reason: str = Field(min_length=REASON_MIN, max_length=REASON_MAX)

    @field_validator("reason")
    @classmethod
    def _a_reason_is_more_than_blanks(cls, value: str) -> str:
        return _reason(value)


class PolicyModeInput(_ProposalInput):
    """Request body of a proposal to change the policy mode."""

    kind: Literal["policy_mode"]
    change: ModeChange
    # A promotion to ENFORCE only: the proposer has read the promotion check and proposes the
    # change although it counted decisions that would have been denied. It is recorded only with
    # a check that did count such decisions: sent with any other, it acknowledges nothing.
    acknowledge_denies: bool = False

    @field_validator("acknowledge_denies")
    @classmethod
    def _only_a_promotion_is_acknowledged(cls, value: bool, info: ValidationInfo) -> bool:
        change = info.data.get("change")
        if value and change is not None and (change.from_, change.to) != (LOG_ONLY, ENFORCE):
            raise ValueError(f"acknowledge_denies goes with a change from {LOG_ONLY} to {ENFORCE} only")
        return value


class ToolSubscriptionInput(_ProposalInput):
    """Request body of a proposal to change tool subscriptions."""

    kind: Literal["tool_subscription"]
    change: ToolChange
    # Accepted as false, so that a client may always send the field. It has no meaning here.
    acknowledge_denies: Literal[False] = False


ProposalInput = Annotated[PolicyModeInput | ToolSubscriptionInput, Field(discriminator="kind")]


class ProposalReasonInput(BaseModel):
    """Request body of a decision on a proposal (approve and reject) and of its withdrawal."""

    model_config = {"extra": "forbid"}

    reason: str = Field(min_length=REASON_MIN, max_length=REASON_MAX)

    @field_validator("reason")
    @classmethod
    def _a_reason_is_more_than_blanks(cls, value: str) -> str:
        return _reason(value)


class Proposal(BaseModel):
    """A proposal as the read API shows it, to a caller who reads the tenant of its Workstream."""

    proposal_id: str
    # The Workstream: its tenant, and its agent id in the cells' configuration (not an agent's id in /agents).
    tenant_id: str
    agent_id: str
    kind: str  # policy_mode | tool_subscription
    # {"from", "to"} for a policy mode, {"add", "remove"} for tool subscriptions.
    change: dict[str, Any]
    status: str  # proposed | approved | rejected | withdrawn
    reason: str  # the proposer's
    proposed_by_label: str | None = None
    proposed_by_role: str | None = None
    proposed_at: str | None = None
    # True when the caller made this proposal, and so may not decide it and may withdraw it.
    proposed_by_me: bool = False
    # Set once the proposal is approved or rejected.
    decided_by_label: str | None = None
    decided_by_role: str | None = None
    decided_at: str | None = None
    decision_reason: str | None = None
    # Set once the proposal is withdrawn.
    withdrawn_at: str | None = None
    withdrawal_reason: str | None = None
    # A promotion to ENFORCE: the promotion check as it stood when the proposal was made, with
    # ``acknowledged`` (the proposer acknowledged the denials it counted). Null for every other
    # proposal, and in the list.
    check: dict[str, Any] | None = None
    # The same check as it stood when the proposal was approved. Null until then, and in the list.
    decision_check: dict[str, Any] | None = None
    # The change descriptor of an approved proposal, exactly as the approval handed it out. Null
    # for every other proposal, and in the list.
    descriptor: dict[str, Any] | None = None
    # GET /proposals/{proposal_id} only: the proposal's events, newest first. Null in the list.
    events: list[AuditEvent] | None = None
    # True when the proposal has older events than the ones listed.
    events_truncated: bool = False


class ProposalCreated(BaseModel):
    """The answer to a proposal that was recorded (201)."""

    action: str = "proposal_create"
    outcome: str = "allowed"
    proposal_id: str
    status: str = "proposed"
    tenant_id: str
    agent_id: str
    kind: str
    # What a proposal is: that nothing that is deployed was changed, when a descriptor takes effect,
    # and where the Workload pipeline takes the value from today.
    note: str | None = None
    request_id: str
    # False when the proposal was recorded and its result event could not be written.
    audit_complete: bool = True


class ProposalDecision(BaseModel):
    """The answer to a decision on a proposal, or to its withdrawal, that was recorded (200)."""

    action: str  # proposal_approve | proposal_reject | proposal_withdraw
    outcome: str = "allowed"
    proposal_id: str
    status: str  # approved | rejected | withdrawn
    reason: str  # the person's reason
    # After an approval: the change descriptor. It is also on the proposal from then on.
    descriptor: dict[str, Any] | None = None
    # After an approval: that nothing that is deployed was changed, when the descriptor takes effect,
    # and where the Workload pipeline takes the value from today.
    note: str | None = None
    request_id: str
    # False when the decision was recorded and its result event could not be written.
    audit_complete: bool = True
