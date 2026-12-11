# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Record a proposed change for a Workstream, its withdrawal, and a second person's decision on it.

Two functions run this code, each under a role of its own, and each serves
only its own half:

- the **proposer** function records a proposal (``create``) and its
  withdrawal by the person who made it (``withdraw``). Its role writes the
  partition of what was proposed and cannot write a decision;
- the **change approver** function records an approval or a rejection by a
  second person (``decide``). Its role writes the partition of the decisions
  and cannot write a proposal.

Neither changes anything that is deployed, in a cell, a registry, a pipeline
or a repository. An approval yields a change descriptor, a JSON document,
which is stored with the decision and handed back; nothing else happens. It
takes effect only when a person has merged it and the Workload pipeline has
run with the new value (``portal_api/proposals.py``, ``EFFECT`` and
``PIPELINE_SOURCE``).

One request, in this order:

1. The caller's role. A role that may propose, or decide, nothing at all is
   refused (403) before anything is looked up, and so is a role that may
   not propose a change of the kind the request names.
2. The Workstream. A proposal names it in the body; a decision and a
   withdrawal name it in the proposal's id. It must be one the function's
   own configuration holds, and the caller must hold its tenant. Otherwise
   the answer is 404, the same for a Workstream or a proposal that does not
   exist and for one of a tenant the caller does not hold. Only then is a
   proposal read, and the role is asked again for the kind it holds.
3. The rules (``portal_api/proposals.py``). From here the caller has a part
   in the Workstream's proposals, and a refusal is written to its history
   once for each person, rule and state, then logged.
4. An ``intent`` event. If it cannot be written, nothing is recorded: 503.
5. The item that is the act: the proposal itself, or the claim of a
   withdrawal or of a decision. Each is written with the condition that it
   does not exist, so of two requests the first gets it.
6. For a withdrawal and a decision, a last look at the other function's
   claim, and for a decision the confirmation that it stands
   (``proposals.State``): a proposal is never both withdrawn and decided.
7. A ``result`` event.
"""

from __future__ import annotations

import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from portal_api import authorities, proposals
from portal_api.actions import audit_writer, proposal_checks
from portal_api.actions.engine import ActionError, rule_of
from portal_api.aws import audit as audit_reader
from portal_api.aws import proposal_store
from portal_api.aws.session import error_code
from portal_api.config import CHANGE_APPROVER_ROLE, PROPOSER_ROLE, ActionSettings
from portal_api.identity.provider import Principal
from portal_api.models.portal import AuditEvent
from portal_api.models.proposals import (
    PolicyModeInput,
    ProposalCreated,
    ProposalDecision,
    ProposalReasonInput,
    ToolSubscriptionInput,
)
from portal_api.proposals import APPROVE, CREATE, PROPOSED, WITHDRAW, WITHDRAWN, Refusal, Workstream

logger = logging.getLogger(__name__)

# The whole answer for a proposal that does not exist, and for one of a tenant the caller does not hold.
NOT_FOUND = "Proposal not found"
# The same for a proposal that names a Workstream that is not configured, or of such a tenant.
WORKSTREAM_NOT_FOUND = "Workstream not found"
TRAIL_NOT_READ = "The audit trail could not be read, so nothing was recorded"
TRAIL_NOT_WRITTEN = "The audit trail could not be written, so nothing was recorded"
NOT_GRANTED = (
    "the account of this Workstream's {environments} cell does not let the portal check a proposed change "
    "there (agenticai/portalProposalChecks on its fleet reader stage), so {what} could not be checked and "
    "nothing was read there ({rule})"
)
READ_FAILED = "{what} ({code}). Nothing was recorded."
NOT_KNOWN = (
    "It is not known whether the {what} was recorded ({code}). Read the proposals again before trying "
    "again: the proposal's status says what was recorded."
)
NOT_CONFIRMED = (
    "The {what} was recorded and could not be confirmed ({code}). Read the proposal again: its status says "
    "whether the {what} stands."
)
DECIDED_ALREADY = (
    "another decision on this proposal was recorded first; nothing was decided by this request; read the proposal again"
)
WITHDRAWN_ALREADY = "this proposal was withdrawn by another request first; read the proposal again"
WITHDRAWN_MEANWHILE = (
    "the proposal was withdrawn at the same moment, so this decision does not stand and nothing was decided; "
    "read the proposal again"
)
DECIDED_MEANWHILE = "the proposal was decided at the same moment, so it was not withdrawn; read the proposal again"
BEING_DECIDED = (
    "a decision on this proposal was being recorded at the same moment, so the withdrawal was not confirmed; "
    "read the proposal again: its status says what became of it"
)
# Said with a proposal that was recorded, and with an approval: that nothing that is deployed was
# changed, when a descriptor takes effect, and where the Workload pipeline takes the value from
# today. ``{key}`` is the CDK context key of the proposal's kind (``proposals.CONTEXT_KEY``).
CREATED_NOTE = (
    "The proposal is recorded and waits for the decision of a second person. Nothing that is deployed was "
    "changed, and an approval changes nothing that is deployed either: it yields a change descriptor, which "
    "takes effect only when it is merged in the repository and the Workload pipeline of the Workstream has "
    "run with the new value. Today that pipeline takes the value from the CDK context value {key} that its "
    "stack was deployed with, not from a file of the repository."
)
APPROVED_NOTE = (
    "The proposal is approved, and nothing that is deployed was changed. The change descriptor takes effect "
    "only when it is merged in the repository and the Workload pipeline of the Workstream has run with the new "
    "value. Today that pipeline takes the value from the CDK context value {key} that its stack was deployed "
    "with, not from a file of the repository, so the person who operates the pipeline deploys the Workload "
    "pipeline stack again with the new value. The descriptor says the same, under "
    "where_the_pipeline_takes_the_value."
)
# What a rule that needs a cell is about, for the sentence that says the cell was not asked.
_CHECKED_WHAT = {
    proposals.KIND_POLICY_MODE: ("the policy mode of the Workstream's Tool Gateways", "PRO-08-N"),
    proposals.KIND_TOOL_SUBSCRIPTION: (
        "whether a Tool Gateway of the Workstream serves the tools to remove",
        "PRO-04-N",
    ),
}


class _OutcomeNotKnown(Exception):
    """A write, or the read that follows a refused one, failed: whether the item is there is not known."""


def _note(sentence: str, kind: str) -> str:
    """One of the two notes, for a proposal of this kind: it names the context key of that kind."""
    return sentence.format(key=proposals.CONTEXT_KEY[kind])


@dataclass
class Target:
    """What a request is about, once the caller is known to have a part in it.

    Everything here comes from the function's configuration and from what
    the audit table holds. The history is keyed by the Workstream's tenant
    and agent id as the configuration has them, never as a caller spelled
    them.
    """

    action: str  # create | withdraw | approve | reject
    workstream: Workstream
    kind: str
    proposal_id: str | None = None  # absent while a proposal is being made
    serial: str | None = None
    proposed_by: str | None = None
    status: str | None = None  # what the proposal was when the request read it

    @property
    def event_action(self) -> str:
        return proposals.EVENT_ACTION[self.action]

    @property
    def partition(self) -> str:
        """The partition this request's function writes: what was proposed, or what was decided."""
        tenant, agent = self.workstream.tenant_id, self.workstream.agent_id
        if self.action in proposals.PROPOSER_ACTIONS:
            return audit_reader.proposal_requests_key(tenant, agent)
        return audit_reader.proposals_key(tenant, agent)

    @property
    def once_state(self) -> str:
        """What "once" is counted in: the proposal as the request found it, or the day for a proposal being made."""
        if self.proposal_id is None:
            return f"{CREATE}:{audit_writer.now_stamp()[:10]}"
        return f"{self.proposal_id}:{self.status or ''}"


class ProposalService:
    def __init__(
        self, settings: ActionSettings, dynamodb: Any, principal: Principal, reader: proposal_checks.Reader
    ) -> None:
        self.settings = settings
        self.dynamodb = dynamodb
        self.principal = principal
        self.reader = reader

    # --- who the caller is to a Workstream ---------------------------------------------------------------

    def _serves(self, action: str) -> None:
        """Each half is served by the function whose role can write it, and by no other."""
        wanted = PROPOSER_ROLE if action in proposals.PROPOSER_ACTIONS else CHANGE_APPROVER_ROLE
        if self.settings.action_role != wanted:
            logger.error("Refusing %s: this function's part is %s", action, self.settings.action_role)
            raise ActionError(404, "Not found")

    def _tenant_refusal(self, workstream: Workstream) -> Refusal | None:
        return proposals.tenant_refusal(
            workstream.tenant_id,
            authorities.tenants_of(self.principal.groups, self.settings.group_tenant_map),
            authorities.holds_all_tenants(self.principal.role),
        )

    # --- audit ---------------------------------------------------------------------------------------------

    def _event(
        self, target: Target, request_id: str, phase: str, outcome: str, reason: str, **extra: Any
    ) -> AuditEvent:
        return AuditEvent(
            event_id=audit_writer.new_event_id(),
            request_id=request_id,
            at=audit_writer.now_stamp(),
            phase=phase,
            action=target.event_action,
            outcome=outcome,
            reason=reason[:1000],
            actor_subject=self.principal.subject,
            actor_label=self.principal.label,
            actor_role=self.principal.role,
            tenant_id=target.workstream.tenant_id,
            agent_id=target.workstream.agent_id,
            proposal_id=target.proposal_id,
            # A decision names who proposed: release approval reads it there.
            proposed_by=target.proposed_by if target.action in proposals.DECIDER_ACTIONS else None,
            **extra,
        )

    def _write(self, target: Target, event: AuditEvent, prefix: str = audit_reader.EVENT_PREFIX) -> bool:
        """Append to the Workstream's history, in this function's partition. The key comes from the configuration."""
        try:
            audit_writer.put_event(self.dynamodb, self.settings.audit_table, target.partition, event, prefix=prefix)
            return True
        except Exception as exc:  # noqa: BLE001 - the caller decides what a failed write means
            logger.error("Audit write failed (%s %s %s): %s", event.action, event.phase, event.outcome, error_code(exc))
            return False

    def _refuse(self, status: int, action: str, reason: str, about: str) -> ActionError:
        """A refusal that is logged, not written to the audit trail, and the error to raise.

        For a caller who has no part in the Workstream's proposals (the
        role, or the tenant), and for a request that failed before anything
        could be decided. Written into a history, such a refusal would let
        any signed-in person fill the history of another tenant's
        Workstream, which is never shortened. ``about`` is what the request
        named, in a form that is safe to log.
        """
        request_id = audit_writer.new_request_id()
        logger.warning(
            "Proposal refusal logged, not written to the audit trail: action=%s role=%s subject=%s about=%s "
            "request_id=%s reason=%s",
            proposals.EVENT_ACTION[action],
            self.principal.role,
            self.principal.subject,
            about,
            request_id,
            reason,
        )
        return ActionError(status, reason, action=proposals.EVENT_ACTION[action], request_id=request_id)

    def _hidden(self, action: str, answer: str, reason: str, about: str) -> ActionError:
        """The answer for what the caller has no part in: 404, the same as for what does not exist.

        The refusal is logged with its reason and a request id. The answer
        carries neither: an answer that differed between a proposal of
        another tenant and no proposal at all would say which exist.
        """
        self._refuse(404, action, f"{reason}; answered 404 as for one that does not exist", about)
        return ActionError(404, answer)

    def _deny(self, target: Target, refusal: Refusal) -> ActionError:
        """A refusal of a caller who has a part in the Workstream's proposals: recorded in its history, once.

        Once for each person, rule and state: the proposal as the request
        found it, or the day for a proposal that is being made. What makes
        the "once" hold is a mark written with the condition that it does
        not exist. If the mark cannot be written, nothing is written into
        the history either. A refusal lies in the range of the events that
        are not actions (``OTHER#``), so the read that release approval
        makes of a Workstream's decisions does not grow with refusals.
        """
        request_id = audit_writer.new_request_id()
        try:
            first: bool | None = audit_writer.mark_once(
                self.dynamodb,
                self.settings.audit_table,
                target.partition,
                target.once_state,
                self.principal.subject,
                target.event_action,
                rule_of(refusal.reason),
                request_id,
            )
        except Exception as exc:  # noqa: BLE001 - logged; the refusal stands either way
            logger.error("Audit mark failed (%s): %s", target.event_action, error_code(exc))
            first = None
        if first:
            denied = self._event(target, request_id, "result", "denied", refusal.reason, status_before=target.status)
            self._write(target, denied, prefix=audit_reader.OTHER_PREFIX)
        else:
            logger.warning(
                "Proposal refusal %s: action=%s subject=%s proposal=%s request_id=%s reason=%s",
                "logged, not written to the audit trail" if first is None else "already on record, not written again",
                target.event_action,
                self.principal.subject,
                target.proposal_id or "-",
                request_id,
                refusal.reason,
            )
        return ActionError(refusal.status, refusal.reason, action=target.event_action, request_id=request_id)

    def _failed(self, target: Target, request_id: str, status: int, reason: str) -> ActionError:
        """Record that an action whose intent is on record did not stand, and return the error to raise."""
        before = None if target.action == CREATE else PROPOSED
        self._write(target, self._event(target, request_id, "result", "failed", reason, status_before=before))
        return ActionError(status, reason, action=target.event_action, request_id=request_id)

    def _intent(self, target: Target, request_id: str, held: list[str]) -> None:
        reason = proposals.allow_reason(target.action, target.kind, held)
        before = None if target.action == CREATE else PROPOSED
        if not self._write(target, self._event(target, request_id, "intent", "allowed", reason, status_before=before)):
            raise ActionError(503, TRAIL_NOT_WRITTEN)

    def _claim(self, partition: str, sort_key: str, fields: dict[str, str | None], request_id: str) -> bool:
        """Write an item that is written once. True when it is this request's, false when another's was there.

        A write can go through while its answer is lost; the SDK then sends
        it again, and that second try is refused by the condition. So a
        refusal is looked at: the item that is there is this request's own
        when it carries this request's id. Raises ``_OutcomeNotKnown`` when
        the write, or that look, fails.
        """
        table = self.settings.audit_table
        try:
            if audit_writer.put_once(self.dynamodb, table, partition, sort_key, fields):
                return True
            stored = proposal_store.fields_of(audit_reader.read_item(self.dynamodb, table, partition, sort_key))
        except Exception as exc:  # noqa: BLE001 - whether the item is there is then not known
            raise _OutcomeNotKnown(error_code(exc)) from exc
        return stored.get("request_id") == request_id

    # --- reads ---------------------------------------------------------------------------------------------

    def _state(self, workstream: Workstream, serial: str) -> proposals.State | None:
        try:
            return proposal_store.read_state(
                self.dynamodb, self.settings.audit_table, workstream.tenant_id, workstream.agent_id, serial
            )
        except Exception as exc:  # noqa: BLE001 - no trail, nothing recorded
            logger.error("Audit trail could not be read: %s", error_code(exc))
            raise ActionError(503, TRAIL_NOT_READ) from exc

    def _resolve(self, action: str, proposal_id: str) -> tuple[Target, proposals.State]:
        """The proposal a withdrawal or a decision is about, for a caller who has a part in it."""
        principal = self.principal
        ref = proposals.parse_proposal_id(proposal_id)
        # What the caller sent is logged only in the form of an id: anything else is not repeated.
        about = proposal_id if ref is not None else "(not a proposal id)"
        blind = proposals.role_refusal(action, principal.role, principal.subject)
        if blind is not None:
            # Refused before anything is looked up, so the answer does not reveal whether the proposal exists.
            raise self._refuse(403, action, blind.reason, about)
        workstream = (
            proposals.workstream_named(self.settings.cells, ref.tenant_id, ref.agent_id) if ref is not None else None
        )
        if ref is None or workstream is None:
            raise self._hidden(action, NOT_FOUND, "the id names no proposal of a configured Workstream", about)
        refusal = self._tenant_refusal(workstream)
        if refusal is not None:
            # The caller does not hold the tenant: nothing is read of the proposal, and nothing is written.
            raise self._hidden(action, NOT_FOUND, refusal.reason, about)
        state = self._state(workstream, ref.serial)
        if state is None:
            raise self._hidden(action, NOT_FOUND, "no such proposal was made", about)
        refusal = proposals.kind_refusal(action, state.made.kind, principal.role)
        if refusal is not None:
            raise self._refuse(403, action, refusal.reason, about)
        target = Target(
            action,
            workstream,
            state.made.kind,
            proposal_id=state.made.proposal_id,
            serial=ref.serial,
            proposed_by=state.made.proposed_by,
            status=state.status,
        )
        return target, state

    def _checked(self, target: Target, change: dict[str, Any], acknowledged: bool) -> tuple[list[str], dict | None]:
        """The rules that rest on what is deployed: PRO-04, PRO-08 and PRO-05.

        Returns the ids of the rules that held, and for a promotion the
        promotion check as it stands now. Each read is made only for a
        change that needs it. A cell that does not let the function in is
        not asked: the refusal says so. A read that fails is answered 502
        and decides nothing.
        """
        what, rule = _CHECKED_WHAT[target.kind]
        try:
            if target.kind == proposals.KIND_TOOL_SUBSCRIPTION:
                add, remove = proposals.tool_ids(change, "add"), proposals.tool_ids(change, "remove")
                approved = self.reader.approved_tool_ids() if add else frozenset()
                served: frozenset[str] = frozenset()
                if remove:
                    served = self.reader.served_tool_ids(self.reader.gateways(target.workstream, with_tools=True))
                refusal = proposals.tools_refusal(add, remove, approved, served)
                if refusal is not None:
                    raise self._deny(target, refusal)
                return ["PRO-04-P"], None
            gateways = self.reader.gateways(target.workstream)
            refusal = proposals.mode_refusal(str(change.get("from")), self.reader.modes(gateways))
            if refusal is not None:
                raise self._deny(target, refusal)
            if not proposals.is_promotion(target.kind, change):
                return ["PRO-08-P"], None
            summary = proposals.check_summary(self.reader.promotion_checks(gateways, _now()), acknowledged)
            refusal = proposals.promotion_refusal(summary, acknowledged, target.action)
            if refusal is not None:
                raise self._deny(target, refusal)
            return ["PRO-08-P", "PRO-05-P"], summary
        except proposal_checks.NotGranted as exc:
            environments = " and ".join(exc.environments)
            reason = NOT_GRANTED.format(environments=environments, what=what, rule=rule)
            raise self._deny(target, Refusal(409, reason)) from exc
        except proposal_checks.ReadFailed as exc:
            about = target.proposal_id or f"{target.workstream.tenant_id}/{target.workstream.agent_id}"
            raise self._refuse(502, target.action, READ_FAILED.format(what=exc.what, code=exc.code), about) from exc

    # --- the proposer function ------------------------------------------------------------------------------

    def create(self, body: PolicyModeInput | ToolSubscriptionInput) -> ProposalCreated:
        """Record a proposal. It changes nothing: it waits for a second person."""
        self._serves(CREATE)
        principal = self.principal
        about = f"{body.tenant_id}/{body.agent_id}"
        # The role, for a proposal at all and for one of this kind: both are known from the request
        # alone, so both are refused before anything is looked up.
        blind = proposals.role_refusal(CREATE, principal.role, principal.subject) or proposals.kind_refusal(
            CREATE, body.kind, principal.role
        )
        if blind is not None:
            raise self._refuse(403, CREATE, blind.reason, about)
        workstream = proposals.workstream_named(self.settings.cells, body.tenant_id, body.agent_id)
        if workstream is None:
            raise self._hidden(CREATE, WORKSTREAM_NOT_FOUND, "no configured cell has this tenant and agent id", about)
        refusal = self._tenant_refusal(workstream)
        if refusal is not None:
            raise self._hidden(CREATE, WORKSTREAM_NOT_FOUND, refusal.reason, about)
        target = Target(CREATE, workstream, body.kind)
        change = body.change.stored()

        # The ones that wait are counted over the Workstream's newest ``COUNT_LIMIT`` proposals, and
        # not over the hundred a list shows: made and withdrawn often enough, newer proposals would
        # otherwise push the ones that wait out of the count. Beyond that bound the count is not
        # known, and the rule refuses.
        try:
            listed, beyond = proposal_store.list_states(
                self.dynamodb,
                self.settings.audit_table,
                workstream.tenant_id,
                workstream.agent_id,
                limit=proposals.COUNT_LIMIT,
            )
        except Exception as exc:  # noqa: BLE001 - no trail, nothing recorded
            logger.error("Audit trail could not be read: %s", error_code(exc))
            raise ActionError(503, TRAIL_NOT_READ) from exc
        waiting = [state.made.kind for state in listed if state.status == PROPOSED]
        refusal = proposals.open_refusal(body.kind, waiting, counted=not beyond)
        if refusal is not None:
            raise self._deny(target, refusal)
        held, check = self._checked(target, change, bool(body.acknowledge_denies))

        # The time the proposal is made: taken before its first event, so that none of them is older.
        stamp = audit_writer.now_stamp()
        target.serial = proposals.new_serial(stamp, _random_hex())
        target.proposal_id = proposals.proposal_id(workstream.tenant_id, workstream.agent_id, target.serial)
        request_id = audit_writer.new_request_id()
        made = proposals.Made(
            proposal_id=target.proposal_id,
            tenant_id=workstream.tenant_id,
            agent_id=workstream.agent_id,
            kind=body.kind,
            change=change,
            reason=body.reason,
            proposed_by=principal.subject,
            proposed_by_label=principal.label,
            proposed_by_role=principal.role,
            proposed_at=stamp,
            request_id=request_id,
            check=check,
        )
        self._intent(target, request_id, ["PRO-01-P", "PRO-02-P", "PRO-06-P", *held])
        try:
            sort_key = audit_reader.state_sort_key(audit_reader.MADE_PREFIX, target.serial)
            mine = self._claim(target.partition, sort_key, made.fields(), request_id)
        except _OutcomeNotKnown as exc:
            raise ActionError(
                502, NOT_KNOWN.format(what="proposal", code=exc), action=target.event_action, request_id=request_id
            ) from exc
        if not mine:
            # Another proposal holds this serial: one in 2^48 within a second. Nothing was recorded.
            raise self._failed(target, request_id, 503, TRAIL_NOT_WRITTEN)
        result = self._event(target, request_id, "result", "allowed", body.reason, status_after=PROPOSED)
        return ProposalCreated(
            action=target.event_action,
            proposal_id=target.proposal_id,
            status=PROPOSED,
            tenant_id=workstream.tenant_id,
            agent_id=workstream.agent_id,
            kind=body.kind,
            note=_note(CREATED_NOTE, body.kind),
            request_id=request_id,
            audit_complete=self._write(target, result),
        )

    def withdraw(self, proposal_id: str, body: ProposalReasonInput) -> ProposalDecision:
        """Take a proposal back. Only the person who made it can, and only while it waits."""
        self._serves(WITHDRAW)
        target, state = self._resolve(WITHDRAW, proposal_id)
        principal, workstream, serial = self.principal, target.workstream, str(target.serial)
        refusal = proposals.proposer_refusal(principal.subject, state.made.proposed_by) or proposals.status_refusal(
            WITHDRAW, state.status
        )
        if refusal is not None:
            raise self._deny(target, refusal)

        request_id = audit_writer.new_request_id()
        self._intent(target, request_id, ["PRO-01-P", "PRO-02-P", "PRO-07-P"])
        withdrawal = proposals.Withdrawal(
            at=audit_writer.now_stamp(),
            reason=body.reason,
            request_id=request_id,
            actor_subject=principal.subject,
            actor_label=principal.label,
            actor_role=principal.role,
        )
        table = self.settings.audit_table
        try:
            sort_key = audit_reader.state_sort_key(audit_reader.WITHDRAWN_PREFIX, serial)
            mine = self._claim(target.partition, sort_key, withdrawal.fields(str(target.proposal_id)), request_id)
        except _OutcomeNotKnown as exc:
            raise ActionError(
                502, NOT_KNOWN.format(what="withdrawal", code=exc), action=target.event_action, request_id=request_id
            ) from exc
        if not mine:
            raise self._failed(target, request_id, 409, WITHDRAWN_ALREADY)
        # The last look, after the claim: a decision that was claimed before it is seen here.
        try:
            decided = proposal_store.read_verdict(
                self.dynamodb, table, workstream.tenant_id, workstream.agent_id, serial
            )
            stands = decided is not None and proposal_store.read_stands(
                self.dynamodb, table, workstream.tenant_id, workstream.agent_id, serial
            )
        except Exception as exc:  # noqa: BLE001 - the claim is written; what became of it is in the proposal
            logger.error("The last look of a withdrawal failed: %s", error_code(exc))
            raise ActionError(
                502,
                NOT_CONFIRMED.format(what="withdrawal", code=error_code(exc)),
                action=target.event_action,
                request_id=request_id,
            ) from exc
        if decided is not None:
            raise self._failed(target, request_id, 409, DECIDED_MEANWHILE if stands else BEING_DECIDED)
        result = self._event(
            target, request_id, "result", "allowed", body.reason, status_before=PROPOSED, status_after=WITHDRAWN
        )
        return ProposalDecision(
            action=target.event_action,
            proposal_id=str(target.proposal_id),
            status=WITHDRAWN,
            reason=body.reason,
            request_id=request_id,
            audit_complete=self._write(target, result),
        )

    # --- the change approver function ------------------------------------------------------------------------

    def decide(self, action: str, proposal_id: str, body: ProposalReasonInput) -> ProposalDecision:
        """Approve or reject a proposal another person made. An approval yields its change descriptor."""
        if action not in proposals.DECIDER_ACTIONS:
            raise ActionError(404, "Not found")
        self._serves(action)
        target, state = self._resolve(action, proposal_id)
        principal, workstream, serial = self.principal, target.workstream, str(target.serial)
        made = state.made
        refusal = proposals.own_refusal(principal.subject, made.proposed_by) or proposals.status_refusal(
            action, state.status
        )
        if refusal is not None:
            raise self._deny(target, refusal)
        held = ["PRO-01-P", "PRO-02-P", "PRO-03-P"]
        check: dict[str, Any] | None = None
        if action == APPROVE:
            # What the proposal assumed is asked again now. A rejection needs none of it.
            more, check = self._checked(target, made.change, made.acknowledged)
            held += more
            # Those reads ask a cell and take their time, so the proposal is read once more.
            again = self._state(workstream, serial)
            refusal = proposals.status_refusal(action, again.status if again is not None else PROPOSED)
            if refusal is not None:
                target.status = again.status if again is not None else target.status
                raise self._deny(target, refusal)

        request_id = audit_writer.new_request_id()
        at = audit_writer.now_stamp()
        descriptor = None
        if action == APPROVE:
            descriptor = proposals.descriptor(
                made,
                environments=workstream.environments,
                approved_by_role=principal.role,
                approved_at=at,
                approval_reason=body.reason,
                approval_request_id=request_id,
                check=check,
            )
        verdict = proposals.Verdict(
            decision=action,
            at=at,
            reason=body.reason,
            request_id=request_id,
            actor_subject=principal.subject,
            actor_label=principal.label,
            actor_role=principal.role,
            descriptor=descriptor,
            check=check,
        )
        self._intent(target, request_id, held)
        table = self.settings.audit_table
        try:
            sort_key = audit_reader.state_sort_key(audit_reader.VERDICT_PREFIX, serial)
            fields = verdict.fields(made.proposal_id, made.proposed_by)
            mine = self._claim(target.partition, sort_key, fields, request_id)
        except _OutcomeNotKnown as exc:
            raise ActionError(
                502, NOT_KNOWN.format(what="decision", code=exc), action=target.event_action, request_id=request_id
            ) from exc
        if not mine:
            raise self._failed(target, request_id, 409, DECIDED_ALREADY)
        # The last look, after the claim: a withdrawal that was claimed before it is seen here.
        # Only then is the decision confirmed to stand.
        try:
            withdrawn = proposal_store.read_withdrawal(
                self.dynamodb, table, workstream.tenant_id, workstream.agent_id, serial
            )
            if withdrawn is None:
                confirmation = proposals.stands_fields(made.proposal_id, audit_writer.now_stamp(), request_id)
                sort_key = audit_reader.state_sort_key(audit_reader.STANDS_PREFIX, serial)
                # False means that this request's own confirmation is there: the write was sent twice.
                audit_writer.put_once(self.dynamodb, table, target.partition, sort_key, confirmation)
        except Exception as exc:  # noqa: BLE001 - the claim is written; what became of it is in the proposal
            logger.error("The confirmation of a decision failed: %s", error_code(exc))
            raise ActionError(
                502,
                NOT_CONFIRMED.format(what="decision", code=error_code(exc)),
                action=target.event_action,
                request_id=request_id,
            ) from exc
        if withdrawn is not None:
            raise self._failed(target, request_id, 409, WITHDRAWN_MEANWHILE)
        status = proposals.DECIDED_STATUS[action]
        result = self._event(
            target, request_id, "result", "allowed", body.reason, status_before=PROPOSED, status_after=status
        )
        return ProposalDecision(
            action=target.event_action,
            proposal_id=made.proposal_id,
            status=status,
            reason=body.reason,
            descriptor=descriptor,
            note=_note(APPROVED_NOTE, made.kind) if action == APPROVE else None,
            request_id=request_id,
            audit_complete=self._write(target, result),
        )


def _now() -> dt.datetime:
    """The moment the window of a promotion check ends in. A test can set it."""
    return dt.datetime.now(dt.UTC)


def _random_hex() -> str:
    """The random part of a proposal's serial. A test can set it."""
    return uuid.uuid4().hex
