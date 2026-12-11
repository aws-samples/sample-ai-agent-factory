# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Current user: who the caller is (``/users/me``) and the caller's own agents (``/me/agents``)."""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import APIRouter, Depends, Request, Response

from portal_api import authorities, proposals
from portal_api.config import Settings, get_settings
from portal_api.deps import CallerScope, CurrentPrincipal, Service
from portal_api.identity import caller_key
from portal_api.identity.provider import console_role
from portal_api.models.portal import MyAgents
from portal_api.models.wire import UserInfo

router = APIRouter(tags=["users"])


def _registration_tenants(role: str, groups: tuple[str, ...], settings: Settings) -> list[str] | None:
    if authorities.holds_all_tenants(role):
        return [authorities.ALL_TENANTS]
    if settings.group_tenant_map is None:
        return None
    return list(authorities.tenants_of(groups, settings.group_tenant_map))


def issued_caller_key(request: Request) -> str | None:
    """The caller key the gateway authorizer made for this request, or ``None`` when the event holds none.

    The one thing a function reads of what Amazon API Gateway puts into the
    event after the authorizer accepted the request. It is handed back to
    the caller, who sends it in ``X-Portal-Caller`` from then on, and nothing
    is decided on it: who the caller is comes from the token alone
    (``identity.deps.principal_from_request``). A principal that invokes the
    function directly writes the event, and is then told what it wrote.

    ``None`` when there is no such context (a local run, a gateway with no
    such authorizer, a direct invocation) and for anything that has not the
    form of a caller key.
    """
    event = request.scope.get("aws.event")
    context = event.get("requestContext") if isinstance(event, Mapping) else None
    accepted = context.get("authorizer") if isinstance(context, Mapping) else None
    passed_on = accepted.get("lambda") if isinstance(accepted, Mapping) else None
    issued = passed_on.get("callerKey") if isinstance(passed_on, Mapping) else None
    return issued if caller_key.well_formed(issued) else None


@router.get("/users/me", response_model=UserInfo)
def me(
    request: Request,
    response: Response,
    principal: CurrentPrincipal,
    scope: CallerScope,
    settings: Settings = Depends(get_settings),
) -> UserInfo:
    role, level = console_role(principal.role)
    # The names of the tenants the caller reads: every tenant of the fleet for a fleet reader,
    # and only the tenants held for a caller who reads by tenant.
    tenants = sorted({cell.tenant_id for cell in settings.cells if scope.holds(cell.tenant_id)})
    # The answer holds the caller's own caller key, which only that person is to have: it is
    # kept out of every cache between the function and the person.
    response.headers["Cache-Control"] = "no-store"
    return UserInfo(
        email=principal.email or "unknown",
        role=role,
        role_level=level,
        # Milestone 1 is read-only: nobody can deploy or change anything through the portal.
        can_deploy=False,
        oid=principal.subject,
        name=principal.name,
        tenants=[{"id": tenant, "name": tenant, "line_of_business": "", "stages": {}} for tenant in tenants],
        portal_role=principal.role,
        groups=list(principal.groups),
        identity_provider=settings.identity_provider,
        can_register=principal.role in authorities.REGISTRAR_ROLES,
        can_approve=principal.role in authorities.APPROVER_ROLES,
        can_contain=principal.role in authorities.CONTAIN_ROLES,
        can_release=principal.role in authorities.RELEASE_ROLES,
        can_read_fleet_cost=authorities.reads_fleet_cost(principal.role, principal.groups, settings.group_role_map),
        # Only where a function can take the decision: without release approval nothing is offered.
        can_approve_release=settings.release_approval and principal.role in authorities.RELEASE_APPROVER_ROLES,
        # Only where the two functions exist: without change proposals nothing is offered.
        can_propose=settings.change_proposals and principal.role in proposals.ANY_PROPOSE_ROLES,
        can_decide_proposals=settings.change_proposals and principal.role in proposals.ANY_DECIDE_ROLES,
        authorities=[
            name
            for name, roles in (("registrar", authorities.REGISTRAR_ROLES), ("approver", authorities.APPROVER_ROLES))
            if principal.role in roles
        ],
        registration_tenants=_registration_tenants(principal.role, principal.groups, settings),
        read_scope=scope.info(),
        caller_key=issued_caller_key(request),
    )


@router.get("/me/agents", response_model=MyAgents)
def my_agents(principal: CurrentPrincipal, service: Service) -> MyAgents:
    """The caller's own agents among those the caller reads, each with its pipeline's newest execution.

    A filter over what the caller reads, never an access rule: the service is bound to the
    caller's read scope like every other read.
    """
    return service.my_agents(principal)
