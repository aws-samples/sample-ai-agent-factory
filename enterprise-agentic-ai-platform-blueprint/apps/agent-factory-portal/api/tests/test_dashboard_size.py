# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Response limits, directory pagination and caller scope at the Lambda handler."""

import json
from dataclasses import replace
from urllib.parse import urlencode

from portal_api.mappers.agents import AgentEntry
from portal_api.models.dashboard import PROXY_BODY_BUDGET, FleetAgentFilters, FleetDashboard
from portal_api.models.portal import FleetHealth, FleetSummary
from portal_api.models.wire import Agent
from portal_api.service import PortalService
from tests import read_scope_world as w


def agent(i, **changes):
    return Agent(
        id=f"agent-{i:03}", name=f"Agent {i}", lifecycle_state="approved", created_at="", updated_at="", **changes
    )


def test_real_proxy_envelope_escapes_and_preserves_fit_sections(monkeypatch):
    world = w.World(monkeypatch)
    _, normal = world.get("/fleet/dashboard", w.PLATFORM)
    model = FleetDashboard.model_validate(normal)
    # The inner UTF-8 JSON fits. Its quote/backslash escaping alone exceeds the real 6 MiB proxy quota.
    model.agents = [agent(0, purpose='"' * 1_580_000)]
    assert len(model.model_dump_json().encode()) < PROXY_BODY_BUDGET
    monkeypatch.setattr(PortalService, "fleet_dashboard", lambda *_: model)
    response = world.handler(w.event("/fleet/dashboard", "GET", w.PLATFORM), None)
    for ascii_only in (True, False):
        assert len(json.dumps(response, ensure_ascii=ascii_only).encode()) < 6 * 1024**2
    parsed = json.loads(response["body"])
    assert response["statusCode"] == 200
    assert parsed["agents"] is None and set(parsed["errors"]) == {"agents"}
    assert parsed["oversized_sections"] == ["agents"]
    for section in ("summary", "health", "posture", "observed"):
        assert parsed[section] == normal[section]
    monkeypatch.setattr(PortalService, "agents", lambda _: [AgentEntry(agent=model.agents[0])])
    assert world.get("/agents", w.PLATFORM)[0] == 413


def test_combined_limit_keeps_health_and_a_transient_error(monkeypatch):
    from portal_api.models import dashboard

    monkeypatch.setattr(dashboard, "PROXY_BODY_BUDGET", 4000)
    model = FleetDashboard(
        summary=FleetSummary(generated_at="now", warnings=["🟠" * 220]),
        health=FleetHealth(checked_at="h" * 1600),
        agents=[],
        errors={"observed": "Temporarily unavailable."},
    )
    result = model.response_json()
    parsed = json.loads(result)
    assert len(json.dumps(result).encode()) < 4000
    assert parsed["oversized_sections"] == ["summary"]
    assert parsed["health"]["checked_at"] == model.health.checked_at and parsed["agents"] == []
    assert parsed["errors"]["observed"] == "Temporarily unavailable."


def test_awaiting_approval_filter_excludes_approved_and_retired_registrations():
    filters = FleetAgentFilters(lifecycle="awaiting")
    registered = agent(1, registration="registered")
    assert filters.matches(registered.model_copy(update={"lifecycle_state": "pending_approval"}))
    assert not filters.matches(registered)
    assert not filters.matches(registered.model_copy(update={"lifecycle_state": "deprecated"}))


def test_fleet_directory_search_cursor_and_scope(monkeypatch):
    world = w.World(monkeypatch)
    code, first = world.get("/fleet/agents-page", w.DEV1)
    assert code == 200
    _, scoped = world.get("/agents", w.DEV1)
    assert {row["id"] for row in first["items"]} == {item["id"] for item in scoped}
    # Security reads the fleet but holds only ws1 for its governed work. The directory
    # applies the existing "My tenants" preference on the server before ordering/paging.
    _, security_agents = world.get("/agents", w.SECURITY)
    _, mine = world.get("/fleet/agents-page", w.SECURITY, "mine=true")
    assert mine["read_scope"]["mode"] == "fleet"
    own = {item["id"] for item in security_agents if item["tenant_id"] == "ws1"}
    assert own and own != {item["id"] for item in security_agents} and own == {r["id"] for r in mine["items"]}
    example = next(a for a in security_agents if a["id"] in own)
    _, filtered = world.get(
        "/fleet/agents-page", w.SECURITY, urlencode({"mine": "true", "state": example["inventory_state"]})
    )
    assert {r["id"] for r in filtered["items"]} == {
        a["id"] for a in security_agents if a["id"] in own and a["inventory_state"] == example["inventory_state"]
    }
    _, second = world.get("/agents", w.DEV2)
    outside = next(r["id"] for r in second if r["id"] not in {item["id"] for item in scoped})
    assert world.get("/fleet/agents-page", w.DEV1, urlencode({"q": outside}))[1]["items"] == []
    assert world.get("/fleet/agents-page", w.READER0)[1]["items"] == []
    original = PortalService._bounded_dashboard_inventory

    def enlarged(service):
        inventory, known = original(service)
        visible = inventory.agents[0].agent
        return replace(
            inventory,
            agents=[
                AgentEntry(agent=visible.model_copy(update={"id": f"test-{i:02}", "name": f"Fixture {i}"}))
                for i in reversed(range(29))
            ],
        ), known

    monkeypatch.setattr(PortalService, "_bounded_dashboard_inventory", enlarged)
    _, first = world.get("/fleet/agents-page", w.DEV1)
    assert len(first["items"]) == 25 and first["next_after"] == "test-24"
    _, last = world.get("/fleet/agents-page", w.DEV1, "after=test-24")
    assert [a["id"] for a in last["items"]] == [f"test-{i}" for i in range(25, 29)] and last["next_after"] is None
    assert last["read_scope"] == first["read_scope"]
    assert world.get("/fleet/agents-page", w.DEV1, "q=FIXTURE+28")[1]["items"] == [last["items"][-1]]
