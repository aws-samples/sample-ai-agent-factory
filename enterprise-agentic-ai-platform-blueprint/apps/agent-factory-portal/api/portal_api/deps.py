# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Shared FastAPI dependencies.

``CurrentPrincipal`` is the caller, and resolving it also settles what the
caller reads (``portal_api/read_scope.py``): the scope is put on the request,
where the application's middleware reads it for the ``X-Portal-Read-Scope``
header. ``Service`` is the service bound to that scope. A route that declares
``service: Service`` is therefore scoped without doing anything for it, and
the process-wide service that is bound to no scope (``get_service``) is not
handed to any route.
"""

from __future__ import annotations

import threading
from typing import Annotated

from fastapi import Depends, Path, Request

from portal_api.config import Settings, get_settings
from portal_api.identity.deps import current_principal
from portal_api.identity.provider import Principal
from portal_api.read_scope import ReadScope, scope_of
from portal_api.service import PortalService

_lock = threading.Lock()
_service: PortalService | None = None


def get_service(settings: Settings = Depends(get_settings)) -> PortalService:
    """One service (clients and cache) per sandbox, rebuilt only if configuration changes.

    It is bound to no read scope and refuses every scoped read. Only ``scoped_service`` uses it.
    """
    global _service
    with _lock:
        if _service is None or _service.settings is not settings:
            _service = PortalService(settings)
        return _service


# Path identifiers are allow-listed before they are used for anything.
EntityId = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")]
PrincipalId = Annotated[str, Path(pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.@:-]{0,255}$")]


def caller_scope(
    request: Request,
    principal: Principal = Depends(current_principal),
    settings: Settings = Depends(get_settings),
) -> ReadScope:
    """What the caller reads. Kept on the request so that every answer to this caller can say it."""
    scope = scope_of(principal, settings)
    request.state.read_scope = scope
    return scope


def scoped_principal(
    principal: Principal = Depends(current_principal), _: ReadScope = Depends(caller_scope)
) -> Principal:
    """The caller, with the caller's read scope settled and recorded on the request."""
    return principal


def scoped_service(
    scope: ReadScope = Depends(caller_scope), engine: PortalService = Depends(get_service)
) -> PortalService:
    """The service as the caller reads it: bound to the caller's read scope."""
    return engine.for_scope(scope)


CurrentPrincipal = Annotated[Principal, Depends(scoped_principal)]
CallerScope = Annotated[ReadScope, Depends(caller_scope)]
Service = Annotated[PortalService, Depends(scoped_service)]
