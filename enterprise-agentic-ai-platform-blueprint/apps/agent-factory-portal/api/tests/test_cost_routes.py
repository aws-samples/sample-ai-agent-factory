# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The two cost routes through the application, on the three-tenant fleet with a collection stored.

Who is answered, what a caller of one tenant is sent, every state through
the application, and that no request reaches AWS Cost Explorer. The
properties that hold for every route (nothing of another tenant, a hidden
agent answers as one that does not exist, the scope header) run over these
routes in ``tests/test_read_scope_routes.py``.
"""

from __future__ import annotations

import ast
import datetime as dt
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from portal_api import authorities
from portal_api import service as service_module
from portal_api.cost import view
from portal_api.identity.provider import Principal
from portal_api.read_scope import FLEET, ReadScope
from portal_api.service import Forbidden
from tests import cost_world
from tests import read_scope_world as w
from tests.cost_fakes import Line
from tests.fakes import client_error
from tests.read_scope_world import World
from tests.test_api import event

ROOT = Path(service_module.__file__).resolve().parents[1]
FORBIDDEN = (403, {"detail": "The cost overview requires the finops or platform role"})
ALPHA = f"/cost/agents/{w.REC_ALPHA}"


def both(*groups: str) -> dict[str, str]:
    """A caller in several groups."""
    return {"sub": "sub-" + "-".join(groups), "email": "several@example.com", "cognito:groups": f"[{' '.join(groups)}]"}


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


# --- who is answered ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("claims", [w.FINOPS, w.PLATFORM], ids=["finops", "platform"])
def test_the_cost_of_the_fleet_is_answered_to_the_finops_and_the_platform_role(world, claims):
    status, body, headers = world.call("/cost/summary", claims)
    assert status == 200 and headers["x-portal-read-scope"] == "fleet"
    answer = world.get("/cost/summary", claims)[1]
    assert (answer["state"], answer["read_scope"]) == ("ok", {"mode": "fleet", "tenants": []})
    assert answer["totals"] == {"month_to_date_usd": 78.5, "previous_month_usd": 50.75}


@pytest.mark.parametrize(
    "claims",
    [w.DEV1, w.DEV_ONE, w.APPROVER1, w.READER1, w.READER0, w.SRE, w.SECURITY, w.AUDITOR],
    ids=[
        "developer",
        "developer-two-tenants",
        "approver",
        "readonly",
        "readonly-no-tenant",
        "sre",
        "security",
        "auditor",
    ],
)
def test_every_other_role_is_refused_the_cost_of_the_fleet_also_one_that_reads_the_fleet(world, claims):
    status, body, headers = world.call("/cost/summary", claims)
    assert (status, body) == (403, '{"detail":"The cost overview requires the finops or platform role"}')
    # The refusal is the route's own: the caller was resolved, and the answer says how it is scoped.
    assert headers["x-portal-read-scope"] in ("fleet", "tenants")
    # Refused before anything of the snapshot is read.
    world.dynamo.queried.clear()
    assert world.get("/cost/summary", claims) == FORBIDDEN
    assert not [pk for pk in world.dynamo.queried if pk.startswith("COST#")]


def test_a_second_group_does_not_take_the_cost_of_the_fleet_away(world):
    """The role is the single highest one. What is shown is decided on every group, like the read scope."""
    # finops and approver: the role is approver, and the finops group still gives the overview.
    status, me = world.get("/users/me", both("fin", "appr1"))
    assert (me["portal_role"], me["can_read_fleet_cost"], me["read_scope"]["mode"]) == ("approver", True, "fleet")
    assert world.get("/cost/summary", both("fin", "appr1"))[0] == 200
    assert world.get("/cost/summary", both("fin", "sres"))[0] == 200  # the role is sre
    assert world.get("/cost/summary", both("devs1", "fin"))[0] == 200  # the role is finops
    # Twin: the second group alone is refused, and a group that maps to no role adds nothing.
    assert world.get("/cost/summary", w.APPROVER1) == FORBIDDEN
    assert world.get("/cost/summary", both("appr1", "strangers")) == FORBIDDEN
    assert world.get("/cost/summary", both("appr1", "devs1", "read1")) == FORBIDDEN


@pytest.mark.parametrize(
    ("claims", "shown"),
    [
        (w.PLATFORM, True),
        (w.FINOPS, True),
        (w.SECURITY, False),
        (w.SRE, False),
        (w.APPROVER1, False),
        (w.DEV1, False),
        (w.READER1, False),
        (w.AUDITOR, False),
    ],
)
def test_the_profile_says_whether_the_caller_is_shown_the_cost_of_the_fleet(world, claims, shown):
    assert world.get("/users/me", claims)[1]["can_read_fleet_cost"] is shown
    assert (world.get("/cost/summary", claims)[0] == 200) is shown


def test_the_rule_for_the_cost_of_the_fleet():
    role_map = {"fin": "finops", "admins": "platform", "appr": "approver", "sec": "security"}
    reads = authorities.reads_fleet_cost
    assert authorities.COST_OVERVIEW_ROLES == {"finops", "platform"}
    assert reads("finops", ("fin",), role_map) and reads("platform", ("admins",), role_map)
    assert reads("approver", ("appr", "fin"), role_map) and reads("security", ("fin", "sec"), role_map)
    assert not reads("approver", ("appr",), role_map) and not reads("security", ("sec", "unmapped"), role_map)
    # The role is enough, whatever the groups say, and no group that is not in the map gives it.
    assert reads("finops", (), {}) and not reads("readonly", ("finops", "platform"), role_map)


def test_the_cost_of_the_fleet_is_never_handed_to_a_view_that_reads_by_tenant(world):
    """Both roles read the fleet today. Were one of them ever to read by tenant, it would be refused, not served."""
    finops = Principal("s", None, None, ("fin",), "finops")
    by_tenant = world.service.for_scope(ReadScope(all_tenants=False, tenants=frozenset({"ws1"})))
    with pytest.raises(Forbidden, match="The cost overview is of the whole fleet, and you read by tenant"):
        by_tenant.cost_summary(finops)
    # Twin: the same caller on a view that reads the fleet is served, and a role that is not shown it is refused there.
    assert world.service.for_scope(FLEET).cost_summary(finops).state == "ok"
    with pytest.raises(Forbidden, match="requires the finops or platform role"):
        world.service.for_scope(FLEET).cost_summary(Principal("s", None, None, ("devs1",), "developer"))


@pytest.mark.parametrize("path", ["/cost/summary", ALPHA])
def test_the_cost_routes_need_a_caller_and_answer_get_alone(world, path):
    assert world.get(path, None) == (401, {"detail": "Not authenticated"})
    unmapped = {"sub": "x", "cognito:groups": "[strangers]"}
    assert world.get(path, unmapped) == (403, {"detail": "No portal role is assigned to this identity"})
    for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD"):
        response = world.handler(event(path, method, w.PLATFORM), None)
        assert response["statusCode"] == 405 and response["headers"]["allow"] == "GET", method
    assert world.get(path, w.PLATFORM)[0] == 200


@pytest.mark.parametrize(
    "claims",
    [w.PLATFORM, w.SECURITY, w.SRE, w.FINOPS, w.DEV1, w.DEV_ONE, w.APPROVER1, w.READER1, w.AUDITOR],
    ids=["platform", "security", "sre", "finops", "developer", "developer-two", "approver", "readonly", "auditor"],
)
def test_the_cost_of_an_agent_is_answered_to_every_role_that_reads_the_agent(world, claims):
    status, body = world.get(ALPHA, claims)
    assert status == 200 and (body["state"], body["month_to_date_usd"], body["previous_month_usd"]) == ("ok", 3.75, 3.0)
    # The same answer for every such caller: no part of it depends on the role.
    assert body == world.get(ALPHA, w.PLATFORM)[1]


def test_an_agent_of_another_tenant_answers_as_one_that_does_not_exist_and_reads_nothing(world):
    missing = (404, {"detail": "Agent not found"})
    for caller in (w.DEV2, w.READER0):
        world.dynamo.queried.clear()
        assert world.get(ALPHA, caller) == missing == world.get(f"/cost/agents/{w.UNKNOWN_AGENT}", caller)
        assert not [pk for pk in world.dynamo.queried if pk.startswith("COST#")]
    # Twin: its own tenant reads it, and the snapshot is read for that.
    world.service.cache.clear()
    world.dynamo.queried.clear()
    assert world.get(ALPHA, w.DEV1)[0] == 200
    assert [pk for pk in world.dynamo.queried if pk.startswith("COST#")]
    assert world.get("/cost/agents/a b", w.PLATFORM)[0] in (404, 422)  # not an id: never looked up


def test_an_agent_answers_under_its_runtimes_id_too(world):
    runtime_id = w.ALPHA_ARN.rsplit("/", 1)[-1]
    assert world.get(f"/cost/agents/{runtime_id}", w.DEV1)[1] == world.get(ALPHA, w.DEV1)[1]
    assert world.get(f"/cost/agents/{runtime_id}", w.DEV2)[0] == 404


# --- what a caller of one tenant is sent ---------------------------------------------------------------------


def test_a_caller_of_one_tenant_is_sent_its_agents_rows_and_its_own_budget(world):
    body = world.get(ALPHA, w.DEV1)[1]
    assert (body["tag"], body["tenant_tag"]) == (
        {"key": "agent-id", "value": "alpha-agent"},
        {"key": "tenant-id", "value": "ws1"},
    )
    assert body["budget"]["name"] == "agenticai-nonprod-ws1" and body["budget"]["limit_usd"] == 100.0
    assert len(body["daily"]) == 30 and body["daily"][-1] == {"date": cost_world.TODAY.isoformat(), "usd": 3.75}
    text = world.call(ALPHA, w.DEV1)[1]
    # Nothing of the account beyond the agent: no total of the account, no other tenant's row or budget.
    for word in ("hub9", "ws2", "35.75", "999", "77.7", w.PLACE_ONE, "60.0", "1.25"):
        assert word not in text, word
    # Twin: the cost of the fleet, for the roles that are shown it, does hold all of them.
    whole = world.call("/cost/summary", w.FINOPS)[1]
    for word in ("hub9", "ws2", "35.75", "999", "77.7", "60.0", "1.25"):
        assert word in whole, word
    assert w.PLACE_ONE not in whole and w.PLACE_TWO not in whole  # an alias and four digits, never the account id


def test_what_another_tenant_bills_in_a_shared_account_changes_nothing_a_tenant_is_sent(world):
    """The account of ws1 is shared with hub9. Whatever hub9 runs and tags there, the answer about alpha stays."""
    before = world.get(ALPHA, w.DEV1)[1]
    fleet_before = world.get("/cost/summary", w.FINOPS)[1]
    today = cost_world.TODAY
    one = world.billing.ce[w.PLACE_ONE]
    one.lines += [
        # Resources of hub9 that carry the agent-id of the agent of ws1, with their own tenant and with none.
        Line(today, Decimal("100.00"), {"agent-id": "alpha-agent", "tenant-id": "hub9", "application-id": "hub9"}),
        Line(today, Decimal("50.00"), {"agent-id": "alpha-agent"}),
        # More of hub9, and more that carries no tag at all.
        Line(today, Decimal("70.00"), {"agent-id": "hub-agent", "tenant-id": "hub9", "application-id": "hub9"}),
        Line(today, Decimal("500.00")),
    ]
    world.billing.budgets[w.PLACE_ONE].budgets["agenticai-nonprod-hub9"]["BudgetLimit"]["Amount"] = "5"
    world.billing.forget()
    world.billing.collect(bill=False)
    assert world.get(ALPHA, w.DEV1)[1] == before
    for caller in (w.APPROVER1, w.READER1):
        assert world.get(ALPHA, caller)[1] == before
    # Twin: the roles that are shown the fleet's cost are told the difference.
    after = world.get("/cost/summary", w.FINOPS)[1]
    assert after["totals"]["month_to_date_usd"] == fleet_before["totals"]["month_to_date_usd"] + 720.0
    rows = {(r["agent_tag"], r["tenant_tag"]): r for r in after["by_agent"] if r["account_alias"] == "place-one"}
    assert (
        rows[("alpha-agent", "hub9")]["month_to_date_usd"] == 100.0
        and rows[("alpha-agent", "hub9")]["agent_ref"] is None
    )
    assert rows[("alpha-agent", None)]["month_to_date_usd"] == 50.0
    assert rows[("alpha-agent", "ws1")] == {
        "agent_tag": "alpha-agent",
        "tenant_tag": "ws1",
        "account_alias": "place-one",
        "agent_ref": w.REC_ALPHA,
        "month_to_date_usd": 3.75,
        "previous_month_usd": 3.0,
        "folded": False,
    }


def test_runtimes_that_carry_the_same_tags_share_one_figure_and_say_so(world):
    twin = w._arn(w.PLACE_ONE, "runtime", "alphatwo_agent-TTTTTTTTTT")
    world.one.runtimes.append(w._runtime(twin, w._tags("ws1", "alpha-agent", "nonprod")))
    world.service.cache.clear()
    body = world.get(ALPHA, w.DEV1)[1]
    assert (body["state"], body["tag_shared_with"], body["month_to_date_usd"]) == ("ok", 1, 3.75)
    assert body["detail"].endswith(
        " 1 other Runtime(s) you are shown carry the same tags in this account, and the figure is of all of them."
    )
    # The row of the fleet's cost is then of two agents, and links to neither.
    rows = world.get("/cost/summary", w.FINOPS)[1]["by_agent"]
    (row,) = [r for r in rows if (r["agent_tag"], r["tenant_tag"]) == ("alpha-agent", "ws1")]
    assert row["agent_ref"] is None


def test_the_totals_are_what_a_direct_request_totals_for_each_account(world):
    """The live check, through the application: each account's figures against an ungrouped reading of the months."""
    today = cost_world.TODAY
    month = today.replace(day=1)
    previous = (month - dt.timedelta(days=1)).replace(day=1)
    end = today + dt.timedelta(days=1)
    answer = world.get("/cost/summary", w.FINOPS)[1]
    by_alias = {a["account_alias"]: a for a in answer["accounts"]}
    for alias, account in (("place-one", w.PLACE_ONE), ("place-two", w.PLACE_TWO)):
        ce = world.billing.ce[account]
        assert by_alias[alias]["month_to_date_usd"] == float(ce.total(month.isoformat(), end.isoformat()))
        assert by_alias[alias]["previous_month_usd"] == float(ce.total(previous.isoformat(), month.isoformat()))
    assert answer["totals"]["month_to_date_usd"] == sum(a["month_to_date_usd"] for a in answer["accounts"])
    for allocation in answer["allocation"].values():
        parts = allocation["allocated_usd"] + allocation["unallocated_usd"] + allocation["not_read_usd"]
        assert parts == pytest.approx(answer["totals"]["month_to_date_usd"], abs=1e-6)


# --- no request reaches AWS Cost Explorer -----------------------------------------------------------------


def test_no_request_to_the_portal_causes_a_request_to_cost_explorer_or_budgets(world):
    billing = world.billing
    asked = {account: len(ce.requests) for account, ce in billing.ce.items()}
    budgets_asked = {account: len(b.requests) for account, b in billing.budgets.items()}
    assumed = len(billing.assumed.calls)
    assert sum(asked.values()) == 6 and assumed > 0  # the one collection the fleet was built with
    services: list[tuple[str, str]] = []
    platform, cell = world.clients.platform, world.clients.cell
    world.clients.platform = lambda service, region: services.append(("platform", service)) or platform(service, region)
    world.clients.cell = lambda c, service: services.append((c.account_id, service)) or cell(c, service)
    for _ in range(40):
        world.service.cache.clear()
        for claims in (w.FINOPS, w.PLATFORM, w.DEV1, w.DEV2, w.SECURITY):
            assert world.get("/cost/summary", claims)[0] in (200, 403)
            for agent_id in (w.REC_ALPHA, w.REC_BETA, w.GAMMA_ID, w.UNTAGGED_ID, w.ROGUE_ID, w.UNKNOWN_AGENT):
                assert world.get(f"/cost/agents/{agent_id}", claims)[0] in (200, 404)
    # Not one more request to either service, and no role was assumed for cost.
    assert {account: len(ce.requests) for account, ce in billing.ce.items()} == asked
    assert {account: len(b.requests) for account, b in billing.budgets.items()} == budgets_asked
    assert len(billing.assumed.calls) == assumed and billing.payer.requests == billing.payer.requests[:1]
    used = {service for _, service in services}
    assert "dynamodb" in used and not used & {"ce", "budgets", "sts", "cost-optimization-hub", "cur", "pricing"}
    # The read API's client factory, as the tests give it one, has no way to assume a role at all.
    assert not hasattr(world.clients, "assumed")


def test_the_read_api_does_not_load_the_collectors_code():
    script = (
        "import sys, handler\n"
        "collector = ('portal_api.cost.collector', 'portal_api.cost.snapshot_writer', "
        "'portal_api.aws.costexplorer', 'portal_api.aws.budgets')\n"
        "loaded = sorted(m for m in sys.modules if m in collector)\n"
        "assert not loaded, loaded\n"
        "assert 'portal_api.cost.view' in sys.modules and 'portal_api.aws.cost_store' in sys.modules\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, check=False)  # noqa: S603
    assert (result.returncode, result.stdout.strip()) == (0, "ok"), result.stderr
    # And no module the read API is made of imports one of those.
    package = ROOT / "portal_api"
    collector_files = {
        package / "cost" / "collector.py",
        package / "cost" / "snapshot_writer.py",
        package / "aws" / "costexplorer.py",
        package / "aws" / "budgets.py",
    }
    assert all(path.is_file() for path in collector_files)
    others = [path for path in sorted(package.rglob("*.py")) if path not in collector_files]
    assert len(others) > 90
    for path in others:
        assert not imports_of(path) & COLLECTOR_MODULES, path.name
    # Twin: the collector's own code does import them, and the check sees it.
    assert imports_of(package / "cost" / "collector.py") >= COLLECTOR_MODULES - {"portal_api.cost.collector"}


COLLECTOR_MODULES = {
    "portal_api.cost.collector",
    "portal_api.cost.snapshot_writer",
    "portal_api.aws.costexplorer",
    "portal_api.aws.budgets",
}


def imports_of(path: Path) -> set[str]:
    """Every module a source file imports, by its full name: ``from a import b`` counts as ``a`` and as ``a.b``."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found |= {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
    return found


class GrantedTables:
    """Amazon DynamoDB as the read role is granted it: the snapshot table for Query under some keys, and no write."""

    def __init__(self, inner: Any, read: tuple[str, ...]) -> None:
        self.inner, self.read = inner, read
        self.cost_reads: list[str] = []

    def get_paginator(self, operation: str) -> Any:
        pages = self.inner.get_paginator(operation)
        granted = self

        class Guarded:
            def paginate(self, **kwargs: Any) -> Any:
                key = kwargs["ExpressionAttributeValues"][":pk"]["S"]
                if kwargs["TableName"] == cost_world.TABLE:
                    granted.cost_reads.append(key)
                    if not key.startswith(granted.read):
                        raise client_error("AccessDeniedException", "Query")
                else:
                    assert not key.startswith("COST#"), "a cost key was read in another table"
                return pages.paginate(**kwargs)

        return Guarded()

    def put_item(self, **kwargs: Any) -> Any:
        raise AssertionError("the read API wrote an item")


def test_the_read_api_reads_the_snapshot_table_under_the_cost_leading_key_and_never_writes(world):
    world.clients.clients[("platform", "dynamodb")] = granted = GrantedTables(world.dynamo, read=("COST#",))
    world.service.cache.clear()
    assert world.get("/cost/summary", w.FINOPS)[1]["state"] == "ok" and world.get(ALPHA, w.DEV1)[1]["state"] == "ok"
    assert granted.cost_reads == ["COST#RUN", f"COST#ACCOUNT#{w.PLACE_ONE}", f"COST#ACCOUNT#{w.PLACE_TWO}"]
    # Twin: a role that is not granted that key is refused, and the answer says so without failing.
    world.clients.clients[("platform", "dynamodb")] = GrantedTables(world.dynamo, read=("RECORD#",))
    world.service.cache.clear()
    status, body = world.get("/cost/summary", w.FINOPS)
    assert status == 200 and (body["state"], body["detail"]) == (
        "snapshot_unreadable",
        "The stored cost snapshot could not be read (AccessDeniedException).",
    )
    assert body["totals"] == {"month_to_date_usd": None, "previous_month_usd": None}
    status, agent = world.get(ALPHA, w.DEV1)
    assert status == 200 and (agent["state"], agent["month_to_date_usd"]) == ("snapshot_unreadable", None)


# --- every state through the application ----------------------------------------------------------------------


def test_a_deployment_that_does_not_collect_cost_says_so_and_still_counts_the_tags(monkeypatch):
    world = World(monkeypatch, billed=False)
    assert world.settings.cost_table is None and world.billing is None
    status, body = world.get("/cost/summary", w.FINOPS)
    assert status == 200 and (body["state"], body["detail"]) == (
        "disabled",
        "Billed cost is not switched on in this deployment.",
    )
    assert body["accounts"] == [] and body["tags"] == [] and body["totals"]["month_to_date_usd"] is None
    # The tags of the Runtimes need no cost reader: they are counted all the same.
    assert body["resource_tag_coverage"] == {
        "runtimes_readable": 5,
        "runtimes_unreadable": 1,
        "by_key": {
            "agent-id": {"tagged": 4, "untagged": 1},
            "tenant-id": {"tagged": 4, "untagged": 1},
            "application-id": {"tagged": 0, "untagged": 5},
            "cost-centre": {"tagged": 4, "untagged": 1},
            "environment": {"tagged": 4, "untagged": 1},
        },
    }
    agent = world.get(ALPHA, w.DEV1)[1]
    assert (agent["state"], agent["month_to_date_usd"], agent["daily"], agent["budget"]) == ("disabled", None, [], None)
    # Still scoped, and still refused to the roles that are not shown the fleet's cost.
    assert world.get(ALPHA, w.DEV2)[0] == 404 and world.get("/cost/summary", w.DEV1) == FORBIDDEN
    # Nothing was asked of the table: there is none.
    assert not [pk for pk in world.dynamo.queried if pk.startswith("COST#")]


def test_before_the_first_collection_and_after_it(world):
    world.billing.forget()
    status, body = world.get("/cost/summary", w.FINOPS)
    assert status == 200 and body["state"] == "never_collected" and body["collected_at"] is None
    assert body["accounts_without_cost_reader"] == [] and body["resource_tag_coverage"]["runtimes_readable"] == 5
    agent = world.get(ALPHA, w.DEV1)[1]
    assert (agent["state"], agent["month_to_date_usd"], agent["collected_at"]) == ("never_collected", None, None)
    # Twin: one collection later the same requests are answered with figures.
    world.billing.collect()
    assert world.get("/cost/summary", w.FINOPS)[1]["state"] == "ok"
    assert world.get(ALPHA, w.DEV1)[1]["month_to_date_usd"] == 3.75


def test_a_collection_that_is_too_old_is_shown_and_said_to_be_old(world, monkeypatch):
    later = cost_world.COLLECTED + dt.timedelta(hours=24, minutes=1)
    monkeypatch.setattr(service_module, "_now", lambda: later)
    body = world.get("/cost/summary", w.FINOPS)[1]
    assert body["state"] == "stale" and "more than 24 hours ago" in body["detail"]
    assert body["totals"]["month_to_date_usd"] == 78.5 and body["warnings"][0] == body["detail"]
    agent = world.get(ALPHA, w.DEV1)[1]
    assert (agent["state"], agent["stale"], agent["month_to_date_usd"]) == ("ok", True, 3.75)
    # Twin: inside twice the interval nothing is said.
    monkeypatch.setattr(service_module, "_now", lambda: cost_world.COLLECTED + dt.timedelta(hours=23))
    assert world.get("/cost/summary", w.FINOPS)[1]["state"] == "ok" and world.get(ALPHA, w.DEV1)[1]["stale"] is False


def test_an_account_without_a_cost_reader_and_an_account_that_could_not_be_read(monkeypatch):
    world = World(monkeypatch)
    # The account of ws2 has no cost reader: its cells say so, and the collector is not told of it.
    world.settings = world.service.settings = type(world.settings)(
        **{
            **world.settings.__dict__,
            "cells": tuple(
                type(c)(**{**c.__dict__, "cost": c.account_id != w.PLACE_TWO}) for c in world.settings.cells
            ),
        }
    )
    world.billing.cells = [c for c in world.billing.cells if c["accountId"] != w.PLACE_TWO]
    world.billing.forget()
    world.billing.collect()
    body = world.get("/cost/summary", w.FINOPS)[1]
    assert [a["account_alias"] for a in body["accounts"]] == ["place-one"]
    assert body["accounts_without_cost_reader"] == ["place-two"]
    beta = world.get(f"/cost/agents/{w.REC_BETA}", w.DEV2)[1]
    assert (beta["state"], beta["month_to_date_usd"], beta["collected_at"]) == ("no_cost_reader", None, None)
    assert beta["detail"] == (
        "The account of this agent's Runtime has no cost reader role, so its billed cost is not collected."
    )
    # The account of ws1 has one, and its role cannot be assumed any more.
    del world.billing.assumed.roles[cost_world.cost_role(w.PLACE_ONE)]
    world.billing.collect()
    body = world.get("/cost/summary", w.FINOPS)[1]
    (one,) = body["accounts"]
    assert (one["state"], one["error_code"], one["month_to_date_usd"]) == ("role_missing", "AccessDenied", None)
    assert body["totals"] == {"month_to_date_usd": None, "previous_month_usd": None}
    alpha = world.get(ALPHA, w.DEV1)[1]
    assert (alpha["state"], alpha["month_to_date_usd"]) == ("account_unreadable", None)
    assert alpha["detail"].startswith(
        "The cost of the account of this agent's Runtime could not be read. The cost reader"
    )
    # Twin: with the role back, the next collection gives the figures again.
    world.billing.assumed.grant(
        cost_world.cost_role(w.PLACE_ONE),
        cost_world.EXTERNAL,
        ce=world.billing.ce[w.PLACE_ONE],
        budgets=world.billing.budgets[w.PLACE_ONE],
    )
    world.billing.collect()
    assert world.get(ALPHA, w.DEV1)[1]["state"] == "ok"


def test_tags_that_are_not_active_give_no_figure_and_say_what_to_do(world):
    billing = world.billing
    billing.payer.tags = dict.fromkeys(cost_world.TAGS, ("Inactive", None))
    for ce in billing.ce.values():
        ce.active_since = {}
    billing.collect()
    body = world.get("/cost/summary", w.FINOPS)[1]
    assert {(t["status"], t["source"]) for t in body["tags"]} == {("inactive", "payer")}
    assert all(t["what_to_do"].startswith("Activate this tag as a cost allocation tag") for t in body["tags"])
    assert all(a["available"] is False and a["allocated_usd"] is None for a in body["allocation"].values())
    assert body["by_agent"] == [] and body["totals"]["month_to_date_usd"] == 78.5
    alpha = world.get(ALPHA, w.DEV1)[1]
    assert (alpha["state"], alpha["month_to_date_usd"]) == ("tag_not_active", None)
    # Without the payer account's word the same cost reads as unknown, never as inactive.
    billing.payer.fail = client_error("AccessDeniedException")
    billing.collect()
    body = world.get("/cost/summary", w.FINOPS)[1]
    assert {(t["status"], t["source"]) for t in body["tags"]} == {("unknown", "none")}
    assert any("could not be read from the payer account (AccessDeniedException)" in said for said in body["warnings"])
    assert world.get(ALPHA, w.DEV1)[1]["state"] == "tag_status_unknown"
    # Twin: active tags and tagged cost.
    billing.payer.fail = None
    billing.payer.tags = dict.fromkeys(cost_world.TAGS, ("Active", "2020-01-01T00:00:00Z"))
    for ce in billing.ce.values():
        ce.active_since = None
    billing.collect()
    assert world.get(ALPHA, w.DEV1)[1]["state"] == "ok"
    assert world.get("/cost/summary", w.FINOPS)[1]["allocation"]["agent"]["available"] is True


def test_an_agent_with_no_cost_under_its_tags_has_no_spend_which_is_not_an_unknown_figure(world):
    # The Runtime of gamma is billed nothing in either month.
    for ce in world.billing.ce.values():
        ce.lines = [entry for entry in ce.lines if entry.tags.get("agent-id") != "gamma-agent"]
    world.billing.collect(bill=False)
    gamma = world.get(f"/cost/agents/{w.GAMMA_ID}", w.DEV2)[1]
    assert (gamma["state"], gamma["month_to_date_usd"], gamma["previous_month_usd"], gamma["daily"]) == (
        "no_spend",
        None,
        None,
        [],
    )
    assert (
        gamma["detail"].startswith("No billed cost of ") and "agent-id=gamma-agent and tenant-id=ws2" in gamma["detail"]
    )
    assert world.get(f"/cost/agents/{w.REC_BETA}", w.DEV2)[1]["state"] == "ok"


# --- the snapshot is read once, and a failure is not kept ------------------------------------------------------


def test_the_snapshot_is_kept_for_the_caches_lifetime_and_a_failed_read_is_not(world):
    world.service.cache.clear()
    world.dynamo.queried.clear()

    def cost_reads() -> list[str]:
        return [pk for pk in world.dynamo.queried if pk.startswith("COST#")]

    for claims in (w.FINOPS, w.PLATFORM, w.DEV1):
        world.get("/cost/summary", claims)
        world.get(ALPHA, claims)
    assert cost_reads() == ["COST#RUN", f"COST#ACCOUNT#{w.PLACE_ONE}", f"COST#ACCOUNT#{w.PLACE_TWO}"]
    # A read that fails is said, and the next request reads again.
    world.service.cache.clear()
    world.dynamo.fail_query = True
    status, body = world.get(ALPHA, w.DEV1)
    assert status == 200 and (body["state"], body["detail"]) == (
        "snapshot_unreadable",
        "The stored cost snapshot could not be read (InternalServerError).",
    )
    world.dynamo.fail_query = False
    assert world.get(ALPHA, w.DEV1)[1]["state"] == "ok"


def test_a_stored_run_that_is_not_a_run_is_said_and_never_shown(world):
    world.dynamo.items[("COST#RUN", "LATEST")]["data"] = {"S": '{"schema": "something else"}'}
    world.service.cache.clear()
    body = world.get("/cost/summary", w.FINOPS)[1]
    assert (body["state"], body["detail"]) == (
        "snapshot_unreadable",
        "The stored cost snapshot could not be read (SnapshotNotReadable).",
    )
    assert world.get(ALPHA, w.DEV1)[1]["state"] == "snapshot_unreadable"
    # An account's item that is not a snapshot is that account's state, and the other account is shown.
    world.billing.forget()
    world.billing.collect()
    world.dynamo.items[(f"COST#ACCOUNT#{w.PLACE_ONE}", "LATEST")]["data"] = {"S": "{}"}
    world.service.cache.clear()
    body = world.get("/cost/summary", w.FINOPS)[1]
    one, two = body["accounts"]
    assert (one["state"], one["error_code"], two["state"]) == ("error", "SnapshotNotReadable", "ok")
    assert body["totals"]["month_to_date_usd"] == 42.75
    assert world.get(ALPHA, w.DEV1)[1]["state"] == "account_unreadable"
    assert world.get(f"/cost/agents/{w.REC_BETA}", w.DEV2)[1]["state"] == "ok"


def test_the_sentences_the_routes_send_are_the_views(world):
    assert view.COST_OVERVIEW_FORBIDDEN == FORBIDDEN[1]["detail"]
    assert (
        world.get("/cost/summary", w.FINOPS)[1]["lag_note"] == view.LAG_NOTE == world.get(ALPHA, w.DEV1)[1]["lag_note"]
    )
