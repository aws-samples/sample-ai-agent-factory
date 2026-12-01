# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What a caller reads: the whole fleet, or the tenants the caller's groups hold. Pure rules, no AWS call.

The ``platform``, ``security``, ``sre`` and ``finops`` roles read the fleet.
The ``developer``, ``approver`` and ``readonly`` roles read only the tenants
their groups hold in the tenant map (``PORTAL_GROUP_TENANT_MAP``). A
``readonly`` group mapped to ``"*"`` reads the fleet and holds no authority.
``PORTAL_READ_SCOPE=fleet`` makes every mapped role read the fleet.

Whose an item is, is decided by where it runs, never by what it says about
itself alone:

- An agent belongs to the tenant of the place its Runtime runs in (the cells
  configured for the Runtime's account and Region, and in a place several
  tenants share, the Runtime's own ``tenant-id`` tag: ``authorities.tenant_for``,
  the rule that also decides who may contain it) together with the tenant its
  registration claims. A caller reads it when the caller holds every one of
  them.
- A Runtime that was detected in an account with no cell is read by fleet
  readers only, registered or not. A registration is written by the people
  it governs and cannot bring such a Runtime into their view. The tenant the
  registration claims reads the registration as it stands, with nothing of
  the Runtime (``Inventory.as_claimed``): the same answer as for a
  registration whose Runtime nobody detected, so it does not say whether a
  Runtime exists at that ARN.
- A Tool Gateway belongs to the tenant of its place, by the same rule and its
  own tag. One in an account with no cell is read by fleet readers only.
- A Tool Gateway of another tenant that an agent the caller reads links to is
  kept as a reference: its name, policy mode and the tools those agents
  subscribe to. A link comes from what a registration claims, so a reference
  never carries more than that. A link counts only when it names the gateway
  by its own ARN: one that spells a listed gateway's id under another ARN is
  not a link to that gateway (``mappers.graph.unmistakable``).

``filter_inventory`` is the one place where the fleet inventory becomes what
a caller reads. ``PortalService.inventory()`` applies it, and every agent,
gateway, graph, summary, export, metrics and evidence read goes through that.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from portal_api import authorities
from portal_api.config import Cell, Settings
from portal_api.mappers.agents import AgentEntry
from portal_api.mappers.common import arn_parts
from portal_api.mappers.mcp import REFERENCE_NOTE, GatewayEntry
from portal_api.models.portal import ReadScopeInfo
from portal_api.models.wire import McpServer, McpTool

if TYPE_CHECKING:  # the service imports this module
    from portal_api.service import Inventory

MODE_FLEET = "fleet"
MODE_TENANTS = "tenants"
# The response header that says how the answer was scoped, on every route that resolved a caller.
HEADER = "X-Portal-Read-Scope"


@dataclass(frozen=True)
class ReadScope:
    """What one caller reads. ``all_tenants`` is the fleet; otherwise only ``tenants``, which can be none."""

    all_tenants: bool
    tenants: frozenset[str] = frozenset()

    def holds(self, tenant: str | None) -> bool:
        """Whether an item of this one tenant is read. An item with no tenant is read by the fleet scope only."""
        return self.all_tenants or (bool(tenant) and tenant in self.tenants)

    def holds_all(self, tenants: Iterable[str]) -> bool:
        """Whether an item that belongs to these tenants is read: there is at least one, and every one is held."""
        if self.all_tenants:
            return True
        wanted = set(tenants)
        return bool(wanted) and wanted <= self.tenants

    @property
    def mode(self) -> str:
        return MODE_FLEET if self.all_tenants else MODE_TENANTS

    def info(self) -> ReadScopeInfo:
        """The scope as an answer states it. A fleet scope names no tenant: it is not limited to any."""
        return ReadScopeInfo(mode=self.mode, tenants=[] if self.all_tenants else sorted(self.tenants))


FLEET = ReadScope(all_tenants=True)


def scope_of(principal: Any, settings: Settings) -> ReadScope:
    """The read scope of a caller: from the deployment's setting, the caller's role, and the caller's groups.

    Without a tenant map a role that reads by tenant holds none, and reads nothing.
    """
    if settings.read_scope == MODE_FLEET or principal.role in authorities.FLEET_READ_ROLES:
        return FLEET
    # The principal carries the highest role alone. What a caller reads is the widest of what
    # its groups give: a member of a finops group who is also in an approver group resolves to
    # approver, and still reads the fleet the finops group gives.
    role_map = settings.group_role_map or {}
    if any(role_map.get(group) in authorities.FLEET_READ_ROLES for group in principal.groups):
        return FLEET
    tenant_map = settings.group_tenant_map or {}
    if any(authorities.ALL_TENANTS in tenant_map.get(group, ()) for group in principal.groups):
        return FLEET
    return ReadScope(all_tenants=False, tenants=frozenset(authorities.tenants_of(principal.groups, tenant_map)))


def hosted(cells: Iterable[Cell], arn: str | None) -> frozenset[str]:
    """The tenants of the cells configured for the account and Region of ``arn``. Empty when there is none."""
    parts = arn_parts(arn)
    if not parts:
        return frozenset()
    place = (parts["account"], parts["region"])
    return frozenset(cell.tenant_id for cell in cells if (cell.account_id, cell.region) == place)


def _place_tenants(place: frozenset[str], tag: str | None) -> frozenset[str]:
    """The tenant a resource in ``place`` belongs to, or every tenant hosted there when the tag does not say.

    ``tag`` is the tenant the resource's own tags name (``authorities.tenant_tag``): none for a
    resource without the tag, and none for one whose tags hold the key in more than one spelling.
    """
    tenant = authorities.tenant_for(place, tag)
    return frozenset({tenant}) if tenant else place


def cost_tenants(cells: Iterable[Cell], account_id: str, tenant_tag: str | None) -> frozenset[str]:
    """The tenants a caller must hold to be shown the billed cost that carries a Runtime's tags in its account.

    Billed cost is read for a whole account, in every Region, so here the
    place is the account and not the account and Region: every tenant with a
    cell in the account, whatever the Region of the cell. With one tenant
    there, that tenant. With several, the tenant the Runtime's own
    ``tenant-id`` tag names when it is one of them, else every one of them:
    cost under such tags can be any of theirs. The same rule as for who
    reads a Runtime in a shared place (``authorities.tenant_for``), applied
    to the account. Empty for an account with no cell: only a fleet reader.

    ``tenant_tag`` is the tenant the Runtime's tags name
    (``authorities.tenant_tag``), not the value billed cost carries: a
    Runtime whose tags hold the key in more than one spelling names none.
    """
    hosts = frozenset(cell.tenant_id for cell in cells if cell.account_id == account_id)
    return _place_tenants(hosts, tenant_tag)


def agent_tenants(entry: AgentEntry, cells: Iterable[Cell]) -> frozenset[str]:
    """The tenants a caller must hold to read this agent. Empty: only a fleet reader reads it.

    - No Runtime ARN, or one in an account and Region with no cell where
      nothing detected a Runtime: the tenant the registration claims.
    - A Runtime that was detected in an account and Region with no cell:
      none, registered or not. Only a fleet reader reads it.
    - A Runtime in a place with cells, where the place (with the Runtime's own
      tag, in a shared place) names one tenant: that tenant, and the claimed one.
    - A Runtime in a shared place whose tag names none of its tenants, or was
      not read: every tenant hosted there, and the claimed one. So is one
      whose tags hold the ``tenant-id`` key in more than one spelling: it
      names no tenant, whatever the values are (``authorities.tenant_tag``).

    So a registration that claims tenant A for a Runtime in B's cell is read
    only by someone who holds both, and an untagged Runtime in a shared
    account by someone who holds every tenant there.
    """
    governance = entry.agent.governance
    claimed = governance.tenant_id if entry.record is not None and governance is not None else None
    tenants = frozenset({claimed}) if claimed else frozenset()
    place = hosted(cells, entry.runtime_arn)
    if not place:
        return frozenset() if entry.runtime is not None else tenants
    tag = authorities.tenant_tag(entry.runtime.tags) if entry.runtime is not None else None
    return _place_tenants(place, tag) | tenants


def gateway_tenants(gateway: GatewayEntry, cells: Iterable[Cell]) -> frozenset[str]:
    """The tenants a caller must hold to read this Tool Gateway in full. Empty: only a fleet reader does.

    In a shared place, the tenant its own tags name, and every tenant hosted
    there for a gateway whose tags name none: no tag, a tenant the place
    does not host, or the key in more than one spelling.
    """
    place = hosted(cells, gateway.arn)
    if not place:
        return frozenset()
    return _place_tenants(place, authorities.tenant_tag(gateway.tags))


def as_reference(gateway: GatewayEntry, tool_ids: Iterable[str]) -> GatewayEntry:
    """A Tool Gateway of another tenant, reduced to what a caller whose agent links to it may know.

    A new entry and a new server: the cached ones are never changed. The
    server is built from the fields that are kept, so a field added to the
    model later is not shown until it is added here.

    Kept: id, name, Region, gateway id and ARN, policy mode, lifecycle state,
    status, authorizer type, protocol, detection sources, whether a reader
    read it, and the dates. The tools are cut to ``tool_ids`` (what the
    caller's agents subscribe to), each without its target. Not kept: the
    description, the endpoint and gateway URL, the tenant, agent and
    environment, the account id and alias, the policy engine's id and ARN, and
    the tags.

    The entry keeps the policy engine ARN and the mode, which nothing returns
    for a reference, so that the governance graph still says whether a policy
    stands between the agent and the gateway. It keeps nothing of the
    targets: not their names either, which name the actions of its policies.
    """
    wanted = set(tool_ids)
    source = gateway.server
    server = McpServer(
        id=source.id,
        name=source.name,
        region=source.region,
        gateway_id=source.gateway_id,
        gateway_arn=source.gateway_arn,
        cedar_enforcement_mode=source.cedar_enforcement_mode,
        lifecycle_state=source.lifecycle_state,
        gateway_status=source.gateway_status,
        authorizer_type=source.authorizer_type,
        protocol=source.protocol,
        detection_sources=list(source.detection_sources),
        reader_status=source.reader_status,
        created_at=source.created_at,
        updated_at=source.updated_at,
        available_tools=[
            McpTool(
                name=tool.name,
                description=tool.description,
                input_schema=dict(tool.input_schema),
                tool_id=tool.tool_id,
                registered=tool.registered,
                owner=tool.owner,
                cost_centre=tool.cost_centre,
                status=tool.status,
                version=tool.version,
            )
            for tool in source.available_tools
            if tool.tool_id is not None and tool.tool_id in wanted
        ],
        detail=REFERENCE_NOTE,
        reference=True,
    )
    return replace(gateway, server=server, url=None, tags={}, reference=True, inline_tools=frozenset())


def filter_inventory(inventory: Inventory, scope: ReadScope, cells: Iterable[Cell]) -> Inventory:
    """The inventory as ``scope`` reads it.

    For the fleet scope it is the same object, unchanged. Otherwise a new
    inventory: the agents the scope holds (the same entries, unchanged), the
    Tool Gateways it holds, a reference for each other gateway one of those
    agents links to, and the unreachable cell accounts that host a tenant it
    holds. What describes a source and not a tenant (the organization
    registry, the review attestations, the moment of assessment) is carried
    over as it is.

    The posture snapshots are those of the accounts that host a tenant the
    scope holds. A snapshot is of an account, so in an account several
    tenants share it also holds findings about Runtimes the scope does not
    read: the service looks up in it only what belongs to an agent of this
    inventory, and never returns it whole.

    An agent whose Runtime was detected in an account with no cell is
    replaced by its registration as it stands (``Inventory.as_claimed``),
    which the tenant it claims reads. ``withheld`` names the registered
    agents of a tenant the scope holds that are left out only because the
    account their Runtime runs in could not be read (``_withheld``).
    """
    if scope.all_tenants:
        return inventory
    cells = tuple(cells)
    agents, withheld = [], []
    for entry in inventory.agents:
        shown = inventory.as_claimed.get(entry.agent.id, entry)
        if scope.holds_all(agent_tenants(shown, cells)):
            agents.append(shown)
        elif _withheld(shown, scope, cells, inventory.unreachable):
            withheld.append(shown.agent.id)
    linked: dict[str, set[str]] = {}
    for entry in agents:
        for link in entry.links:
            linked.setdefault(link.gateway_id, set()).update(link.tool_ids)
    gateways = []
    for gateway in inventory.gateways:
        if scope.holds_all(gateway_tenants(gateway, cells)):
            gateways.append(gateway)
        elif gateway.server.id in linked:
            gateways.append(as_reference(gateway, linked[gateway.server.id]))
    held_scopes = {cell.scope for cell in cells if scope.holds(cell.tenant_id)}
    return replace(
        inventory,
        agents=agents,
        gateways=gateways,
        unreachable={key: code for key, code in inventory.unreachable.items() if key in held_scopes},
        posture={key: snapshot for key, snapshot in inventory.posture.items() if key in held_scopes},
        as_claimed={},
        withheld=tuple(withheld),
    )


def _withheld(entry: AgentEntry, scope: ReadScope, cells: tuple[Cell, ...], unreachable: Any) -> bool:
    """Whether an agent the scope does not read is left out only because its Runtime's account was not read.

    That is: it is registered to a tenant the scope holds, its Runtime's
    place hosts that tenant and others, no cell reader read the Runtime (so
    its ``tenant-id`` tag is not known), and the reader of that place
    failed. Had the tag been read and named the claimed tenant, the scope
    would read the agent. The place hosts a tenant the scope holds, so its
    failure is among the unreachable accounts the scope is told about
    anyway: saying that an agent is withheld tells it nothing more.
    """
    governance = entry.agent.governance
    claimed = governance.tenant_id if entry.record is not None and governance is not None else None
    if not claimed or not scope.holds(claimed) or claimed not in hosted(cells, entry.runtime_arn):
        return False
    if entry.runtime is not None and entry.runtime.cell is not None:
        return False  # a reader read it: it is left out for what its tag says, not for a failed read
    parts = arn_parts(entry.runtime_arn) or {}
    place = (parts.get("account"), parts.get("region"))
    return any(cell.scope in unreachable for cell in cells if (cell.account_id, cell.region) == place)
