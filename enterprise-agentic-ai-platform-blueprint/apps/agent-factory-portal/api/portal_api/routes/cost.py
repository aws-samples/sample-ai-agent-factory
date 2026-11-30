# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Billed cost, served from the snapshot a scheduled collector stores. Read only.

Neither route asks AWS Cost Explorer or AWS Budgets anything: every request
to that API is billed, so the collector asks on a schedule and these routes
read what it stored. However many requests are sent here, none of them
causes a billed call.
"""

from __future__ import annotations

from fastapi import APIRouter

from portal_api.deps import CurrentPrincipal, EntityId, Service
from portal_api.models.cost import AgentCost, CostSummary

router = APIRouter(prefix="/cost", tags=["cost"])


@router.get("/summary", response_model=CostSummary)
def summary(principal: CurrentPrincipal, service: Service) -> CostSummary:
    """The billed cost of the fleet: by account, by allocation tag, with the budgets and the tag coverage.

    For a caller one of whose groups gives the finops or the platform role; 403 for every other.
    A snapshot that is missing, old or unreadable is a state of the answer, never an error.
    """
    return service.cost_summary(principal)


@router.get("/agents/{agent_id}", response_model=AgentCost)
def agent(agent_id: EntityId, _: CurrentPrincipal, service: Service) -> AgentCost:
    """The billed cost of one agent the caller reads, with the state that says what its figures mean.

    Open to every mapped role, like the other reads of an agent, and scoped the same way: an
    agent the caller does not read answers as one that does not exist.
    """
    return service.agent_cost(agent_id)
