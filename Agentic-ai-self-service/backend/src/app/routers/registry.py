"""Agent Registry API — Phase 2 Gap 2A.

Org-wide catalog for publishing, discovering, and cloning agents.

Endpoints:
  POST   /api/registry                  publish a deployed agent (canvas snapshot)
  GET    /api/registry?q=&tag=&scope=   search/list (visibility-filtered)
  GET    /api/registry/{slug}           fetch one entry (visibility-checked)
  POST   /api/registry/{slug}/clone     clone the canvas snapshot to the caller
  PUT    /api/registry/{slug}           update metadata/visibility (owner only)
  DELETE /api/registry/{slug}           unpublish (owner only)

Tenant model (see registry_store docstring):
  - ``private`` entries are visible only to ``owner_sub``.
  - ``org`` entries are visible to everyone in the same ``org_id``.
  - ``public`` entries are visible cross-org.
  - Mutations require ``owner_sub == caller`` (404-on-mismatch via assert_owner).

Until Gap 2E wires Cognito-group-backed orgs, every caller is in
``DEFAULT_ORG_ID`` so ``org`` ≈ "all platform users". This is called out in
the responses via the ``org_id`` field so the frontend can label it.

Workstream B: the backend behind these handlers is pluggable. They call
``get_registry_provider()`` instead of ``get_registry_store()``; with the default
``dynamodb`` provider that resolves to the same ``RegistryStore`` methods as
before, which is why the store and RBAC suites pass unedited. A provider that
cannot back part of the surface says so via ``capabilities()`` and the handler
answers 501 — see ``_registry_errors`` and ``_assert_mutable``.
"""

from __future__ import annotations

import functools
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.workflow import DeploymentGovernanceV1, Viewport
from app.services.auth import (
    _LOCAL_DEV_SUB,
    assert_owner,
    get_caller_sub,
    is_registry_admin,
)
from app.services.owned_slug import EntryOwnershipConflict, owner_slug
from app.services.rbac import require_scopes
from app.services.registry_providers import get_registry_provider
from app.services.registry_store import (
    DEFAULT_ORG_ID,
    RegistryEntry,
    slugify,
)

logger = logging.getLogger(__name__)

_F = TypeVar("_F", bound=Callable[..., Awaitable[Any]])


def _registry_errors(handler: _F) -> _F:
    """Map the provider seam's exceptions onto honest HTTP status codes.

    Applied to every handler rather than to the few that "can" raise, so a new
    provider or a new call site cannot leak one of these as a 500. The three cases
    are deliberately distinct status codes:

    * ``RegistryQueryFailed`` -> **503**. The catalog could not be READ, so the
      answer is unknown. Never 404/200-with-fewer-rows: a governance catalog that
      silently returns a short list reads as "that entry does not exist".
    * ``UnsupportedRegistryOperation`` -> **501**. The active backend genuinely
      cannot do this. The provider's message names why and what to do instead.
    * ``RegistryEntryConflict`` -> **409**. The write collides with something the
      backend already owns.

    ``functools.wraps`` matters here: FastAPI reads the handler signature via
    ``inspect.signature``, which follows ``__wrapped__``, so dependency injection
    and the response model keep working through the wrapper.
    """

    @functools.wraps(handler)
    async def _wrapped(*args, **kwargs):
        from app.services.aws_agent_registry import RegistryQueryFailed
        from app.services.registry_providers.base import UnsupportedRegistryOperation

        try:
            return await handler(*args, **kwargs)
        except RegistryQueryFailed as e:
            logger.error("registry backend could not be queried: %s", e)
            raise HTTPException(
                status_code=503,
                detail=(
                    "The configured registry backend could not be queried, so the catalog "
                    f"is unavailable ({e}). Refusing to answer with a partial catalog."
                ),
            ) from e
        except UnsupportedRegistryOperation as e:
            raise HTTPException(status_code=501, detail=e.detail) from e
        except ValueError as e:
            if isinstance(e, EntryOwnershipConflict):
                raise HTTPException(status_code=409, detail="Registry name is already in use.") from e
            # RegistryEntryConflict subclasses ValueError; keep the import local so
            # the default path never imports the LiteLLM module.
            from app.services.registry_providers.litellm import RegistryEntryConflict

            if isinstance(e, RegistryEntryConflict):
                raise HTTPException(status_code=409, detail=str(e)) from e
            raise

    return _wrapped  # type: ignore[return-value]


def _assert_mutable(entry: RegistryEntry, provider, verb: str) -> None:
    """Refuse a mutation on an entry the active backend projects read-only.

    Per-ENTRY, not per-operation: under the LiteLLM backend the catalog is mixed —
    rows projected from LiteLLM are read-only, while platform-published rows keep
    the full review workflow. Refusing the whole operation would strand every
    sidecar row at ``pending`` and hide it from non-owners forever.
    """
    caps = provider.capabilities()
    if caps.is_read_only(entry):
        raise HTTPException(
            status_code=501,
            detail=(
                f"'{entry.agent_slug}' is projected from {caps.authoritative_catalog} and "
                f"cannot be {verb} here. {caps.notes}"
            ),
        )


def _validate_slug(slug: str) -> str:
    if not slug or len(slug) > 128:
        raise HTTPException(status_code=400, detail="Invalid agent_slug")
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", slug):
        raise HTTPException(status_code=400, detail="Invalid agent_slug format")
    return slug


def _caller_org_id(caller_sub: str) -> str:
    # Gap 2E will derive this from a Cognito group claim. For now everyone is
    # in the default org so org-visible entries are shared platform-wide.
    return DEFAULT_ORG_ID


def caller_is_admin(
    request: Request,
    caller_sub: str = Depends(get_caller_sub),
) -> bool:
    """Whether the caller has registry-admin privileges, as a FastAPI dependency.

    Wraps services.auth.is_registry_admin (group-based, local-dev=True) so the
    router gets a single, override-able injection point for admin status. Tests
    override THIS dependency to simulate admin vs developer without real Cognito.

    Guard: is_registry_admin returns True in local dev (no aws.event). To avoid
    that local-dev escalation leaking into requests where a *specific* caller
    identity has been injected (i.e. the caller is NOT the local-dev sentinel),
    we only honour the local-dev admin grant for the local-dev sentinel sub.
    This preserves single-user local full-access while keeping per-caller tenant
    isolation intact for explicitly-identified callers.
    """
    admin = is_registry_admin(request)
    aws_event = request.scope.get("aws.event") if request.scope else None
    if aws_event is None and caller_sub != _LOCAL_DEV_SUB:
        # Identity was explicitly injected (e.g. a unit-test caller); the
        # local-dev blanket-admin grant must not apply to a named caller.
        return False
    return admin


router = APIRouter(prefix="/api/registry", tags=["registry"])


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class LegacyRegistryCanvasSnapshot(BaseModel):
    """Read-compatible shape for snapshots written before governance schema V2."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    schema_version: Literal[1] = Field(default=1, alias="schemaVersion")
    name: str = Field(default="", max_length=200)
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    viewport: Viewport = Field(default_factory=Viewport)


class RegistryCanvasSnapshotV2(BaseModel):
    """Current registry blueprint boundary; governance is mandatory and typed."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    schema_version: Literal[2] = Field(alias="schemaVersion")
    name: str = Field(min_length=1, max_length=200)
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    viewport: Viewport
    governance: DeploymentGovernanceV1

    @model_validator(mode="before")
    @classmethod
    def _never_publish_raw_credentials(cls, value):
        # A published snapshot is cloned into other users' canvases: a raw LiteLLM key, MCP
        # apiKey or OAuth clientSecret anywhere in it (nodes, edges, viewport, governance) would be
        # handed to every cloner. Scrub the WHOLE snapshot, not one field of it.
        from app.services.credential_scrub import (
            scrub_write_only_credentials,
            strip_invalid_identity_secret_references,
        )

        return (
            strip_invalid_identity_secret_references(scrub_write_only_credentials(value))
            if isinstance(value, dict)
            else value
        )


RegistryCanvasSnapshot = LegacyRegistryCanvasSnapshot | RegistryCanvasSnapshotV2


class PublishRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    visibility: Literal["private", "org", "public"] = "org"
    canvas_snapshot: RegistryCanvasSnapshotV2
    source_runtime_name: str | None = None
    latest_version_id: str | None = None


class UpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    tags: list[str] | None = Field(default=None, max_length=20)
    visibility: Literal["private", "org", "public"] | None = None


class RegistryEntryResponse(BaseModel):
    org_id: str
    agent_slug: str
    display_name: str
    description: str
    tags: list[str]
    visibility: str
    latest_version_id: str | None = None
    usage_count: int
    content_digest: str
    source_runtime_name: str | None = None
    created_at: str
    updated_at: str
    is_owner: bool = False
    status: str = "approved"
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    rejection_reason: str | None = None
    # Which catalog this row came from. With a third possible backend the UI can no
    # longer assume every row is a platform DynamoDB entry, so it needs a
    # provenance badge — and a read-only row needs to render without edit controls
    # that would only 501.
    source: str = "platform"
    read_only: bool = False
    # Populated ONLY on single-entry GET (detail view's Components tab), never in
    # the list response — including the full snapshot in every browse-grid card
    # would bloat the list payload. None on list items by design.
    canvas_snapshot: RegistryCanvasSnapshot | None = None

    @classmethod
    def from_entry(
        cls,
        e: RegistryEntry,
        caller_sub: str,
        *,
        include_snapshot: bool = False,
        read_only: bool = False,
    ) -> RegistryEntryResponse:
        return cls(
            org_id=e.org_id,
            agent_slug=e.agent_slug,
            display_name=e.display_name,
            description=e.description,
            tags=e.tags,
            visibility=e.visibility,
            latest_version_id=e.latest_version_id,
            usage_count=e.usage_count,
            content_digest=e.content_digest,
            source_runtime_name=e.source_runtime_name,
            created_at=e.created_at,
            updated_at=e.updated_at,
            is_owner=(e.owner_sub == caller_sub),
            status=e.status,
            reviewed_by=e.reviewed_by,
            reviewed_at=e.reviewed_at,
            rejection_reason=e.rejection_reason,
            source=getattr(e, "source", "platform"),
            read_only=read_only,
            canvas_snapshot=e.canvas_snapshot if include_snapshot and e.canvas_snapshot else None,
        )


class CloneResponse(BaseModel):
    agent_slug: str
    display_name: str
    canvas_snapshot: RegistryCanvasSnapshot


# ---------------------------------------------------------------------------
# Visibility helper
# ---------------------------------------------------------------------------


def _visible_to(entry: RegistryEntry, caller_sub: str, caller_org: str) -> bool:
    if entry.owner_sub == caller_sub:
        return True
    if entry.visibility == "public":
        return True
    if entry.visibility == "org" and entry.org_id == caller_org:
        return True
    return False


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("", response_model=RegistryEntryResponse, dependencies=[Depends(require_scopes("registry:write"))])
@_registry_errors
async def publish(
    body: PublishRequest,
    caller_sub: str = Depends(get_caller_sub),
) -> RegistryEntryResponse:
    """Publish an agent to the registry.

    The slug is derived from display_name. If a different owner already holds
    that slug in this org, we suffix a short disambiguator so publishing never
    silently overwrites another tenant's entry (the same class of bug as
    Bug 122 — never let a tenant-supplied name collide across owners).
    """
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    base_slug = slugify(body.display_name)
    slug = base_slug

    existing = store.get(org_id, slug)
    if existing is not None and existing.owner_sub != caller_sub:
        # Collision with another owner — disambiguate with a sub-derived suffix.
        slug = owner_slug(base_slug, caller_sub)
        existing = store.get(org_id, slug)  # re-check the disambiguated slug
        if existing is not None and existing.owner_sub != caller_sub:
            raise HTTPException(status_code=409, detail="Registry name is already in use.")

    own_existing = existing if (existing and existing.owner_sub == caller_sub) else None
    snapshot = body.canvas_snapshot.model_dump(mode="json", by_alias=True)

    # Status on (re)publish (PR #3 review — mNemlaghi):
    #   * brand-new entry            -> pending (needs approval)
    #   * owner re-publishes, content UNCHANGED -> PRESERVE existing status, so a
    #     no-op/metadata re-publish never silently un-publishes an approved agent
    #     (which would 404 clones until an admin re-approves).
    #   * owner re-publishes, canvas snapshot CHANGED -> reset to pending (the
    #     deployed blueprint differs from what was approved, so re-review).
    if own_existing is None:
        status = "pending"
    elif own_existing.canvas_snapshot == snapshot:
        status = own_existing.status or "pending"
    else:
        status = "pending"

    entry = RegistryEntry(
        org_id=org_id,
        agent_slug=slug,
        owner_sub=caller_sub,
        display_name=body.display_name,
        description=body.description,
        tags=body.tags,
        visibility=body.visibility,
        latest_version_id=body.latest_version_id,
        canvas_snapshot=snapshot,
        source_runtime_name=body.source_runtime_name,
        usage_count=(own_existing.usage_count if own_existing else 0),
        status=status,
        # Preserve review provenance when status is carried over unchanged.
        reviewed_by=(own_existing.reviewed_by if (own_existing and status == own_existing.status) else None),
        reviewed_at=(own_existing.reviewed_at if (own_existing and status == own_existing.status) else None),
    )
    store.put(entry, expected_entry=own_existing)
    return RegistryEntryResponse.from_entry(entry, caller_sub)


@router.get("", response_model=list[RegistryEntryResponse], dependencies=[Depends(require_scopes("registry:read"))])
@_registry_errors
async def search(
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=64),
    scope: Literal["all", "mine", "public", "pending"] = Query(default="all"),
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> list[RegistryEntryResponse]:
    """List/search registry entries visible to the caller.

    Approval-workflow rules:
      - admin: scope='pending' -> the org review queue. Other scopes -> ALL
        matching entries regardless of status.
      - developer: scope='pending' -> ONLY the caller's own pending entries.
        Other scopes -> own entries (any status) PLUS non-owner entries only
        when status=='approved' AND _visible_to.
    """
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()

    if scope == "pending":
        if is_admin:
            entries = store.list_pending(org_id)
        else:
            # Developers only ever see their OWN pending submissions.
            entries = [e for e in store.list_for_owner(caller_sub) if e.status == "pending"]
        visible = entries
    else:
        if scope == "mine":
            entries = store.list_for_owner(caller_sub)
        elif scope == "public":
            entries = store.list_public()
        else:
            # "all" = everything in the caller's org + the caller's own private
            # entries (which are already in-org). list_for_org returns the org
            # rows; we then visibility/status-filter.
            entries = store.list_for_org(org_id)

        def _shows(e: RegistryEntry) -> bool:
            if e.owner_sub == caller_sub:
                return True  # own entries always visible to the owner (any status)
            if is_admin:
                return True  # admin sees all matching entries regardless of status
            # Non-owner developer: approved AND visibility-allowed only.
            return e.status == "approved" and _visible_to(e, caller_sub, org_id)

        visible = [e for e in entries if _shows(e)]

    if q:
        ql = q.lower()
        visible = [e for e in visible if ql in e.display_name.lower() or ql in e.description.lower()]
    if tag:
        visible = [e for e in visible if tag in e.tags]

    # Newest-updated first.
    visible.sort(key=lambda e: e.updated_at, reverse=True)
    caps = store.capabilities()
    return [RegistryEntryResponse.from_entry(e, caller_sub, read_only=caps.is_read_only(e)) for e in visible]


def _can_view(entry: RegistryEntry, caller_sub: str, caller_org: str, is_admin: bool) -> bool:
    """An entry is viewable if approved+visible, or the caller owns it, or admin."""
    if entry.owner_sub == caller_sub or is_admin:
        return True
    return entry.status == "approved" and _visible_to(entry, caller_sub, caller_org)


# ---------------------------------------------------------------------------
# Phase 6 (Loom) — AWS Bedrock AgentCore Agent Registry federation. Opt-in.
# DECLARED BEFORE the /{slug} routes: FastAPI matches in declaration order, so
# these literal /aws-* paths must precede the /{slug} path parameter or they'd
# be captured as a slug and 404 (caught live). Degrades gracefully when the
# feature is unconfigured / the API is absent (public preview).
# ---------------------------------------------------------------------------


class AwsRegistryEnableRequest(BaseModel):
    registry_id: str = Field(min_length=1, max_length=256)


@router.get("/aws-config", dependencies=[Depends(require_scopes("registry:read"))])
async def aws_registry_config(caller_sub: str = Depends(get_caller_sub)) -> dict:
    """Return AWS Agent Registry federation and Region availability.

    Region support is separate from SDK support and registry lifecycle. An
    unsupported Region never constructs an AWS Registry client, and the response
    names the built-in DynamoDB registry as the supported fallback.
    """
    from app.services.aws_agent_registry import (
        REGISTRY_STATUS_READY,
        agent_registry_region,
        agent_registry_region_supported,
        agent_registry_region_unavailable_reason,
        agent_registry_supported,
        get_configured_registry_id,
        get_registry,
    )

    region = agent_registry_region()
    region_ok = agent_registry_region_supported(region)
    reason = agent_registry_region_unavailable_reason(region)
    sdk_ok = agent_registry_supported()
    rid = get_configured_registry_id()
    base = {
        "enabled": bool(rid),
        "registry_id": rid,
        "available": False,
        "sdk_supported": sdk_ok,
        "status": None,
        "region": region,
        "region_supported": region_ok,
        "unavailable_reason": reason,
    }
    if not region_ok or not rid:
        return base
    reg = get_registry()
    status = reg.registry_status() if reg else None
    return {
        **base,
        "available": status == REGISTRY_STATUS_READY,
        "status": status,
    }


@router.post("/aws-config", dependencies=[Depends(require_scopes("registry:write"))])
async def aws_registry_enable(
    body: AwsRegistryEnableRequest,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> dict:
    """Enable AWS Agent Registry federation with a registryId. Admin only."""
    if not is_admin:
        raise HTTPException(status_code=403, detail="Requires registry-admin role")
    from app.services.aws_agent_registry import (
        MIN_BOTO3,
        REGISTRY_STATUS_READY,
        AwsAgentRegistry,
        agent_registry_region,
        agent_registry_region_supported,
        agent_registry_region_unavailable_reason,
        agent_registry_supported,
        set_configured_registry_id,
    )

    region = agent_registry_region()
    if not agent_registry_region_supported(region):
        raise HTTPException(
            status_code=400,
            detail=agent_registry_region_unavailable_reason(region),
        )

    # An old bundle has no agent-registry client at all, so available() would be
    # False for a perfectly valid registryId. Say so, rather than blaming the id.
    if not agent_registry_supported():
        raise HTTPException(
            status_code=400,
            detail=(
                "This deployment's AWS SDK predates the GA Agent Registry API. "
                f"Redeploy with boto3 >= {'.'.join(str(p) for p in MIN_BOTO3)}."
            ),
        )
    # Validate reachability before persisting so a typo fails loudly here. Read the
    # status rather than just available(), so "still being created" is not reported
    # as "wrong registryId" — a registry takes tens of seconds to reach READY, and
    # enabling federation right after creating one is the normal sequence.
    status = AwsAgentRegistry(body.registry_id).registry_status()
    if status is None:
        raise HTTPException(
            status_code=400,
            detail="Registry not reachable (check the registryId / region / permissions)",
        )
    if status != REGISTRY_STATUS_READY:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Registry {body.registry_id} exists but its status is {status}, not "
                f"{REGISTRY_STATUS_READY}; it cannot accept records yet. "
                "Retry once it finishes provisioning."
            ),
        )
    set_configured_registry_id(body.registry_id)
    return {
        "enabled": True,
        "registry_id": body.registry_id,
        "available": True,
        "region": region,
        "region_supported": True,
        "unavailable_reason": None,
    }


@router.get("/aws-search", dependencies=[Depends(require_scopes("registry:read"))])
async def aws_registry_search(
    q: str = Query(min_length=1, max_length=256),
    caller_sub: str = Depends(get_caller_sub),
) -> dict:
    """Semantic search across the AWS Agent Registry (empty when disabled).

    Results come from the data plane's search index, whose per-record ``status``
    lags the control plane — a record demoted APPROVED -> DRAFT (which is what a
    redeploy does, since register() upserts) keeps being served as APPROVED. This
    is a governance surface, so showing that stale badge would tell a reviewer an
    integration is approved when it is waiting on re-review.

    So each hit's status is overwritten from the authoritative control-plane
    listing. Best-effort by design: if that listing fails we drop ``status``
    rather than fail the request or pass the index's version through, because
    "unknown" is honest and the other two options are respectively useless and
    misleading. ``status_authoritative`` tells the UI which case it got.
    """
    from app.services.aws_agent_registry import (
        RegistryQueryFailed,
        agent_registry_region,
        agent_registry_region_supported,
        agent_registry_region_unavailable_reason,
        get_registry,
    )

    region = agent_registry_region()
    if not agent_registry_region_supported(region):
        return {
            "enabled": False,
            "results": [],
            "region": region,
            "region_supported": False,
            "unavailable_reason": agent_registry_region_unavailable_reason(region),
        }

    reg = get_registry()
    if reg is None:
        return {"enabled": False, "results": []}

    results = reg.search(q)
    authoritative = True
    try:
        truth = {r.get("recordId"): r.get("status") for r in reg.list_records_strict() if r.get("recordId")}
    except RegistryQueryFailed as e:
        logger.info("could not reconcile search statuses against the control plane: %s", e)
        truth, authoritative = {}, False

    for hit in results:
        if not isinstance(hit, dict):
            continue
        if authoritative:
            # A hit absent from the control plane was deleted but not yet
            # de-indexed; report it as gone rather than as its last known status.
            hit["status"] = truth.get(hit.get("recordId"), "DELETED")
        else:
            hit.pop("status", None)

    return {"enabled": True, "results": results, "status_authoritative": authoritative}


# ---------------------------------------------------------------------------
# Workstream B — LiteLLM as the registry backend. Opt-in; dynamodb is default.
# ALSO DECLARED BEFORE the /{slug} routes, for the same reason the /aws-* routes
# are: FastAPI matches in declaration order, so a literal path after /{slug}
# would be swallowed by the path parameter.
#
# Every handler imports the litellm service module INSIDE its body — the same
# convention the /aws-* handlers follow, and the only reason tests can
# monkeypatch module-level functions on it.
# ---------------------------------------------------------------------------


class LiteLLMRegistryConfigRequest(BaseModel):
    base_url: str = Field(min_length=1, max_length=2048)
    # The raw virtual key. exclude+repr=False so it cannot land in a log line, an
    # error body, or a model_dump; it is minted into Secrets Manager and dropped.
    api_key: str | None = Field(default=None, max_length=512, exclude=True, repr=False)
    # Or reference an already-minted secret (redeploy / rotate-out-of-band).
    api_key_ref: str | None = Field(default=None, max_length=2048)
    # Whether to also switch the platform registry backend to litellm. Separated so
    # an admin can save and probe the config before flipping the whole catalog over.
    activate: bool = True


@router.get("/litellm-config", dependencies=[Depends(require_scopes("registry:read"))])
async def litellm_registry_config(caller_sub: str = Depends(get_caller_sub)) -> dict:
    """The active registry backend plus the LiteLLM config, if any.

    Never returns the virtual key — only the ARN it lives at. ``verified`` is
    False when the proxy could not be probed from the control plane, which for a
    private LiteLLM is normal and not an error.
    """
    from app.services.registry_providers import default_registry_provider
    from app.services.registry_providers.litellm import get_litellm_registry_config

    provider = default_registry_provider()
    cfg = get_litellm_registry_config()
    caps = get_registry_provider().capabilities()
    return {
        "provider": provider,
        "configured": cfg is not None,
        "base_url": (cfg or {}).get("base_url"),
        "api_key_ref": (cfg or {}).get("api_key_ref") or None,
        "verified": bool((cfg or {}).get("verified")),
        "capabilities": caps.model_dump(),
    }


@router.post("/litellm-config", dependencies=[Depends(require_scopes("registry:write"))])
async def litellm_registry_enable(
    body: LiteLLMRegistryConfigRequest,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> dict:
    """Point the registry at a LiteLLM proxy. Admin only."""
    if not is_admin:
        raise HTTPException(status_code=403, detail="Requires registry-admin role")
    from app.services.gateway_deployer import _validate_outbound_url
    from app.services.registry_providers import set_default_registry_provider
    from app.services.registry_providers.litellm import (
        probe_litellm_registry,
        put_registry_secret,
        set_litellm_registry_config,
        validate_secret_ref,
    )

    # SSRF: the existing shared guard — https-only, plus the DNS-resolved
    # private/IMDS denylist. The label is passed so a rejection names the registry
    # base URL rather than the guard's original subject ("OIDC discovery URL"),
    # which would send an admin to their IdP config. A private-IP base URL is a
    # 400 here and NOT saved-as-unverified: unreachable is tolerable, pointing the
    # control plane at link-local or RFC1918 space is not.
    try:
        base_url = _validate_outbound_url(body.base_url.strip(), label="LiteLLM registry base URL rejected —")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        api_key_ref = validate_secret_ref((body.api_key_ref or "").strip())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    raw_key = (body.api_key or "").strip()
    if not raw_key and not api_key_ref:
        raise HTTPException(
            status_code=400,
            detail="A LiteLLM virtual key is required (api_key, or api_key_ref for an existing secret).",
        )

    if raw_key:
        probe_key = raw_key
    else:
        from app.services.registry_providers.litellm import _read_api_key

        try:
            probe_key = _read_api_key(api_key_ref)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=f"Could not read the stored key: {type(e).__name__}") from e

    try:
        probe = probe_litellm_registry(base_url, probe_key)
    except ValueError as e:
        # A rejected key or a wrong base URL is the admin's to fix — 400, not saved.
        raise HTTPException(status_code=400, detail=str(e)) from e

    # Mint only AFTER the probe, so a typo does not leave an orphan secret behind
    # on every failed attempt (same ordering as the LiteLLM gateway deployer).
    if raw_key:
        try:
            api_key_ref = put_registry_secret(raw_key)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"Could not store the key: {type(e).__name__}") from e

    set_litellm_registry_config(base_url, api_key_ref, verified=bool(probe["reachable"]))
    if body.activate:
        set_default_registry_provider("litellm")

    return {
        "provider": "litellm" if body.activate else "dynamodb",
        "configured": True,
        "base_url": base_url,
        "api_key_ref": api_key_ref,
        "verified": bool(probe["reachable"]),
        "detail": probe["detail"],
    }


@router.delete("/litellm-config", dependencies=[Depends(require_scopes("registry:write"))])
async def litellm_registry_disable(
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> dict:
    """Revert the registry to the platform's own catalog. Admin only.

    The config row is cleared and the backend goes back to ``dynamodb``. The
    minted secret is deliberately left in place: it may be shared with a gateway
    node, and deleting a credential as a side effect of changing a setting is not
    something an admin asked for. Its ARN is returned so it can be removed
    explicitly.
    """
    if not is_admin:
        raise HTTPException(status_code=403, detail="Requires registry-admin role")
    from app.services.registry_providers import set_default_registry_provider
    from app.services.registry_providers.litellm import (
        clear_litellm_registry_config,
        get_litellm_registry_config,
    )

    cfg = get_litellm_registry_config() or {}
    set_default_registry_provider("dynamodb")
    clear_litellm_registry_config()
    return {
        "provider": "dynamodb",
        "configured": False,
        "orphaned_api_key_ref": cfg.get("api_key_ref") or None,
    }


@router.get("/litellm-servers", dependencies=[Depends(require_scopes("registry:read"))])
@_registry_errors
async def litellm_registry_servers(caller_sub: str = Depends(get_caller_sub)) -> dict:
    """The MCP servers LiteLLM is serving, as the admin panel sees them.

    Distinct from ``GET /api/registry``: this shows the RAW upstream catalog with
    disabled servers included and flagged, so an admin can tell "LiteLLM does not
    have it" apart from "LiteLLM has it disabled" — which the projected catalog
    deliberately cannot show, since a disabled server is not in the catalog at all.
    """
    from app.services.registry_providers.litellm import (
        _server_description,
        _server_is_enabled,
        _server_name,
        get_litellm_registry_config,
        list_litellm_servers,
    )

    if get_litellm_registry_config() is None:
        return {"configured": False, "servers": []}
    return {
        "configured": True,
        "servers": [
            {
                "name": _server_name(s),
                "slug": slugify(_server_name(s)),
                "description": _server_description(s),
                "enabled": _server_is_enabled(s),
            }
            for s in list_litellm_servers()
            if _server_name(s)
        ],
    }


@router.get("/{slug}", response_model=RegistryEntryResponse, dependencies=[Depends(require_scopes("registry:read"))])
@_registry_errors
async def get_entry(
    slug: str,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> RegistryEntryResponse:
    slug = _validate_slug(slug)
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    entry = store.get(org_id, slug)
    if entry is None or not _can_view(entry, caller_sub, org_id, is_admin):
        # 404 (not 403) — don't disclose existence of entries the caller
        # can't see. Same rule as services/auth.assert_owner.
        raise HTTPException(status_code=404, detail="Not found")
    # Single-entry detail view carries the snapshot so the UI's Components tab
    # can render the blueprint's nodes/edges without a clone side-effect.
    return RegistryEntryResponse.from_entry(
        entry,
        caller_sub,
        include_snapshot=True,
        read_only=store.capabilities().is_read_only(entry),
    )


# Clone is a CONSUME action (copy a blueprint onto your own canvas) — it does NOT
# mutate the registry entry's ownership (the increment_usage bump is incidental
# telemetry). So it needs registry:READ, not write; otherwise the very users the
# org catalog exists to serve (browse + reuse) couldn't clone. Publish/approve/
# reject/update/delete remain registry:write (govern).
@router.post("/{slug}/clone", response_model=CloneResponse, dependencies=[Depends(require_scopes("registry:read"))])
@_registry_errors
async def clone(
    slug: str,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> CloneResponse:
    """Return the canvas snapshot for the caller to drop onto their canvas.

    Increments usage_count on the source entry. Does NOT mutate the registry
    entry's ownership — the clone lives entirely in the caller's own canvas/
    workflow storage once they save it. A pending entry is NOT clonable by
    non-owners (approval gates reuse).
    """
    slug = _validate_slug(slug)
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    entry = store.get(org_id, slug)
    if entry is None or not _can_view(entry, caller_sub, org_id, is_admin):
        raise HTTPException(status_code=404, detail="Not found")
    # A projected external entry has no canvas snapshot to clone — an MCP server
    # is not a blueprint. Returning an empty snapshot would drop an empty canvas
    # on the user with no explanation, so say what it is instead.
    _assert_mutable(entry, store, "cloned onto a canvas — it has no blueprint")
    store.increment_usage(org_id, slug, expected_entry=entry)
    return CloneResponse(
        agent_slug=entry.agent_slug,
        display_name=entry.display_name,
        canvas_snapshot=entry.canvas_snapshot,
    )


@router.put("/{slug}", response_model=RegistryEntryResponse, dependencies=[Depends(require_scopes("registry:write"))])
@_registry_errors
async def update_entry(
    slug: str,
    body: UpdateRequest,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> RegistryEntryResponse:
    slug = _validate_slug(slug)
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    entry = store.get(org_id, slug)
    if entry is None:
        raise HTTPException(status_code=404, detail="Not found")
    # Before assert_owner deliberately. A projected entry's owner_sub is a sentinel
    # nobody matches, so assert_owner would 404 it for EVERY caller and hide the
    # real reason. Answering 501 first discloses nothing: a projected entry is
    # org-visible and approved, so any caller with registry:read can already list it.
    _assert_mutable(entry, store, "updated")
    assert_owner(entry.owner_sub, caller_sub)  # 404 on mismatch

    updates = {k: v for k, v in body.model_dump(exclude_none=True).items()}
    # An empty-body PUT is a no-op — do NOT flip status (otherwise a content-less
    # request would needlessly bounce an approved entry back to pending).
    if not updates:
        return RegistryEntryResponse.from_entry(entry, caller_sub)
    # A non-admin content/visibility change requires re-review: reset to pending.
    # Admin edits preserve the existing status.
    if not is_admin:
        updates["status"] = "pending"
    updated = store.update(org_id, slug, updates, expected_entry=entry)
    if updated is None:
        raise HTTPException(status_code=404, detail="Not found")
    return RegistryEntryResponse.from_entry(updated, caller_sub)


@router.delete("/{slug}", dependencies=[Depends(require_scopes("registry:write"))])
@_registry_errors
async def delete_entry(
    slug: str,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> dict:
    slug = _validate_slug(slug)
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    entry = store.get(org_id, slug)
    if entry is None:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_mutable(entry, store, "deleted")
    # Owner OR registry-admin may delete. Non-owner non-admin -> 404 (no
    # existence disclosure), so check admin before falling back to assert_owner.
    if not is_admin:
        assert_owner(entry.owner_sub, caller_sub)  # 404 on mismatch
    # F-34: a delete that did not happen is not a 200. The store raises; the exception type
    # (never its text, which can echo the request) is logged and the client gets a 503 to retry.
    try:
        store.delete(org_id, slug, expected_entry=entry)
    except EntryOwnershipConflict:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("Registry entry %s/%s was not deleted (%s)", org_id, slug, type(exc).__name__)
        raise HTTPException(status_code=503, detail="The entry could not be deleted. Try again.") from exc
    return {"success": True, "agent_slug": slug}


# ---------------------------------------------------------------------------
# Approval workflow (admin only)
# ---------------------------------------------------------------------------


class RejectRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


class ApproveRequest(BaseModel):
    expected_content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


@router.post(
    "/{slug}/approve", response_model=RegistryEntryResponse, dependencies=[Depends(require_scopes("registry:write"))]
)
@_registry_errors
async def approve_entry(
    slug: str,
    body: ApproveRequest | None = None,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> RegistryEntryResponse:
    """Approve a submission. Admin (registry-admin/org-admin) only."""
    if not is_admin:
        raise HTTPException(status_code=403, detail="Requires registry-admin role")
    slug = _validate_slug(slug)
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    _entry = store.get(org_id, slug)
    if _entry is None:
        raise HTTPException(status_code=404, detail="Not found")
    # Review state belongs to whoever owns the entry. Under an external backend a
    # projected row's approval lives THERE (enable/disable the MCP server), so
    # writing a platform verdict onto it would be a badge that governs nothing.
    _assert_mutable(_entry, store, "approved")
    if body is None:
        raise HTTPException(status_code=428, detail="Review the submission and include its content digest.")
    if body.expected_content_digest != _entry.content_digest:
        raise HTTPException(status_code=409, detail="The submission changed. Review it again before approval.")
    now = datetime.now(timezone.utc).isoformat()
    updated = store.update(
        org_id,
        slug,
        {
            "status": "approved",
            "reviewed_by": caller_sub,
            "reviewed_at": now,
            "rejection_reason": None,
        },
        expected_entry=_entry,
        expected_content_digest=body.expected_content_digest,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Not found")
    return RegistryEntryResponse.from_entry(updated, caller_sub)


@router.post(
    "/{slug}/reject", response_model=RegistryEntryResponse, dependencies=[Depends(require_scopes("registry:write"))]
)
@_registry_errors
async def reject_entry(
    slug: str,
    body: RejectRequest | None = None,
    caller_sub: str = Depends(get_caller_sub),
    is_admin: bool = Depends(caller_is_admin),
) -> RegistryEntryResponse:
    """Reject a submission. Admin (registry-admin/org-admin) only."""
    if not is_admin:
        raise HTTPException(status_code=403, detail="Requires registry-admin role")
    slug = _validate_slug(slug)
    org_id = _caller_org_id(caller_sub)
    store = get_registry_provider()
    _entry = store.get(org_id, slug)
    if _entry is None:
        raise HTTPException(status_code=404, detail="Not found")
    _assert_mutable(_entry, store, "rejected")
    now = datetime.now(timezone.utc).isoformat()
    updated = store.update(
        org_id,
        slug,
        {
            "status": "rejected",
            "reviewed_by": caller_sub,
            "reviewed_at": now,
            "rejection_reason": (body.reason if body else None),
        },
        expected_entry=_entry,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Not found")
    return RegistryEntryResponse.from_entry(updated, caller_sub)


# (AWS Agent Registry federation routes are declared ABOVE the /{slug} routes —
# see near the top of the endpoint section — so literal /aws-* paths aren't
# swallowed by the /{slug} path parameter.)
