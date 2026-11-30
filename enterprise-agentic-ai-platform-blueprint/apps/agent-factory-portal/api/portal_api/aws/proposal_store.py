# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Reading change proposals from the audit table (Amazon DynamoDB). Query only; writes live in ``portal_api/actions``.

A proposal is four items that are each written once
(``portal_api.aws.audit.MADE_PREFIX`` and the three beside it), in the two
partitions of its Workstream: what was proposed, and what was decided.
What a proposal is at any moment is read from those four by their keys
(``read_state``), which costs four requests however long the Workstream's
history is. The newest proposals of a Workstream are read with one bounded
request for each kind of item (``list_states``); a list shows the newest of
them and the older ones that still wait (``list_shown``). Only the history of one
proposal follows events, back to the moment the proposal was made and no
further (``read_events``).

Every read is strongly consistent: a function that has just written its
own claim is told of another function's claim that was written before.
"""

from __future__ import annotations

import logging
from typing import Any

from portal_api import proposals
from portal_api.aws import audit
from portal_api.models.portal import AuditEvent

logger = logging.getLogger(__name__)

# The ranges a proposal's events lie in: what was done and what was refused, in each of the two
# partitions of its Workstream.
_RANGES = (audit.EVENT_PREFIX, audit.OTHER_PREFIX)


def fields_of(item: dict[str, Any] | None) -> dict[str, str]:
    """The string attributes of an item, by name. Empty for no item."""
    return {name: value["S"] for name, value in (item or {}).items() if isinstance(value, dict) and "S" in value}


def _keys(tenant_id: str, agent_id: str) -> tuple[str, str]:
    """The two partitions of a Workstream's proposals: what was proposed, and what was decided."""
    return audit.proposal_requests_key(tenant_id, agent_id), audit.proposals_key(tenant_id, agent_id)


def read_withdrawal(client: Any, table: str, tenant_id: str, agent_id: str, serial: str) -> dict[str, str] | None:
    """The claim of a proposal's withdrawal, or ``None`` when there is none. One request."""
    requests, _ = _keys(tenant_id, agent_id)
    item = audit.read_item(client, table, requests, audit.state_sort_key(audit.WITHDRAWN_PREFIX, serial))
    return fields_of(item) if item is not None else None


def read_verdict(client: Any, table: str, tenant_id: str, agent_id: str, serial: str) -> dict[str, str] | None:
    """The claim of a decision on a proposal, or ``None`` when there is none. One request."""
    _, decisions = _keys(tenant_id, agent_id)
    item = audit.read_item(client, table, decisions, audit.state_sort_key(audit.VERDICT_PREFIX, serial))
    return fields_of(item) if item is not None else None


def read_stands(client: Any, table: str, tenant_id: str, agent_id: str, serial: str) -> bool:
    """Whether the decision on a proposal was confirmed to stand. One request."""
    _, decisions = _keys(tenant_id, agent_id)
    return audit.read_item(client, table, decisions, audit.state_sort_key(audit.STANDS_PREFIX, serial)) is not None


def read_state(client: Any, table: str, tenant_id: str, agent_id: str, serial: str) -> proposals.State | None:
    """One proposal and what was settled about it, or ``None`` when no such proposal was made.

    Four requests, each for one item by its key. The proposal itself is read
    first: without it nothing else is asked. An item that is not a complete
    proposal is not one.
    """
    requests, _ = _keys(tenant_id, agent_id)
    item = audit.read_item(client, table, requests, audit.state_sort_key(audit.MADE_PREFIX, serial))
    made = proposals.Made.of(fields_of(item)) if item is not None else None
    if made is None:
        if item is not None:
            logger.warning("An item under a proposal's key is not a complete proposal and was not read as one")
        return None
    withdrawn = read_withdrawal(client, table, tenant_id, agent_id, serial)
    verdict = read_verdict(client, table, tenant_id, agent_id, serial)
    return proposals.State(
        made=made,
        withdrawal=proposals.Withdrawal.of(withdrawn) if withdrawn is not None else None,
        verdict=proposals.Verdict.of(verdict) if verdict is not None else None,
        stands=verdict is not None and read_stands(client, table, tenant_id, agent_id, serial),
    )


def _by_serial(items: list[dict[str, Any]], prefix: str) -> dict[str, dict[str, str]]:
    return {item["sk"]["S"][len(prefix) :]: fields_of(item) for item in items}


def list_states(
    client: Any, table: str, tenant_id: str, agent_id: str, limit: int | None = None
) -> tuple[list[proposals.State], bool]:
    """The newest proposals of one Workstream, newest first, and whether older ones were left out.

    One request for the newest ``limit`` proposals (``proposals.LIST_LIMIT``
    unless a caller names another number). When there are any,
    three more: the withdrawals, the decisions and the confirmations of
    those same proposals. Each of them is read down to the oldest proposal
    that is listed and no further, so none follows a partition to its end.
    A Workstream with no proposal costs one request.
    """
    requests, decisions = _keys(tenant_id, agent_id)
    limit = proposals.LIST_LIMIT if limit is None else limit
    made, truncated = audit.read_items(client, table, requests, audit.MADE_PREFIX, limit=limit)
    if not made:
        return [], False
    oldest = made[-1]["sk"]["S"][len(audit.MADE_PREFIX) :]

    def beside(partition: str, prefix: str) -> dict[str, dict[str, str]]:
        found, _ = audit.read_items(
            client, table, partition, prefix, limit=len(made), floor=audit.state_sort_key(prefix, oldest)
        )
        return _by_serial(found, prefix)

    withdrawn = beside(requests, audit.WITHDRAWN_PREFIX)
    verdicts = beside(decisions, audit.VERDICT_PREFIX)
    standing = beside(decisions, audit.STANDS_PREFIX)
    states = []
    for serial, fields in _by_serial(made, audit.MADE_PREFIX).items():
        proposal = proposals.Made.of(fields)
        if proposal is None:
            logger.warning("An item under a proposal's key is not a complete proposal and was not listed")
            continue
        states.append(
            proposals.State(
                made=proposal,
                withdrawal=proposals.Withdrawal.of(withdrawn[serial]) if serial in withdrawn else None,
                verdict=proposals.Verdict.of(verdicts[serial]) if serial in verdicts else None,
                stands=serial in standing,
            )
        )
    return states, truncated


def list_shown(client: Any, table: str, tenant_id: str, agent_id: str) -> tuple[list[proposals.State], bool]:
    """What a list shows of one Workstream, newest first, and whether one that waits may be missing.

    The newest ``proposals.LIST_LIMIT`` proposals, and every older one that
    still waits for a decision, so that a proposal a person has to decide
    does not leave the list because newer ones were made. The older ones
    are looked for among the Workstream's newest ``proposals.COUNT_LIMIT``
    proposals, in the same read: a Workstream with fewer costs what
    ``list_states`` costs. ``True`` is returned beside them when the
    Workstream holds more than that: one that waits beyond them is not
    found, and the list says that it was cut.
    """
    read, beyond = list_states(client, table, tenant_id, agent_id, limit=proposals.COUNT_LIMIT)
    newest, older = read[: proposals.LIST_LIMIT], read[proposals.LIST_LIMIT :]
    return [*newest, *(state for state in older if state.status == proposals.PROPOSED)], beyond


def read_events(
    client: Any, table: str, made: proposals.Made, limit: int = audit.MAX_VIEW_EVENTS
) -> tuple[list[AuditEvent], bool]:
    """The events of one proposal, newest first, and whether older ones of it may have been left out.

    A proposal's events lie among those of its Workstream, in both
    partitions and both ranges. Each of the four is read back from its
    newest event to the moment the proposal was made, which no event of it
    is older than, and never further than ``limit`` events. The events that
    name the proposal are kept. ``True`` is returned beside them when one of
    the reads stopped at the bound before it reached that moment.
    """

    def reached(events: list[AuditEvent]) -> bool:
        return bool(events) and events[-1].at < made.proposed_at

    found: list[AuditEvent] = []
    truncated = False
    for partition in _keys(made.tenant_id, made.agent_id):
        for prefix in _RANGES:
            trail = audit.read_back(client, table, partition, reached, max_events=limit, page_size=limit, prefix=prefix)
            found.extend(event for event in trail.events if event.proposal_id == made.proposal_id)
            truncated = truncated or not (trail.ended or reached(trail.events))
    found.sort(key=lambda event: (event.at, event.event_id), reverse=True)
    return found[:limit], truncated or len(found) > limit
