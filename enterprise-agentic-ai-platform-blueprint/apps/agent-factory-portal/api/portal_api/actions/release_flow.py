# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Decide the production approval of an agent's Workload pipeline: approve it or reject it.

One request, in this order:

1. The caller's role. A role that may not decide a release is refused (403)
   before anything is looked up, so the answer says nothing about which
   cells exist.
2. The cell. The request names a Workstream cell: its agent id in the path,
   its tenant and environment in the body. The function finds it in its own
   configuration and takes the pipeline from there. A cell that is not
   configured answers 404, and so does a cell whose pipeline belongs to a
   tenant the caller does not hold, with the same body: neither says which
   cells another tenant has. The function reads no registry and no cell
   account, so a registration plays no part in what is decided.
3. The pipeline's state, with the function's own role: which production
   approval waits, for which execution, and its token. When none waits and
   the pipeline is paused at another manual approval, the refusal says at
   which. The function answers no such step and reads no token of one.
4. The rules (``portal_api/release.py``): the approval that waits is for the
   execution the caller reviewed (REL-02), and for an approval three more.
   The pipeline does not take its production approval only with a release
   receipt (REL-05): that is read from the pipeline's declaration, for an
   approval alone, and an approval of a pipeline that does, or whose
   declaration does not tell, is refused for everybody before anything else
   is looked up. A declaration tells only for the version of the pipeline
   whose state step 3 read: one of another version, or an answer that names
   no version, is one that does not tell. The caller did not propose a
   change that was approved for the Workstream in the last 30 days
   (REL-03). The evaluation gate of that execution succeeded (REL-04). A
   refusal from here on is one of a caller who has a part in the release,
   and is written to the Workstream's history once for each person,
   decision, rule and execution, then logged (``_deny`` says which
   execution that is while none waits to be decided). A read that failed
   (the declaration, the proposals, the gate) is no refusal by a rule:
   nothing is decided, the answer says what could not be read, and it is
   in the function's log and not in the history.
5. An ``intent`` event. If it cannot be written, nothing is sent: 503.
6. The answer to the pipeline (``PutApprovalResult``), sent once, with the
   token that step 3 read. The stage and the action are the ones the state
   named among the two the configuration allows, never the caller's.
7. A ``result`` event: ``allowed`` with what the pipeline was told, or
   ``failed``. When it is not known whether the pipeline received the answer
   (no reply, or a server error), the event says ``status_after: unknown``
   and the answer tells the person to look at the pipeline.

What the pipeline records is the function's role and the summary it was
given, which names the portal's request id, the caller's portal role and the
reason. The person is in the portal's audit trail, under the same request id.

The token of an approval is in no answer, no log line and no audit event.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from typing import Any

from portal_api import authorities, release
from portal_api.actions import audit_writer
from portal_api.actions import release as release_calls
from portal_api.actions.engine import ActionError, rule_of
from portal_api.aws import audit as audit_reader
from portal_api.aws import pipeline_state
from portal_api.aws.session import error_code
from portal_api.config import ActionSettings, Cell
from portal_api.identity.provider import Principal
from portal_api.mappers.common import iso
from portal_api.models.portal import AuditEvent
from portal_api.models.release import ReleaseDecisionInput, ReleaseDecisionResult

logger = logging.getLogger(__name__)

# The whole answer for a cell that is not configured, and for one of a tenant the caller does not hold.
NOT_FOUND = "Agent not found"
NO_PIPELINE = "No pipeline is configured for this agent's cell, so there is no release to decide here."
STATE_NOT_READ = "The state of the pipeline could not be read ({code}). Nothing was decided."
GATE_NOT_READ = "The evaluation gate of the execution could not be read ({code}). Nothing was decided."
DECLARATION_NOT_READ = (
    "The declaration of the pipeline could not be read ({code}), so it is not known whether the pipeline takes "
    "its production approval only with a release receipt. Nothing was decided. A rejection can still be taken."
)
TRAIL_NOT_READ = "The audit trail could not be read, so no decision was taken"
TRAIL_NOT_WRITTEN = "The audit trail could not be written, so the decision was not sent to the pipeline"
PROPOSERS_NOT_FOUND = (
    f"The history of this Workstream's proposals holds more than {audit_reader.MAX_DECISION_EVENTS} events in "
    f"the last {release.PROPOSER_WINDOW_DAYS} days, or an approval that names no proposer, so who proposed the "
    "changes that were approved could not be established. Nothing was approved. A rejection can still be taken."
)
NOT_KNOWN_WHETHER_SENT = (
    "It is not known whether the pipeline received the decision ({code}). Look at the pipeline's approval "
    "before deciding again: when it did, the approval is answered and its summary names this request."
)
PIPELINE_REFUSED = "The pipeline service refused the decision ({code}). Nothing was decided."
APPROVAL_NOT_THERE = "The pipeline no longer has this approval ({code}). Nothing was decided."
UNKNOWN = "unknown"


@dataclass
class Target:
    """The release a request is about, once the caller is known to have a part in it.

    Everything here comes from the function's configuration and from the
    pipeline itself. The history is keyed by the cell's tenant and agent id
    as the configuration has them, so it cannot be a spelling a caller chose.
    """

    action: str  # approve | reject
    cell: Cell
    pipeline_name: str
    # The execution whose approval waits and that approval, as the pipeline's state gave them.
    execution_id: str | None = None
    approval_action: str | None = None  # <stage>/<action>
    # What a refusal of this request is on record once under (``_deny``), as
    # ``release.recorded_for`` reads it from the pipeline's state: never the request's word.
    recorded_for: str = ""

    @property
    def event_action(self) -> str:
        return release.EVENT_ACTION[self.action]

    @property
    def partition(self) -> str:
        return audit_reader.release_key(self.cell.tenant_id, self.cell.agent_id)


class ReleaseService:
    def __init__(
        self, settings: ActionSettings, pipelines: Any, approvals: Any, dynamodb: Any, principal: Principal
    ) -> None:
        self.settings = settings
        self.pipelines = pipelines  # the pipeline service, for the reads
        self.approvals = approvals  # the same service through a client that sends an answer once
        self.dynamodb = dynamodb
        self.principal = principal

    # --- audit ---------------------------------------------------------------------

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
            tenant_id=target.cell.tenant_id,
            agent_id=target.cell.agent_id,
            pipeline_name=target.pipeline_name,
            execution_id=target.execution_id,
            approval_action=target.approval_action,
            **extra,
        )

    def _write(self, target: Target, event: AuditEvent) -> bool:
        """Append to the Workstream's release history. The key comes from the configuration, never from a caller."""
        try:
            audit_writer.put_event(self.dynamodb, self.settings.audit_table, target.partition, event)
            return True
        except Exception as exc:  # noqa: BLE001 - the caller decides what a failed write means
            logger.error("Audit write failed (%s %s %s): %s", event.action, event.phase, event.outcome, error_code(exc))
            return False

    def _refuse(self, status: int, action: str, agent_id: str, body: ReleaseDecisionInput, reason: str) -> ActionError:
        """A refusal that is logged, not written to the audit trail, and the error to raise.

        For a caller who has no part in the release (the role, or the
        pipeline's tenants), for a cell that is not configured or names no
        pipeline, and for a request that failed before anything could be
        decided. Written into a history, such a refusal would let any
        signed-in person fill the history of another tenant's Workstream,
        which is never shortened. The function's log keeps the attempt, and
        the answer carries the same ``request_id``.
        """
        request_id = audit_writer.new_request_id()
        logger.warning(
            "Release refusal logged, not written to the audit trail: action=%s role=%s subject=%s "
            "cell=%s/%s/%s request_id=%s reason=%s",
            action,
            self.principal.role,
            self.principal.subject,
            body.tenant_id,
            agent_id,
            body.environment,
            request_id,
            reason,
        )
        return ActionError(status, reason, action=action, request_id=request_id)

    def _hidden(self, action: str, agent_id: str, body: ReleaseDecisionInput, reason: str) -> ActionError:
        """The answer for a cell the caller has no part in: 404, the same as for one that is not configured.

        The refusal is logged with its reason and a request id. The answer
        carries neither: an answer that differed between a cell of another
        tenant and no cell at all would say which cells exist.
        """
        self._refuse(404, action, agent_id, body, f"{reason}; answered 404 as for a cell that is not configured")
        return ActionError(404, NOT_FOUND)

    def _deny(self, target: Target, refusal: release.ReleaseDecision) -> ActionError:
        """A refusal of a caller who has a part in the release: recorded in the Workstream's history, once.

        Once for each person, decision, rule and execution, and logged
        after that. The execution is ``target.recorded_for``
        (``release.recorded_for``): the one whose production approval
        waits; while none waits and the pipeline is paused at another
        manual approval, the one that the first such step the state lists
        holds, on record apart from a wait of the same execution at its
        production approval; and none (the empty text) while nothing waits
        at all, while a production approval is in progress that cannot be
        decided here, and for a pause whose stage names no execution. It is
        always the pipeline's own word, never the one the request named.
        The event itself names an execution only when its production
        approval waited (``target.execution_id``). What makes the "once"
        hold is a mark written with the condition that it does not exist
        (``audit_writer.mark_once``). If the mark cannot be written, nothing
        is written into the history either.
        """
        request_id = audit_writer.new_request_id()
        try:
            first: bool | None = audit_writer.mark_once(
                self.dynamodb,
                self.settings.audit_table,
                target.partition,
                target.recorded_for,
                self.principal.subject,
                target.event_action,
                # The rule the sentence ends with. A refusal that names where the pipeline is
                # paused holds names of the pipeline before it, and those are not the rule.
                release.refusal_rule(refusal.reason) or rule_of(refusal.reason),
                request_id,
            )
        except Exception as exc:  # noqa: BLE001 - logged; the refusal stands either way
            logger.error("Audit mark failed (%s): %s", target.event_action, error_code(exc))
            first = None
        if first:
            self._write(target, self._event(target, request_id, "result", "denied", refusal.reason))
        else:
            logger.warning(
                "Release refusal %s: action=%s subject=%s pipeline=%s request_id=%s reason=%s",
                "logged, not written to the audit trail" if first is None else "already on record, not written again",
                target.event_action,
                self.principal.subject,
                target.pipeline_name,
                request_id,
                refusal.reason,
            )
        return ActionError(refusal.status, refusal.reason, action=target.event_action, request_id=request_id)

    def _approved_proposers(self, target: Target, agent_id: str, body: ReleaseDecisionInput) -> frozenset[str]:
        """The subjects of those whose proposals were approved, in the window, for a Workstream of the pipeline.

        Fails closed twice over, as every decision that reads a history
        does. No trail, no approval. And a history that could not be read
        back through the whole window, or that holds an approval naming no
        proposer, does not say whose changes were approved, which must not
        read as "nobody's".
        """
        since = _now() - dt.timedelta(days=release.PROPOSER_WINDOW_DAYS)
        proposers: frozenset[str] = frozenset()
        for tenant_id, workstream_agent in release.pipeline_workstreams(self.settings.cells, target.pipeline_name):
            try:
                found = audit_reader.read_approved_proposals(
                    self.dynamodb, self.settings.audit_table, tenant_id, workstream_agent, since
                )
            except Exception as exc:  # noqa: BLE001 - no trail, no decision
                logger.error("Audit trail could not be read: %s", error_code(exc))
                raise ActionError(503, TRAIL_NOT_READ) from exc
            if not found.settled:
                raise self._refuse(409, target.event_action, agent_id, body, PROPOSERS_NOT_FOUND)
            proposers = proposers | found.proposers
        return proposers

    # --- the action -------------------------------------------------------------------

    def decide(self, action: str, agent_id: str, body: ReleaseDecisionInput) -> ReleaseDecisionResult:
        principal, cells = self.principal, self.settings.cells
        event_action = release.EVENT_ACTION[action]
        blind = release.role_refusal(action=action, role=principal.role, principal_id=principal.subject)
        if blind is not None:
            # Refused before anything is looked up, so the answer does not reveal whether the cell exists.
            raise self._refuse(403, event_action, agent_id, body, blind.reason)

        cell = release.cell_named(cells, body.tenant_id, agent_id, body.environment)
        if cell is None:
            raise self._hidden(
                event_action, agent_id, body, "no configured cell has this tenant, agent and environment"
            )
        # The pipeline is the one the cell names, and whose it is, is said by every cell that names it.
        tenants = release.pipeline_tenants(cells, cell.pipeline_name) or frozenset({cell.tenant_id})
        caller = {
            "action": action,
            "role": principal.role,
            "principal_id": principal.subject,
            "pipeline_tenants": tenants,
            "held_tenants": authorities.tenants_of(principal.groups, self.settings.group_tenant_map),
            "holds_all_tenants": authorities.holds_all_tenants(principal.role),
        }
        refusal = release.access_refusal(**caller)
        if refusal is not None:
            # The caller does not hold the pipeline's tenants, so has no part in its releases.
            # Nothing was read of the pipeline, and nothing is written into its history.
            raise self._hidden(event_action, agent_id, body, refusal.reason)
        if not cell.pipeline_name:
            raise self._refuse(409, event_action, agent_id, body, NO_PIPELINE)
        target = Target(action, cell, cell.pipeline_name)

        try:
            state, token, version = pipeline_state.read_for_decision(self.pipelines, target.pipeline_name)
        except Exception as exc:  # noqa: BLE001 - nothing was decided, and nothing could have been
            logger.error("The state of a pipeline could not be read: %s", error_code(exc))
            raise self._refuse(502, event_action, agent_id, body, STATE_NOT_READ.format(code=error_code(exc))) from exc
        waiting = state.waiting if token is not None else None
        if waiting is not None:
            target.execution_id = waiting.execution_id
            target.approval_action = f"{waiting.stage}/{waiting.action}"
        facts: dict[str, Any] = {
            "waiting_execution_id": target.execution_id,
            "undecidable": state.undecidable or (state.waiting is not None and token is None),
            "reviewed_execution_id": body.execution_id,
            # Where the pipeline is paused when no production approval waits. It words the
            # refusal and is no part of any rule: nothing of such a step is decided here.
            "pauses": state.pauses,
            "pauses_more": state.pauses_more,
        }
        # What a refusal from here on is on record once under: the execution that waits or, at
        # a pause, the one the first step listed holds, each as the pipeline names it.
        target.recorded_for = release.recorded_for(
            waiting_execution_id=target.execution_id, undecidable=facts["undecidable"], pauses=state.pauses
        )
        refusal = release.pending_refusal(**facts)
        if refusal is not None or waiting is None or token is None:
            nothing = release.nothing_waits(state.pauses, state.pauses_more)
            raise self._deny(target, refusal or release.ReleaseDecision(False, nothing, 409))

        facts.update(has_gate=state.has_gate, evidence_attested=body.evidence_attested)
        if action == "approve":
            # The three rules of an approval, each asked only of a caller who passed the one before.
            # First the one that holds for everybody: a pipeline that takes its production approval
            # only with a release receipt is not approved here, and neither is one whose declaration
            # does not tell. Nothing was sent to the pipeline, and nothing is.
            try:
                declared, declared_version = pipeline_state.declared_receipt(self.pipelines, target.pipeline_name)
            except Exception as exc:  # noqa: BLE001 - an approval is not taken of a pipeline that was not read
                logger.error("The declaration of a pipeline could not be read: %s", error_code(exc))
                raise self._refuse(
                    502, event_action, agent_id, body, DECLARATION_NOT_READ.format(code=error_code(exc))
                ) from exc
            # The token is of the version whose state was read. What the declaration says counts
            # for that version alone: a pipeline that was updated between the two reads, or an
            # answer that names no version, is one whose declaration does not tell.
            facts["needs_receipt"] = release.receipt_as_declared(declared, version, declared_version)
            if facts["needs_receipt"] is None and declared is not None:
                logger.warning(
                    "The state of a pipeline is of version %s and its declaration of version %s: no approval is taken",
                    version,
                    declared_version,
                )
            refusal = release.receipt_refusal(needs_receipt=facts["needs_receipt"])
            if refusal is not None:
                raise self._deny(target, refusal)
            facts["approved_proposers"] = self._approved_proposers(target, agent_id, body)
            refusal = release.proposer_refusal(
                principal_id=principal.subject, approved_proposers=facts["approved_proposers"]
            )
            if refusal is not None:
                raise self._deny(target, refusal)
            if state.has_gate:
                try:
                    facts["gate"] = pipeline_state.gate_run(self.pipelines, target.pipeline_name, waiting.execution_id)
                except Exception as exc:  # noqa: BLE001 - an approval is not taken on a gate that was not read
                    logger.error("The evaluation gate of an execution could not be read: %s", error_code(exc))
                    raise self._refuse(
                        502, event_action, agent_id, body, GATE_NOT_READ.format(code=error_code(exc))
                    ) from exc
        # Every rule once more, on everything that was read: the decision that is recorded.
        decision = release.evaluate(**caller, **facts)
        if not decision.allowed:
            raise self._deny(target, decision)

        request_id = audit_writer.new_request_id()
        evidence = {
            "evidence_sha256": body.evidence_sha256,
            "evidence_attested": True if body.evidence_attested else None,
        }
        intent = self._event(
            target, request_id, "intent", "allowed", decision.reason, status_before=release.IN_PROGRESS, **evidence
        )
        if not self._write(target, intent):
            raise ActionError(503, TRAIL_NOT_WRITTEN)

        status = release.PIPELINE_STATUS[action]
        summary = release.approval_summary(request_id, principal.role, body.reason)
        try:
            decided_at = release_calls.put_approval_result(
                self.approvals, target.pipeline_name, waiting.stage, waiting.action, token, status, summary
            )
        except Exception as exc:  # noqa: BLE001 - every failure of the answer is reported, none is raised raw
            raise self._failed(target, request_id, exc, evidence) from exc

        result = self._event(
            target,
            request_id,
            "result",
            "allowed",
            body.reason,
            status_before=release.IN_PROGRESS,
            status_after=status,
            **evidence,
        )
        return ReleaseDecisionResult(
            action=target.event_action,
            decision=status,
            reason=body.reason,
            request_id=request_id,
            tenant_id=cell.tenant_id,
            agent_id=cell.agent_id,
            environment=cell.environment,
            pipeline_name=target.pipeline_name,
            approval_action=str(target.approval_action),
            execution_id=waiting.execution_id,
            decided_at=iso(decided_at),
            summary=summary,
            evidence_sha256=body.evidence_sha256,
            audit_complete=self._write(target, result),
        )

    def _failed(self, target: Target, request_id: str, exc: BaseException, evidence: dict[str, Any]) -> ActionError:
        """Record an answer the pipeline did not take, or may not have taken, and the error to raise for it.

        Told apart by what the pipeline service replied. The answer was
        sent once, so a reply that says the approval was already answered
        means that somebody else answered it.

        ``status_after`` of the event says what became of the approval, and
        never what the pipeline was told: on a failed result the pipeline
        took nothing from this request, as far as is known.

        - ``InProgress``: the pipeline refused the answer, and the approval
          still waits. Nothing was told and nothing changed.
        - ``unknown``: it is not known whether the pipeline took the answer.
        - absent: the approval is not there to be answered any more.
          Somebody else answered it, it expired, or the pipeline no longer
          has the stage or the action.
        """
        code = error_code(exc)
        logger.error("The answer to a production approval failed: %s", code)
        after: str | None = release.IN_PROGRESS  # a refusal changed nothing: the approval still waits
        if code in release_calls.ANSWERED_CODES:
            status, reason, after = 409, release.ANSWERED_MEANWHILE.format(code=code), None
        elif release_calls.may_have_been_applied(exc):
            status, reason, after = 502, NOT_KNOWN_WHETHER_SENT.format(code=code), UNKNOWN
        elif code in release_calls.NOT_THERE_CODES:
            # The approval does not wait: the pipeline has none under this name any more.
            status, reason, after = 409, APPROVAL_NOT_THERE.format(code=code), None
        else:
            status, reason = 502, PIPELINE_REFUSED.format(code=code)
        failed = self._event(
            target,
            request_id,
            "result",
            "failed",
            reason,
            status_before=release.IN_PROGRESS,
            status_after=after,
            **evidence,
        )
        self._write(target, failed)
        return ActionError(status, reason, action=target.event_action, request_id=request_id)


def _now() -> dt.datetime:
    """The time the window of the proposer rule ends at. A test can set it."""
    return dt.datetime.now(dt.UTC)
