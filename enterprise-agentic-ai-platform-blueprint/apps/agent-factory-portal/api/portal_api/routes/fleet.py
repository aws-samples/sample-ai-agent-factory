# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Fleet health across Workstream cells, the posture sources of their accounts, and the accounts tenants share."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response

from portal_api import authorities
from portal_api.aws.deadline import DASHBOARD_SECONDS, ReadDeadlineExceeded
from portal_api.aws.registry_cache import CacheWarming
from portal_api.deps import CurrentPrincipal, Service
from portal_api.models.agent_contexts import AgentContextsPage, ContextTooLarge
from portal_api.models.dashboard import FleetAgentFilters, FleetAgentsPage, FleetDashboard
from portal_api.models.portal import FleetHealth, FleetSummary
from portal_api.models.posture import FleetPosture, SharedAccount
from portal_api.routes.omni import own_account_id

router = APIRouter(prefix="/fleet", tags=["fleet"])


def _seconds(request: Request) -> float:
    remaining = getattr(request.scope.get("aws.context"), "get_remaining_time_in_millis", None)
    return min(DASHBOARD_SECONDS, remaining() / 1000 - 2) if callable(remaining) else DASHBOARD_SECONDS


@router.get("/dashboard", response_model=FleetDashboard)
def dashboard(request: Request, _: CurrentPrincipal, service: Service) -> Response:
    model = service.fleet_dashboard(own_account_id(request), _seconds(request))
    return Response(model.response_json(), media_type="application/json")


@router.get("/agents-page", response_model=FleetAgentsPage)
def agents_page(
    request: Request,
    principal: CurrentPrincipal,
    service: Service,
    filters: Annotated[FleetAgentFilters, Query()],
) -> FleetAgentsPage:
    mine = None
    if filters.mine and not authorities.holds_all_tenants(principal.role):
        mine = frozenset(authorities.tenants_of(principal.groups, service.settings.group_tenant_map or {}))
    try:
        return service.fleet_agents_page(filters, mine, _seconds(request))
    except (ReadDeadlineExceeded, CacheWarming):
        raise HTTPException(503, "The inventory is temporarily unavailable. Try again shortly.") from None


@router.get("/agent-contexts", response_model=AgentContextsPage)
def agent_contexts(
    request: Request,
    _: CurrentPrincipal,
    service: Service,
    after: Annotated[str, Query(max_length=2048)] = "",
) -> Response:
    try:
        page = service.fleet_agent_contexts(after, _seconds(request))
    except (ReadDeadlineExceeded, CacheWarming):
        raise HTTPException(503, "The inventory is temporarily unavailable. Try again shortly.") from None
    except ContextTooLarge:
        raise HTTPException(413, "This agent context exceeds the response size limit.") from None
    return Response(page.model_dump_json(), media_type="application/json")


@router.get("/health", response_model=FleetHealth)
def health(_: CurrentPrincipal, service: Service) -> FleetHealth:
    return service.fleet_health_with_agents()


@router.get("/summary", response_model=FleetSummary)
def summary(_: CurrentPrincipal, service: Service) -> FleetSummary:
    return service.fleet_summary()


@router.get("/posture", response_model=FleetPosture)
def posture(_: CurrentPrincipal, service: Service) -> FleetPosture:
    """For each account and Region the caller reads agents in: which security services could be read there.

    A caller who is shown no account gets an empty list, never a refusal.
    """
    return service.fleet_posture()


@router.get("/shared-accounts", response_model=list[SharedAccount])
def shared_accounts(_: CurrentPrincipal, service: Service) -> list[SharedAccount]:
    """The accounts that cells of several tenants share, and whether the tenant-tag guard was found on each.

    The state is reported only. A caller who is shown no shared account gets an empty list.
    """
    return service.shared_accounts()
