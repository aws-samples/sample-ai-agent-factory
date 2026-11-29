# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Fleet health across Workstream cells, the posture sources of their accounts, and the accounts tenants share."""

from __future__ import annotations

from fastapi import APIRouter

from portal_api.deps import CurrentPrincipal, Service
from portal_api.models.portal import FleetHealth, FleetSummary
from portal_api.models.posture import FleetPosture, SharedAccount

router = APIRouter(prefix="/fleet", tags=["fleet"])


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
