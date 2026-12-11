# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Change proposals: what was proposed for a Workstream, and what a second person decided. Read only.

A proposal is made, withdrawn, approved and rejected through the two
proposal functions (``portal_api/actions/proposal_flow.py``). These three
routes read what they recorded, for a caller who reads the tenant of the
Workstream.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from portal_api.deps import CurrentPrincipal, Service
from portal_api.mappers.proposals import LIST_TRUNCATED_HEADER
from portal_api.models.proposals import Proposal

router = APIRouter(prefix="/proposals", tags=["proposals"])

_SLUG = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$"
# A proposal's id is not held to a pattern: anything that is not the id of a proposal the caller
# reads answers 404 with one body, whatever its form.
ProposalId = Annotated[str, Path(max_length=320)]


@router.get("", response_model=list[Proposal])
def list_proposals(
    response: Response,
    principal: CurrentPrincipal,
    service: Service,
    tenant_id: Annotated[str | None, Query(pattern=_SLUG)] = None,
    agent_id: Annotated[str | None, Query(pattern=_SLUG)] = None,
    status: Annotated[str | None, Query(pattern="^(proposed|approved|rejected|withdrawn)$")] = None,
) -> list[Proposal]:
    """The newest proposals of the Workstreams the caller reads, and the older ones that wait. Newest first.

    A row holds no history, no check and no descriptor: the proposal's own
    read does. A filter never widens the list. An answer that left
    proposals out says so in the header ``X-Portal-List-Truncated: true``.
    """
    rows, truncated = service.proposals(principal.subject, tenant_id, agent_id, status)
    if truncated:
        response.headers[LIST_TRUNCATED_HEADER] = "true"
    return rows


@router.get("/{proposal_id}", response_model=Proposal)
def get_proposal(proposal_id: ProposalId, principal: CurrentPrincipal, service: Service) -> Proposal:
    """One proposal with its history, and its change descriptor once it is approved."""
    return service.proposal(proposal_id, principal.subject)


@router.get("/{proposal_id}/descriptor")
def get_descriptor(proposal_id: ProposalId, _: CurrentPrincipal, service: Service) -> Response:
    """The change descriptor of an approved proposal as a JSON download: the file a person adds to the repository.

    It changes nothing by itself, as it says: it takes effect only when it
    is merged and the Workload pipeline has run with the new value.
    """
    name, content = service.proposal_descriptor(proposal_id)
    return Response(
        content=content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )
