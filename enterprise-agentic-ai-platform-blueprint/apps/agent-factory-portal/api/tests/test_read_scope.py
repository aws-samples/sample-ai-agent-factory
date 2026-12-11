# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The read scope: who reads what, whose an item is, and the one place where the fleet is narrowed."""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import re
from typing import Any

import pytest

from portal_api import authorities, read_scope
from portal_api.app import ReadScopeHeaderMiddleware
from portal_api.config import ConfigError, load_settings
from portal_api.identity.provider import Principal
from portal_api.mappers import agents as agent_mapper
from portal_api.mappers.mcp import REFERENCE_NOTE, GatewayEntry
from portal_api.models.dashboard import FleetAgentFilters
from portal_api.models.portal import ReadScopeInfo
from portal_api.models.wire import Agent, AgentGovernance, McpServer, McpTool
from portal_api.read_scope import (
    FLEET,
    ReadScope,
    agent_tenants,
    as_reference,
    filter_inventory,
    gateway_tenants,
    scope_of,
)
from portal_api.service import Inventory, PortalService, ScopeRequired
from tests import read_scope_world as w
from tests.conftest import BASE_ENV, make_service
from tests.read_scope_world import World

ROLES = ("platform", "security", "sre", "finops", "developer", "approver", "readonly")
ROLE_MAP = {f"{role}-group": role for role in ROLES} | {"auditors": "readonly", "idle": "developer"}
TENANT_MAP = {f"{role}-group": ["ws1"] for role in ROLES if role != "platform"} | {
    "platform-group": ["*"],
    "auditors": ["*"],
}


def settings(read_scope_value: str | None = None, tenant_map: dict[str, list[str]] | None = TENANT_MAP) -> Any:
    env = {**BASE_ENV, "PORTAL_GROUP_ROLE_MAP": json.dumps(ROLE_MAP)}
    env.pop("PORTAL_GROUP_TENANT_MAP")
    if tenant_map is not None:
        env["PORTAL_GROUP_TENANT_MAP"] = json.dumps(tenant_map)
    if read_scope_value is not None:
        env["PORTAL_READ_SCOPE"] = read_scope_value
    return load_settings(env)


def principal(role: str, *groups: str) -> Principal:
    return Principal(subject="s", email=None, display_name=None, groups=groups or (f"{role}-group",), role=role)


def only(*tenants: str) -> ReadScope:
    return ReadScope(all_tenants=False, tenants=frozenset(tenants))


# --- who reads what ----------------------------------------------------------------------------------


def test_the_fleet_readers_are_the_central_roles():
    assert authorities.FLEET_READ_ROLES == frozenset({"platform", "security", "sre", "finops"})


@pytest.mark.parametrize("role", ROLES)
def test_the_scope_of_each_role(role):
    scope = scope_of(principal(role), settings())
    if role in ("platform", "security", "sre", "finops"):
        assert scope == FLEET and scope.mode == "fleet"
    else:
        assert scope == only("ws1") and scope.mode == "tenants"
    # Twin: with scoping switched off, the same caller reads the fleet.
    assert scope_of(principal(role), settings("fleet")) == FLEET


def test_a_readonly_group_mapped_to_every_tenant_reads_the_fleet_and_holds_none():
    auditor = principal("readonly", "auditors")
    assert scope_of(auditor, settings()) == FLEET
    assert authorities.tenants_of(auditor.groups, settings().group_tenant_map) == ()
    assert not authorities.holds_all_tenants("readonly")
    # Twin: a readonly group with a tenant reads that tenant.
    assert scope_of(principal("readonly"), settings()) == only("ws1")


def test_a_caller_with_no_mapped_tenant_reads_nothing():
    idle = principal("developer", "idle")
    assert scope_of(idle, settings()) == only()
    assert scope_of(principal("developer"), settings(tenant_map=None)) == only()
    # Twins: a fleet role needs no map, and neither does anyone with scoping switched off.
    assert scope_of(principal("security"), settings(tenant_map=None)) == FLEET
    assert scope_of(idle, settings("fleet")) == FLEET


def test_a_caller_holds_the_tenants_of_all_of_its_groups():
    mapped = settings(tenant_map={"developer-group": ["ws1"], "idle": ["ws2", "ws1"]})
    assert scope_of(principal("developer", "developer-group", "idle"), mapped) == only("ws1", "ws2")


def test_what_a_scope_holds():
    assert only("ws1").holds("ws1") and not only("ws1").holds("ws2")
    assert not only("ws1").holds(None) and not only("ws1").holds("") and not only().holds("ws1")
    assert FLEET.holds("anything") and FLEET.holds(None)
    assert only("ws1", "ws2").holds_all({"ws1"}) and only("ws1", "ws2").holds_all({"ws1", "ws2"})
    assert not only("ws1").holds_all({"ws1", "ws2"})
    assert not only("ws1").holds_all(set())  # an item that belongs to no tenant is the fleet's alone
    assert FLEET.holds_all(set()) and FLEET.holds_all({"x"})
    assert only("ws2", "ws1").info() == ReadScopeInfo(mode="tenants", tenants=["ws1", "ws2"])
    assert only().info() == ReadScopeInfo(mode="tenants", tenants=[])
    assert FLEET.info() == ReadScopeInfo(mode="fleet", tenants=[])
    assert ReadScopeInfo() == ReadScopeInfo(
        mode="tenants", tenants=[]
    )  # a document given no scope claims the narrowest


# --- configuration -----------------------------------------------------------------------------------


def test_reads_are_scoped_by_tenant_unless_the_deployment_says_fleet():
    assert load_settings(BASE_ENV).read_scope == "tenant"
    assert load_settings({**BASE_ENV, "PORTAL_READ_SCOPE": "  "}).read_scope == "tenant"
    assert load_settings({**BASE_ENV, "PORTAL_READ_SCOPE": "tenant"}).read_scope == "tenant"
    assert load_settings({**BASE_ENV, "PORTAL_READ_SCOPE": "fleet"}).read_scope == "fleet"


@pytest.mark.parametrize("value", ["Fleet", "all", "tenants", "*", "none", "0"])
def test_any_other_read_scope_is_refused(value):
    with pytest.raises(ConfigError, match="PORTAL_READ_SCOPE must be tenant or fleet"):
        load_settings({**BASE_ENV, "PORTAL_READ_SCOPE": value})


def test_the_read_scope_is_part_of_what_the_settings_are_cached_on(monkeypatch):
    from portal_api import config

    assert "PORTAL_READ_SCOPE" in config._CONFIG_KEYS
    assert config.get_settings().read_scope == "tenant"
    monkeypatch.setenv("PORTAL_READ_SCOPE", "fleet")
    assert config.get_settings().read_scope == "fleet"


@pytest.mark.parametrize("role", ["platform", "readonly"])
def test_every_tenant_is_accepted_for_a_platform_and_for_a_readonly_group(role):
    env = {**BASE_ENV, "PORTAL_GROUP_ROLE_MAP": json.dumps({"g": role}), "PORTAL_GROUP_TENANT_MAP": '{"g": ["*"]}'}
    assert load_settings(env).group_tenant_map == {"g": ("*",)}


@pytest.mark.parametrize("role", ["developer", "approver", "security", "sre", "finops"])
def test_every_tenant_is_refused_for_any_other_group(role):
    env = {**BASE_ENV, "PORTAL_GROUP_ROLE_MAP": json.dumps({"g": role}), "PORTAL_GROUP_TENANT_MAP": '{"g": ["*"]}'}
    with pytest.raises(ConfigError, match="only for a group mapped to platform or readonly"):
        load_settings(env)
    # Twin: the same group with a tenant by name is accepted.
    assert load_settings({**env, "PORTAL_GROUP_TENANT_MAP": '{"g": ["ws1"]}'}).group_tenant_map == {"g": ("ws1",)}


def test_the_action_functions_accept_the_same_tenant_map():
    """One map is deployed to the read API and to the action functions: a readonly group's "*" must not stop them."""
    from portal_api.config import load_action_settings

    env = {
        **BASE_ENV,
        "PORTAL_ACTION_ROLE": "registrar",
        "PORTAL_GROUP_ROLE_MAP": json.dumps({"auditors": "readonly", "devs": "developer"}),
        "PORTAL_GROUP_TENANT_MAP": json.dumps({"auditors": ["*"], "devs": ["ws1"]}),
    }
    loaded = load_action_settings(env)
    assert authorities.tenants_of(("auditors",), loaded.group_tenant_map) == ()
    assert authorities.tenants_of(("devs",), loaded.group_tenant_map) == ("ws1",)


# --- whose an agent is -------------------------------------------------------------------------------

CELLS = load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(list(w.CELLS.values()))}).cells  # ws1 + hub9, and ws2


def runtime(arn: str, tenant: str | None) -> agent_mapper.Runtime:
    parts = arn.split(":")
    return agent_mapper.Runtime(
        arn=arn,
        runtime_id=arn.rsplit("/", 1)[-1],
        name="r",
        status="READY",
        version="1",
        description=None,
        created_at=None,
        updated_at=None,
        tags={"tenant-id": tenant} if tenant else {},
        gateway_url=None,
        cell=None,
        account_id=parts[4],
        region=parts[3],
    )


def agent(arn: str | None, *, claimed: str | None = None, tag: str | None = None, read: bool = True) -> Any:
    """An inventory entry: registered when ``claimed`` is given, with a Runtime that was read when ``read``."""
    governance = AgentGovernance(tenant_id=claimed) if claimed else None
    wire = Agent(id="a", name="a", lifecycle_state="approved", created_at="x", updated_at="x", governance=governance)
    return agent_mapper.AgentEntry(
        agent=wire,
        runtime=runtime(arn, tag) if arn and read else None,
        runtime_arn=arn,
        record={"recordId": "a"} if claimed else None,
    )


FLEET_ONLY: tuple[str, ...] = ()
AGENT_CASES = {
    # name: (entry, the tenants it belongs to, a caller that reads it, callers that do not)
    "registered only": (agent(None, claimed="ws1"), {"ws1"}, ("ws1",), [("ws2",), ()]),
    "registered, Runtime in an account with no cell that nothing detected": (
        agent(w.ROGUE_ARN, claimed="ws1", read=False),
        {"ws1"},
        ("ws1",),
        [("ws2",)],
    ),
    # TR-4: a registration does not bring a Runtime detected in an account with no cell into a tenant's view.
    "registered, Runtime detected in an account with no cell": (
        agent(w.ROGUE_ARN, claimed="ws1"),
        set(),
        FLEET_ONLY,
        [("ws1",), ("ws1", "ws2", "hub9")],
    ),
    "registered, Runtime in its own tenant's cell": (
        agent(w.BETA_ARN, claimed="ws2", tag="ws2"),
        {"ws2"},
        ("ws2",),
        [("ws1",)],
    ),
    "registration claims ws1 for a Runtime in the cell of ws2": (
        agent(w.BETA_ARN, claimed="ws1", tag="ws2"),
        {"ws1", "ws2"},
        ("ws1", "ws2"),
        [("ws1",), ("ws2",)],
    ),
    "the tag does not decide in a place of one tenant": (agent(w.BETA_ARN, tag="ws1"), {"ws2"}, ("ws2",), [("ws1",)]),
    "tagged Runtime in a shared place": (agent(w.ALPHA_ARN, tag="ws1"), {"ws1"}, ("ws1",), [("hub9",), ("ws2",)]),
    "tagged for the other tenant of a shared place": (agent(w.ALPHA_ARN, tag="hub9"), {"hub9"}, ("hub9",), [("ws1",)]),
    "untagged Runtime in a shared place": (
        agent(w.UNTAGGED_ARN),
        {"ws1", "hub9"},
        ("ws1", "hub9"),
        [("ws1",), ("hub9",), ("ws1", "ws2")],
    ),
    "a tag that names a tenant the shared place does not host": (
        agent(w.ALPHA_ARN, tag="ws2"),
        {"ws1", "hub9"},
        ("ws1", "hub9"),
        [("ws2",), ("ws1",)],
    ),
    "registered in a shared place, Runtime not read": (
        agent(w.ALPHA_ARN, claimed="ws1", read=False),
        {"ws1", "hub9"},
        ("ws1", "hub9"),
        [("ws1",)],
    ),
    "registered in a shared place for a third tenant": (
        agent(w.ALPHA_ARN, claimed="ws2", tag="ws1"),
        {"ws1", "ws2"},
        ("ws1", "ws2"),
        [("ws1",), ("ws2",)],
    ),
    "detected only, in an account with no cell": (
        agent(w.ROGUE_ARN),
        set(),
        FLEET_ONLY,
        [("ws1",), ("ws1", "ws2", "hub9")],
    ),
    "an ARN that is not one": (agent("not-an-arn", claimed="ws1", read=False), {"ws1"}, ("ws1",), [("ws2",)]),
}


@pytest.mark.parametrize("name", sorted(AGENT_CASES))
def test_whose_an_agent_is(name):
    entry, tenants, reader, others = AGENT_CASES[name]
    assert agent_tenants(entry, CELLS) == frozenset(tenants)
    if reader is not FLEET_ONLY:
        assert only(*reader).holds_all(agent_tenants(entry, CELLS))
    for other in others:
        assert not only(*other).holds_all(agent_tenants(entry, CELLS)), other
    assert FLEET.holds_all(agent_tenants(entry, CELLS))  # security reads every one of them


def test_a_claim_counts_only_for_a_registered_agent():
    """A detected agent's wire object can carry a tenant from a tag. It is not a registration's claim."""
    entry = agent(w.ROGUE_ARN)
    entry.agent.governance = AgentGovernance(tenant_id="ws1")
    assert agent_tenants(entry, CELLS) == frozenset()
    entry.record = {"recordId": "a"}
    entry.runtime = None  # registered, and nothing detected the Runtime: the claim is all there is
    assert agent_tenants(entry, CELLS) == frozenset({"ws1"})


def test_one_rule_decides_who_contains_and_who_reads():
    from portal_api.actions import containment_rules

    assert containment_rules.tenant_for is authorities.tenant_for
    assert list(inspect.signature(authorities.tenant_for).parameters) == ["cell_tenants", "runtime_tenant_tag"]


# --- whose a gateway is, and references --------------------------------------------------------------


def gateway_entry(arn: str, tenant: str | None, **server: Any) -> GatewayEntry:
    gateway_id = arn.rsplit("/", 1)[-1]
    tools = [
        McpTool(
            name="tool-echo", tool_id="tool-echo", target_name="t1", target_type="mcp:lambda", target_status="READY"
        ),
        McpTool(name="tool-hidden", tool_id="tool-hidden", target_name="t2", description="Secret tool"),
        McpTool(name="unregistered", target_name="t3"),
    ]
    values = {
        "id": gateway_id,
        "name": "tools",
        "description": "A description",
        "region": w.REGION,
        "endpoint_url": "https://gateway.example.com/mcp",
        "gateway_url": "https://gateway.example.com/mcp",
        "available_tools": tools,
        "gateway_arn": arn,
        "gateway_id": gateway_id,
        "cedar_policy_engine_id": "engine-1",
        "cedar_policy_engine_arn": w.HUB_ENGINE_ARN,
        "cedar_enforcement_mode": "enforce",
        "tenant_id": tenant,
        "environment": "nonprod",
        "agent_id": "hub-tools",
        "account_id": arn.split(":")[4],
        "account_alias": "place-one",
        "gateway_status": "READY",
        "authorizer_type": "AWS_IAM",
        "protocol": "MCP",
        "detection_sources": ["cell_reader"],
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        **server,
    }
    return GatewayEntry(
        server=McpServer(**values),
        cell=CELLS[0],
        arn=arn,
        url="https://gateway.example.com/mcp",
        tags={"tenant-id": tenant} if tenant else {},
        policy_engine_arn=w.HUB_ENGINE_ARN,
        enforcement_mode="enforce",
    )


@pytest.mark.parametrize(
    ("arn", "tag", "tenants"),
    [
        (w.G2_ARN, "ws2", {"ws2"}),
        (w.G2_ARN, "ws1", {"ws2"}),  # one tenant there: the tag does not decide
        (w.G1_ARN, "ws1", {"ws1"}),
        (w.HUB_ARN, "hub9", {"hub9"}),
        (w.HUB_ARN, None, {"ws1", "hub9"}),  # untagged in a shared place
        (w.HUB_ARN, "ws2", {"ws1", "hub9"}),  # a tag that names a tenant the place does not host
        (w.ROGUE_ARN.replace(":runtime/", ":gateway/"), "ws1", set()),  # no cell there: the fleet's alone
    ],
)
def test_whose_a_gateway_is(arn, tag, tenants):
    assert gateway_tenants(gateway_entry(arn, tag), CELLS) == frozenset(tenants)


def test_a_reference_holds_exactly_what_is_kept_and_the_cached_entry_is_untouched():
    cached = gateway_entry(w.HUB_ARN, "hub9")
    before = copy.deepcopy(cached)
    reference = as_reference(cached, ["tool-echo", "tool-not-there", "unregistered"])
    assert cached == before and reference is not cached and reference.server is not cached.server
    assert reference.reference is True and cached.reference is False
    kept = {
        "id": w.HUB_ID,
        "name": "tools",
        "region": w.REGION,
        "gateway_id": w.HUB_ID,
        "gateway_arn": w.HUB_ARN,
        "cedar_enforcement_mode": "enforce",
        "lifecycle_state": "approved",
        "gateway_status": "READY",
        "authorizer_type": "AWS_IAM",
        "protocol": "MCP",
        "detection_sources": ["cell_reader"],
        "reader_status": "ok",
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-01-02T00:00:00Z",
        "detail": REFERENCE_NOTE,
        "reference": True,
    }
    blank = McpServer(id=w.HUB_ID, name="tools", created_at="2026-01-01T00:00:00Z", updated_at="2026-01-02T00:00:00Z")
    dumped = reference.server.model_dump()
    tools = dumped.pop("available_tools")
    # Every field is either one of the kept ones, or what a server that says nothing has.
    assert dumped == {**blank.model_dump(exclude={"available_tools"}), **kept}
    # Only a subscribed tool the catalog knows by that id, and nothing of its target.
    assert tools == [McpTool(name="tool-echo", tool_id="tool-echo").model_dump()]
    # The entry: no address and no tags. The engine and mode stay inside for the graph's edge.
    assert (reference.url, reference.tags, reference.arn) == (None, {}, w.HUB_ARN)
    assert reference.has_policy and reference.read
    # Twin: with no subscribed tool, no tool is shown.
    assert as_reference(cached, []).server.available_tools == []


def test_a_field_added_to_the_gateway_model_is_not_shown_on_a_reference_until_it_is_kept():
    """The reference is built from the kept fields, so the model's fields are all accounted for here."""
    accounted = {
        # kept
        "id", "name", "region", "gateway_id", "gateway_arn", "cedar_enforcement_mode", "lifecycle_state",
        "gateway_status", "authorizer_type", "protocol", "detection_sources", "reader_status", "created_at",
        "updated_at", "available_tools", "detail", "reference",
        # never set on a reference
        "description", "kind", "owner_oid", "owner_email", "business_unit", "data_classification", "endpoint_url",
        "version", "cedar_policy_engine_id", "cedar_policy_engine_arn", "gateway_url", "runtime_arn",
        "identity_status", "tenant_id", "published", "shared", "created_by", "environment", "account_id", "agent_id",
        "account_alias",
    }  # fmt: skip
    assert set(McpServer.model_fields) == accounted


# --- the filter --------------------------------------------------------------------------------------


def test_the_fleet_scope_gets_the_inventory_itself():
    inventory = Inventory(agents=[agent(w.BETA_ARN, tag="ws2")], gateways=[gateway_entry(w.G2_ARN, "ws2")])
    assert filter_inventory(inventory, FLEET, CELLS) is inventory
    narrowed = filter_inventory(inventory, only("ws2"), CELLS)
    assert narrowed is not inventory and narrowed.agents == inventory.agents
    assert narrowed.agents[0] is inventory.agents[0]  # the entries are shared, unchanged


def test_the_filter_keeps_what_the_scope_holds_and_carries_the_rest_over():
    mine, theirs, nobodys = agent(w.ALPHA_ARN, tag="ws1"), agent(w.BETA_ARN, tag="ws2"), agent(w.ROGUE_ARN)
    own, linked, unlinked = (
        gateway_entry(w.G1_ARN, "ws1"),
        gateway_entry(w.HUB_ARN, "hub9"),
        gateway_entry(w.G2_ARN, "ws2"),
    )
    mine.links = [agent_mapper.GatewayLink(w.HUB_ID, w.HUB_ARN, "registry", ("tool-echo",))]
    theirs.links = [agent_mapper.GatewayLink(w.G1_ID, w.G1_ARN, "registry", ("tool-echo",))]
    place_one, place_two = CELLS[0].scope, CELLS[2].scope
    inventory = Inventory(
        agents=[mine, theirs, nobodys],
        gateways=[own, linked, unlinked],
        unreachable={place_one: "AccessDenied", place_two: "Throttling"},
        discovery="ok",
        attestations={"a": []},
        review_attestations="ok",
        attestations_truncated=True,
        assessed_at="2026-01-01T00:00:00.000000Z",
    )
    before = copy.deepcopy(inventory)
    narrowed = filter_inventory(inventory, only("ws1"), CELLS)
    assert inventory == before  # the cached inventory is never changed
    assert narrowed.agents == [mine]
    assert [(g.server.id, g.reference) for g in narrowed.gateways] == [(w.G1_ID, False), (w.HUB_ID, True)]
    assert narrowed.gateways[0] is own
    assert narrowed.unreachable == {place_one: "AccessDenied"}
    assert (narrowed.discovery, narrowed.review_attestations, narrowed.attestations_truncated) == ("ok", "ok", True)
    assert narrowed.assessed_at == inventory.assessed_at and narrowed.attestations is inventory.attestations
    # The same rule the other way: the agent of ws2 links to the gateway of ws1, so ws2 gets a
    # reference to it. The link of the agent of ws1, which ws2 does not read, keeps nothing.
    other = filter_inventory(inventory, only("ws2"), CELLS)
    assert other.agents == [theirs]
    assert [(g.server.id, g.reference) for g in other.gateways] == [(w.G1_ID, True), (w.G2_ID, False)]
    assert other.unreachable == {place_two: "Throttling"}
    # Nobody's tenants: nothing.
    empty = filter_inventory(inventory, only(), CELLS)
    assert (empty.agents, empty.gateways, empty.unreachable) == ([], [], {})


# --- the cache holds the fleet, whoever loaded it ----------------------------------------------------


def _agent_ids(service: PortalService) -> list[str]:
    return sorted(entry.agent.id for entry in service.agents())


WS1_AGENTS = sorted([w.REC_ALPHA, w.REC_OMEGA])
ALL_AGENTS = sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA, w.REC_CROSS, w.GAMMA_ID, w.UNTAGGED_ID, w.ROGUE_ID])


@pytest.mark.parametrize("first", ["scoped", "fleet"])
def test_the_cached_inventory_is_complete_whoever_loaded_it(monkeypatch, first):
    world = World(monkeypatch)
    scoped, fleet = world.service.for_scope(only("ws1")), world.service.for_scope(FLEET)
    loads = []
    original = PortalService._load_inventory
    monkeypatch.setattr(PortalService, "_load_inventory", lambda self: loads.append(1) or original(self))
    if first == "scoped":
        assert _agent_ids(scoped) == WS1_AGENTS and _agent_ids(fleet) == ALL_AGENTS
    else:
        assert _agent_ids(fleet) == ALL_AGENTS and _agent_ids(scoped) == WS1_AGENTS
    assert loads == [1]  # one load served both: the views share the cache
    assert _agent_ids(scoped) == WS1_AGENTS and _agent_ids(fleet) == ALL_AGENTS
    # The risk of an agent was assessed on the fleet, whoever triggered the load.
    alpha_scoped = next(e for e in scoped.agents() if e.agent.id == w.REC_ALPHA)
    alpha_fleet = next(e for e in fleet.agents() if e.agent.id == w.REC_ALPHA)
    assert alpha_scoped is alpha_fleet


def test_fleet_health_is_cached_for_the_fleet_whoever_loaded_it(monkeypatch):
    world = World(monkeypatch)
    scoped, fleet = world.service.for_scope(only("ws1")), world.service.for_scope(FLEET)
    assert [c.tenant_id for c in scoped.fleet_health().cells] == ["ws1"]
    assert sorted(c.tenant_id for c in fleet.fleet_health().cells) == ["hub9", "ws1", "ws2"]
    assert fleet.fleet_health().totals.cells == 3 and scoped.fleet_health().totals.cells == 1
    # The cached document is not changed by answering for a scope.
    assert world.service._fleet_health().read_scope == ReadScopeInfo()


def test_views_share_the_cache_the_clients_and_the_reload_limit(monkeypatch):
    world = World(monkeypatch)
    a, b = world.service.for_scope(only("ws1")), world.service.for_scope(FLEET)
    assert a is not b and a is not world.service and world.service._scope is None
    assert a.cache is b.cache is world.service.cache and a.clients is b.clients and a.settings is b.settings
    assert a._may_reload() is True
    # One limit for every view: a reload one caller caused counts for the next caller too.
    assert b._may_reload() is False and world.service._reload_allowed() is False
    assert a.scope == only("ws1") and b.scope == FLEET


# --- an unbound service refuses ----------------------------------------------------------------------

# Every public method of the service. ``scoped``: what it returns depends on the caller's scope,
# and a service bound to no scope refuses it. ``global``: the governance catalog and pure helpers,
# the same for every caller. ``loader``: reads the fleet for the cache, and no route may call it
# (``tests/test_read_scope_routes.py::test_no_route_reaches_the_service_another_way``).
SCOPED = {
    "inventory": (),
    "agents": (),
    "agent": ("x",),
    "agent_current": ("x",),
    "runtime_status": ("x",),
    "deployments": ("x", 5),
    "agent_mcp_grants": ("x",),
    "agent_tool_access": ("x",),
    "agent_posture": ("x", "security"),
    "agent_data_access": ("x", "security"),
    "containment_view": ("x", "subject", "security"),
    "traces": ("x", 1, 10, 24),
    "agent_metrics": ("x", None, None),
    "scope_metrics": (None, None),
    "eval_runs": ("x",),
    "gateways": (),
    "gateway": ("x",),
    "policies": ("x",),
    "mcp_grants": ("x",),
    "promotion_check": ("x", 7),
    "graph": (),
    "principal": ("x",),
    "fleet_dashboard": (None,),
    "fleet_agent_contexts": ("", 23.0),
    "fleet_agents_page": (FleetAgentFilters(), None, 23.0),
    "fleet_health": (),
    "fleet_health_with_agents": (),
    "fleet_posture": (),
    "shared_accounts": (),
    "registrations": (),
    "registration": ("recNoSuch001", "subject"),
    "registration_history": ("recNoSuch001",),
    "fleet_summary": (),
    "observed_services": (None, None, 24),
    "export_rows": (),
    "evidence": ("x", Principal("s", None, None, (), "security")),
    "catalog_golden_paths": (),
    "my_agents": (Principal("s", None, None, ("devs1",), "developer"),),
    "cost_summary": (Principal("s", None, None, ("fin",), "finops"),),
    "agent_cost": ("x",),
    "proposals": ("subject",),
    "proposal": ("x", "subject"),
    "proposal_descriptor": ("x",),
}
GLOBAL = {"guardrails", "guardrail", "catalog_models", "catalog_tools", "window", "for_scope"}
LOADERS = {"records", "agent_registry_records"}


def _public_methods() -> set[str]:
    return {
        name
        for name, member in vars(PortalService).items()
        if not name.startswith("_") and (callable(member) or isinstance(member, staticmethod))
    }


def test_every_public_method_of_the_service_is_classified():
    methods = _public_methods()
    unclassified = sorted(methods - set(SCOPED) - GLOBAL - LOADERS)
    assert not unclassified, f"classify these PortalService methods as scoped, global or loader: {unclassified}"
    assert not sorted((set(SCOPED) | GLOBAL | LOADERS) - methods), "a classified method no longer exists"
    assert not (set(SCOPED) & GLOBAL) and not (set(SCOPED) & LOADERS) and not (GLOBAL & LOADERS)
    # Twin: a method added without a classification is caught.
    assert "new_read" in ({*methods, "new_read"} - set(SCOPED) - GLOBAL - LOADERS)


@pytest.mark.parametrize("name", sorted(SCOPED))
def test_a_scoped_read_is_refused_by_a_service_bound_to_no_scope(monkeypatch, name):
    world = World(monkeypatch)
    assert world.service._scope is None
    with pytest.raises(ScopeRequired):
        getattr(world.service, name)(*SCOPED[name])
    assert world.clients.cell_calls == []  # refused before any cell was asked
    with pytest.raises(ScopeRequired):
        _ = world.service.scope
    # Twin: bound to a scope, the same call is served (or says that the id does not exist).
    from portal_api.service import NotFound

    try:
        getattr(world.service.for_scope(FLEET), name)(*SCOPED[name])
    except NotFound:
        pass


def test_the_catalog_is_served_without_a_scope(monkeypatch):
    world = World(monkeypatch)
    assert [t.tool_id for t in world.service.catalog_tools()] == ["tool-echo", "tool-hidden"]
    assert len(world.service.catalog_models()) == 2
    assert [g.name for g in world.service.guardrails()] == ["baseline"]
    assert world.service.guardrail("aaa111").name == "baseline"


def test_the_service_made_for_a_test_is_bound_to_the_fleet_unless_it_asks(settings):
    from tests.conftest import FakeClients

    assert make_service(settings, FakeClients({})).scope == FLEET
    assert make_service(settings, FakeClients({}), scope=None)._scope is None


def test_nothing_that_fills_the_cache_looks_at_the_scope():
    """The loaders run on whichever view asked first. One that read the scope would cache a narrowed fleet."""
    loaders = (
        "_load_inventory",
        "_assess",
        "_cell_states",
        "_detections",
        "_load_attestations",
        "_load_fleet_health",
        # What the security services of an account hold, what was read for one role, and the state
        # of the tenant-tag guard of an account: each is kept for whoever asks next.
        "_posture",
        "_observation",
        "_tenant_guard",
        # The cost snapshot the collector stored: of the fleet, and cut for each caller afterwards.
        "_cost_snapshot",
        # What a pipeline's state says about its production approval, and the proposals that were
        # approved for a Workstream: of the pipeline and of the Workstream, whoever asked first.
        "_release_facts",
        "_approved_proposals",
    )
    scoped_reads = re.compile(
        r"self\._scope\b|_require_scope|self\.scope\b|self\.inventory\(|self\.fleet_health\(|self\.agents\(|for_scope"
    )
    for name in loaders:
        assert not scoped_reads.findall(inspect.getsource(getattr(PortalService, name))), name
    # Twin: the scoped reads do.
    assert "_require_scope" in inspect.getsource(PortalService.inventory)
    assert "_require_scope" in inspect.getsource(PortalService.fleet_health)


# --- the header middleware ---------------------------------------------------------------------------


def _run(app: Any, scope: dict[str, Any]) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    return sent


def _inner(set_scope: ReadScope | None, copy_scope: bool = False) -> Any:
    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        from starlette.requests import Request

        # As a router that hands a copy of the scope to the route it matched.
        request = Request(dict(scope) if copy_scope else scope)
        if set_scope is not None:
            request.state.read_scope = set_scope
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})

    return app


@pytest.mark.parametrize("copied", [False, True])
@pytest.mark.parametrize(("scope", "expected"), [(FLEET, b"fleet"), (ReadScope(False, frozenset({"ws1"})), b"tenants")])
def test_the_header_is_read_from_the_request_state_when_the_response_starts(scope, expected, copied):
    sent = _run(ReadScopeHeaderMiddleware(_inner(scope, copied)), {"type": "http", "method": "GET", "path": "/"})
    assert (b"x-portal-read-scope", expected) in sent[0]["headers"]
    assert sent[1] == {"type": "http.response.body", "body": b"ok"}


def test_no_header_when_no_scope_was_settled_and_other_connections_pass_through():
    sent = _run(ReadScopeHeaderMiddleware(_inner(None)), {"type": "http", "method": "GET", "path": "/"})
    assert sent[0]["headers"] == [(b"content-type", b"text/plain")]

    seen = []

    async def lifespan(scope: Any, receive: Any, send: Any) -> None:
        seen.append(scope)

    asyncio.run(ReadScopeHeaderMiddleware(lifespan)({"type": "lifespan"}, None, None))
    assert seen == [{"type": "lifespan"}]  # untouched: no state was added


def test_the_header_name():
    assert read_scope.HEADER == "X-Portal-Read-Scope"
