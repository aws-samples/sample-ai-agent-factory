# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Agents and their per-agent read views."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from portal_api import evidence as evidence_builder
from portal_api import export
from portal_api.deps import CurrentPrincipal, EntityId, Service
from portal_api.models.dashboard import PROXY_BODY_BUDGET, agent_list_json
from portal_api.models.portal import AgentToolAccess, ContainmentView
from portal_api.models.posture import AgentDataAccess, AgentPosture
from portal_api.models.wire import (
    Agent,
    AgentMcpGrant,
    AgentMetrics,
    Deployment,
    EvalRuns,
    RuntimeStatus,
    TracePage,
)

router = APIRouter(prefix="/agents", tags=["agents"])

_FILTER = r"^[A-Za-z0-9 _.:-]{1,128}$"


@router.get("", response_model=list[Agent])
def list_agents(
    _: CurrentPrincipal,
    service: Service,
    lifecycle_state: Annotated[str | None, Query(pattern=_FILTER)] = None,
    business_unit: Annotated[str | None, Query(pattern=_FILTER)] = None,
    region: Annotated[str | None, Query(pattern=_FILTER)] = None,
    platform: Annotated[str | None, Query(pattern=_FILTER)] = None,
    tenant_id: Annotated[str | None, Query(pattern=_FILTER)] = None,
) -> Response:
    agents = [entry.agent for entry in service.agents()]
    wanted = {
        "lifecycle_state": lifecycle_state,
        "business_unit": business_unit,
        "region": region,
        "platform": platform,
        "tenant_id": tenant_id,
    }
    for name, value in wanted.items():
        if value is not None:
            agents = [a for a in agents if getattr(a, name) == value]
    body, size = agent_list_json(agents, PROXY_BODY_BUDGET)
    if size > PROXY_BODY_BUDGET:
        raise HTTPException(413, "This inventory exceeds the response size limit. Use the paged agent directory.")
    return Response(body, media_type="application/json")


@router.get("/export")
def export_agents(
    _: CurrentPrincipal,
    service: Service,
    format: Annotated[str, Query(pattern="^(csv|json)$")] = "csv",  # noqa: A002 - the query parameter's name
) -> Response:
    """The inventory the caller reads, as a downloadable file. Declared before the agent id route on purpose.

    The columns are the same for every caller. A file that holds only the caller's tenants says
    so in its name (``agents-scoped-<date>``) and in the ``X-Portal-Read-Scope`` header.
    """
    rows = service.export_rows()
    stamp = dt.datetime.now(dt.UTC).date().isoformat()
    name = "agents" if service.scope.all_tenants else "agents-scoped"
    if format == "json":
        body, media_type = export.to_json(rows), "application/json"
    else:
        body, media_type = export.to_csv(rows), "text/csv; charset=utf-8"
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{name}-{stamp}.{format}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/{agent_id}", response_model=Agent)
def get_agent(agent_id: EntityId, _: CurrentPrincipal, service: Service) -> Agent:
    """One agent, for its own page: it reflects a decision about the agent that was taken a moment ago."""
    return service.agent_current(agent_id).agent


Stage = Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


@router.get("/{agent_id}/runtime", response_model=RuntimeStatus)
def runtime(agent_id: EntityId, _: CurrentPrincipal, service: Service, stage: Stage = None) -> RuntimeStatus:
    return service.runtime_status(agent_id, stage)


@router.get("/{agent_id}/deployments", response_model=list[Deployment])
def deployments(
    agent_id: EntityId,
    _: CurrentPrincipal,
    service: Service,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    stage: Stage = None,
) -> list[Deployment]:
    return service.deployments(agent_id, limit, stage)


@router.get("/{agent_id}/traces", response_model=TracePage)
def traces(
    agent_id: EntityId,
    _: CurrentPrincipal,
    service: Service,
    page: Annotated[int, Query(ge=1, le=100)] = 1,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    hours: Annotated[int, Query(ge=1, le=720)] = 168,
) -> TracePage:
    return service.traces(agent_id, page, limit, hours)


@router.get("/{agent_id}/metrics", response_model=AgentMetrics)
def metrics(
    agent_id: EntityId,
    _: CurrentPrincipal,
    service: Service,
    date_from: Annotated[str | None, Query(max_length=40)] = None,
    date_to: Annotated[str | None, Query(max_length=40)] = None,
) -> AgentMetrics:
    return service.agent_metrics(agent_id, date_from, date_to)


@router.get("/{agent_id}/evals/runs", response_model=EvalRuns)
def eval_runs(agent_id: EntityId, principal: CurrentPrincipal, service: Service) -> EvalRuns:
    """The executions of the agent's Workload pipeline and, with release approval, its production approval.

    Read-only: a decision on an approval that waits is taken by the release approval function,
    which has a role of its own. What the caller may do about it is said for the page's sake.
    """
    return service.eval_runs(agent_id, principal)


@router.get("/{agent_id}/containment", response_model=ContainmentView)
def containment(agent_id: EntityId, principal: CurrentPrincipal, service: Service) -> ContainmentView:
    return service.containment_view(agent_id, principal.subject, principal.role)


@router.get("/{agent_id}/evidence")
def evidence(agent_id: EntityId, principal: CurrentPrincipal, service: Service) -> Response:
    """The agent's evidence document as a JSON download. The model is ``AgentEvidence``."""
    document = service.evidence(agent_id, principal)
    name = evidence_builder.file_name(document.agent.name, document.agent.id, dt.datetime.now(dt.UTC).date())
    return Response(
        content=document.model_dump_json(indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"},
    )


@router.get("/{agent_id}/mcp-grants", response_model=list[AgentMcpGrant])
def mcp_grants(agent_id: EntityId, _: CurrentPrincipal, service: Service) -> list[AgentMcpGrant]:
    return service.agent_mcp_grants(agent_id)


@router.get("/{agent_id}/tool-access", response_model=AgentToolAccess)
def tool_access(agent_id: EntityId, _: CurrentPrincipal, service: Service) -> AgentToolAccess:
    """What the policy engine of each linked Tool Gateway decides for this agent, tool by tool.

    One layer of what decides a call, not a full evaluation: ``not_evaluated`` in the answer
    names the layers that are not looked at.
    """
    return service.agent_tool_access(agent_id)


@router.get("/{agent_id}/posture", response_model=AgentPosture)
def posture(agent_id: EntityId, principal: CurrentPrincipal, service: Service) -> AgentPosture:
    """What the security services of the agent's account hold about it, and whether each could be read.

    Read-only: nothing here enables a service or changes a finding. The findings themselves, the
    role and the container image are sent only to the roles that are shown them (``details_shown``).
    """
    return service.agent_posture(agent_id, principal.role)


@router.get("/{agent_id}/data-access", response_model=AgentDataAccess)
def data_access(agent_id: EntityId, principal: CurrentPrincipal, service: Service) -> AgentDataAccess:
    """What the registration declares about data, beside what the role the agent's Runtime runs as can reach.

    The observed side is an upper bound read from the role's identity policies; ``limits`` in the
    answer says what was not evaluated. The names of the role and of the stores are sent only to
    the roles that are shown them (``details_shown``), and to an approver only for an agent of the
    tenants the approver's groups hold.
    """
    return service.agent_data_access(agent_id, principal.role, principal.groups)
