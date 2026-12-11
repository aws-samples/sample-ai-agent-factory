# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Scoped, bounded context pages for selectors, links, graph and metrics enrichment."""

import json
from urllib.parse import urlencode

import pytest

from portal_api.aws import deadline, registry_cache
from portal_api.models import agent_contexts
from portal_api.models.dashboard import escaped_body_size
from portal_api.models.portal import ReadScopeInfo
from portal_api.models.wire import Agent, AgentFlags
from portal_api.service import PortalService
from tests import read_scope_world as w


def test_context_pages_match_the_caller_visible_agents_even_with_another_tenants_cursor(monkeypatch):
    world = w.World(monkeypatch)
    for caller in (w.DEV1, w.DEV2, w.READER0, w.PLATFORM):
        _, agents = world.get("/agents", caller)
        by_id = {row["id"]: row for row in agents}
        _, other = world.get("/agents", w.DEV2)
        cursor = other[0]["id"]
        for after in ("", cursor):
            code, page = world.get("/fleet/agent-contexts", caller, urlencode({"after": after}))
            assert code == 200
            assert [row["id"] for row in page["items"]] == sorted(key for key in by_id if key > after)
            for row in page["items"]:
                expect = by_id[row["id"]]
                assert row == {
                    **{k: expect[k] for k in ("id", "name", "tenant_id", "account_id", "account_alias", "agent_arn")},
                    "flags": {"contained": expect["flags"]["contained"]},
                }


def test_context_projection_byte_and_count_pagination_no_dropped_rows(monkeypatch):
    rows = [
        Agent(
            id=f"agent-{i:03}",
            name=str(i) + '🟠"\\' * 18,
            lifecycle_state="approved",
            created_at="",
            updated_at="",
            purpose="unneeded" * 120,
            flags=AgentFlags(contained=None),
        )
        for i in reversed(range(12))
    ]
    scope = ReadScopeInfo(tenants=["tenant-one"])
    monkeypatch.setattr(agent_contexts, "PAGE_COUNT", 4)
    full = agent_contexts.page_for(rows, "", scope)
    assert len(full.items) == 4 and full.next_after == full.items[-1].id
    budget = escaped_body_size(full.model_dump_json()) - 1
    monkeypatch.setattr(agent_contexts, "PROXY_BODY_BUDGET", budget)
    results = []
    after = ""
    while True:
        page = agent_contexts.page_for(rows, after, scope)
        assert escaped_body_size(page.model_dump_json()) <= budget
        if not after:
            assert len(page.items) == 3
        for row in page.items:
            assert row.flags.contained is None and row.name == next(a.name for a in rows if a.id == row.id)
        results.extend(r.id for r in page.items)
        if page.next_after is None:
            break
        assert page.next_after == page.items[-1].id > after
        after = page.next_after
    assert results == sorted(a.id for a in rows)


@pytest.mark.parametrize("failure", [deadline.ReadDeadlineExceeded, registry_cache.CacheWarming])
def test_context_route_refuses_incomplete_snapshot(monkeypatch, failure):
    world = w.World(monkeypatch)

    def unavailable(_):
        raise failure

    monkeypatch.setattr(PortalService, "_bounded_dashboard_inventory", unavailable)
    assert world.get("/fleet/agent-contexts", w.DEV1)[0] == 503


def test_context_route_controlled_single_row_size(monkeypatch):
    world = w.World(monkeypatch)
    monkeypatch.setattr(agent_contexts, "PROXY_BODY_BUDGET", 128)
    reply = world.handler(w.event("/fleet/agent-contexts", "GET", w.DEV1), None)
    assert reply["statusCode"] == 413
    assert "exceeds the response size limit" in json.loads(reply["body"])["detail"]
