# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""FastAPI applications of the action functions.

Six of them: the registrar, the approver, the containment function, the
release approver, and the two functions of change proposals (the proposer
and the change approver). Each function serves only its own routes. Anything else, including the other
function's routes and every read route, is answered with 404. A function whose
``PORTAL_ACTION_ROLE`` does not match the handler it runs answers 404 for
everything, so a mis-wired function fails closed.

The caller is taken from the bearer token, which each function verifies itself
(``portal_api/identity/deps.py`` and ``verify.py``). The claims API Gateway
puts in the event are not read, here or in the read API.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from typing import Annotated, Any

import boto3
from fastapi import APIRouter, Depends, FastAPI, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from portal_api.actions import proposal_checks, sweep_queue
from portal_api.actions import release as release_calls
from portal_api.actions.containment_flow import ContainmentService
from portal_api.actions.engine import ActionEngine, ActionError
from portal_api.actions.proposal_flow import ProposalService
from portal_api.actions.release_flow import ReleaseService
from portal_api.aws.session import BOTO_CONFIG, SESSION_CONTAINMENT, SESSION_PROPOSALS, AwsClients
from portal_api.config import (
    ACTION_ROLES,
    ACTION_ROLES_SAID,
    CHANGE_APPROVER_ROLE,
    PROPOSER_ROLE,
    RELEASE_APPROVER_ROLE,
    ActionSettings,
    ConfigError,
    get_action_settings,
)
from portal_api.identity import verify as tokens
from portal_api.identity.deps import KEYS_UNAVAILABLE, principal_from_request
from portal_api.identity.provider import NotAuthenticated, NotAuthorized, Principal
from portal_api.logging_setup import set_log_level
from portal_api.models.portal import (
    ActionResult,
    ContainmentInput,
    ContainmentResult,
    DecisionInput,
    RegistrationInput,
    RetireInput,
    ReviewInput,
)
from portal_api.models.proposals import ProposalCreated, ProposalDecision, ProposalInput, ProposalReasonInput
from portal_api.models.release import ReleaseDecisionInput, ReleaseDecisionResult

logger = logging.getLogger("portal_api.actions")

API_PREFIX = "/api/v1"
RecordId = Annotated[str, Path(pattern=r"^[A-Za-z0-9]{12}$")]
_NOT_FOUND = {"detail": "Not found"}

_lock = threading.Lock()
_clients: dict[str, Any] = {}


def _client(service: str, region: str, config: Any = BOTO_CONFIG, variant: str = "") -> Any:
    """One client for a service and Region, reused across invocations. ``variant`` names another configuration."""
    key = f"{service}:{region}:{variant}"
    with _lock:
        if key not in _clients:
            _clients[key] = boto3.session.Session().client(service, region_name=region, config=config)
        return _clients[key]


def registry_client(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    return _client("agent-registry-control", settings.registry_region)


def dynamodb_client(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    return _client("dynamodb", settings.registry_region)


def action_principal(request: Request, settings: ActionSettings = Depends(get_action_settings)) -> Principal:
    """The caller, from the bearer token this function verifies itself (``identity.deps.principal_from_request``).

    Nothing of the event's authorizer context is read: a caller who can
    invoke the function directly chooses that. The read API takes its
    caller the same way.
    """
    return principal_from_request(request, settings)


def engine(
    settings: ActionSettings = Depends(get_action_settings),
    principal: Principal = Depends(action_principal),
    registry: Any = Depends(registry_client),
    dynamodb: Any = Depends(dynamodb_client),
) -> ActionEngine:
    return ActionEngine(settings, registry, dynamodb, principal)


Engine = Annotated[ActionEngine, Depends(engine)]


class RoleGuardMiddleware:
    """Answers 404 for everything unless this function is configured for the handler it runs."""

    def __init__(self, app: ASGIApp, role: str) -> None:
        self.app = app
        self.role = role

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] != "OPTIONS":
            configured = os.environ.get("PORTAL_ACTION_ROLE")
            if configured != self.role:
                logger.error("Refusing request: handler is %s but PORTAL_ACTION_ROLE is %s", self.role, configured)
                await JSONResponse(_NOT_FOUND, status_code=404)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _registrar_router() -> APIRouter:
    from portal_api.actions import registrar_flow

    router = APIRouter(prefix="/registrations", tags=["registrations"])

    @router.post("", response_model=ActionResult, status_code=201)
    def create(body: RegistrationInput, engine: Engine) -> ActionResult:
        return registrar_flow.create(engine, body)

    @router.put("/{record_id}", response_model=ActionResult)
    def update(record_id: RecordId, body: RegistrationInput, engine: Engine) -> ActionResult:
        return registrar_flow.update(engine, record_id, body)

    @router.post("/{record_id}/submit", response_model=ActionResult)
    def submit(record_id: RecordId, engine: Engine) -> ActionResult:
        return registrar_flow.submit(engine, record_id)

    @router.delete("/{record_id}", response_model=ActionResult)
    def delete(record_id: RecordId, engine: Engine) -> ActionResult:
        return registrar_flow.delete(engine, record_id)

    return router


def _approver_router() -> APIRouter:
    from portal_api.actions import approver_flow, lifecycle_flow

    router = APIRouter(prefix="/registrations", tags=["registrations"])

    @router.post("/{record_id}/approve", response_model=ActionResult)
    def approve(record_id: RecordId, body: DecisionInput, engine: Engine) -> ActionResult:
        return approver_flow.decide(engine, "approve", record_id, body)

    @router.post("/{record_id}/reject", response_model=ActionResult)
    def reject(record_id: RecordId, body: DecisionInput, engine: Engine) -> ActionResult:
        return approver_flow.decide(engine, "reject", record_id, body)

    @router.post("/{record_id}/retire", response_model=ActionResult)
    def retire(record_id: RecordId, body: RetireInput, engine: Engine) -> ActionResult:
        return lifecycle_flow.retire(engine, record_id, body)

    @router.post("/{record_id}/review", response_model=ActionResult)
    def review(record_id: RecordId, body: ReviewInput, engine: Engine) -> ActionResult:
        return lifecycle_flow.review(engine, record_id, body)

    return router


def containment_clients(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    """Assumed-role clients for the cells' containment roles, reused across invocations."""
    key = f"containment:{settings.registry_region}"
    with _lock:
        if key not in _clients:
            _clients[key] = AwsClients(home_region=settings.registry_region, session_name=SESSION_CONTAINMENT)
        return _clients[key]


def sweep_queue_client(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    """The queue client for background sweeps, or ``None`` when no sweep queue is configured."""
    if not settings.sweep_queue_url:
        return None
    return _client("sqs", sweep_queue.region_of(settings.sweep_queue_url) or settings.registry_region)


def containment_service(
    settings: ActionSettings = Depends(get_action_settings),
    principal: Principal = Depends(action_principal),
    registry: Any = Depends(registry_client),
    dynamodb: Any = Depends(dynamodb_client),
    clients: Any = Depends(containment_clients),
    sqs: Any = Depends(sweep_queue_client),
) -> ContainmentService:
    return ContainmentService(settings, clients, registry, dynamodb, principal, sqs)


Containment = Annotated[ContainmentService, Depends(containment_service)]
AgentId = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")]


def _containment_router() -> APIRouter:
    router = APIRouter(prefix="/agents", tags=["containment"])

    @router.post("/{agent_id}/containment/contain", response_model=ContainmentResult)
    def contain(agent_id: AgentId, body: ContainmentInput, service: Containment) -> ContainmentResult:
        return service.run("contain", agent_id, body)

    @router.post("/{agent_id}/containment/release", response_model=ContainmentResult)
    def release(agent_id: AgentId, body: ContainmentInput, service: Containment) -> ContainmentResult:
        return service.run("release", agent_id, body)

    return router


def pipeline_client(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    """AWS CodePipeline in the function's own account and Region, where the Workload pipelines are: for the reads."""
    return _client("codepipeline", settings.registry_region)


def approval_client(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    """The same service through a client that sends a request once: for the answer to an approval.

    An answer the SDK sent a second time, after the first was taken and its
    reply was lost, would come back as "already answered" and be recorded as
    somebody else's decision (``actions/release.APPROVAL_CONFIG``).
    """
    return _client("codepipeline", settings.registry_region, release_calls.APPROVAL_CONFIG, "once")


def release_service(
    settings: ActionSettings = Depends(get_action_settings),
    principal: Principal = Depends(action_principal),
    pipelines: Any = Depends(pipeline_client),
    approvals: Any = Depends(approval_client),
    dynamodb: Any = Depends(dynamodb_client),
) -> ReleaseService:
    return ReleaseService(settings, pipelines, approvals, dynamodb, principal)


Release = Annotated[ReleaseService, Depends(release_service)]


def _release_router() -> APIRouter:
    """The two routes of the release approval function.

    ``agent_id`` is the agent id of a Workstream cell, as the cell's
    configuration has it (``pending_approval.cell.agent_id`` of the read
    API). It is not a registration's record id: the function reads no
    registry, and decides on what its own configuration names.
    """
    router = APIRouter(prefix="/agents", tags=["release"])

    @router.post("/{agent_id}/release/approve", response_model=ReleaseDecisionResult)
    def approve(agent_id: AgentId, body: ReleaseDecisionInput, service: Release) -> ReleaseDecisionResult:
        return service.decide("approve", agent_id, body)

    @router.post("/{agent_id}/release/reject", response_model=ReleaseDecisionResult)
    def reject(agent_id: AgentId, body: ReleaseDecisionInput, service: Release) -> ReleaseDecisionResult:
        return service.decide("reject", agent_id, body)

    return router


def proposal_clients(settings: ActionSettings = Depends(get_action_settings)) -> Any:
    """Assumed-role clients for the reader role of the cells that let the proposal functions in, reused."""
    key = f"proposals:{settings.registry_region}"
    with _lock:
        if key not in _clients:
            _clients[key] = AwsClients(home_region=settings.registry_region, session_name=SESSION_PROPOSALS)
        return _clients[key]


def proposal_service(
    settings: ActionSettings = Depends(get_action_settings),
    principal: Principal = Depends(action_principal),
    registry: Any = Depends(registry_client),
    dynamodb: Any = Depends(dynamodb_client),
    clients: Any = Depends(proposal_clients),
) -> ProposalService:
    """The service of the two proposal functions. ``registry`` is the Platform Registry: the one they are told of."""
    return ProposalService(settings, dynamodb, principal, proposal_checks.Reader(settings, clients, registry))


Proposals = Annotated[ProposalService, Depends(proposal_service)]
# A proposal's id is the caller's own words until it is found. It is not held to a pattern here:
# anything that is not the id of a proposal the caller has a part in is answered 404, with one body.
ProposalId = Annotated[str, Path(max_length=320)]


def _proposer_router() -> APIRouter:
    """The two routes of the proposer function: a proposal is made, and taken back by the person who made it."""
    router = APIRouter(prefix="/proposals", tags=["proposals"])

    @router.post("", response_model=ProposalCreated, status_code=201)
    def create(body: ProposalInput, service: Proposals) -> ProposalCreated:
        return service.create(body)

    @router.post("/{proposal_id}/withdraw", response_model=ProposalDecision)
    def withdraw(proposal_id: ProposalId, body: ProposalReasonInput, service: Proposals) -> ProposalDecision:
        return service.withdraw(proposal_id, body)

    return router


def _change_approver_router() -> APIRouter:
    """The two routes of the change approver function: a second person approves or rejects a proposal."""
    router = APIRouter(prefix="/proposals", tags=["proposals"])

    @router.post("/{proposal_id}/approve", response_model=ProposalDecision)
    def approve(proposal_id: ProposalId, body: ProposalReasonInput, service: Proposals) -> ProposalDecision:
        return service.decide("approve", proposal_id, body)

    @router.post("/{proposal_id}/reject", response_model=ProposalDecision)
    def reject(proposal_id: ProposalId, body: ProposalReasonInput, service: Proposals) -> ProposalDecision:
        return service.decide("reject", proposal_id, body)

    return router


def _allowed_origins() -> list[str]:
    try:
        origins = json.loads(os.environ.get("PORTAL_ALLOWED_ORIGINS") or "[]")
    except ValueError:
        return []
    return [o for o in origins if isinstance(o, str) and o != "*"] if isinstance(origins, list) else []


def create_action_app(role: str) -> FastAPI:
    if role not in ACTION_ROLES:
        raise ValueError(f"role must be {ACTION_ROLES_SAID}")
    set_log_level()
    app = FastAPI(
        title=f"Agent Factory Portal {role} API", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_middleware(RoleGuardMiddleware, role=role)
    origins = _allowed_origins()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            # Every function but the registrar serves POST alone.
            allow_methods=["POST", "PUT", "DELETE"] if role == "registrar" else ["POST"],
            allow_headers=["authorization", "content-type", tokens.CALLER_HEADER],
            max_age=600,
        )

    @app.exception_handler(ConfigError)
    async def config_error(_: Request, exc: ConfigError) -> JSONResponse:
        logger.error("Refusing request, configuration is invalid: %s", exc)
        return JSONResponse({"detail": f"Portal configuration error: {exc}"}, status_code=500)

    @app.exception_handler(NotAuthenticated)
    async def not_authenticated(_: Request, exc: NotAuthenticated) -> JSONResponse:
        return JSONResponse({"detail": "Not authenticated"}, status_code=401)

    @app.exception_handler(NotAuthorized)
    async def not_authorized(_: Request, exc: NotAuthorized) -> JSONResponse:
        return JSONResponse({"detail": "No portal role is assigned to this identity"}, status_code=403)

    @app.exception_handler(tokens.KeysUnavailable)
    async def keys_unavailable(_: Request, exc: tokens.KeysUnavailable) -> JSONResponse:
        logger.error("No token can be verified: %s", exc)
        return JSONResponse({"detail": KEYS_UNAVAILABLE}, status_code=503)

    @app.exception_handler(ActionError)
    async def action_error(_: Request, exc: ActionError) -> JSONResponse:
        return JSONResponse({"detail": exc.detail, **exc.extra}, status_code=exc.status)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # A route this function does not serve (wrong path or wrong method) does not exist here.
        if exc.status_code in (404, 405):
            return JSONResponse(_NOT_FOUND, status_code=404)
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        detail = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg", ""), "type": e.get("type", "")} for e in exc.errors()
        ]
        return JSONResponse({"detail": detail}, status_code=422)

    routers = {
        "registrar": _registrar_router,
        "approver": _approver_router,
        "containment": _containment_router,
        RELEASE_APPROVER_ROLE: _release_router,
        PROPOSER_ROLE: _proposer_router,
        CHANGE_APPROVER_ROLE: _change_approver_router,
    }
    app.include_router(routers[role](), prefix=API_PREFIX)
    return app
