# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Read-only orchestration: AWS reads, merged and mapped for the routes.

Nothing in this module (or anything it calls) creates, updates or deletes an
AWS resource. Workstream cells are changed only by their pipelines.

Every read is made for a read scope (``portal_api/read_scope.py``): the whole
fleet, or the tenants the caller holds. The routes are handed a view of the
service that is bound to the caller's scope (``PortalService.for_scope``, from
``portal_api/deps.py``). ``inventory()`` narrows the cached fleet inventory
to that scope, and the few reads that do not go through the inventory
(registrations, their history, fleet health, the Omni hand-off, change
proposals) apply the scope themselves, each beginning with
``_require_scope()``. A service
that is bound to no scope refuses to serve any of them (``ScopeRequired``).

What is cached is always the fleet, whoever asked first: nothing that fills
the cache (``_load_inventory``, ``_assess``, ``_cell_states``, ``_detections``,
``_load_attestations``, ``_load_fleet_health``, ``_posture``, ``_tenant_guard``,
``_observation``, ``_cost_snapshot``, ``_release_facts``, ``_approved_proposals``)
may look at the scope.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import heapq
import logging
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from portal_api import (
    arns,
    authorities,
    containment_policy,
    containment_timing,
    data_reach,
    golden_paths,
    posture,
    read_scope,
    reviews,
    risk,
    sweeps,
    tenant_guard,
)
from portal_api import evidence as evidence_builder
from portal_api import proposals as proposal_rules
from portal_api import registrations as registration_helpers
from portal_api import release as release_approval
from portal_api.aws import (
    agentcore,
    cloudwatch,
    cost_store,
    datastores,
    deadline,
    guardrails,
    logs,
    omni,
    organizations,
    pipeline_state,
    pipelines,
    proposal_store,
    registry,
    registry_cache,
)
from portal_api.aws import audit as audit_reader
from portal_api.aws import posture as posture_reader
from portal_api.aws.cache import TTLCache
from portal_api.aws.parallel import pmap
from portal_api.aws.session import SESSION_READER, AwsClients, error_code
from portal_api.config import Cell, ConfigError, Settings
from portal_api.cost import snapshot as cost_snapshot
from portal_api.cost import view as cost_view
from portal_api.identity.provider import Principal
from portal_api.mappers import agents as agent_mapper
from portal_api.mappers import discovery as discovery_mapper
from portal_api.mappers import graph as graph_mapper
from portal_api.mappers import guardrails as guardrail_mapper
from portal_api.mappers import health as health_mapper
from portal_api.mappers import mcp as mcp_mapper
from portal_api.mappers import observability as observability_mapper
from portal_api.mappers import omni as omni_mapper
from portal_api.mappers import promotion as promotion_mapper
from portal_api.mappers import proposals as proposal_mapper
from portal_api.mappers import registry as registry_mapper
from portal_api.mappers import release as release_mapper
from portal_api.mappers import tool_access as tool_access_mapper
from portal_api.mappers.agents import AgentEntry, Runtime
from portal_api.mappers.common import arn_parts, arn_resource_id, now_iso, now_precise, parse_instant
from portal_api.mappers.mcp import GatewayEntry
from portal_api.models import agent_contexts
from portal_api.models.cost import AgentCost, CostSummary
from portal_api.models.dashboard import FleetAgentFilters, FleetAgentLink, FleetAgentsPage, FleetDashboard
from portal_api.models.evidence import AgentEvidence
from portal_api.models.portal import (
    AgentAttention,
    AgentToolAccess,
    AuditEvent,
    CatalogModel,
    CatalogTool,
    ContainmentSweeps,
    ContainmentView,
    FleetHealth,
    FleetSummary,
    GoldenPathCatalog,
    GoldenPathDeclared,
    MyAgent,
    MyAgentPipeline,
    MyAgents,
    MyAgentsMatch,
    ObservedService,
    ObservedServices,
    OmniDomain,
    PromotionCheck,
    Registration,
    RegistrationDetail,
    RegistrationHistory,
)
from portal_api.models.posture import (
    AgentDataAccess,
    AgentPosture,
    DataFindingModel,
    DataStore,
    DeclaredData,
    FleetPosture,
    FleetPostureAccount,
    ObservedData,
    ObservedGuardrail,
    ObservedMemory,
    PostureItem,
    PostureRuntime,
    PostureSource,
    SensitiveInformation,
    SharedAccount,
    TenantTagGuard,
)
from portal_api.models.proposals import Proposal
from portal_api.models.wire import (
    AgentMcpGrant,
    AgentMetricRow,
    AgentMetrics,
    AgentRisk,
    CedarPolicySet,
    Deployment,
    EvalRuns,
    GovernanceGraph,
    Grant,
    GuardrailTemplate,
    MetricTotals,
    PrincipalDetail,
    RiskReason,
    RuntimeStatus,
    ScopeMetrics,
    TracePage,
)
from portal_api.read_scope import ReadScope

logger = logging.getLogger(__name__)

MAX_HISTORY_CHECKS_PER_CELL = 25
FLAG_NAMES = ("unmanaged", "ownerless", "review_overdue", "inactive", "contained")
NO_RUNTIME = "This agent has no Runtime."
# The portal reads a Runtime's policy and its containment history only under the ARN it builds
# itself from the cell's configuration. A registration can spell the same Runtime another way.
NOT_CANONICAL = (
    "The registration names its Runtime by an ARN whose partition is not the one of the Runtime's cell, "
    "so its containment state was not read."
)
HOLDER_NOT_FOUND = (
    f"Who contained the agent could not be established: the Runtime's history holds more than "
    f"{audit_reader.MAX_DECISION_EVENTS} events since its last contain or release."
)
OLDER_EVENTS = "The {what} holds more events than the {limit} newest, which are the ones listed here."
MAX_WINDOW = dt.timedelta(days=31)
# The evidence document and the single-agent read load the inventory again when a decision about
# the agent is newer than the cached one. Loading it reads every cell, so between them they do it
# no more often than this in one execution environment.
DECISION_RELOAD_SECONDS = 15.0
# How many of a history's newest events the single-agent read looks at to tell whether something
# was decided since the inventory was assessed, in one request. The newest event alone would not
# say: a refusal, an intent or a background sweep can have followed the decision.
DECISION_CHECK_EVENTS = 20
# "My agents" lists at most this many agents, and reads the pipelines of their cells on this many
# threads. A pipeline is two requests: its newest executions, and the actions of the newest one.
MAX_MY_AGENTS = 50
MY_AGENTS_PIPELINE_WORKERS = 4
MY_AGENTS_NOTE = (
    "This list is a filter over the agents you are shown, not an access rule. It holds the agents whose "
    "owner group is one of your groups, and the agents of the tenants your groups hold by name."
)
# How long what the security services of an account hold is kept, once it was read whole. A
# finding that was archived in its service can therefore stay listed, and keep its risk reason,
# for this long and the lifetime of the inventory after it.
POSTURE_TTL_SECONDS = 300
# How long what was read for the data-access view of one role is kept.
DATA_ACCESS_TTL_SECONDS = 900
# How long the state of the tenant-tag guard of an account is kept, and for how long an answer
# that it could not be checked is.
GUARD_TTL_SECONDS = 900
GUARD_RETRY_SECONDS = 60
READER_UNREACHABLE = "The reader of this agent's account could not be used{code}, so {what} was not read."
RUNTIME_NOT_READ = "The agent's Runtime was not found by the reader of its account, so {what} was not read."
POSTURE_UNREADABLE = "The security services of this agent's account could not be read ({code})."
DATA_ACCESS_NOT_GRANTED = "The agent's cell has not granted the data-access reads."
ROLE_NOT_KNOWN = "The role this agent's Runtime runs as is not known, so its policies were not read."
ROLE_ELSEWHERE = "The role this agent's Runtime runs as is in another account, where its policies were not read."
POLICIES_UNREADABLE = "The policies of the role this agent's Runtime runs as could not be read ({code})."
# Said with the adoption counts of the golden-path catalog when a source of the inventory was not read.
ADOPTION_INCOMPLETE = "Agents known only from a source that was not read are missing from the adoption counts."
# How many of a Workstream's release decisions the release evidence lists: its newest events.
MAX_RELEASE_EVENTS = 50


def _day_bounds(start: dt.datetime, end: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """Whole UTC days covering the window, so daily metric buckets line up with calendar dates."""
    floor = start.replace(hour=0, minute=0, second=0, microsecond=0)
    ceiling = end.replace(hour=0, minute=0, second=0, microsecond=0)
    if ceiling < end:
        ceiling += dt.timedelta(days=1)
    return floor, ceiling


# Said in place of "Agent not found" to a caller who holds the tenant an agent is registered to,
# while the account its Runtime runs in cannot be read (``read_scope._withheld``).
AGENT_WITHHELD = (
    "This agent is not shown for now: the account its Runtime runs in could not be read, so it is not "
    "known which tenant the Runtime belongs to. Its registration can still be read."
)
AGENTS_WITHHELD = (
    "{count} registered agent(s) of your tenants are not listed: the account their Runtime runs in could "
    "not be read, so it is not known which tenant each Runtime belongs to. Their registrations are still listed."
)


class NotFound(Exception):
    """The requested entity does not exist (HTTP 404)."""


class Forbidden(Exception):
    """The caller's role does not allow the request (HTTP 403)."""


class BadRequest(Exception):
    """A request parameter is invalid (HTTP 400)."""


class ScopeRequired(Exception):
    """A read was asked of a service that is bound to no read scope (HTTP 500).

    The routes get a scope-bound view through ``portal_api.deps.Service``. A
    service reached another way has no caller to scope for, and serves nothing
    rather than the fleet.
    """


@dataclass
class _ReloadLimiter:
    """When a decision last made a request load the inventory again. One for a service and all of its views."""

    clock: Callable[[], float]
    reloaded_at: float | None = None


@dataclass(frozen=True)
class _ReleaseFacts:
    """What was read of one pipeline for release approval, whoever asked. It holds no token."""

    # With an approval that waits: since when, as far as the action executions of its execution
    # said it (``state.waiting.waiting_since``; the state itself holds no such time).
    state: release_approval.ApprovalState
    # The newest run of the evaluation gate in the execution whose approval waits. None when
    # nothing waits, when the pipeline has no such action, and when its runs could not be read.
    gate: release_approval.GateRun | None
    # The error code when the action executions of the execution that waits could not be read:
    # the gate, the time the approval began to wait and what was deployed before it are then
    # not known.
    actions_error: str | None
    # When the pipeline was asked, to the microsecond and taken before the request: a release
    # decision that is on record later than this may not be in what was read.
    read_at: str
    # The deployment actions of that execution that succeeded before the approval. None when
    # nothing waits and when it could not be told (``release.deployments_before``). Of the
    # pipeline, whoever asked: which of them ran in production is said for the agent's own
    # Workstream when the answer is made.
    deployments: tuple[release_approval.ActionRun, ...] | None = None
    # Whether the pipeline takes its production approval only with a release receipt, as its
    # declaration says it (``release.declares_receipt``). None when nothing waits, because the
    # declaration is read only while a production approval does, and when it is not known.
    needs_receipt: bool | None = None
    # The error code when the declaration could not be read. None when it was read, whatever
    # could be told from it.
    declaration_error: str | None = None


@dataclass
class Inventory:
    agents: list[AgentEntry] = field(default_factory=list)
    gateways: list[GatewayEntry] = field(default_factory=list)
    unreachable: dict[tuple[Any, ...], str] = field(default_factory=dict)
    # A governance descriptor could not be read. Its record summary alone cannot identify its tenant.
    incomplete_registry: bool = False
    # "disabled" (no discovery registry configured), "ok", or the error code when it could not be read.
    discovery: str = "disabled"
    # Review attestations by record id, newest first, and how reading them went: "disabled" (no
    # audit table configured), "ok", or the error code when they could not be read.
    attestations: dict[str, list[reviews.Attestation]] = field(default_factory=dict)
    review_attestations: str = "disabled"
    attestations_truncated: bool = False
    # The moment this inventory describes, to the microsecond: taken before anything was read for
    # it. What the audit trail recorded before it is reflected in the agents' registration,
    # reviews, flags and risk; an event later than it may not be.
    assessed_at: str = ""
    # For a registered agent whose Runtime was detected in an account with no cell: the agent as
    # its registration alone states it, with nothing of the Runtime, by agent id. A caller who
    # reads by tenant gets this in place of the agent (``read_scope.filter_inventory``): such a
    # Runtime is read by fleet readers only. Empty in an inventory that was filtered for a scope.
    as_claimed: dict[str, AgentEntry] = field(default_factory=dict)
    # In an inventory filtered for a scope: the ids of the registered agents of a tenant the scope
    # holds that are not listed only because the account their Runtime runs in could not be read.
    withheld: tuple[str, ...] = ()
    # What the security services of each cell account hold, by the cell's scope. A snapshot is of
    # an account and Region: it is looked up for one agent at a time and never returned whole.
    posture: dict[tuple[Any, ...], posture.Snapshot] = field(default_factory=dict)

    def gateway_index(self) -> dict[str, GatewayEntry]:
        """The gateways by id. A gateway that a reader read is never replaced by one that was only detected."""
        index: dict[str, GatewayEntry] = {}
        for gateway in self.gateways:
            current = index.get(gateway.server.id)
            if current is None or (gateway.read and not current.read):
                index[gateway.server.id] = gateway
        return index


def _cell_for_tags(cells: list[Cell], tags: dict[str, str]) -> Cell | None:
    """The configured cell a resource's own tags name: its tenant, agent and environment. ``None`` when they name none.

    The tenant is the one ``authorities.tenant_tag`` reads. Tags that hold
    the ``tenant-id`` key in more than one spelling name no tenant, so they
    name no cell either, exactly as the tags of a resource without the key.
    """
    identity = (
        authorities.tenant_tag(tags),
        tags.get(agent_mapper.TAG_AGENT),
        tags.get(agent_mapper.TAG_ENVIRONMENT),
    )
    for cell in cells:
        if (cell.tenant_id, cell.agent_id, cell.environment) == identity:
            return cell
    return None


class PortalService:
    def __init__(
        self,
        settings: Settings,
        clients: AwsClients | None = None,
        cache: TTLCache | None = None,
        clock: Callable[[], float] = time.monotonic,
        scope: ReadScope | None = None,
    ) -> None:
        self.settings = settings
        self.clients = clients or AwsClients(
            home_region=settings.registry_region,
            session_name=SESSION_READER,
            registry_get_interval_ms=settings.registry_get_interval_ms,
        )
        self.cache = cache or TTLCache()
        # Cache keys that are being loaded again whatever is cached (see ``_reading_afresh``).
        self._afresh: frozenset[Any] = frozenset()
        # When a decision last made a request load the inventory again (see ``_may_reload``).
        # Shared by every view of this service, like the settings, the clients and the cache.
        self._reloads = _ReloadLimiter(clock)
        # What this service reads for. None: bound to no caller, and it serves no scoped read.
        self._scope = scope
        self._dashboard_lookup: registry_cache.Lookup | None = None

    # --- read scope ----------------------------------------------------------

    def for_scope(self, scope: ReadScope) -> PortalService:
        """A view of this service that reads for ``scope``. It shares the settings, clients, cache and reload limit."""
        view = copy.copy(self)
        view._scope = scope
        return view

    @property
    def scope(self) -> ReadScope:
        """The read scope this view is bound to. Raises ``ScopeRequired`` on a service bound to none."""
        return self._require_scope()

    def _require_scope(self) -> ReadScope:
        if self._scope is None:
            raise ScopeRequired("this service is bound to no read scope")
        return self._scope

    @property
    def _clock(self) -> Callable[[], float]:
        return self._reloads.clock

    @_clock.setter
    def _clock(self, clock: Callable[[], float]) -> None:
        self._reloads.clock = clock

    @property
    def _reloaded_at(self) -> float | None:
        return self._reloads.reloaded_at

    @_reloaded_at.setter
    def _reloaded_at(self, value: float | None) -> None:
        self._reloads.reloaded_at = value

    # --- cached reads --------------------------------------------------------

    def _cached(self, key: Any, loader: Any) -> Any:
        return self.cache.get_or_load(key, self.settings.cache_ttl_seconds, loader, refresh=key in self._afresh)

    @contextmanager
    def _reading_afresh(self, *keys: Any) -> Iterator[None]:
        """Inside this block these cache keys are loaded again and the new values replace the cached ones."""
        before = self._afresh
        self._afresh = before | frozenset(keys)
        try:
            yield
        finally:
            self._afresh = before

    def _registry_keys(self) -> tuple[Any, ...]:
        return (
            ("registry-records", self.settings.registry_id),
            ("registry-records", self.settings.effective_agent_registry_id),
        )

    def _registry_client(self) -> Any:
        return self.clients.platform("agent-registry-control", self.settings.registry_region)

    def _registry_lookup(self) -> registry_cache.Lookup | None:
        if self._dashboard_lookup is not None:
            return self._dashboard_lookup
        if not self.settings.registry_cache_table:
            return None
        return registry_cache.Lookup(self.clients.descriptor_cache(), self.settings.registry_cache_table)

    def _registry_records(self, registry_id: str) -> list[dict[str, Any]]:
        client, lookup = self._registry_client(), self._registry_lookup()
        if lookup is None:
            return registry.list_records(client, registry_id)
        return registry.list_records(client, registry_id, lookup)

    def records(self) -> list[dict[str, Any]]:
        """Records of the platform registry (``PORTAL_REGISTRY_ID``): the tool records.

        A loader of the fleet: it is not scoped, and no route calls it.
        """

        def load() -> list[dict[str, Any]]:
            return self._registry_records(self.settings.registry_id)

        return self._cached(("registry-records", self.settings.registry_id), load)

    def agent_registry_records(self) -> list[dict[str, Any]]:
        """Records of the registry that holds agent governance records.

        That is ``PORTAL_AGENT_REGISTRY_ID`` when set. Otherwise one registry holds both
        kinds of record and this is the same (cached) list as ``records()``.

        A loader of the fleet: it is not scoped, and no route calls it.
        """
        registry_id = self.settings.effective_agent_registry_id
        if registry_id == self.settings.registry_id:
            return self.records()

        def load() -> list[dict[str, Any]]:
            return self._registry_records(registry_id)

        return self._cached(("registry-records", registry_id), load)

    def _scopes(self) -> dict[tuple[Any, ...], list[Cell]]:
        scopes: dict[tuple[Any, ...], list[Cell]] = {}
        for cell in self.settings.cells:
            scopes.setdefault(cell.scope, []).append(cell)
        return scopes

    def inventory(self) -> Inventory:
        """The inventory as this view's scope reads it. For the fleet scope, the cached inventory itself."""
        scope = self._require_scope()
        return read_scope.filter_inventory(self._fleet_inventory(), scope, self.settings.cells)

    def _fleet_inventory(self) -> Inventory:
        """The cached inventory of the whole fleet. Only ``inventory()`` and the fleet loaders read it."""
        return self._cached_inventory("inventory", self._load_inventory)

    def _cached_inventory(self, key: str, load: Callable[[], Inventory]) -> Inventory:
        ttl = self.settings.cache_ttl_seconds
        return self.cache.get_or_load(
            key, ttl, load, refresh=key in self._afresh, ttl_for=lambda inv: 0 if inv.incomplete_registry else ttl
        )

    def _dashboard_inventory(self) -> tuple[Inventory, frozenset[str]]:
        """The visible snapshot and all known Runtime ARNs used to scope Omni telemetry."""
        scope = self._require_scope()
        if scope.all_tenants or not self.settings.discovery_registry_id:
            snapshot = self._fleet_inventory()
        else:
            # Shared by tenant dashboards: this load never depends on which tenants the caller holds.
            # Its summaries of out-of-cell detections must never populate the full inventory cache.
            snapshot = self._cached_inventory(
                "tenant-dashboard-inventory", lambda: self._load_inventory(tenant_dashboard=True)
            )
        known_arns = frozenset(entry.runtime_arn for entry in snapshot.agents if entry.runtime_arn)
        return read_scope.filter_inventory(snapshot, scope, self.settings.cells), known_arns

    def _load_inventory(self, *, tenant_dashboard: bool = False) -> Inventory:
        # Taken before anything is read, and the registry is read now and not from the cache: so
        # whatever was decided before this moment is in the inventory, and an event later than it
        # may not be. The evidence document relies on that.
        assessed_at = now_precise()
        with self._reading_afresh(*self._registry_keys()):
            records = self.records()
            # One registry can hold both kinds of record: it is then read once, not twice.
            separate = self.settings.effective_agent_registry_id != self.settings.registry_id
            agent_registry_records = self.agent_registry_records() if separate else records
        tool_index = registry_mapper.tool_index(records)
        agent_records = registry_mapper.agent_records(agent_registry_records)
        scopes = self._scopes()

        def discover(
            cells: list[Cell],
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str | None] | None, posture.Snapshot]:
            client = self.clients.cell(cells[0], "bedrock-agentcore-control")
            runtime_bundles, gateway_bundles = agentcore.list_runtimes(client), agentcore.list_gateways(client)
            # One metric request per cell account for all of its Runtimes, never one per agent.
            activity: dict[str, str | None] | None = None
            try:
                activity = cloudwatch.runtime_activity(
                    self.clients.cell(cells[0], "cloudwatch"),
                    [bundle["summary"]["agentRuntimeArn"] for bundle in runtime_bundles],
                    self.settings.inactive_days,
                )
            except Exception as exc:  # noqa: BLE001 - activity is then unknown, not an error
                logger.warning("Runtime activity could not be read: %s", error_code(exc))
            # What the account's security services hold about these Runtimes. Only in a cell that
            # granted the reads, kept longer than the inventory, and never a reason to fail it.
            snapshot = self._posture(cells, [agent_mapper.runtime_from_bundle(b, cells[0]) for b in runtime_bundles])
            return runtime_bundles, gateway_bundles, activity, snapshot

        inventory = Inventory(
            assessed_at=assessed_at,
            incomplete_registry=any(isinstance(record, registry.UnreadRecord) for record in records)
            or (separate and any(isinstance(record, registry.UnreadRecord) for record in agent_registry_records)),
        )
        runtimes: dict[str, Runtime] = {}
        runtime_cells: dict[str, Cell | None] = {}
        scope_items = list(scopes.items())
        for (scope, cells), result in zip(scope_items, pmap(discover, [c for _, c in scope_items]), strict=True):
            if isinstance(result, BaseException):
                code = error_code(result)
                logger.warning("Cell account %s in %s could not be read: %s", scope[0], scope[1], code)
                inventory.unreachable[scope] = code
                inventory.posture[scope] = (
                    posture.unreadable(code) if any(c.posture for c in cells) else posture.NOT_GRANTED_SNAPSHOT
                )
                continue
            runtime_bundles, gateway_bundles, activity, inventory.posture[scope] = result
            for bundle in runtime_bundles:
                matched = _cell_for_tags(cells, bundle.get("tags") or {})
                runtime = agent_mapper.runtime_from_bundle(bundle, matched or cells[0])
                if activity is not None and runtime.arn in activity:
                    runtime = replace(runtime, activity_known=True, last_invoked_on=activity[runtime.arn])
                runtimes[runtime.arn] = runtime
                runtime_cells[runtime.arn] = matched
            for bundle in gateway_bundles:
                matched = _cell_for_tags(cells, bundle.get("tags") or {})
                inventory.gateways.append(mcp_mapper.gateway_entry(bundle, matched or cells[0], tool_index))

        # The organization-scoped discovery registry: a Runtime seen by both sources is one agent,
        # and a gateway seen by both is one gateway. A gateway that only the registry detected is
        # listed too, with what the detection says and nothing more.
        gateway_arns: set[str] = set()
        read_gateway_arns = {gateway.arn for gateway in inventory.gateways}
        # Ids already listed. A detection is keyed by an ARN that whoever registered it wrote: one
        # that carries the id of a listed gateway under another ARN must not take its place, in
        # the list or under ``/mcp-servers/{id}``. What a reader read stands.
        listed_gateway_ids = {gateway.server.id for gateway in inventory.gateways}
        # A registration may link to an out-of-cell gateway. Its scoped reference still
        # carries the gateway's protocol and authorizer, so read these gateways in full.
        linked_gateways = (
            {arn for record in agent_records if (arn := registry_mapper.agent_governance(record).gateway_arn)}
            if tenant_dashboard
            else None
        )
        for detection in self._detections(inventory, set(runtimes), read_gateway_arns, linked_gateways):
            if detection.kind == "gateway":
                gateway_arns.add(detection.arn)
                gateway_id = arn_resource_id(detection.arn) or detection.arn
                if detection.arn not in read_gateway_arns and gateway_id not in listed_gateway_ids:
                    listed_gateway_ids.add(gateway_id)
                    inventory.gateways.append(
                        mcp_mapper.gateway_from_detection(
                            detection, self._gateway_reader_status(detection.arn, inventory)
                        )
                    )
            elif detection.arn in runtimes:
                runtimes[detection.arn] = agent_mapper.with_source(
                    runtimes[detection.arn], agent_mapper.SOURCE_ORGANIZATION_REGISTRY, detection.authorizer_type
                )
            else:
                runtimes[detection.arn] = agent_mapper.runtime_from_detection(detection)
                runtime_cells[detection.arn] = None
        aliases = {c.account_id: c.account_alias for c in self.settings.cells if c.account_alias}
        for gateway in inventory.gateways:
            gateway.server.account_alias = aliases.get(gateway.server.account_id or "")
            if gateway.read:
                gateway.server.detection_sources = sorted(
                    {agent_mapper.SOURCE_CELL_READER}
                    | ({agent_mapper.SOURCE_ORGANIZATION_REGISTRY} if gateway.arn in gateway_arns else set())
                )

        referenced: set[str] = set()
        for record in agent_records:
            governance = registry_mapper.agent_governance(record)
            runtime = runtimes.get(governance.runtime_arn or "")
            if runtime:
                referenced.add(runtime.arn)
            cell = self.settings.cell_for(governance.tenant_id, governance.agent_id, governance.environment)
            access_cell = self._access_cell(governance.runtime_arn)
            entry = agent_mapper.registered_agent(record, runtime, cell, access_cell)
            inventory.agents.append(entry)
            if runtime is not None and access_cell is None:
                # Detected in an account with no cell: fleet readers read the Runtime. The tenant
                # the registration claims reads the registration alone, as if nothing was detected.
                inventory.as_claimed[entry.agent.id] = agent_mapper.registered_agent(record, None, cell, None)
        for arn, runtime in runtimes.items():
            if arn in referenced:
                continue
            entry = agent_mapper.discovered_agent(runtime, runtime_cells.get(arn))
            entry.links = graph_mapper.derive_links(entry, inventory.gateways)
            entry.agent.mcp_server_ids = [link.gateway_id for link in entry.links]
            inventory.agents.append(entry)

        # A registration's link counts for the gateway whose ARN it names, never for one that only
        # shares its id (``graph_mapper.unmistakable``).
        listed = inventory.gateway_index()
        for entry in (*inventory.agents, *inventory.as_claimed.values()):
            links = [graph_mapper.unmistakable(link, listed) for link in entry.links]
            if links != entry.links:
                entry.links = links
                entry.agent.mcp_server_ids = [link.gateway_id for link in links]
                entry.agent.declared_mcp_server_ids = [link.gateway_id for link in links]

        inventory.agents.sort(key=lambda e: (e.agent.name.lower(), e.agent.id))
        inventory.gateways.sort(key=lambda g: (g.server.name.lower(), g.server.id))
        self._load_attestations(inventory)
        self._assess(inventory)
        return inventory

    def _posture(self, cells: list[Cell], runtimes: list[Runtime]) -> posture.Snapshot:
        """What the security services of one account and Region hold about the Runtimes there. Never raises.

        ``cells`` are the cells of one scope: they share the account, the
        Region and the reader role, and the grant is on that role. So the
        reads are made when one of the cells declares them, and nothing at
        all is asked of an account none of whose cells does.

        The snapshot is kept for ``POSTURE_TTL_SECONDS``, under a key that
        names the Runtimes it was read for: a Runtime that appears, or one
        whose role or image changes, is read for at once and never judged by
        a snapshot that did not ask about it. A snapshot in which a source
        could not be read is kept only as long as the inventory. This is
        not among the keys a decision makes a request load again
        (``_inventory_afresh``): a decision in the portal changes nothing a
        security service holds.

        The reads are of the account, and an account can host several
        tenants. What is read about one Runtime must not depend on what
        another tenant runs there, so the reader is told whose each Runtime
        is (``authorities.tenant_for``: the tenant of the place, and in a
        place several tenants share the Runtime's own tag), for the one
        bound it keeps by tenant. That is configuration and tags, never the
        scope of whoever asked.
        """
        if not any(cell.posture for cell in cells):
            return posture.NOT_GRANTED_SNAPSHOT
        cell = cells[0]
        hosted = {
            other.tenant_id
            for other in self.settings.cells
            if (other.account_id, other.region) == (cell.account_id, cell.region)
        }

        def tenant_of(runtime: Runtime) -> str | None:
            return authorities.tenant_for(hosted, authorities.tenant_tag(runtime.tags))

        asked = tuple(sorted((r.arn, r.role_arn or "", r.container_uri or "", tenant_of(r) or "") for r in runtimes))

        def load() -> posture.Snapshot:
            return posture_reader.read(
                lambda service: self.clients.cell(cell, service), cell.account_id, runtimes, _now(), tenant_of
            )

        def lifetime(snapshot: posture.Snapshot) -> float:
            return POSTURE_TTL_SECONDS if posture.fully_read(snapshot) else self.settings.cache_ttl_seconds

        ttl = POSTURE_TTL_SECONDS if self.settings.cache_ttl_seconds > 0 else 0
        try:
            return self.cache.get_or_load(("posture", cell.scope, asked), ttl, load, ttl_for=lifetime)
        except Exception as exc:  # noqa: BLE001 - every source is then not readable, and no rule applies
            logger.warning("The posture sources of a cell account could not be read: %s", error_code(exc))
            return posture.unreadable(error_code(exc))

    def _load_attestations(self, inventory: Inventory) -> None:
        """The latest review attestation of every record, without a query per agent.

        A failure never fails the inventory. When they cannot be read, each
        agent's review date is its registration's own and the fleet summary
        carries a warning.
        """
        table = self.settings.audit_table
        if not table:
            return
        try:
            dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
            found, inventory.attestations_truncated = audit_reader.query_attestations(dynamodb, table)
        except Exception as exc:  # noqa: BLE001 - the registrations' own dates are used instead
            inventory.review_attestations = error_code(exc)
            logger.warning("Review attestations could not be read: %s", inventory.review_attestations)
            return
        inventory.attestations = reviews.by_record(found)
        inventory.review_attestations = "ok"

    def _cell_states(self) -> dict[str, str]:
        """Fleet-health state per cell key, for the cells that could be read."""
        try:
            fleet = self._fleet_health()
        except Exception as exc:  # noqa: BLE001 - health is then unknown for every agent
            logger.warning("Fleet health could not be read for risk: %s", error_code(exc))
            return {}
        return {f"{c.tenant_id}/{c.agent_id}/{c.environment}": c.state for c in fleet.cells if c.reachable}

    def _assess(self, inventory: Inventory) -> None:
        """Set every agent's flags and risk from the facts gathered for the inventory."""
        gateways = inventory.gateway_index()
        cell_states = self._cell_states()
        today = dt.datetime.now(dt.UTC).date()
        aliases = {c.account_id: c.account_alias for c in self.settings.cells if c.account_alias}
        roster = self.settings.owner_groups
        catalog = self._golden_path_catalog()
        for entry in (*inventory.agents, *inventory.as_claimed.values()):
            agent, runtime, governance = entry.agent, entry.runtime, entry.agent.governance
            registered = agent.registration == "registered"
            omni_cell = entry.cell or entry.access_cell
            agent.omni_url = omni_cell.omni_domain_url if omni_cell else None
            agent.account_alias = aliases.get(agent.account_id or "")
            if entry.access_cell is None:
                agent.reader_status = "none"
            else:
                agent.reader_status = "unreachable" if entry.access_cell.scope in inventory.unreachable else "ok"
            flags = agent.flags
            flags.unmanaged = not (registered and agent.lifecycle_state == "approved")
            # The accountable owner of an agent is its owner group. Sponsor and contact are optional
            # and only produce a low nudge when both are absent.
            group_missing: bool | None = None
            group_in_roster: bool | None = None
            sponsor_missing: bool | None = None
            if registered and governance is not None:
                owner_group = (governance.owner_group or "").strip()
                group_missing = not owner_group
                if roster is not None and not group_missing:
                    group_in_roster = owner_group in roster
                flags.ownerless = group_missing or group_in_roster is False
                sponsor_missing = not governance.sponsor and not governance.contact
                # An attestation for a record that no longer exists is never looked up, so it is ignored.
                attested = (inventory.attestations.get(agent.id) or [None])[0]
                agent.review_by = reviews.effective(governance.review_by, attested).review_by
                if attested is not None:
                    agent.last_reviewed_at, agent.last_reviewed_by = attested.at, attested.reviewed_by_label
                retired = (agent.registry_status or "").upper() == "DEPRECATED"
                flags.review_overdue = reviews.overdue(agent.review_by, today, retired=retired)
            if runtime is not None:
                flags.contained = runtime.contained
                if runtime.activity_known:
                    flags.inactive = runtime.last_invoked_on is None
                    agent.last_invoked_on = runtime.last_invoked_on

            # What the security services of the Runtime's account hold about this agent. Only for
            # a Runtime a cell reader read: for any other there is nothing to read, and no fact.
            agent.posture_sources = None
            posture_facts = posture.PostureFacts()
            if runtime is not None and runtime.cell is not None:
                snapshot = inventory.posture.get(runtime.cell.scope, posture.NOT_GRANTED_SNAPSHOT)
                agent_views = posture.views(snapshot, runtime)
                agent.posture_sources = posture.states(agent_views)
                posture_facts = posture.facts(agent_views)

            modes = [gateways[link.gateway_id].enforcement_mode for link in entry.links if link.gateway_id in gateways]
            verdict = (governance.evaluation or {}).get("verdict") if governance else None
            facts = risk.RiskFacts(
                risk_class=governance.risk_class if governance else None,
                data_classification=governance.data_classification if governance else None,
                registered=registered,
                registry_status=(agent.registry_status or "").upper() or None if registered else None,
                runtime_known=runtime is not None,
                runtime_reader_unreachable=agent.reader_status == "unreachable",
                owner_group_missing=group_missing,
                owner_group_in_roster=group_in_roster,
                sponsor_missing=sponsor_missing,
                review_overdue=flags.review_overdue,
                inactive=flags.inactive,
                gateway_policy_mode=risk.weakest_policy_mode(modes),
                guardrail_configured=runtime.guardrail_configured if runtime else None,
                authorizer_type=runtime.authorizer_type if runtime else None,
                # A registered agent with no recorded verdict has not been evaluated.
                evaluation_verdict=verdict or ("not_run" if registered else None),
                cell_health_state=cell_states.get(entry.cell.key) if entry.cell else None,
                threat_finding_severity=posture_facts.threat_finding_severity,
                control_failure_severity=posture_facts.control_failure_severity,
                image_vulnerability_severity=posture_facts.image_vulnerability_severity,
                role_external_access=posture_facts.role_external_access,
                # Read by the portal itself with the reader's own permissions, in every cell.
                resource_policy_public=runtime.resource_policy_public if runtime else None,
            )
            assessed = risk.assess(facts)
            agent.risk = AgentRisk(
                level=assessed.level,
                reasons=[RiskReason(code=r.code, severity=r.severity, detail=r.detail) for r in assessed.reasons],
            )
            # A retired registration with nothing deployed: no rule applied (``risk.closed``), and
            # the flags about it do not apply either. That is not "unknown", and the fleet summary
            # counts it as neither.
            agent.obligations_closed = risk.closed(facts)
            if agent.obligations_closed:
                flags.unmanaged = flags.ownerless = flags.review_overdue = flags.inactive = None
            # What the registration declares, against the catalog of this deployment. It does not
            # apply to an agent whose obligations are closed, and it is not known without a catalog.
            agent.golden_path_support = (
                None
                if catalog is None or agent.obligations_closed
                else golden_paths.classify(governance.golden_path if governance else None, catalog, today)
            )

    @staticmethod
    def _golden_path_catalog() -> golden_paths.Catalog | None:
        """The golden-path catalog of this package, or ``None`` when there is none to read.

        A catalog that is missing or breaks its contract never fails the
        inventory: the agents then carry no support class, and
        ``/catalog/golden-paths`` answers 500 with the reason.
        """
        try:
            return golden_paths.load_catalog()
        except ConfigError as exc:
            logger.warning("The golden-path catalog could not be read: %s", exc)
            return None

    def _gateway_reader_status(self, arn: str, inventory: Inventory) -> str:
        """Why no reader read a detected gateway: no reader there, a reader that failed, or one that did not list it."""
        cell = self._access_cell(arn)
        if cell is None:
            return mcp_mapper.READER_NONE
        return mcp_mapper.READER_UNREACHABLE if cell.scope in inventory.unreachable else mcp_mapper.READER_NOT_LISTED

    def _detections(
        self,
        inventory: Inventory,
        known_runtime_arns: set[str],
        known_gateway_arns: set[str],
        linked_gateways: set[str] | None = None,
    ) -> list[discovery_mapper.Detection]:
        """What the discovery registry detected. Its absence or failure never fails the inventory."""
        registry_id = self.settings.discovery_registry_id
        if not registry_id:
            return []
        try:
            client = self._registry_client()
            summaries = registry.list_summaries(client, registry_id)
            found = discovery_mapper.detections(summaries)
            # Summaries name the source. The authorizer (and, for a gateway, the protocol) of a
            # resource that no cell reader saw is in the full record, so only those are fetched.
            known = {"runtime": known_runtime_arns, "gateway": known_gateway_arns}
            # Tenant scopes can see no Runtime details outside configured cells. Gateway
            # references are the one exception. Keep *all* summaries for scope decisions,
            # ARN collisions, and exclusion of other agents' telemetry.
            wanted = [
                d.record_id
                for d in found
                if d.arn not in known[d.kind]
                and d.record_id
                and d.authorizer_type is None
                and (linked_gateways is None or d.arn in linked_gateways or self._access_cell(d.arn) is not None)
            ]
            if wanted:
                lookup = self._registry_lookup()
                if lookup is None:
                    records = registry.get_records(client, registry_id, wanted)
                else:
                    wanted_ids = set(wanted)
                    requested = [s for s in summaries if s.get("recordId") in wanted_ids]
                    records = registry.cached_records(client, registry_id, requested, lookup)
                detailed = {d.arn: d for d in discovery_mapper.detections(list(records.values()))}
                found = [detailed.get(d.arn, d) for d in found]
            inventory.discovery = "ok"
            return found
        except registry_cache.CacheWarming:
            raise  # the dashboard must return an explicit retryable state
        except Exception as exc:  # noqa: BLE001 - the cell readers still cover the configured cells
            inventory.discovery = error_code(exc)
            logger.warning("Discovery registry could not be read: %s", inventory.discovery)
            return []

    def _access_cell(self, arn: str | None) -> Cell | None:
        """A configured cell whose reader role covers the account and Region of ``arn``."""
        parts = arn_parts(arn)
        if not parts:
            return None
        for cell in self.settings.cells:
            if (cell.account_id, cell.region) == (parts["account"], parts["region"]):
                return cell
        return None

    # --- agents --------------------------------------------------------------

    def agents(self) -> list[AgentEntry]:
        return self.inventory().agents

    def agent(self, agent_id: str) -> AgentEntry:
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        return entry

    @staticmethod
    def _agent_not_found(inventory: Inventory, agent_id: str) -> NotFound:
        """The 404 for an agent the caller's inventory does not hold, with the reason when one may be said."""
        return NotFound(AGENT_WITHHELD if agent_id in inventory.withheld else "Agent not found")

    def agent_current(self, agent_id: str) -> AgentEntry:
        """The agent for its own page: as the inventory has it, unless something was decided about it since.

        The list of agents is served from the inventory as it was last
        assessed, and for up to the cache's lifetime that is behind what
        was decided a moment ago. A person who has just retired a
        registration or contained an agent opens the agent's page and must
        not be shown the state from before. So this read asks the audit
        trail first: the newest events of the agent's registration and of
        its Runtime's containment, one request each. When one of them is a
        decision that was carried out (``evidence.changes_inventory``) and
        is newer than the inventory, the inventory is loaded again, once,
        and the answer comes from that. An id the inventory does not hold
        yet is asked about in the same way when it is a registration's.

        The load reads every cell, so it shares the limit of the evidence
        document: at most one in ``DECISION_RELOAD_SECONDS`` per execution
        environment. Inside that time the trail is not asked at all, and
        the answer is the cached one, as it is when the trail cannot be
        read or the load fails.
        """
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if self._reload_allowed() and self._decided_since(inventory, entry, agent_id) and self._may_reload():
            fresh = self._inventory_afresh()
            if fresh is not None:
                # Also when the agent is gone from it: a registration that was deleted, for example.
                inventory = fresh
                entry = self._entry_of(fresh, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        return entry

    def _decided_since(self, inventory: Inventory, entry: AgentEntry | None, agent_id: str) -> bool:
        """Whether the audit trail holds a decision about this agent that is newer than the inventory.

        One request for each of the agent's histories, for its newest
        ``DECISION_CHECK_EVENTS`` events: never a read of a history. A
        history that cannot be read says nothing, and the answer is then
        the cached one.
        """
        table = self.settings.audit_table
        if not table:
            return False
        keys: list[str] = []
        if entry is None:
            # Not in the inventory (yet): only a registration's own id names a history.
            if registration_helpers.RECORD_ID.fullmatch(agent_id):
                keys.append(audit_reader.record_key(agent_id))
        else:
            if entry.record is not None:
                keys.append(audit_reader.record_key(entry.agent.id))
            runtime_arn = self._canonical_runtime_arn(entry)
            if runtime_arn:
                keys.append(audit_reader.containment_key(runtime_arn))
        if not keys:
            return False
        dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
        for key in keys:
            try:
                events = audit_reader.latest(dynamodb, table, key, DECISION_CHECK_EVENTS)
            except Exception as exc:  # noqa: BLE001 - the cached answer is still an answer
                logger.warning("The newest events of a history could not be read: %s", error_code(exc))
                continue
            if self._recorded_after(inventory.assessed_at, events):
                return True
        return False

    def runtime_status(self, agent_id: str, stage: str | None = None) -> RuntimeStatus:
        entry = self.agent(agent_id)
        if stage and stage != (entry.agent.environment or "unknown"):
            # The agent owns no runtime in that environment; never answer with another one's reading.
            return RuntimeStatus(agent_id=entry.agent.id, stage=stage, status="not_deployed", checked_at=now_iso())
        cell = entry.access_cell
        reachable = cell is not None and cell.scope not in self.inventory().unreachable
        return agent_mapper.runtime_status(entry, reachable)

    def deployments(self, agent_id: str, limit: int, stage: str | None = None) -> list[Deployment]:
        entry = self.agent(agent_id)
        if stage and stage != (entry.agent.environment or "unknown"):
            return []
        runtime_id = arn_resource_id(entry.runtime_arn)
        if not runtime_id or entry.access_cell is None:
            return []
        cell = entry.access_cell

        def load() -> list[dict[str, Any]]:
            client = self.clients.cell(cell, "bedrock-agentcore-control")
            return agentcore.list_runtime_versions(client, runtime_id)

        versions = self._cached(("runtime-versions", cell.scope, runtime_id), load)
        return agent_mapper.deployments(entry, versions, limit)

    def agent_mcp_grants(self, agent_id: str) -> list[AgentMcpGrant]:
        return graph_mapper.agent_mcp_grants(self.agent(agent_id), self.inventory().gateway_index())

    def agent_tool_access(self, agent_id: str) -> AgentToolAccess:
        """What the policy engine of each Tool Gateway the agent is linked to decides for it, tool by tool.

        One layer of what decides a call, and the answer names the others
        (``tool_access.NOT_EVALUATED``). It is worked out from what the cell
        reader reads anyway: the gateway's tools and policy mode, the
        policies of its policy engine, and the role the agent's Runtime runs
        as. A policy that is not one of the permits the blueprint compiles
        makes the tools of its gateway ``unknown``: nothing is guessed
        (``portal_api/mappers/tool_access.py``).

        The gateways are those of the caller's own inventory. The policies
        of a gateway of a tenant the caller does not hold (a reference) are
        never read: its tools carry what its policy mode alone says. A
        gateway whose policies cannot be read never fails the answer.
        """
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        index = inventory.gateway_index()
        role_arn = entry.runtime.role_arn if entry.runtime is not None else None
        gateways = []
        for link in entry.links:
            gateway = index.get(link.gateway_id)
            engine = None
            if gateway is not None and gateway.read and not gateway.reference and gateway.has_policy:
                try:
                    engine = tool_access_mapper.read_engine(self._policies(gateway))
                except Exception as exc:  # noqa: BLE001 - said on the gateway's tools instead
                    logger.warning("Tool access: a gateway's policies could not be read: %s", error_code(exc))
                    engine = tool_access_mapper.unread_engine(
                        f"The policies of this gateway could not be read ({error_code(exc)})."
                    )
            gateways.append(
                tool_access_mapper.gateway_access(link, gateway, engine, role_arn, entry.record is not None)
            )
        return AgentToolAccess(
            agent_id=entry.agent.id,
            evaluated_at=now_iso(),
            runtime_role_known=tool_access_mapper.assumed_role_principal(role_arn) is not None,
            gateways=gateways,
            not_evaluated=list(tool_access_mapper.NOT_EVALUATED),
        )

    # --- security posture and data access -------------------------------------

    def _not_read(self, inventory: Inventory, entry: AgentEntry, what: str) -> str | None:
        """Why nothing can be read in the cell about this agent, as a sentence, or ``None`` when a reader read it."""
        if not entry.runtime_arn:
            return NO_RUNTIME
        if entry.access_cell is None:
            return agent_mapper.NO_READER.format(what=what)
        if entry.runtime is not None and entry.runtime.cell is not None:
            return None
        if entry.agent.reader_status == "unreachable":
            code = inventory.unreachable.get(entry.access_cell.scope)
            return READER_UNREACHABLE.format(code=f" ({code})" if code else "", what=what)
        return RUNTIME_NOT_READ.format(what=what)

    def agent_posture(self, agent_id: str, caller_role: str = "") -> AgentPosture:
        """What the security services of the agent's account hold about it, and whether each could be read.

        The portal only reads: it enables no service and changes no finding.
        A source that is off, that the agent's cell did not grant, or that
        could not be read says so, and says nothing about the agent.

        Every mapped role is sent the state of each source and its counts.
        The findings themselves, the role the Runtime runs as and its
        container image are sent only to the roles of
        ``authorities.POSTURE_DETAIL_ROLES``. Two numbers count beyond the
        agent itself: the other Runtimes on its role, and the account's
        other findings. Both are counted as the caller reads: a Runtime
        the caller does not read is not counted on the role, and a finding
        about the role of such a Runtime is not among the account's others.
        The account's other findings are sent only to a caller who reads
        the fleet (``_account_counts_shown``): they hold the findings that
        name no agent's role, and which those are changes with the Runtimes
        that exist in the account, another tenant's included.

        An agent with no Runtime, in an account with no reader, or in a cell
        that did not grant the reads answers ``readable: false`` with the
        reason, never an error.
        """
        self._require_scope()
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        return self._agent_posture(inventory, entry, caller_role)

    def _agent_posture(self, inventory: Inventory, entry: AgentEntry, caller_role: str) -> AgentPosture:
        details = caller_role in authorities.POSTURE_DETAIL_ROLES
        answer = AgentPosture(agent_id=entry.agent.id, assessed_at=inventory.assessed_at, details_shown=details)
        why = self._not_read(inventory, entry, "its security posture")
        runtime = entry.runtime
        if why is not None or runtime is None or runtime.cell is None:
            answer.detail = why
            return answer
        snapshot = inventory.posture.get(runtime.cell.scope, posture.NOT_GRANTED_SNAPSHOT)
        results = self._rule_results(runtime) if snapshot.config.state == posture.ENABLED else None
        agent_views = posture.views(snapshot, runtime, results)
        shared = None
        if runtime.role_arn:
            # Counted over the agents the caller reads: this is the caller's inventory.
            shared = sum(
                1
                for other in inventory.agents
                if other.runtime is not None
                and other.runtime.arn != runtime.arn
                and other.runtime.role_arn == runtime.role_arn
            )
        here = self._runtimes_in(inventory, runtime.account_id, runtime.region)
        counted = self._unattributed(snapshot.guardduty, here, runtime.account_id)
        if not self._account_counts_shown():
            # What the account holds beside this agent's findings includes the findings that name
            # no agent's role. That is not for a caller who reads by tenant to be told.
            counted = None
        answer.runtime = PostureRuntime(
            role_arn=runtime.role_arn if details else None,
            role_shared_with=shared,
            artifact=runtime.artifact_kind,
            container_image=runtime.container_uri if details and runtime.artifact_kind == "container" else None,
            network_mode=runtime.network_mode,
            resource_policy_public=runtime.resource_policy_public,
            inbound_authorizer=runtime.authorizer_type,
        )
        answer.sources = [self._posture_source(agent_views[name], details, counted) for name in posture.SOURCES]
        answer.assessed_at = snapshot.read_at or inventory.assessed_at
        if not snapshot.granted:
            answer.detail = posture.NOT_GRANTED_DETAIL
        elif snapshot.uniform is not None:
            answer.detail = POSTURE_UNREADABLE.format(code=snapshot.guardduty.detail or "not read")
        else:
            answer.readable = True
        return answer

    @staticmethod
    def _runtimes_in(inventory: Inventory, account_id: str, region: str) -> list[Runtime]:
        """The Runtimes a cell reader read in one account and Region, among the agents of this inventory."""
        return [
            entry.runtime
            for entry in inventory.agents
            if entry.runtime is not None
            and entry.runtime.cell is not None
            and (entry.runtime.account_id, entry.runtime.region) == (account_id, region)
        ]

    def _account_counts_shown(self) -> bool:
        """Whether this view's scope is sent a count that is of an account and not of an agent it reads.

        One such count exists: the GuardDuty findings of an account that
        name no agent's role (``_unattributed``). It is sent to a caller
        who reads the fleet, and to no caller who reads by tenant, in an
        account several tenants share and in an account of one tenant
        alike. Were it sent wherever a caller holds every tenant of the
        account, a caller who holds one tenant of a shared account would
        learn from its absence that others run there, which no answer
        tells such a caller (``shared_accounts``).
        """
        return self._require_scope().all_tenants

    @staticmethod
    def _unattributed(read: posture.SourceRead, runtimes: list[Runtime], account_id: str) -> tuple[int, int] | None:
        """Of the account's GuardDuty findings: how many name a role of these Runtimes, and how many no agent's role.

        ``runtimes`` are those the caller reads. A finding that names the
        role of a Runtime the caller does not read is in neither number: it
        is not the caller's, and it is not left to be counted among "the
        account's other findings" either. A finding that names two roles
        (an attack sequence can) is one finding in each number. ``None``
        when the source was not read, when the account's total is not
        known, or when more findings exist than were read.

        The first number does not change with what the caller may not read.
        The second does: a finding names no agent's role only for as long
        as no Runtime runs as the role it names. It leaves that number when
        a Runtime of any tenant of the account appears on that role, and
        comes back when the Runtime goes, so a caller of one tenant could
        tell when another tenant's Runtime is created or deleted, and how
        many findings its role has. It is therefore handed only to a caller
        who reads the fleet (``_account_counts_shown``); the callers of
        this method see to that.
        """
        if read.state != posture.ENABLED or read.account_findings is None or read.incomplete != frozenset():
            return None
        names = {posture.role_name(runtime.role_arn, account_id) for runtime in runtimes}
        mine = PortalService._distinct(finding for name in names for finding in read.of(name))
        of_any_agent = PortalService._distinct(finding for findings in read.findings.values() for finding in findings)
        return mine, max(read.account_findings - of_any_agent, 0)

    @staticmethod
    def _distinct(findings: Iterable[posture.Finding]) -> int:
        """How many findings these are. One that names two roles is listed under each, and is one finding."""
        held = list(findings)
        return len({finding.id for finding in held if finding.id}) + sum(1 for finding in held if not finding.id)

    @staticmethod
    def _posture_source(view: posture.SourceView, details: bool, counted: tuple[int, int] | None) -> PostureSource:
        """One source of one agent as the answer carries it, cut to what the caller is sent."""
        others = None
        if counted is not None and view.source == posture.GUARDDUTY and view.state == posture.ENABLED:
            # The account's findings of the window that do not name this agent's role: those that
            # name another agent the caller reads, and those that name no agent's role at all.
            others = max(counted[0] - len(view.items), 0) + counted[1]
        return PostureSource(
            source=view.source,
            state=view.state,
            detail=view.detail,
            features=view.features,
            counts=view.counts,
            truncated=view.truncated,
            evaluated=view.evaluated,
            account_findings_not_attributed=others,
            items=[PostureItem(**dataclasses.asdict(finding), matched_on=view.matched_on) for finding in view.items]
            if details
            else [],
        )

    def _rule_results(self, runtime: Runtime) -> posture.RuleResults:
        """The results of the AWS Config rules for one Runtime, read when its posture is asked for. Never raises."""
        cell = runtime.cell
        if cell is None:
            return posture.RuleResults(error="NoReader")

        def load() -> posture.RuleResults:
            return posture_reader.rule_results(self.clients.cell(cell, "config"), runtime.runtime_id)

        try:
            return self._cached(("posture-rules", cell.scope, runtime.runtime_id), load)
        except Exception as exc:  # noqa: BLE001 - said on the source, never an error answer
            logger.warning("AWS Config rule results could not be read: %s", error_code(exc))
            return posture.RuleResults(error=error_code(exc))

    def agent_data_access(
        self, agent_id: str, caller_role: str = "", caller_groups: Iterable[str] = ()
    ) -> AgentDataAccess:
        """What the agent's registration declares about data, beside what its Runtime's role can reach.

        "Observed" is read from the identity policies of the role the
        Runtime runs as: an upper bound taken from their Allow statements
        (``portal_api/data_reach.py``). ``limits`` says what was not
        evaluated, on every answer, and ``comparison`` what an empty list
        of findings means. The findings are worked out when this is asked
        for, from what was read of the role (kept for
        ``DATA_ACCESS_TTL_SECONDS``, and ``assessed_at`` is when that
        was), and are not part of the agent's risk level.

        Every mapped role is sent what is declared, the findings, the
        limits and how many stores of each kind the role can reach. The
        names of the role and of the stores are sent only to the roles of
        ``authorities.DATA_ACCESS_DETAIL_ROLES``, and to an approver only
        for an agent of the tenants ``caller_groups`` hold
        (``_data_access_names_shown``).

        An agent with no Runtime, in an account with no reader, in a cell
        that did not grant the reads, or whose role's policies cannot be
        read answers ``readable: false`` with the reason, never an error.
        """
        self._require_scope()
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        return self._agent_data_access(inventory, entry, caller_role, caller_groups)

    def _data_access_names_shown(self, entry: AgentEntry, caller_role: str, caller_groups: Iterable[str]) -> bool:
        """Whether this caller is sent the names of the role and of the stores of this agent.

        The roles that answer an incident (security, platform, sre) are,
        for every agent. An approver is, for the agents whose registration
        it may decide on: those whose tenants its groups hold by name, by
        the rule of the action functions (``authorities.tenants_of``). What
        the caller reads plays no part. A second group can widen that to
        the fleet (a finops group, an auditors' group) and gives no
        authority over the agents it adds, so it gives no names of them
        either: a caller is shown the names of another tenant's stores no
        sooner with two groups than with either alone.
        """
        if caller_role not in authorities.DATA_ACCESS_DETAIL_ROLES:
            return False
        if caller_role not in authorities.DATA_ACCESS_DETAIL_BY_TENANT_ROLES:
            return True
        held = authorities.tenants_of(caller_groups, self.settings.group_tenant_map or {})
        of_the_agent = read_scope.agent_tenants(entry, self.settings.cells)
        return ReadScope(all_tenants=False, tenants=frozenset(held)).holds_all(of_the_agent)

    def _agent_data_access(
        self, inventory: Inventory, entry: AgentEntry, caller_role: str, caller_groups: Iterable[str] = ()
    ) -> AgentDataAccess:
        details = self._data_access_names_shown(entry, caller_role, caller_groups)
        governance = entry.agent.governance if entry.record is not None else None
        declared = data_reach.Declared(
            registered=entry.record is not None,
            data_classification=governance.data_classification if governance else None,
            memory_id=data_reach.memory_id_of(governance.memory_id) if governance else None,
        )
        answer = AgentDataAccess(
            agent_id=entry.agent.id,
            assessed_at=now_iso(),
            details_shown=details,
            declared=DeclaredData(**dataclasses.asdict(declared)),
            limits=list(data_reach.ALWAYS_LIMITS),
        )
        answer.detail = self._not_read(inventory, entry, "what its role can reach")
        runtime = entry.runtime
        if answer.detail is not None or runtime is None or runtime.cell is None:
            return answer
        cell = runtime.cell
        if not any(other.data_access for other in self.settings.cells if other.scope == cell.scope):
            answer.detail = DATA_ACCESS_NOT_GRANTED
            return answer
        if not runtime.role_arn:
            answer.detail = ROLE_NOT_KNOWN
            return answer
        name = posture.role_name(runtime.role_arn, cell.account_id)
        if name is None:
            answer.detail = ROLE_ELSEWHERE
            return answer
        try:
            observation = self._observation(cell, runtime.role_arn, name, declared.memory_id)
        except Exception as exc:  # noqa: BLE001 - said in the answer, never an error answer
            logger.warning("The policies of a Runtime's role could not be read: %s", error_code(exc))
            answer.detail = POLICIES_UNREADABLE.format(code=error_code(exc))
            return answer
        assessment = data_reach.assess(
            declared,
            observation,
            code_bucket=runtime.code_bucket,
            inference_gateway=runtime.inference_gateway,
            max_policies=datastores.MAX_POLICIES,
        )
        guardrail = assessment.guardrail
        answer.readable = True
        # When the role was read, not when this was asked: what was read is kept and served again.
        answer.assessed_at = observation.read_at or answer.assessed_at
        answer.comparison = assessment.comparison
        answer.observed = ObservedData(
            basis=data_reach.BASIS,
            role_arn=runtime.role_arn if details else None,
            policies_read=observation.policies_read,
            policies_truncated=observation.policies_truncated or bool(observation.policies_unread),
            unbounded=list(assessment.unbounded),
            stores=[DataStore(**dataclasses.asdict(store)) for store in assessment.stores] if details else [],
            counts=dict(assessment.counts),
            memory=[
                ObservedMemory(
                    # The Memory the registration names can be read in the registration by whoever
                    # reads the agent. Any other is a name the role's policies hold.
                    **{
                        **dataclasses.asdict(memory),
                        "memory_id": memory.memory_id if details or memory.declared else None,
                        "resource": memory.resource if details else None,
                    }
                )
                for memory in assessment.memory
            ],
            guardrail=ObservedGuardrail(
                state=guardrail.state,
                count=guardrail.count,
                detail=guardrail.detail,
                sensitive_information=SensitiveInformation(**guardrail.sensitive_information)
                if guardrail.sensitive_information is not None
                else None,
            ),
        )
        answer.findings = [DataFindingModel(**dataclasses.asdict(finding)) for finding in assessment.findings]
        answer.limits = list(assessment.limits)
        return answer

    def _observation(
        self, cell: Cell, role_arn: str, role_name: str, declared_memory_id: str | None
    ) -> data_reach.Observation:
        """What was read for one role, kept for ``DATA_ACCESS_TTL_SECONDS``. Raises when its policies cannot be listed.

        Kept by role, whoever asked: the answer is then cut to what the
        caller's role is sent. An observation in which something could not
        be read is kept only as long as the inventory. It carries the time
        it was read at, which is what an answer made from it gives as
        ``assessed_at``: a finding whose cause was removed since then can
        stay listed until the observation is read again.
        """

        def load() -> data_reach.Observation:
            observation = datastores.observe(
                lambda service: self.clients.cell(cell, service),
                account_id=cell.account_id,
                region=cell.region,
                partition=cell.partition,
                role_name=role_name,
                declared_memory_id=declared_memory_id,
                tag_key=self.settings.data_classification_tag,
            )
            # Stamped once, when it was read: every answer made from it says that time.
            return dataclasses.replace(observation, read_at=now_iso())

        def lifetime(observation: data_reach.Observation) -> float:
            return DATA_ACCESS_TTL_SECONDS if observation.complete else self.settings.cache_ttl_seconds

        ttl = DATA_ACCESS_TTL_SECONDS if self.settings.cache_ttl_seconds > 0 else 0
        key = ("data-access", cell.scope, role_arn, declared_memory_id)
        return self.cache.get_or_load(key, ttl, load, ttl_for=lifetime)

    def containment_view(self, agent_id: str, caller_subject: str, caller_role: str = "") -> ContainmentView:
        """Whether the agent's Runtime is contained (read fresh through the cell reader), by whom, and the events.

        Who contained it, why, and the history of attempts are an incident
        record: they are returned only to a caller whose role can contain or
        release. Every other mapped role gets the state, when it was
        contained, and whether the caller is the one who cannot release it.
        """
        entry = self.agent(agent_id)
        view = self._containment_state(entry)
        runtime_arn = self._canonical_runtime_arn(entry)
        if self.settings.audit_table and runtime_arn:
            self._containment_history(view, runtime_arn, caller_subject, caller_role, self.settings.audit_table)
        return view

    @staticmethod
    def _canonical_runtime_arn(entry: AgentEntry) -> str | None:
        """The agent's Runtime ARN when it is the one the portal builds for the Runtime's cell, else ``None``.

        A history exists only under that ARN: the functions that write one
        build it the same way (``portal_api/arns.py``). ``None`` for an agent
        with no Runtime, for a Runtime in an account with no cell, and for a
        registration that spells the ARN another way.
        """
        return arns.canonical_in(entry.access_cell, entry.runtime_arn)

    def _containment_state(self, entry: AgentEntry) -> ContainmentView:
        """The containment state of the agent's Runtime, read fresh through the cell reader. No events."""
        cell = entry.access_cell
        runtime_arn = self._canonical_runtime_arn(entry)
        view = ContainmentView(
            agent_id=entry.agent.id,
            state="unknown",
            runtime_arn=entry.runtime_arn,
            enforcement_delay_seconds=containment_timing.CONTAIN_DELAY_SECONDS,
            release_delay_seconds=containment_timing.RELEASE_DELAY_SECONDS,
            # The actions can work: the Runtime is named by the ARN the portal builds for its cell
            # (the containment function refuses any other), and a cell there has a containment role.
            enabled=bool(
                runtime_arn
                and any(
                    c.containment_role_arn
                    for c in self.settings.cells
                    if (c.account_id, c.region) == (entry.agent.account_id, entry.agent.region)
                )
            ),
        )
        place = self._shared_place(entry.runtime_arn)
        if place is not None:
            # Several tenants share the Runtime's account: its own tag names its tenant. Whether
            # the guard of that tag is attached is reported, and changes nothing about who may act.
            view.shared_account = True
            view.tenant_tag_guard = self._tenant_guard(place).state
        if not entry.runtime_arn:
            view.detail = NO_RUNTIME
        elif cell is None:
            view.detail = agent_mapper.NO_READER.format(what="its containment state")
        elif runtime_arn is None:
            view.detail = NOT_CANONICAL
        else:
            state = agentcore.containment_state(self.clients.cell(cell, "bedrock-agentcore-control"), runtime_arn)
            if state is None:
                view.detail = "The Runtime's resource policy could not be read."
            elif state == containment_policy.CONTAINED:
                view.state = "contained"
            else:
                view.state = "not_contained"
                if state == containment_policy.FOREIGN:
                    # A statement that only carries the portal's Sid is not containment, and says so.
                    view.detail = containment_policy.FOREIGN_STATEMENT
        return view

    def _containment_history(
        self, view: ContainmentView, runtime_arn: str, caller_subject: str, caller_role: str, table: str
    ) -> list[AuditEvent]:
        """Add to ``view`` what the audit trail says about the containment of this Runtime.

        Who contained it, why, and the events are put in the view only for a caller whose role
        can contain or release; see ``containment_view``. The events are returned whatever the
        role, for the caller's own use (the evidence document checks how recent they are).
        """
        dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
        # The history belongs to the Runtime, whatever id the agent is listed under. Who holds the
        # containment is read from the events that can settle it, back to the one that does; the
        # sweeps and repeated contains since are read back to the time of that event, and both
        # far enough to show the newest events: never to the end for its own sake.
        history = audit_reader.read_history(dynamodb, table, runtime_arn, at_least=audit_reader.MAX_VIEW_EVENTS)
        events = history.events
        incident_reader = caller_role in (authorities.CONTAIN_ROLES | authorities.RELEASE_ROLES)
        settled = history.settled
        holder = history.holder.event if settled else None
        if not settled and view.state == "contained":
            view.detail = HOLDER_NOT_FOUND
        if holder is not None and view.state != "not_contained":
            view.contained_at = holder.at
            view.contained_by_me = holder.actor_subject == caller_subject
            # The result of the contain itself. Its sweeps carry the same request id and say nothing
            # about the request: ``partial`` describes the request and does not change afterwards.
            result = next(
                (
                    e
                    for e in events
                    if e.request_id == holder.request_id and e.phase == "result" and e.action == holder.action
                ),
                None,
            )
            # Partial: sessions were left running, or their discovery was not clean.
            view.partial = result is None or bool(result.sessions_failed) or result.detail not in (None, "ok")
            if incident_reader:
                view.contained_by, view.contained_by_label = holder.actor_subject, holder.actor_label
                view.reason = holder.reason
        # The background sweeps are part of the state, like ``partial``: every role sees how many
        # were scheduled and have run, and since when the agent is known to be quiet.
        # Everything the summary counts is newer than the event that began the containment, so the
        # events read back to that event are all it needs.
        swept = sweeps.summary(events, view.contained_at, containment_timing.CONTAIN_DELAY_SECONDS)
        view.sweeps = ContainmentSweeps(scheduled=swept.scheduled, done=swept.done)
        view.quiet_at = swept.quiet_at
        # Whether containing again is worth it is part of the state too, for every role: the rule
        # the containment function applies, on the events of the containment that holds.
        if holder is not None and view.state == "contained" and view.enabled:
            signal = sweeps.repeat_signal(
                events[: history.holder.current],
                view.contained_at,
                _now(),
                contain_delay_seconds=containment_timing.CONTAIN_DELAY_SECONDS,
                sweep_delays_seconds=containment_timing.SWEEP_DELAYS_SECONDS,
                repeat_after_seconds=containment_timing.REPEAT_AFTER_SECONDS,
                sweeps_over_after_seconds=containment_timing.SWEEPS_OVER_AFTER_SECONDS,
                recheck_seconds=containment_timing.REPEAT_RECHECK_SECONDS,
            )
            view.repeat_after_seconds, view.repeat_reason, view.repeat_detail = (
                signal.after_seconds,
                signal.reason,
                signal.detail,
            )
        shown = events[: audit_reader.MAX_VIEW_EVENTS]
        if incident_reader:
            view.events = shown
            view.events_truncated = len(events) > len(shown)
        return shown

    # --- traces and metrics --------------------------------------------------

    def traces(self, agent_id: str, page: int, limit: int, hours: int) -> TracePage:
        entry = self.agent(agent_id)
        if not entry.runtime_arn:
            return TracePage(warnings=[NO_RUNTIME])
        if entry.access_cell is None:
            return TracePage(warnings=[agent_mapper.NO_READER.format(what="its traces")])
        end = dt.datetime.now(dt.UTC)
        start = end - dt.timedelta(hours=hours)
        fetch = min(page * limit, logs.MAX_TRACE_ROWS)
        query = logs.traces_query(entry.runtime_arn, fetch)
        client = self.clients.cell(entry.access_cell, "logs")
        results, warnings = logs.run_queries(client, {"traces": query}, int(start.timestamp()), int(end.timestamp()))
        rows = [r for r in (observability_mapper.trace_row(row) for row in results["traces"]) if r is not None]
        if page * limit > logs.MAX_TRACE_ROWS:
            warnings.append(f"Only the newest {logs.MAX_TRACE_ROWS} traces in the window are available.")
        return TracePage(data=rows[(page - 1) * limit : page * limit], total=len(rows), warnings=warnings)

    @staticmethod
    def window(date_from: str | None, date_to: str | None) -> tuple[dt.datetime, dt.datetime]:
        def parse(value: str, label: str) -> dt.datetime:
            try:
                parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise BadRequest(f"{label} is not an ISO-8601 date") from exc
            return parsed.replace(tzinfo=dt.UTC) if parsed.tzinfo is None else parsed.astimezone(dt.UTC)

        end = parse(date_to, "date_to") if date_to else dt.datetime.now(dt.UTC)
        if date_to and len(date_to) <= 10:
            end += dt.timedelta(days=1)  # a bare date means through the end of that day
        end = min(end, dt.datetime.now(dt.UTC))
        start = parse(date_from, "date_from") if date_from else end - dt.timedelta(days=7)
        if start >= end:
            raise BadRequest("date_from must be before date_to")
        if end - start > MAX_WINDOW:
            raise BadRequest("The date range may not exceed 31 days")
        return start, end

    def agent_metrics(self, agent_id: str, date_from: str | None, date_to: str | None) -> AgentMetrics:
        entry = self.agent(agent_id)
        start, end = self.window(date_from, date_to)
        if not entry.runtime_arn or entry.access_cell is None:
            why = NO_RUNTIME if not entry.runtime_arn else agent_mapper.NO_READER.format(what="its metrics")
            return observability_mapper.agent_metrics({}, "m", start, end, warnings=[why])
        cell, arn = entry.access_cell, entry.runtime_arn
        warnings: list[str] = []
        series: dict[str, dict[str, float]] = {}
        try:
            series = cloudwatch.get_metric_data(
                self.clients.cell(cell, "cloudwatch"),
                cloudwatch.runtime_metric_queries(arn, "m", 86400),
                *_day_bounds(start, end),
            )
        except logs.UnsafeQueryValue:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as a warning
            logger.warning("Runtime metrics could not be read: %s", error_code(exc))
            warnings.append(f"Runtime metrics could not be read ({error_code(exc)}).")
        results, query_warnings = logs.run_queries(
            self.clients.cell(cell, "logs"),
            {
                "tokens_by_day": logs.tokens_by_day_query(arn),
                "tokens_by_model": logs.tokens_by_model_query(arn),
                "traces_by_user": logs.traces_by_user_query(arn),
            },
            int(start.timestamp()),
            int(end.timestamp()),
        )
        return observability_mapper.agent_metrics(
            series,
            "m",
            start,
            end,
            token_days=results["tokens_by_day"],
            token_models=results["tokens_by_model"],
            user_rows=results["traces_by_user"],
            warnings=warnings + query_warnings,
        )

    def scope_metrics(self, date_from: str | None, date_to: str | None) -> ScopeMetrics:
        """Metrics of the agents the caller reads: one GetMetricData call and one spans query per cell account."""
        start, end = self.window(date_from, date_to)
        by_scope: dict[tuple[Any, ...], list[AgentEntry]] = {}
        for entry in self.agents():
            if entry.runtime_arn and entry.access_cell is not None:
                by_scope.setdefault(entry.access_cell.scope, []).append(entry)

        def load(entries: list[AgentEntry]) -> tuple[list[AgentMetrics], list[str]]:
            cell = entries[0].access_cell
            if cell is None:
                return [], []
            queries: list[dict[str, Any]] = []
            for index, entry in enumerate(entries):
                queries.extend(cloudwatch.runtime_metric_queries(entry.runtime_arn or "", f"r{index}", 86400))
            series = cloudwatch.get_metric_data(
                self.clients.cell(cell, "cloudwatch"), queries, *_day_bounds(start, end)
            )
            results, warnings = logs.run_queries(
                self.clients.cell(cell, "logs"),
                {"tokens_by_runtime": logs.TOKENS_BY_RUNTIME_QUERY},
                int(start.timestamp()),
                int(end.timestamp()),
                max_wait_seconds=8.0,
            )
            metrics = []
            for index, entry in enumerate(entries):
                item = observability_mapper.agent_metrics(series, f"r{index}", start, end)
                prefix = f"{entry.runtime_arn}/"
                item.totals.tokens = sum(
                    int(float(row.get("tokens") or 0))
                    for row in results["tokens_by_runtime"]
                    if (row.get("resource_id") or "").startswith(prefix)
                )
                metrics.append(item)
            return metrics, warnings

        result = ScopeMetrics(read_scope=self._require_scope().info())
        daily: dict[str, Any] = {}
        groups = list(by_scope.values())
        for entries, loaded in zip(groups, pmap(load, groups), strict=True):
            if isinstance(loaded, logs.UnsafeQueryValue):
                raise loaded
            if isinstance(loaded, BaseException):
                logger.warning("Fleet metrics could not be read for one cell account: %s", error_code(loaded))
                result.warnings.append(f"Metrics could not be read for one cell account ({error_code(loaded)}).")
                continue
            metrics, warnings = loaded
            result.warnings.extend(warnings)
            for entry, item in zip(entries, metrics, strict=True):
                result.by_agent.append(
                    AgentMetricRow(
                        agent_id=entry.agent.id,
                        agent_name=entry.agent.name,
                        tenant_id=entry.agent.tenant_id,
                        totals=MetricTotals(traces=item.totals.traces, tokens=item.totals.tokens),
                    )
                )
                result.totals.traces += item.totals.traces
                result.totals.tokens += item.totals.tokens
                for field_name in ("invocations", "system_errors", "user_errors", "throttles"):
                    setattr(
                        result.runtime,
                        field_name,
                        getattr(result.runtime, field_name) + getattr(item.runtime, field_name),
                    )
                for day in item.daily:
                    if day.date in daily:
                        daily[day.date].traces += day.traces
                        daily[day.date].errors += day.errors
                    else:
                        daily[day.date] = day.model_copy()
        result.daily = [daily[key] for key in sorted(daily)]
        result.by_agent.sort(key=lambda row: row.totals.traces, reverse=True)
        return result

    # --- release evidence ----------------------------------------------------

    def eval_runs(self, agent_id: str, principal: Principal | None = None) -> EvalRuns:
        """The release evidence of one agent the caller reads: its pipeline's executions and its production approval.

        The executions are those of the Workload pipeline of the agent's
        cell. Where release approval is switched on, the answer also says
        whether the pipeline's production approval waits, for which
        execution, with the evidence that stands beside a decision, and
        what ``principal`` may do about it (``_release_approval``). Without
        a principal nothing is said about that last part.
        """
        entry = self.agent(agent_id)
        runs = self._eval_runs(entry)
        self._release_approval(runs, entry, principal)
        return runs

    def _eval_runs(self, entry: AgentEntry) -> EvalRuns:
        cell = entry.cell
        if cell is None:
            return EvalRuns(warnings=["This agent does not belong to a configured cell, so it has no pipeline."])
        if not cell.pipeline_name:
            return EvalRuns(warnings=["No pipeline name is configured for this agent's cell."])
        pipeline_name = cell.pipeline_name

        def load() -> list[dict[str, Any]]:
            client = self.clients.platform("codepipeline", self.settings.registry_region)
            return pipelines.recent_executions(client, pipeline_name)

        items = self._cached(("pipeline-executions", pipeline_name), load)
        return release_mapper.eval_runs(
            entry.agent.id, cell.environment, pipeline_name, items, pipeline_region=self.settings.registry_region
        )

    # --- release approval ----------------------------------------------------

    def _release_approval(self, runs: EvalRuns, entry: AgentEntry, principal: Principal | None) -> None:
        """Add to ``runs`` what the pipeline's production approval is doing, for an agent the caller reads.

        Nothing is read unless release approval is switched on: the read
        role holds ``codepipeline:GetPipelineState`` and
        ``codepipeline:GetPipeline`` only then. The state is
        that of the pipeline the agent's cell names, read with the read
        function's own role and kept like the executions beside it. A state
        that cannot be read is said (``not_readable``) and never fails the
        answer.

        The read is of the pipeline, whoever asked, and holds no token: the
        token of an approval is dropped where the pipeline's answer is read
        (``aws/pipeline_state.read``), so it is in nothing this service
        keeps and in no answer.

        When no production approval waits and the pipeline is paused at
        another manual approval, the answer says so (``paused_elsewhere``)
        with the stage and the action, from the same read of the state and
        with no other request. Nothing can be decided about such a step
        here, so the answer offers no decision and names no evidence. A
        production approval that waits wins: the answer is then what it
        is without the pause.

        Since when the approval waits, and which deployment actions of its
        execution succeeded before it, come from the action executions of
        that execution: the state holds neither. When they could not be
        read, the time and the list are null and ``warnings`` says why.
        Which of those deployments ran in production is said by the cells
        of the agent's own Workstream, so that nothing in the answer rests
        on a cell of another tenant that names the same pipeline.

        The release decisions listed are those of the Workstream of the
        agent's cell, which the caller reads. They are read when they are
        asked for, not from the cache, and a decision that is newer than
        what was read of the pipeline makes it be read again, once: a
        person who has just decided is not shown the approval as waiting.

        A pipeline that takes its production approval only with a release
        receipt (the managed runtime canary of a Workload pipeline) is
        not approved through the portal: the approval would end the
        release. Whether the pipeline is one is read from its
        declaration while an approval waits. The state stays ``waiting``,
        the approval and its evidence are shown as always, and for a
        caller who may decide ``can_approve`` is false with the sentence
        of REL-05, also when the declaration could not be read. A
        rejection stays what it is.

        What the caller may do is what the release approval function would
        decide on the same facts (``release.evaluate``): it is an aid for
        the page, and the function decides again on what it reads itself.
        """
        scope = self._require_scope()
        view = runs.release_approval
        if not self.settings.release_approval:
            view.detail = release_mapper.NOT_ACTIVE
            return
        cell = entry.cell
        if cell is None or not cell.pipeline_name:
            view.state = "no_pipeline"
            view.detail = release_mapper.NO_CELL if cell is None else release_mapper.NO_PIPELINE
            return
        pipeline_name = cell.pipeline_name
        try:
            facts = self._release_facts(pipeline_name)
        except Exception as exc:  # noqa: BLE001 - said as the state of the answer
            code = error_code(exc)
            logger.warning("The state of a pipeline could not be read: %s", code)
            view.state, view.error_code = "not_readable", code
            view.detail = release_mapper.NOT_READABLE.format(code=code)
            return

        if scope.holds(cell.tenant_id):
            decisions = self._release_decisions(runs, cell)
            if decisions and decisions[0].at > facts.read_at:
                # Something was decided after the pipeline was read. It is read again, once.
                try:
                    with self._reading_afresh(("release-approval", pipeline_name)):
                        facts = self._release_facts(pipeline_name)
                except Exception as exc:  # noqa: BLE001 - what was read before is still an answer
                    logger.warning("The state of a pipeline could not be read again: %s", error_code(exc))

        state = facts.state
        waiting = state.waiting
        if waiting is None:
            if state.undecidable:
                view.state, view.detail = "not_decidable", release_mapper.NOT_DECIDABLE
            elif state.pauses:
                # Paused at a manual approval the portal does not decide: said, with nothing to decide.
                view.state, view.detail = "paused_elsewhere", release_mapper.paused_elsewhere(state)
                view.paused_at, view.paused_more = release_mapper.release_pauses(state), state.pauses_more
            else:
                view.state = "none"
            return
        view.state = "waiting"
        view.attestation_required = not state.has_gate
        if facts.actions_error:
            if state.has_gate:
                runs.warnings.append(release_mapper.GATE_NOT_READ.format(code=facts.actions_error))
            runs.warnings.append(release_mapper.WAITING_NOT_READ.format(code=facts.actions_error))
        elif waiting.waiting_since is None:
            runs.warnings.append(release_mapper.WAITING_NOT_LISTED)
        if facts.declaration_error:
            runs.warnings.append(release_mapper.DECLARATION_NOT_READ.format(code=facts.declaration_error))

        # The approved proposals of every Workstream the pipeline releases: the rule about the
        # proposer reads them all. The evidence lists those of the agent's own Workstream.
        approvals = {
            workstream: self._approved_proposals(*workstream)
            for workstream in release_approval.pipeline_workstreams(self.settings.cells, pipeline_name)
        }
        own = approvals.get((cell.tenant_id, cell.agent_id)) if scope.holds(cell.tenant_id) else None
        own_read = own is not None and own.settled
        if not own_read:
            runs.warnings.append(release_mapper.PROPOSALS_NOT_READ)
        # Which account is production is said by the cells of the agent's own Workstream, which
        # the caller reads, and by no other cell that names the pipeline.
        production, nonproduction = release_approval.workstream_accounts(
            self.settings.cells, cell.tenant_id, cell.agent_id
        )
        runs.pending_approval = release_mapper.pending_approval(
            waiting, cell, release_mapper.deployed_before(facts.deployments, production, nonproduction)
        )
        runs.release_evidence = release_mapper.release_evidence(
            entry=entry,
            cell=cell,
            waiting=waiting,
            has_gate=state.has_gate,
            gate=facts.gate,
            run=next((run for run in runs.runs if run.run_id == waiting.execution_id), None),
            approved=own.events if own is not None and own_read else None,
        )
        if principal is None:
            return
        proposers: frozenset[str] | None = frozenset()
        for found in approvals.values():
            if found is None or not found.settled:
                proposers = None
                break
            proposers = proposers | found.proposers
        caller = {
            "role": principal.role,
            "principal_id": principal.subject,
            "pipeline_tenants": release_approval.pipeline_tenants(self.settings.cells, pipeline_name),
            "held_tenants": authorities.tenants_of(principal.groups, self.settings.group_tenant_map or {}),
            "holds_all_tenants": authorities.holds_all_tenants(principal.role),
            "waiting_execution_id": waiting.execution_id,
            "reviewed_execution_id": waiting.execution_id,
            "approved_proposers": proposers,
            "has_gate": state.has_gate,
            "gate": facts.gate,
            # Whether an approval is open to a caller who attests where that is asked for.
            "evidence_attested": True,
            # Not known refuses an approval, like a pipeline that is known to need a receipt.
            "needs_receipt": facts.needs_receipt,
        }
        approve = release_approval.evaluate(action="approve", **caller)
        reject = release_approval.evaluate(action="reject", **caller)
        view.can_approve, view.approve_refusal = approve.allowed, None if approve.allowed else approve.reason
        view.can_reject, view.reject_refusal = reject.allowed, None if reject.allowed else reject.reason

    def _release_facts(self, pipeline_name: str) -> _ReleaseFacts:
        """What the pipeline says about its production approval, kept for the cache's lifetime.

        Of the pipeline, whoever asked first. Three reads at most: the
        state of its stages and, when a production approval waits, the
        declaration of the pipeline and the action executions of that
        execution. The declaration says whether the pipeline takes its
        production approval only with a release receipt, and nothing else
        of it is kept. The state says which approval waits
        and holds no time for it, and at which other manual approval the
        pipeline is paused. The action executions say when it began to wait (the
        start of the approval's own), what the evaluation gate ended with
        in a pipeline that has one, and which deployment actions succeeded
        before the approval.

        A state that cannot be read raises and is not kept. Action
        executions that cannot be read do not fail the state: the approval
        is still shown, the facts say what is not known, and they are not
        kept either, so that the next request asks again. The same holds
        when the list does not hold the approval that waits, and for a
        declaration that could not be read.
        """

        def load() -> _ReleaseFacts:
            read_at = now_precise()
            client = self.clients.platform("codepipeline", self.settings.registry_region)
            state = pipeline_state.read(client, pipeline_name)
            waiting = state.waiting
            if waiting is None:
                return _ReleaseFacts(state, None, None, read_at)
            # Asked only now that a production approval waits: whether the pipeline takes it only
            # with a release receipt. A failure leaves that not known, which refuses an approval.
            said: dict[str, Any] = {"needs_receipt": None, "declaration_error": None}
            try:
                said["needs_receipt"] = pipeline_state.needs_receipt(client, pipeline_name)
            except Exception as exc:  # noqa: BLE001 - the approval is still shown, and an approval is refused
                said["declaration_error"] = error_code(exc)
                logger.warning("The declaration of a pipeline could not be read: %s", said["declaration_error"])
            try:
                listing = pipeline_state.action_runs(client, pipeline_name, waiting.execution_id)
            except Exception as exc:  # noqa: BLE001 - the approval is still shown, and an approval is refused
                code = error_code(exc)
                logger.warning("The action executions of an execution could not be read: %s", code)
                return _ReleaseFacts(state, None, code, read_at, **said)
            approval = release_approval.waiting_run(listing, waiting)
            since = release_approval.began_to_wait(approval)
            return _ReleaseFacts(
                replace(state, waiting=replace(waiting, waiting_since=since)),
                release_approval.newest_gate(listing) if state.has_gate else None,
                None,
                read_at,
                release_approval.deployments_before(listing, approval),
                **said,
            )

        def lifetime(facts: _ReleaseFacts) -> float:
            waiting = facts.state.waiting
            unread = facts.actions_error or facts.declaration_error
            gap = unread or (waiting is not None and waiting.waiting_since is None)
            return 0.0 if gap else self.settings.cache_ttl_seconds

        key = ("release-approval", pipeline_name)
        return self.cache.get_or_load(
            key, self.settings.cache_ttl_seconds, load, refresh=key in self._afresh, ttl_for=lifetime
        )

    def _release_decisions(self, runs: EvalRuns, cell: Cell) -> list[AuditEvent]:
        """Put the newest release decisions of the cell's Workstream into ``runs``, and return them. Never raises.

        Read when they are asked for, in one request, from the partition of
        the Workstream of a cell whose tenant the caller holds. Without an
        audit table, and when the read fails, nothing is listed and a
        warning says so.
        """
        table = self.settings.audit_table
        if not table:
            return []
        try:
            dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
            key = audit_reader.release_key(cell.tenant_id, cell.agent_id)
            events, truncated = audit_reader.newest(dynamodb, table, key, MAX_RELEASE_EVENTS)
        except Exception as exc:  # noqa: BLE001 - the approval that waits is still shown
            logger.warning("The release decisions of a Workstream could not be read: %s", error_code(exc))
            runs.warnings.append(f"The release decisions of this Workstream could not be read ({error_code(exc)}).")
            return []
        runs.release_decisions, runs.release_decisions_truncated = events, truncated
        return events

    def _approved_proposals(self, tenant_id: str, agent_id: str) -> audit_reader.ApprovedProposals | None:
        """The approvals of one Workstream's proposals in the window, or ``None`` when they could not be read.

        Of the Workstream, whoever asked, and kept for the cache's lifetime.
        The window is the one the release approval function applies
        (``release.PROPOSER_WINDOW_DAYS``). ``None`` without an audit table.
        """
        table = self.settings.audit_table
        if not table:
            return None

        def load() -> audit_reader.ApprovedProposals:
            dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
            since = _now() - dt.timedelta(days=release_approval.PROPOSER_WINDOW_DAYS)
            return audit_reader.read_approved_proposals(dynamodb, table, tenant_id, agent_id, since)

        try:
            return self._cached(("approved-proposals", tenant_id, agent_id), load)
        except Exception as exc:  # noqa: BLE001 - said in the answer, and an approval is refused
            logger.warning("The approved proposals of a Workstream could not be read: %s", error_code(exc))
            return None

    # --- MCP servers (Tool Gateways) ----------------------------------------

    def gateways(self) -> list[GatewayEntry]:
        return self.inventory().gateways

    def gateway(self, gateway_id: str) -> GatewayEntry:
        for entry in self.inventory().gateways:
            if entry.server.id == gateway_id:
                return entry
        raise NotFound("MCP server not found")

    def policies(self, gateway_id: str) -> CedarPolicySet:
        return self._policies(self.gateway(gateway_id))

    def _policies(self, entry: GatewayEntry) -> CedarPolicySet:
        if entry.reference:
            # A gateway of a tenant the caller does not hold: its mode and a note, before any
            # read of its cell. The policy engine is not named either.
            return mcp_mapper.policy_set(replace(entry, policy_engine_arn=None), [], [mcp_mapper.REFERENCE_NOTE])
        if entry.cell is None:
            # Known from the organization registry only: no policy is claimed, and none is denied.
            return mcp_mapper.policy_set(
                entry, [], [entry.server.detail or mcp_mapper.NOT_READ[mcp_mapper.READER_NONE]]
            )
        engine = arn_parts(entry.policy_engine_arn)
        if not engine:
            return mcp_mapper.policy_set(entry, [])
        if (engine["account"], engine["region"]) != (entry.cell.account_id, entry.cell.region):
            return mcp_mapper.policy_set(
                entry, [], ["The policy engine is outside this gateway's cell, so its policies are not shown."]
            )
        engine_id = engine["resource_id"]
        cell = entry.cell

        def load() -> list[dict[str, Any]]:
            return agentcore.list_policies(self.clients.cell(cell, "bedrock-agentcore-control"), engine_id)

        return mcp_mapper.policy_set(entry, self._cached(("policies", cell.scope, engine_id), load))

    def mcp_grants(self, gateway_id: str) -> list[Grant]:
        """The agents linked to a gateway, among the agents the caller reads."""
        if not self.gateway(gateway_id).read:
            return []  # who can call a gateway that no reader read is not known
        return graph_mapper.mcp_grants(gateway_id, self.agents())

    def promotion_check(self, gateway_id: str, days: int = promotion_mapper.DEFAULT_DAYS) -> PromotionCheck:
        """What a Tool Gateway's policy engine decided while it only logged: the check before it enforces.

        Read from the engine's decision metrics in the gateway's cell,
        through the cell reader (``cloudwatch:ListMetrics`` and
        ``GetMetricData``), for the ``days`` days that end with the running
        hour. The metrics name no caller: the check states counts, and a
        person decides (``portal_api/mappers/promotion.py``).

        Nothing is read unless the engine only logs. Nothing is read either
        for a gateway of a tenant the caller does not hold (a reference):
        its decisions are those of every caller of the gateway. A read that
        fails gives ``not_readable`` with the error code, never an error
        answer, and is not kept. Neither is a read in which the data of a
        series did not come back whole: the next request asks again.
        """
        if not promotion_mapper.MIN_DAYS <= days <= promotion_mapper.MAX_DAYS:
            raise BadRequest(f"days must be {promotion_mapper.MIN_DAYS} to {promotion_mapper.MAX_DAYS}")
        entry = self.gateway(gateway_id)
        cell, engine = entry.cell, arn_parts(entry.policy_engine_arn)
        if entry.enforcement_mode != promotion_mapper.LOG_ONLY or cell is None or not engine:
            # A gateway whose engine only logs was read by a reader and names its engine.
            return promotion_mapper.not_applicable(entry)
        if entry.reference:
            return promotion_mapper.not_shown(entry)  # before any read of its cell
        start, end = promotion_mapper.window(_now(), days)
        if (engine["account"], engine["region"]) != (cell.account_id, cell.region):
            return promotion_mapper.not_readable(entry, start, end, days, [promotion_mapper.ENGINE_OUTSIDE_CELL])
        engine_id = engine["resource_id"]

        def load() -> cloudwatch.PolicyDecisions:
            client = self.clients.cell(cell, "cloudwatch")
            # The gateway as the metrics can name it: by its id, or by its ARN.
            return cloudwatch.policy_decision_metrics(client, engine_id, (entry.server.id, entry.arn), start, end)

        def lifetime(decisions: cloudwatch.PolicyDecisions) -> float:
            return 0.0 if decisions.incomplete else self.settings.cache_ttl_seconds

        key = ("policy-decisions", cell.scope, engine_id, entry.server.id, start, end)
        try:
            decisions = self.cache.get_or_load(key, self.settings.cache_ttl_seconds, load, ttl_for=lifetime)
        except Exception as exc:  # noqa: BLE001 - the check then says that it has no result, and why
            code = error_code(exc)
            logger.warning("The decision metrics of a gateway could not be read: %s", code)
            return promotion_mapper.not_readable(entry, start, end, days, promotion_mapper.refused(code))
        return promotion_mapper.check(entry, start, end, days, decisions)

    # --- governance graph ----------------------------------------------------

    def graph(self) -> GovernanceGraph:
        inventory = self.inventory()
        graph = graph_mapper.build_graph(inventory.agents, inventory.gateways)
        graph.read_scope = self._require_scope().info()
        return graph

    def principal(self, principal_id: str) -> PrincipalDetail:
        detail = graph_mapper.owner_group_detail(principal_id, self.agents())
        if detail is None:
            raise NotFound("Principal not found")
        return detail

    # --- guardrails ----------------------------------------------------------

    def _guardrail_summaries(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            client = self.clients.platform("bedrock", self.settings.registry_region)
            return guardrails.list_tagged(client, self.settings.guardrail_tag_key, self.settings.guardrail_tag_value)

        return self._cached("guardrails", load)

    def guardrails(self, status: str | None = None) -> list[GuardrailTemplate]:
        templates = [guardrail_mapper.from_summary(s) for s in self._guardrail_summaries()]
        if status:
            templates = [t for t in templates if t.status == status]
        return sorted(templates, key=lambda t: t.name.lower())

    def guardrail(self, guardrail_id: str) -> GuardrailTemplate:
        if not any(s["id"] == guardrail_id for s in self._guardrail_summaries()):
            raise NotFound("Guardrail not found")

        def load() -> dict[str, Any]:
            return guardrails.get(self.clients.platform("bedrock", self.settings.registry_region), guardrail_id)

        return guardrail_mapper.from_detail(self._cached(("guardrail", guardrail_id), load))

    # --- fleet health --------------------------------------------------------

    def fleet_health(self) -> FleetHealth:
        """The health of the cells of the tenants the caller reads, with totals of those cells."""
        scope = self._require_scope()
        fleet = self._fleet_health()
        if scope.all_tenants:
            return fleet.model_copy(update={"read_scope": scope.info()})
        visible = health_mapper.fleet(fleet.checked_at, [cell for cell in fleet.cells if scope.holds(cell.tenant_id)])
        visible.read_scope = scope.info()
        return visible

    def _fleet_health(self) -> FleetHealth:
        """The cached health of every configured cell. Only ``fleet_health()`` and the risk assessment read it."""
        return self._cached("fleet-health", self._load_fleet_health)

    def fleet_health_with_agents(self) -> FleetHealth:
        """Fleet health with each cell's ``agent_ref`` filled in when the inventory can be read.

        Best effort: health is still returned if the registry or a cell cannot be read.
        """
        fleet = self.fleet_health()
        try:
            agents = self.agents()
        except Exception as exc:  # noqa: BLE001 - enrichment only
            logger.warning("Agents could not be read for fleet health links: %s", error_code(exc))
            return fleet
        return self._health_with_links(fleet, agents)

    @staticmethod
    def _health_with_links(fleet: FleetHealth, agents: list[AgentEntry]) -> FleetHealth:
        fleet = fleet.model_copy(deep=True)
        refs = {entry.cell.key: entry.agent.id for entry in reversed(agents) if entry.cell is not None}
        for cell in fleet.cells:
            cell.agent_ref = refs.get(f"{cell.tenant_id}/{cell.agent_id}/{cell.environment}")
        return fleet

    def _load_fleet_health(self) -> FleetHealth:
        now = dt.datetime.now(dt.UTC)
        since = now - dt.timedelta(hours=24)

        def check(cell: Cell) -> Any:
            client = self.clients.cell(cell, "cloudwatch")
            alarms = cloudwatch.describe_alarms(client, cell.effective_alarm_prefix)
            states = [str(alarm.get("StateValue")) for alarm in alarms]
            entered = False
            if health_mapper.ALARM not in states:
                # Only an alarm whose state changed inside the window can have been in ALARM in it.
                recent = [
                    alarm
                    for alarm in alarms
                    if (changed := alarm.get("StateTransitionedTimestamp") or alarm.get("StateUpdatedTimestamp"))
                    and changed >= since
                ]
                for alarm in recent[:MAX_HISTORY_CHECKS_PER_CELL]:
                    if cloudwatch.entered_alarm_since(client, alarm["AlarmName"], since, now):
                        entered = True
                        break
            return health_mapper.cell_health(cell, states, entered)

        cells = list(self.settings.cells)
        results = []
        for cell, result in zip(cells, pmap(check, cells), strict=True):
            if isinstance(result, BaseException):
                code = error_code(result)
                logger.warning("Cell %s could not be checked: %s", cell.key, code)
                results.append(health_mapper.unreachable(cell, f"Cell could not be read ({code})."))
            else:
                results.append(result)
        return health_mapper.fleet(now_iso(), results)

    # --- posture sources and shared accounts of the fleet ----------------------

    def fleet_posture(self) -> FleetPosture:
        """For each account and Region of the cells the caller reads: which security services could be read there.

        A row is of an account and Region, and is listed for a caller who
        holds a tenant whose cell runs there. Four states are of the
        account. Amazon Inspector is read image by image, so its state is
        what it is for the agents the caller reads there
        (``posture.account_states``). ``granted`` says what the portal's
        configuration declares, not that the cell's reader holds the
        reads: a source that could not be read says why in
        ``source_details``. Two counts of findings: those that
        name the role of an agent the caller reads there, and those that
        name no agent's role at all. A finding about the role of an agent
        the caller does not read is in neither. The second count is null
        for a caller who reads by tenant: which findings name no agent's
        role changes when a Runtime of another tenant of the account
        appears or goes, and no number of a row may change with what the
        caller does not read.
        """
        return self._posture_from_inventory(self.inventory())

    def _posture_from_inventory(self, inventory: Inventory) -> FleetPosture:
        scope = self._require_scope()
        places: dict[tuple[str, str], list[Cell]] = {}
        for cell in self.settings.cells:
            places.setdefault((cell.account_id, cell.region), []).append(cell)
        rows = []
        for (account_id, region), cells in sorted(places.items()):
            cells = [cell for cell in cells if scope.holds(cell.tenant_id)]
            if not cells:
                continue
            snapshots = [inventory.posture[cell.scope] for cell in cells if cell.scope in inventory.posture]
            snapshot = next((s for s in snapshots if s.granted), snapshots[0] if snapshots else None)
            if snapshot is None:
                snapshot = posture.NOT_GRANTED_SNAPSHOT
            runtimes = self._runtimes_in(inventory, account_id, region)
            read = snapshot.guardduty
            counted = self._unattributed(read, runtimes, account_id)
            attributed = others = None
            if counted is not None:
                attributed = counted[0]
                others = counted[1] if self._account_counts_shown() else None
            elif read.state == posture.ENABLED:
                # What was read is still what was read; what the account holds besides is not known.
                names = {posture.role_name(runtime.role_arn, account_id) for runtime in runtimes}
                attributed = self._distinct(finding for name in names for finding in read.of(name))
            rows.append(
                FleetPostureAccount(
                    account_alias=next((cell.account_alias for cell in cells if cell.account_alias), None),
                    account_id=account_id,
                    region=region,
                    granted=snapshot.granted,
                    sources=posture.account_states(snapshot, runtimes),
                    source_details=posture.account_details(snapshot),
                    ai_protection=read.features.get(posture.AI_PROTECTION) if read.state == posture.ENABLED else None,
                    findings_attributed=attributed,
                    findings_not_attributed=others,
                )
            )
        return FleetPosture(generated_at=now_iso(), accounts=rows, read_scope=scope.info())

    def shared_accounts(self) -> list[SharedAccount]:
        """The accounts that cells of several tenants share, and whether the tenant-tag guard was found on each.

        An account is shared, for a caller, when cells of more than one
        tenant the caller reads run there, and those are the tenants that
        are listed. That another tenant runs in the same account is a fact
        about that tenant: a caller who holds one tenant of an account is
        not told that others are there, here or anywhere else. The state of
        the guard is reported and changes no authority
        (``portal_api/tenant_guard.py``). Nothing is asked of AWS
        Organizations for a caller who is shown no account.
        """
        return [
            SharedAccount(
                account_id=place.account_id,
                account_alias=place.account_alias,
                region=place.region,
                tenants=list(place.tenants),
                tenant_tag_guard=TenantTagGuard(**dataclasses.asdict(self._tenant_guard(place))),
            )
            for place in self._shared_places()
        ]

    def _shared_places(self) -> list[tenant_guard.SharedPlace]:
        """The accounts and Regions that several tenants share, as this view's scope reads them.

        The cells of the tenants the scope holds, and of no other, say what
        is shared: for a caller who reads the fleet that is every cell.
        """
        scope = self._require_scope()
        return tenant_guard.shared_accounts(cell for cell in self.settings.cells if scope.holds(cell.tenant_id))

    def _shared_place(self, arn: str | None) -> tenant_guard.SharedPlace | None:
        """The shared account and Region a resource runs in, as this view's scope reads it. Else ``None``.

        ``None`` when the cells of one tenant alone run there, among the
        tenants the scope holds: see ``shared_accounts``.
        """
        parts = arn_parts(arn)
        if not parts:
            return None
        where = (parts["account"], parts["region"])
        return next((place for place in self._shared_places() if (place.account_id, place.region) == where), None)

    def _tenant_guard(self, place: tenant_guard.SharedPlace) -> tenant_guard.Status:
        """Whether the tenant-tag guard is on a shared account, kept for ``GUARD_TTL_SECONDS``. Never raises.

        Read from AWS Organizations with the function's own role. The guard
        is of the account, whatever the Region, and it counts in the form
        that matches resources of the account's partition. An answer that
        it could not be checked is kept for ``GUARD_RETRY_SECONDS`` only.
        """

        def load() -> tenant_guard.Status:
            checked_at = now_iso()
            try:
                region = organizations.endpoint_region(place.partition, self.settings.registry_region)
                client = self.clients.platform("organizations", region)
            except Exception as exc:  # noqa: BLE001 - said as not checked
                logger.warning("No AWS Organizations client could be made: %s", error_code(exc))
                return tenant_guard.unknown(checked_at, organizations.NOT_READ.format(code=error_code(exc)))
            return organizations.guard_status(client, place.account_id, checked_at, place.partition)

        def lifetime(status: tenant_guard.Status) -> float:
            return GUARD_RETRY_SECONDS if status.state == tenant_guard.UNKNOWN else GUARD_TTL_SECONDS

        ttl = GUARD_TTL_SECONDS if self.settings.cache_ttl_seconds > 0 else 0
        key = ("tenant-guard", place.account_id, place.partition)
        return self.cache.get_or_load(key, ttl, load, ttl_for=lifetime)

    # --- registrations -------------------------------------------------------

    def registrations(self, status: str | None = None, tenant_id: str | None = None) -> list[Registration]:
        """Agent governance records, read fresh so the list reflects an action that just completed.

        A record is listed for a caller who holds the tenant its document names.
        """
        scope = self._require_scope()
        result = []
        for record in self._registry_records(self.settings.effective_agent_registry_id):
            document = registration_helpers.agent_document(record)
            if document is None:
                continue
            item = registration_helpers.to_registration(record, document)
            if not scope.holds(item.tenant_id):
                continue
            if status and item.status != status:
                continue
            if tenant_id and item.tenant_id != tenant_id:
                continue
            result.append(item)
        return sorted(result, key=lambda r: (r.updated_at or "", r.name), reverse=True)

    def registration(self, record_id: str, caller_subject: str) -> RegistrationDetail:
        """One agent governance record, with who created, submitted and decided it.

        A record of a tenant the caller does not hold is answered like one that does not exist.
        """
        scope = self._require_scope()
        try:
            record = self._registry_client().get_registry_record(
                registryId=self.settings.effective_agent_registry_id, recordId=record_id
            )
        except ClientError as exc:
            if error_code(exc) == "ResourceNotFoundException":
                raise NotFound("Registration not found") from exc
            raise
        document = registration_helpers.agent_document(record)
        if document is None:
            raise NotFound("Registration not found")
        tenant = document.get("tenantId")
        if not scope.holds(tenant if isinstance(tenant, str) else None):
            raise NotFound("Registration not found")  # before anything of its history is read
        detail = RegistrationDetail(**registration_helpers.to_registration(record, document).model_dump())
        registration_review_by = registry_mapper.agent_governance(record).review_by
        detail.effective_review_by = registration_review_by
        if not self.settings.audit_table:
            return detail
        dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
        # The newest part of the record's history, bounded: who submitted, decided and reviewed it
        # last are among its newest events.
        key = audit_reader.record_key(record_id)
        trail = audit_reader.read_back(dynamodb, self.settings.audit_table, key)
        items, events = trail.items, trail.events
        # Read from the record's own events, so an attestation shows here as soon as it is made.
        reviewed = audit_reader.last_review(events)
        if reviewed is not None:
            detail.last_reviewed_at, detail.last_reviewed_by = reviewed.at, reviewed.reviewed_by_label
            detail.effective_review_by = reviews.effective(registration_review_by, reviewed).review_by
        approved = audit_reader.last_approved_document(items)
        if approved:
            detail.previous_approved = registration_helpers.snake_document(approved)
        done = [e for e in events if e.phase == "result" and e.outcome == "allowed"]  # newest first
        oldest = done
        if not trail.ended:
            # The creation is the oldest event of a record. In a history longer than was read it
            # is looked up from the other end.
            first = audit_reader.read_back(
                dynamodb, self.settings.audit_table, key, max_events=5, page_size=5, oldest_first=True
            )
            oldest = [e for e in reversed(first.events) if e.phase == "result" and e.outcome == "allowed"]
        created = next((e for e in reversed(oldest) if e.action == "create"), None)
        if created:
            detail.created_by, detail.created_by_label = created.actor_subject, created.actor_label
        if detail.status in ("PENDING_APPROVAL", "APPROVED", "REJECTED"):
            submitted = audit_reader.submitter(events)
            if submitted:
                detail.submitted_by, detail.submitted_by_label = submitted.actor_subject, submitted.actor_label
                detail.submitted_at = submitted.at
                detail.submitted_by_me = submitted.actor_subject == caller_subject
        if detail.status in ("APPROVED", "REJECTED"):
            decided = next((e for e in done if e.action in ("approve", "reject")), None)
            if decided:
                detail.decision, detail.decided_by_label = decided.action, decided.actor_label
                detail.decided_at, detail.decision_reason = decided.at, decided.reason
        return detail

    def registration_history(self, record_id: str) -> RegistrationHistory:
        """The audit trail of one record, newest first. Works for a deleted record too.

        The record may be gone, so the tenant is taken from the events that
        were read: the history is shown when at least one of them names a
        tenant and the caller holds every tenant they name. Otherwise the
        answer is the one a record with no history gets.
        """
        scope = self._require_scope()
        table = self.settings.audit_table
        if not table:
            raise ConfigError("PORTAL_AUDIT_TABLE is not set")
        events, truncated = self._record_events(table, record_id)
        if not events:
            raise NotFound("No history for this registration")
        if not scope.holds_all(event.tenant_id for event in events if event.tenant_id):
            raise NotFound("No history for this registration")
        return RegistrationHistory(record_id=record_id, events=events, events_truncated=truncated)

    def _record_events(self, table: str, record_id: str) -> tuple[list[AuditEvent], bool]:
        """The newest audit events of one record, newest first, and whether older ones were left out.

        At most ``audit.MAX_VIEW_EVENTS`` are returned, from at most that many
        read of the record's own history and of the history filed under its
        name: the newest of the two together are among the newest of each.
        """
        limit = audit_reader.MAX_VIEW_EVENTS
        dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
        events, truncated = audit_reader.newest(dynamodb, table, audit_reader.record_key(record_id), limit)
        # Decisions taken before the record had an id (its creation) are filed under its name.
        names = {event.record_name for event in events if event.record_name}
        # A record's name is built from its tenant, agent and environment, and two tenants can
        # arrive at the same name (``ws1`` with ``alpha-agent``, ``ws1-alpha`` with ``agent``). What
        # is filed under the name is therefore taken only when it carries a tenant the record's
        # own events carry: another tenant's create under that name is not part of this record.
        own = {event.tenant_id for event in events if event.tenant_id}
        for name in sorted(names):
            named, cut = audit_reader.newest(dynamodb, table, audit_reader.name_key(name), limit)
            # Older events under the name may be this record's own, whoever wrote the newer ones.
            truncated = truncated or cut
            events.extend(e for e in named if e.record_id in (None, record_id) and e.tenant_id in own)
        events.sort(key=lambda e: (e.at, e.event_id), reverse=True)
        return events[:limit], truncated or len(events) > limit

    # --- change proposals ----------------------------------------------------

    def _proposals_table(self) -> str:
        """The audit table the proposals are read from, where the deployment takes proposals.

        Without the opt-in nothing is read, and the answer says that
        proposals are not switched on: 404 with that sentence, for every
        caller alike.
        """
        if not self.settings.change_proposals:
            raise NotFound(proposal_mapper.NOT_ACTIVE)
        if not self.settings.audit_table:
            raise ConfigError("PORTAL_AUDIT_TABLE is not set")
        return self.settings.audit_table

    def proposals(
        self,
        caller_subject: str,
        tenant_id: str | None = None,
        agent_id: str | None = None,
        status: str | None = None,
    ) -> tuple[list[Proposal], bool]:
        """The change proposals of the Workstreams whose tenant the caller reads, newest first, and whether it was cut.

        A proposal belongs to its Workstream, and a Workstream to the tenant
        the cells' configuration gives it. Only the partitions of such
        Workstreams are read, so what a caller is sent does not depend on
        what any other tenant proposed. Of each Workstream the newest
        ``proposals.LIST_LIMIT`` proposals are listed, and every older one
        that still waits for a decision; any other is still read by its id.
        Read when it is asked for, never from the cache: a person who has
        just proposed or decided is shown what is on record. The filters
        narrow the list and never widen it.

        A row holds neither the proposal's checks nor its descriptor
        (``proposal_mapper.row``), and the answer holds at most
        ``proposals.LIST_TOTAL`` rows, so its size has a bound however many
        Workstreams the caller reads. When there are more, the proposals
        that wait are kept and the oldest settled ones are left out. The
        second value is true when that happened, or when a Workstream holds
        more proposals than are read to find the ones that wait: the route
        says so in a header, and a filter gets a caller under either.
        """
        scope = self._require_scope()
        table = self._proposals_table()
        dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
        wanted = [
            workstream
            for workstream in proposal_rules.workstreams(self.settings.cells)
            if scope.holds(workstream.tenant_id)
            and tenant_id in (None, workstream.tenant_id)
            and agent_id in (None, workstream.agent_id)
        ]

        def read(workstream: proposal_rules.Workstream) -> tuple[list[proposal_rules.State], bool]:
            return proposal_store.list_shown(dynamodb, table, workstream.tenant_id, workstream.agent_id)

        found: list[proposal_rules.State] = []
        truncated = False
        for result in pmap(read, wanted):
            if isinstance(result, BaseException):
                # A list that left a Workstream out would read as one with no proposals there.
                raise result
            states, beyond = result
            truncated = truncated or beyond
            found.extend(state for state in states if status in (None, state.status))

        def newest_first(states: list[proposal_rules.State]) -> list[proposal_rules.State]:
            return sorted(states, key=lambda state: (state.made.proposed_at, state.made.proposal_id), reverse=True)

        found = newest_first(found)
        if len(found) > proposal_rules.LIST_TOTAL:
            # The ones that wait are what a person has to act on: they are kept before any settled one.
            waiting = [state for state in found if state.status == proposal_rules.PROPOSED]
            settled = [state for state in found if state.status != proposal_rules.PROPOSED]
            kept = waiting[: proposal_rules.LIST_TOTAL]
            found = newest_first([*kept, *settled[: proposal_rules.LIST_TOTAL - len(kept)]])
            truncated = True
        return [proposal_mapper.row(state, caller_subject) for state in found], truncated

    def proposal(self, proposal_id: str, caller_subject: str) -> Proposal:
        """One change proposal with its history, for a caller who reads the tenant of its Workstream.

        A proposal's id names its Workstream. One of a Workstream that is
        not configured, or of a tenant the caller does not read, is answered
        like one that does not exist, and before anything is read. The
        status is read from the proposal's own items by their keys, and the
        history back to the moment the proposal was made.
        """
        dynamodb, table, state = self._proposal_state(proposal_id)
        events, truncated = proposal_store.read_events(dynamodb, table, state.made)
        return proposal_mapper.proposal(state, caller_subject, events, truncated)

    def proposal_descriptor(self, proposal_id: str) -> tuple[str, str]:
        """The change descriptor of an approved proposal as a file: its name, and its content.

        For a caller who reads the tenant of the proposal's Workstream, as
        the proposal itself is. The content is the stored document, as
        indented JSON: the same file for every reader, and the one the
        approval handed out. A proposal that is not approved has no
        descriptor, and the answer says so. Four reads by key; the
        proposal's history is not read.
        """
        _, _, state = self._proposal_state(proposal_id)
        descriptor = state.descriptor
        ref = proposal_rules.parse_proposal_id(state.made.proposal_id)
        if descriptor is None or ref is None:
            raise NotFound(proposal_mapper.NO_DESCRIPTOR)
        # The name is made from the serial of the id, which has one form: nothing stored reaches a header.
        return proposal_rules.descriptor_file_name(ref.serial), proposal_rules.descriptor_file(descriptor)

    def _proposal_state(self, proposal_id: str) -> tuple[Any, str, proposal_rules.State]:
        """One proposal as its four items say, for a caller who reads the tenant of its Workstream.

        Returns the table's client and name beside it. Anything else is
        answered like a proposal that does not exist: an id that names no
        proposal, a Workstream that is not configured, and a tenant the
        caller does not read, which is refused before anything is read.
        """
        scope = self._require_scope()
        table = self._proposals_table()
        ref = proposal_rules.parse_proposal_id(proposal_id)
        workstream = proposal_rules.workstream_named(self.settings.cells, ref.tenant_id, ref.agent_id) if ref else None
        if ref is None or workstream is None or not scope.holds(workstream.tenant_id):
            raise NotFound(proposal_mapper.NOT_FOUND)
        dynamodb = self.clients.platform("dynamodb", self.settings.registry_region)
        state = proposal_store.read_state(dynamodb, table, workstream.tenant_id, workstream.agent_id, ref.serial)
        if state is None:
            raise NotFound(proposal_mapper.NOT_FOUND)
        return dynamodb, table, state

    # --- fleet summary and export --------------------------------------------

    def _bounded_dashboard_inventory(self) -> tuple[Inventory, frozenset[str]]:
        try:
            self._dashboard_lookup = self._registry_lookup()
            if self._dashboard_lookup is not None:
                self._dashboard_lookup.remaining_reads = 8
            snapshot = self._dashboard_inventory()
            deadline.check()
            return snapshot
        finally:
            self._dashboard_lookup = None

    def fleet_agent_contexts(self, after: str, seconds: float) -> agent_contexts.AgentContextsPage:
        scope = self._require_scope()
        with deadline.dashboard_budget(seconds):
            inventory, _ = self._bounded_dashboard_inventory()
            if inventory.incomplete_registry:
                raise registry_cache.CacheWarming
            page = agent_contexts.page_for((entry.agent for entry in inventory.agents), after, scope.info())
            deadline.check()
            return page

    def fleet_agents_page(
        self, filters: FleetAgentFilters, tenants: frozenset[str] | None, seconds: float
    ) -> FleetAgentsPage:
        """Small searchable detail links for an inventory that cannot travel in a single response."""
        scope = self._require_scope()
        with deadline.dashboard_budget(seconds):
            inventory, _ = self._bounded_dashboard_inventory()
            if inventory.incomplete_registry:
                raise registry_cache.CacheWarming
            term = filters.q.strip().casefold()
            # Bound page construction, keep stable order if a cursor's agent is deleted and
            # evaluate the search only over the same tenant-filtered inventory as the dashboard.
            matches = (
                entry.agent
                for entry in inventory.agents
                if entry.agent.id > filters.after
                and (tenants is None or entry.agent.tenant_id in tenants)
                and (term in entry.agent.name.casefold() or term in entry.agent.id.casefold())
                and filters.matches(entry.agent)
            )
            rows = heapq.nsmallest(26, matches, key=lambda agent: agent.id)
            deadline.check()
            return FleetAgentsPage(
                items=[
                    FleetAgentLink(id=a.id, name=a.name if len(a.name) <= 256 else a.name[:255] + "…")
                    for a in rows[:25]
                ],
                next_after=rows[24].id if len(rows) > 25 else None,
                read_scope=scope.info(),
            )

    def fleet_dashboard(
        self, own_account_id: str | None, seconds: float = deadline.DASHBOARD_SECONDS
    ) -> FleetDashboard:
        """Build the initial Fleet page from one caller-scoped inventory, even with caching disabled."""
        self._require_scope()
        result = FleetDashboard()
        with deadline.dashboard_budget(seconds):
            try:
                self._dashboard_sections(result, own_account_id)
            except deadline.ReadDeadlineExceeded:
                # Preserve only sections that finished before the request ran out of time.
                for section in ("health", "agents", "summary", "posture", "observed"):
                    if getattr(result, section) is None:
                        result.errors[section] = "Fleet data took too long to read. Retry the page."
        return result

    def _dashboard_sections(self, result: FleetDashboard, own_account_id: str | None) -> None:
        deadline.check()
        try:
            health = self.fleet_health()
            deadline.check()
            result.health = health
        except (ClientError, BotoCoreError) as exc:
            logger.warning("Dashboard cell health could not be read: %s", error_code(exc))
            result.errors["health"] = "Cell health could not be read."
        unavailable = "The registry inventory could not be read in full."
        try:
            snapshot = self._bounded_dashboard_inventory()
        except registry_cache.CacheWarming:
            snapshot = None
            unavailable = "The registry inventory is warming. Retry after the next cache refresh."
        except (ClientError, BotoCoreError) as exc:
            logger.warning("Dashboard inventory could not be read: %s", error_code(exc))
            snapshot = None
        if snapshot is None or snapshot[0].incomplete_registry:
            # Health is independent. Everything else needs a trustworthy inventory, including
            # Omni's exclusion of telemetry for agents outside the caller's scope.
            for section in ("agents", "summary", "posture", "observed"):
                result.errors[section] = unavailable
            return

        inventory, _ = snapshot
        result.agents = [entry.agent for entry in inventory.agents]
        result.summary = self._summary_from_inventory(inventory)
        result.posture = self._posture_from_inventory(inventory)
        if result.health is not None:
            result.health = self._health_with_links(result.health, inventory.agents)
        observed = self._observed_services(None, own_account_id, 24, snapshot)
        deadline.check()
        result.observed = observed

    def fleet_summary(self) -> FleetSummary:
        """Counts of what the caller reads. Nothing here counts, or hints at, what the scope leaves out."""
        return self._summary_from_inventory(self.inventory())

    def _summary_from_inventory(self, inventory: Inventory) -> FleetSummary:
        scope = self._require_scope()
        # A reference is a gateway of another tenant: it is shown, and it is not one of the caller's.
        gateways = [gateway for gateway in inventory.gateways if not gateway.reference]
        summary = FleetSummary(
            generated_at=now_iso(),
            agents_total=len(inventory.agents),
            by_inventory_state=dict.fromkeys(
                (agent_mapper.REGISTERED_AND_DETECTED, agent_mapper.REGISTERED_ONLY, agent_mapper.DETECTED_ONLY), 0
            ),
            by_risk_level=dict.fromkeys(risk.SEVERITIES, 0),
            flags=dict.fromkeys(FLAG_NAMES, 0),
            flags_unknown=dict.fromkeys(FLAG_NAMES, 0),
            gateways_total=len(gateways),
            # "unknown": gateways that no reader read. They are not counted as having no policy engine.
            gateways_by_policy_mode=dict.fromkeys(("enforce", "log_only", "none", mcp_mapper.UNKNOWN_MODE), 0),
            organization_registry=inventory.discovery,
            review_attestations=inventory.review_attestations,
            unreachable_cells=len(inventory.unreachable),
            inactive_days=self.settings.inactive_days,
            read_scope=scope.info(),
        )
        for entry in inventory.agents:
            agent = entry.agent
            summary.by_inventory_state[agent.inventory_state] = (
                summary.by_inventory_state.get(agent.inventory_state, 0) + 1
            )
            summary.by_lifecycle[agent.lifecycle_state] = summary.by_lifecycle.get(agent.lifecycle_state, 0) + 1
            summary.by_risk_level[agent.risk.level] = summary.by_risk_level.get(agent.risk.level, 0) + 1
            if agent.obligations_closed:
                continue  # its flags do not apply: neither set nor unknown
            for name in FLAG_NAMES:
                value = getattr(agent.flags, name)
                if value is True:
                    summary.flags[name] += 1
                elif value is None:
                    summary.flags_unknown[name] += 1
        for gateway in gateways:
            mode = gateway.enforcement_mode
            summary.gateways_by_policy_mode[mode] = summary.gateways_by_policy_mode.get(mode, 0) + 1
        seen: set[str] = set()
        for cell in self.settings.cells:
            if not scope.holds(cell.tenant_id):
                continue
            if cell.omni_domain_url and cell.omni_domain_url not in seen:
                seen.add(cell.omni_domain_url)
                summary.omni_domains.append(
                    OmniDomain(
                        account_alias=cell.account_alias or f"account-{cell.account_id[-4:]}",
                        region=cell.omni_region,
                        url=cell.omni_domain_url,
                    )
                )
        summary.omni_url = summary.omni_domains[0].url if len(summary.omni_domains) == 1 else None
        urgent = [e.agent for e in inventory.agents if e.agent.risk.level in ("critical", "high")]
        urgent.sort(key=lambda a: (-risk.SEVERITIES.index(a.risk.level), -len(a.risk.reasons), a.name.lower(), a.id))
        summary.needs_attention = [
            AgentAttention(
                agent_id=agent.id,
                name=agent.name,
                risk_level=agent.risk.level,
                flags=[name for name in FLAG_NAMES if getattr(agent.flags, name) is True],
                reasons=[reason.model_dump() for reason in agent.risk.reasons],
            )
            for agent in urgent[:20]
        ]
        summary.warnings.extend(self._coverage_warnings(inventory))
        summary.warnings.extend(self._review_warnings(inventory))
        return summary

    @staticmethod
    def _coverage_warnings(inventory: Inventory) -> list[str]:
        """What to say when a source of the inventory was not read, so agents can be missing from it."""
        warnings = []
        if inventory.incomplete_registry:
            warnings.append("Some registry records could not be read. Inventory data may be incomplete.")
        if inventory.unreachable:
            warnings.append(f"{len(inventory.unreachable)} cell account(s) could not be read.")
        if inventory.withheld:
            warnings.append(AGENTS_WITHHELD.format(count=len(inventory.withheld)))
        if inventory.discovery not in ("ok", "disabled"):
            warnings.append(f"The organization registry could not be read ({inventory.discovery}).")
        return warnings

    @staticmethod
    def _review_warnings(inventory: Inventory) -> list[str]:
        """What to say when the review attestations could not be read, or not all of them."""
        warnings = []
        if inventory.review_attestations not in ("ok", "disabled"):
            warnings.append(
                f"Review attestations could not be read ({inventory.review_attestations}), "
                "so every review date shown is the registration's own."
            )
        if inventory.attestations_truncated:
            warnings.append(
                "Not every review attestation was read. For an agent whose latest attestation was "
                "left out, the review date shown is an earlier one or the registration's own."
            )
        return warnings

    # --- CloudWatch Omni hand-off ------------------------------------------------

    def observed_services(self, cell_key: str | None, own_account_id: str | None, hours: int) -> ObservedServices:
        """Agents the Omni Context Graph observes in telemetry, for the cells in the portal's own account.

        The graph is read with the function's own role (a same-account SigV4
        call needs only the IAM action, no Omni access grant). An Omni domain
        sees its own Region, so what it reports can be an agent that is
        neither registered nor detected: ``inventory_state`` is then
        ``observed_only``. Cells in other accounts are skipped with a warning.

        A caller who reads by tenant is answered for the cells of the tenants
        held (another tenant's cell is "Cell not found"), and is shown a node
        when it is an agent the caller reads, or when it is no agent of the
        fleet inventory and its Runtime runs in a place that hosts exactly
        one tenant, which the caller holds. A node of an agent the caller
        does not read, and a node with no Runtime ARN, are shown to fleet
        readers only.
        """
        return self._observed_services(cell_key, own_account_id, hours)

    def _observed_services(
        self,
        cell_key: str | None,
        own_account_id: str | None,
        hours: int,
        snapshot: tuple[Inventory, frozenset[str]] | None = None,
    ) -> ObservedServices:
        scope = self._require_scope()
        end = dt.datetime.now(dt.UTC)
        start = end - dt.timedelta(hours=hours)
        result = ObservedServices(checked_at=now_iso(), window_hours=hours, read_scope=scope.info())
        cells = [c for c in self.settings.cells if scope.holds(c.tenant_id)]
        if cell_key:
            cells = [c for c in cells if c.key == cell_key or c.key.rsplit("/", 1)[0] == cell_key]
            if not cells:
                raise NotFound("Cell not found")
        if snapshot is None:
            inventory = self.inventory()
            fleet_arns = (
                frozenset()
                if scope.all_tenants
                else frozenset(e.runtime_arn for e in self._fleet_inventory().agents if e.runtime_arn)
            )
        else:
            inventory, fleet_arns = snapshot
        known = {
            entry.runtime_arn: omni_mapper.KnownAgent(
                agent_id=entry.agent.id,
                registered=entry.agent.registration == "registered",
                detected=entry.runtime is not None,
                inventory_state=entry.agent.inventory_state,
            )
            for entry in inventory.agents
            if entry.runtime_arn
        }

        def shown(service: ObservedService) -> bool:
            if scope.all_tenants or service.matched_agent_id is not None:
                return True
            if not service.runtime_arn or service.runtime_arn in fleet_arns:
                return False
            place = read_scope.hosted(self.settings.cells, service.runtime_arn)
            return len(place) == 1 and scope.holds(next(iter(place)))

        by_account: dict[str, list[Cell]] = {}
        for cell in cells:
            by_account.setdefault(cell.account_id, []).append(cell)
        for account_id, account_cells in by_account.items():
            alias = next((c.account_alias for c in account_cells if c.account_alias), f"account-{account_id[-4:]}")
            if own_account_id is None or account_id != own_account_id:
                result.warnings.append(f"{alias}: skipped, Omni is read only in the portal's own account.")
                continue
            regions = list(dict.fromkeys(c.omni_region for c in account_cells if c.omni_region))
            if not regions:
                result.warnings.append(f"{alias}: no Omni Region is configured for this account's cells.")
                continue
            for region in regions:
                url = next(
                    (c.omni_domain_url for c in account_cells if c.omni_region == region and c.omni_domain_url), None
                )
                domain = OmniDomain(account_alias=alias, region=region, url=url)
                try:
                    client = self.clients.platform("cloudwatchomni", region)
                    found, truncated = omni.agent_nodes(client, account_id, start, end)
                except Exception as exc:  # noqa: BLE001 - reported per account, never fatal
                    logger.warning("Omni Context Graph could not be read: %s", error_code(exc))
                    result.warnings.append(
                        f"{alias}: the Omni Context Graph in {region} could not be read ({error_code(exc)})."
                    )
                    continue
                result.domains.append(domain)
                result.omni_url = result.omni_url or url
                result.services.extend(s for s in omni_mapper.observed_services(found, known, domain) if shown(s))
                if truncated:
                    result.warnings.append(f"{alias}: only the first {omni.MAX_NODES} agents in {region} are listed.")
        result.services.sort(key=lambda s: (s.last_observed_at or "", s.name), reverse=True)
        return result

    def export_rows(self) -> list[dict[str, Any]]:
        """One row per agent, for the inventory export. No raw account id outside an ARN."""
        rows = []
        for entry in self.agents():
            agent, governance = entry.agent, entry.agent.governance
            declared = golden_paths.declared(governance.golden_path if governance else None)
            cell = entry.cell or entry.access_cell
            if cell is not None and cell.account_alias:
                alias = cell.account_alias
            else:
                alias = f"account-{agent.account_id[-4:]}" if agent.account_id else ""
            rows.append(
                {
                    "agent_id": agent.id,
                    "name": agent.name,
                    "record_name": agent.record_name,
                    "tenant_id": agent.tenant_id,
                    "environment": agent.environment,
                    "owner_group": governance.owner_group if governance else None,
                    "sponsor": governance.sponsor if governance else None,
                    "contact": governance.contact if governance else None,
                    "risk_class": governance.risk_class if governance else None,
                    "data_classification": governance.data_classification if governance else None,
                    "inventory_state": agent.inventory_state,
                    "detection_sources": list(agent.detection_sources),
                    "lifecycle_state": agent.lifecycle_state,
                    **{name: getattr(agent.flags, name) for name in FLAG_NAMES},
                    "risk_level": agent.risk.level,
                    "risk_reasons": [reason.code for reason in agent.risk.reasons],
                    "runtime_arn": agent.agent_arn,
                    "account_alias": alias,
                    "region": agent.region,
                    "updated_at": agent.updated_at,
                    "review_by": agent.review_by,
                    "last_reviewed_at": agent.last_reviewed_at,
                    "golden_path_name": declared[0] if declared else None,
                    "golden_path_version": declared[1] if declared else None,
                    "golden_path_support": agent.golden_path_support,
                }
            )
        return rows

    # --- evidence document ---------------------------------------------------

    def evidence(self, agent_id: str, principal: Principal) -> AgentEvidence:
        """One document about one agent, for an auditor. Read-only, and it never fails on a missing part.

        The agent, registration, reviews and risk come from the inventory as it
        was assessed. The audit events, the containment state, the gateways'
        policies, the latest pipeline execution, the security posture and
        the data access are read for the document.
        Whatever cannot be read is left empty and named in ``limitations``.
        A Tool Gateway of a tenant the caller does not hold contributes its
        policy mode and a limitation, never its policies or their hashes.
        """
        # One inventory for the whole document, so its sections describe the same moment.
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        limitations: list[str] = []
        table = self.settings.audit_table

        decisions: list[AuditEvent] = []
        decisions_truncated = False
        if not table:
            limitations.append(
                "No audit table is configured for the read API, so decisions, review attestations "
                "and containment events are not available."
            )
        elif entry.record is not None:
            try:
                decisions, decisions_truncated = self._record_events(table, entry.agent.id)
            except Exception as exc:  # noqa: BLE001 - named in the document instead
                logger.warning("Evidence: the registration's events could not be read: %s", error_code(exc))
                limitations.append(f"The registration's audit events could not be read ({error_code(exc)}).")
            if decisions_truncated:
                limitations.append(
                    OLDER_EVENTS.format(what="registration's history", limit=audit_reader.MAX_VIEW_EVENTS)
                )
        after_decisions = len(limitations)  # where the notes about the reviews go, once the inventory is settled

        containment: ContainmentView | None = None
        containment_events: list[AuditEvent] = []
        try:
            containment = self._containment_state(entry)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Evidence: the containment state could not be read: %s", error_code(exc))
            limitations.append(f"The containment state could not be read ({error_code(exc)}).")
        else:
            if containment.state == "unknown" and entry.runtime_arn and containment.detail:
                limitations.append(containment.detail)
            runtime_arn = self._canonical_runtime_arn(entry)
            if table and runtime_arn:
                try:
                    containment_events = self._containment_history(
                        containment, runtime_arn, principal.subject, principal.role, table
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Evidence: the containment events could not be read: %s", error_code(exc))
                    limitations.append(f"The containment events could not be read ({error_code(exc)}).")
                else:
                    if containment.detail == HOLDER_NOT_FOUND:
                        limitations.append(HOLDER_NOT_FOUND)
                    if containment.events_truncated:
                        limitations.append(
                            OLDER_EVENTS.format(what="containment history", limit=audit_reader.MAX_VIEW_EVENTS)
                        )

        # Something was decided after the cached inventory was assessed (a moment ago, typically).
        # The document must not list an approval and still call the registration pending, so the
        # inventory is loaded again, once. If that fails, or the agent is no longer in it, the
        # sections stay as they were and the document says that they lag (``build``).
        #
        # Only an event that can change what the inventory shows counts (``changes_inventory``):
        # a refusal, an intent and a background sweep change nothing. And the load reads every
        # cell, so it happens at most once in ``DECISION_RELOAD_SECONDS`` per execution
        # environment, however many documents are asked for: otherwise the document says that it lags.
        if self._recorded_after(inventory.assessed_at, decisions, containment_events) and self._may_reload():
            fresh = self._inventory_afresh()
            fresh_entry = self._entry_of(fresh, agent_id) if fresh is not None else None
            if fresh is not None and fresh_entry is not None:
                inventory, entry = fresh, fresh_entry
        limitations[after_decisions:after_decisions] = self._review_warnings(inventory)

        index = inventory.gateway_index()
        gateways: list[evidence_builder.GatewayPolicies] = []
        for link in entry.links:
            gateway = index.get(link.gateway_id)
            policies = None
            if gateway is None:
                limitations.append(
                    f"Tool Gateway {link.gateway_id} was not found in a cell the portal can read, "
                    "so its policy mode and policies are not known."
                )
            else:
                try:
                    policies = self._policies(gateway)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Evidence: a gateway's policies could not be read: %s", error_code(exc))
                    limitations.append(
                        f"The policies of Tool Gateway {link.gateway_id} could not be read ({error_code(exc)})."
                    )
                else:
                    if policies.warnings:
                        limitations.extend(f"Tool Gateway {link.gateway_id}: {w}" for w in policies.warnings)
                        policies = None
            gateways.append(evidence_builder.GatewayPolicies(link=link, gateway=gateway, policies=policies))

        release = None
        try:
            runs = self._eval_runs(entry)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Evidence: the pipeline executions could not be read: %s", error_code(exc))
            limitations.append(f"The pipeline executions could not be read ({error_code(exc)}).")
        else:
            release = runs.current_run
            limitations.extend(runs.warnings)
            if release is None and not runs.warnings:
                limitations.append("The pipeline of this agent's cell has no execution to show.")

        # The security posture and the data access of the agent, as their own reads answer them
        # for this caller's role. A section that holds nothing says why, here and under limitations.
        scope = self._require_scope()
        try:
            posture_answer = self._agent_posture(inventory, entry, principal.role)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Evidence: the security posture could not be read: %s", error_code(exc))
            posture_answer = AgentPosture(
                agent_id=entry.agent.id, detail=f"The security posture could not be read ({error_code(exc)})."
            )
        if not posture_answer.readable:
            limitations.append(evidence_builder.POSTURE_NOT_READ.format(detail=posture_answer.detail))
        limitations.extend(
            evidence_builder.POSTURE_SOURCE_NOT_READ.format(
                source=posture.SOURCE_NAMES.get(source.source, source.source), detail=source.detail
            )
            for source in posture_answer.sources
            if posture_answer.readable and source.state == posture.NOT_READABLE
        )
        try:
            data_answer = self._agent_data_access(inventory, entry, principal.role, principal.groups)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Evidence: the data access could not be read: %s", error_code(exc))
            data_answer = AgentDataAccess(
                agent_id=entry.agent.id,
                detail=f"What this agent's role can reach could not be read ({error_code(exc)}).",
                limits=list(data_reach.ALWAYS_LIMITS),
            )
        if not data_answer.readable:
            limitations.append(evidence_builder.DATA_ACCESS_NOT_READ.format(detail=data_answer.detail))

        # The review date comes from the inventory, like the sections beside it. What is listed is
        # every attestation that was read for this record: the ones among its events above, where
        # the history of attestations is kept, and what the inventory holds (the latest).
        known = inventory.attestations.get(entry.agent.id, []) if entry.record is not None else []
        return evidence_builder.build(
            entry=entry,
            generated_at=now_iso(),
            generated_by_label=principal.label,
            generated_by_role=principal.role,
            portal_environment=self.settings.env,
            assessed_at=inventory.assessed_at,
            decisions=decisions,
            decisions_truncated=decisions_truncated,
            attestations=reviews.merged(known, audit_reader.attestations_in(decisions)),
            latest_attestation=known[0] if known else None,
            containment=containment,
            containment_details=principal.role in (authorities.CONTAIN_ROLES | authorities.RELEASE_ROLES),
            gateways=gateways,
            release=release,
            posture=posture_answer,
            data_access=data_answer,
            limitations=limitations,
            read_scope=scope.info(),
        )

    @staticmethod
    def _entry_of(inventory: Inventory, agent_id: str) -> AgentEntry | None:
        """The agent with this id in an inventory, or ``None``.

        An agent is addressed by its id: its registration's record id, or
        its Runtime's id while it has no registration. A Runtime that was
        detected first and registered afterwards keeps answering under the
        Runtime id it was known by, so a link to it, or a person who knows
        the Runtime and not the record, still finds it. Only an agent the
        inventory holds is found, so a caller who reads by tenant learns
        nothing from it about a Runtime that inventory leaves out.
        """
        found = next((e for e in inventory.agents if e.agent.id == agent_id), None)
        if found is not None:
            return found
        return next(
            (e for e in inventory.agents if e.runtime is not None and e.runtime.runtime_id == agent_id),
            None,
        )

    @staticmethod
    def _recorded_after(assessed_at: str, *event_lists: Iterable[AuditEvent]) -> bool:
        """Whether any of these events was recorded after the moment the inventory describes."""
        assessed = parse_instant(assessed_at)
        if assessed is None:
            return False
        return any(
            evidence_builder.changes_inventory(event) and (at := parse_instant(event.at)) is not None and at > assessed
            for events in event_lists
            for event in events
        )

    def _reload_allowed(self) -> bool:
        """Whether a decision may make a request load the inventory again now. Asking counts for nothing."""
        reloads = self._reloads
        return reloads.reloaded_at is None or reloads.clock() - reloads.reloaded_at >= DECISION_RELOAD_SECONDS

    def _may_reload(self) -> bool:
        """Whether this request may load the inventory again now. Saying yes counts as doing it.

        One limit for the evidence document and the single-agent read: the
        load is the same, and so is what it costs.
        """
        if not self._reload_allowed():
            return False
        self._reloads.reloaded_at = self._reloads.clock()
        return True

    def _inventory_afresh(self) -> Inventory | None:
        """The inventory loaded again now, whatever is cached. ``None`` when that fails.

        The fresh inventory replaces the cached one, so the next request is
        served from it. When the load fails the cached one stays.
        """
        try:
            with self._reading_afresh("inventory"):
                return self.inventory()
        except Exception as exc:  # noqa: BLE001 - the caller keeps what it had and says that it lags
            logger.warning("The inventory could not be loaded again: %s", error_code(exc))
            return None

    # --- catalogue -----------------------------------------------------------

    def catalog_models(self) -> list[CatalogModel]:
        return [
            CatalogModel(model_id=m.model_id, provider=m.provider, regions=list(m.regions), status=m.status)
            for m in self.settings.model_allowlist
        ]

    def catalog_tools(self) -> list[CatalogTool]:
        tools = [registry_mapper.catalog_tool(r) for r in registry_mapper.tool_records(self.records())]
        return sorted(tools, key=lambda t: t.tool_id)

    def catalog_golden_paths(self) -> GoldenPathCatalog:
        """The golden-path catalog of this deployment, and how the agents the caller reads spread over it.

        The catalog is the same for every caller: the file the package was
        built with, each version with its support status today. The
        adoption counts are those of the caller's scope, and leave out the
        agents whose obligations are closed, as the flags of the fleet
        summary do. They count what registrations declare: nothing here
        is verified against an image that is deployed.

        A catalog that is missing or breaks its contract raises
        ``ConfigError`` (500 with the reason), before any cell is read.
        """
        scope = self._require_scope()
        catalog = golden_paths.load_catalog()
        inventory = self.inventory()
        view = golden_paths.catalog_view(
            catalog,
            (
                golden_paths.Declaration(
                    agent_id=entry.agent.id,
                    name=entry.agent.name,
                    golden_path=entry.agent.governance.golden_path if entry.agent.governance else None,
                )
                for entry in inventory.agents
                if not entry.agent.obligations_closed
            ),
            dt.datetime.now(dt.UTC).date(),
        )
        warnings = self._coverage_warnings(inventory)
        if warnings:
            warnings.append(ADOPTION_INCOMPLETE)
        return GoldenPathCatalog(
            generated_at=now_iso(),
            paths=view["paths"],
            adoption=view["adoption"],
            basis=golden_paths.BASIS,
            warnings=[*warnings, *view["warnings"]],
            read_scope=scope.info(),
        )

    # --- my agents -----------------------------------------------------------

    def my_agents(self, principal: Principal) -> MyAgents:
        """The caller's own agents among those the caller reads, each with its pipeline's newest execution.

        An agent is the caller's own when its owner group is one of the
        caller's groups, or when it belongs to the tenants those groups
        hold by name. Whose an agent is, is decided by the rule that
        decides what a tenant reads (``read_scope.agent_tenants``): so a
        caller who reads by tenant gets every agent it reads, and a caller
        who reads the fleet gets the agents it would read by tenant. The
        ``"*"`` of a platform group or an auditors' group names no tenant
        and matches nothing, or the list would be the fleet.

        It is a filter over ``inventory()`` and never an access rule:
        nothing is listed that the caller does not read anyway. At most
        ``MAX_MY_AGENTS`` agents are listed, by name.

        The pipeline of a row is the Workload pipeline of the agent's cell,
        which ``/agents/{id}/evals/runs`` reads too: here only its newest
        execution, in two requests. A pipeline that cannot be read never
        fails the list: the row says ``unreadable`` with the error code.
        """
        scope = self._require_scope()
        inventory = self.inventory()
        groups = tuple(dict.fromkeys(principal.groups))
        held = authorities.tenants_of(groups, self.settings.group_tenant_map or {})
        named = ReadScope(all_tenants=False, tenants=frozenset(held))
        cells = self.settings.cells

        def mine(entry: AgentEntry) -> bool:
            if entry.owner_group and entry.owner_group in groups:
                return True
            # A fleet reader's inventory holds a Runtime that was detected in an account with no
            # cell as one agent with its registration. Whose it is, is judged as for the tenant
            # that registration claims: by the registration alone.
            claimed = inventory.as_claimed.get(entry.agent.id, entry)
            return named.holds_all(read_scope.agent_tenants(claimed, cells))

        matched = [entry for entry in inventory.agents if mine(entry)]
        shown = matched[:MAX_MY_AGENTS]
        # One read for each pipeline among the rows, whatever the number of rows that share it.
        names = list(dict.fromkeys(e.cell.pipeline_name for e in shown if e.cell is not None and e.cell.pipeline_name))
        latest: dict[str, MyAgentPipeline] = {}
        for name, found in zip(
            names, pmap(self._latest_execution, names, max_workers=MY_AGENTS_PIPELINE_WORKERS), strict=True
        ):
            if isinstance(found, BaseException):
                # Said on the rows of this pipeline, with the error code and nothing else.
                logger.warning("The executions of a pipeline could not be read: %s", error_code(found))
                found = MyAgentPipeline(state="unreadable", error_code=error_code(found), pipeline_name=name)
            latest[name] = found

        def pipeline(entry: AgentEntry) -> MyAgentPipeline:
            if entry.cell is None:
                return MyAgentPipeline(state="no_cell")
            if not entry.cell.pipeline_name:
                return MyAgentPipeline(state="no_pipeline_configured")
            return latest[entry.cell.pipeline_name]

        rows = []
        for entry in shown:
            agent, governance = entry.agent, entry.agent.governance
            declared = golden_paths.declared(governance.golden_path if governance else None)
            rows.append(
                MyAgent(
                    agent_id=agent.id,
                    name=agent.name,
                    tenant_id=agent.tenant_id,
                    environment=agent.environment,
                    lifecycle_state=agent.lifecycle_state,
                    inventory_state=agent.inventory_state,
                    risk_level=agent.risk.level,
                    contained=agent.flags.contained,
                    golden_path=GoldenPathDeclared(name=declared[0], version=declared[1]) if declared else None,
                    golden_path_support=agent.golden_path_support,
                    pipeline=pipeline(entry),
                )
            )
        return MyAgents(
            matched_by=MyAgentsMatch(groups=list(groups), tenants=sorted(held)),
            agents=rows,
            truncated=len(matched) > len(shown),
            note=MY_AGENTS_NOTE,
            read_scope=scope.info(),
        )

    def _latest_execution(self, pipeline_name: str) -> MyAgentPipeline:
        """The newest execution of a Workload pipeline, as a row of "my agents" shows it. Cached by pipeline name.

        The caller passes the pipeline of the cell of an agent it reads, and
        no other name. A failure raises and is not kept.
        """

        def load() -> dict[str, Any] | None:
            client = self.clients.platform("codepipeline", self.settings.registry_region)
            return pipelines.latest_execution(client, pipeline_name)

        return release_mapper.latest_execution(pipeline_name, self._cached(("pipeline-latest", pipeline_name), load))

    # --- billed cost ---------------------------------------------------------

    def cost_summary(self, principal: Principal) -> CostSummary:
        """The billed cost of the fleet, from the snapshot the scheduled collector stored.

        Shown to a caller one of whose groups gives the ``finops`` or the
        ``platform`` role (``authorities.reads_fleet_cost``); every other
        caller is refused. Both roles read the fleet, and the figures are
        those of whole accounts, so a view that reads by tenant is refused
        as well: no aggregate is handed to a caller who does not read
        everything it counts.

        Nothing here asks AWS Cost Explorer or AWS Budgets anything, and no
        role is assumed for it: the answer is built from the stored
        snapshot and from the inventory (which Runtime carries which tags).
        A snapshot that is missing, old or unreadable is a state of the
        answer, never an error answer.
        """
        scope = self._require_scope()
        if not authorities.reads_fleet_cost(principal.role, principal.groups, self.settings.group_role_map):
            raise Forbidden(cost_view.COST_OVERVIEW_FORBIDDEN)
        if not scope.all_tenants:
            raise Forbidden(cost_view.COST_OVERVIEW_NEEDS_FLEET)
        inventory = self.inventory()
        runtimes = [facts for entry in inventory.agents if (facts := self._runtime_facts(entry)) is not None]
        coverage = cost_view.tag_coverage(
            (
                entry.runtime_arn,
                entry.runtime is not None and entry.runtime.cell is not None,
                entry.runtime.tags if entry.runtime is not None else {},
            )
            for entry in inventory.agents
            if entry.runtime_arn
        )
        return cost_view.summary(self._cost_source(), self.settings.cells, runtimes, coverage, scope.info(), _now())

    def agent_cost(self, agent_id: str) -> AgentCost:
        """The billed cost of one agent the caller reads, from the stored snapshot, with the state that explains it.

        An agent the caller does not read answers as one that does not
        exist, before anything of the snapshot is read. The cost that is an
        agent's is the cost that carries the two tags of its Runtime in the
        Runtime's account (``portal_api/cost/view.py``): the tags are those
        the cell reader read, never those a registration claims. How many
        other Runtimes carry the same tags there is counted over the agents
        the caller reads. The budget is the one of the agent's cell, whose
        tenant the caller holds.

        A snapshot is of a whole account, in every Region, and whose a
        Runtime is, is decided by its account and Region. So a caller who
        reads the agent is shown the cost under its Runtime's tags only when
        that cost is of tenants the caller holds, judged on every tenant of
        the account (``read_scope.cost_tenants``); otherwise the answer says
        that it is not shown, with no figure. That is judged by the tenant
        the Runtime's tags name (``authorities.tenant_tag``), never by the
        value its cost is billed under: a Runtime whose tags hold the
        ``tenant-id`` key in more than one spelling names no tenant, and its
        cost is shown only to a caller who holds every tenant of the account.

        Nothing here asks AWS Cost Explorer or AWS Budgets anything.
        """
        scope = self._require_scope()
        inventory = self.inventory()
        entry = self._entry_of(inventory, agent_id)
        if entry is None:
            raise self._agent_not_found(inventory, agent_id)
        runtime = self._runtime_facts(entry)
        shared = None
        if runtime is not None and runtime.agent_tag:
            tagged_alike = (runtime.account_id, runtime.agent_tag, runtime.tenant_tag)
            shared = len(
                {
                    other.runtime_arn
                    for other in map(self._runtime_facts, inventory.agents)
                    if other is not None
                    and other.runtime_arn != runtime.runtime_arn
                    and (other.account_id, other.agent_tag, other.tenant_tag) == tagged_alike
                }
            )
        facts = cost_view.AgentFacts(
            agent_id=entry.agent.id,
            has_runtime=bool(entry.runtime_arn),
            not_read=self._not_read(inventory, entry, "what its Runtime is tagged with") if entry.runtime_arn else None,
            account_id=runtime.account_id if runtime is not None else None,
            agent_tag=runtime.agent_tag if runtime is not None else None,
            tenant_tag=runtime.tenant_tag if runtime is not None else None,
            budget_cell=entry.cell,
            shared_with=shared,
            withheld=runtime is not None
            and not scope.holds_all(read_scope.cost_tenants(self.settings.cells, runtime.account_id, runtime.tenant)),
            several_spellings=runtime is not None and runtime.several_spellings,
        )
        return cost_view.agent_cost(self._cost_source(), self.settings.cells, facts, _now())

    @staticmethod
    def _runtime_facts(entry: AgentEntry) -> cost_view.RuntimeFacts | None:
        """An agent's Runtime as the cost rules need it: its account and two tags. ``None`` unless a reader read it.

        Two things are read of the ``tenant-id`` tag, and they are not the
        same thing. ``tenant_tag`` is the value under that exact key, the
        key the collector asks AWS Cost Explorer to group by: it says which
        row of cost is looked up. ``tenant`` is the tenant the tags name
        (``authorities.tenant_tag``), which decides who is shown that row:
        none where the tags hold the key in more than one spelling.
        """
        runtime = entry.runtime
        if runtime is None or runtime.cell is None:
            return None
        return cost_view.RuntimeFacts(
            agent_id=entry.agent.id,
            runtime_arn=runtime.arn,
            account_id=runtime.account_id,
            agent_tag=runtime.tags.get(agent_mapper.TAG_AGENT) or None,
            tenant_tag=runtime.tags.get(agent_mapper.TAG_TENANT) or None,
            tenant=authorities.tenant_tag(runtime.tags),
            several_spellings=authorities.has_several_tenant_tag_spellings(runtime.tags),
        )

    def _cost_source(self) -> cost_view.Source:
        """What this function has of the cost snapshot for one answer. Never raises.

        Without a snapshot table the feature is off. A snapshot that cannot
        be read is said with the error code, and is not kept: the next
        request reads again.
        """
        table = self.settings.cost_table
        if not table:
            return cost_view.Source(configured=False)
        try:
            return cost_view.Source(configured=True, stored=self._cost_snapshot(table))
        except cost_snapshot.SnapshotError as exc:
            logger.error("The stored cost snapshot is not of the stored form: %s", exc)
            return cost_view.Source(configured=True, error_code=cost_snapshot.NOT_A_SNAPSHOT)
        except Exception as exc:  # noqa: BLE001 - said as the state of the answer
            logger.warning("The cost snapshot could not be read: %s", error_code(exc))
            return cost_view.Source(configured=True, error_code=error_code(exc))

    def _cost_snapshot(self, table: str) -> cost_snapshot.Stored:
        """The stored cost snapshot, kept for the cache's lifetime. Raises when the last run cannot be read.

        It is of the fleet, whoever asked first: the last run, the item of
        each account the run names, and the item of each account whose
        cells say that it has a cost reader. Each answer is cut for its
        caller afterwards.
        """
        flagged = sorted({cell.account_id for cell in self.settings.cells if cell.cost})

        def load() -> cost_snapshot.Stored:
            client = self.clients.platform("dynamodb", self.settings.registry_region)
            return cost_store.read(client, table, flagged)

        return self._cached(("cost-snapshot", table), load)


def _now() -> dt.datetime:
    """The time of day the containment view decides by. A test can set it."""
    return dt.datetime.now(dt.UTC)
