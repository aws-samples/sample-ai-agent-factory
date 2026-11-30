# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A change proposal as the read API shows it."""

from __future__ import annotations

from portal_api import proposals
from portal_api.models.portal import AuditEvent
from portal_api.models.proposals import Proposal

# The answer for a proposal that does not exist, and for one of a tenant the caller does not read.
NOT_FOUND = "Proposal not found"
# The answer of every read in a deployment that does not take proposals.
NOT_ACTIVE = "Change proposals are not switched on in this deployment."
# The answer of the download for a proposal the caller reads that is not approved.
NO_DESCRIPTOR = "This proposal has no change descriptor: only an approved proposal has one."


def proposal(
    state: proposals.State,
    caller_subject: str,
    events: list[AuditEvent] | None = None,
    events_truncated: bool = False,
) -> Proposal:
    """One proposal for one caller. ``events`` is its history, for the read of a single proposal.

    The status, the decision and the descriptor are what the proposal's four
    items say (``proposals.State``): a decision is shown only when it
    settled the proposal, and a descriptor only for an approval that did.
    """
    made, decision, status = state.made, state.decision, state.status
    withdrawal = state.withdrawal if status == proposals.WITHDRAWN else None
    return Proposal(
        proposal_id=made.proposal_id,
        tenant_id=made.tenant_id,
        agent_id=made.agent_id,
        kind=made.kind,
        change=made.change,
        status=status,
        reason=made.reason,
        proposed_by_label=made.proposed_by_label,
        proposed_by_role=made.proposed_by_role,
        proposed_at=made.proposed_at,
        # The subject is the identity: a label can change, and is never compared.
        proposed_by_me=bool(caller_subject) and made.proposed_by == caller_subject,
        decided_by_label=decision.actor_label if decision else None,
        decided_by_role=decision.actor_role if decision else None,
        decided_at=decision.at if decision else None,
        decision_reason=decision.reason if decision else None,
        withdrawn_at=withdrawal.at if withdrawal else None,
        withdrawal_reason=withdrawal.reason if withdrawal else None,
        check=made.check,
        decision_check=decision.check if decision and status == proposals.APPROVED else None,
        descriptor=state.descriptor,
        events=events,
        events_truncated=events_truncated,
    )
