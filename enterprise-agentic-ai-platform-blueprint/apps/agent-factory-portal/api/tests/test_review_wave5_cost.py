# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Regression tests for the cost findings of the review of wave 5 (COST-1 to COST-7). Nothing touches the network.

Each test names its finding, fails on the code the review read, and keeps a
twin that shows what is still answered.

COST-1 runs on a fleet of its own: one account that two tenants hold in
different Regions, which the fleet of ``tests/read_scope_world.py`` has not
(all of its cells are in one Region). The snapshot is the real collector's.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from dataclasses import replace
from decimal import Decimal
from typing import Any

import boto3
import pytest
from botocore.awsrequest import AWSResponse
from mangum import Mangum

from portal_api import config, deps
from portal_api.app import create_app
from portal_api.aws import budgets as budgets_reader
from portal_api.aws import cost_store, costexplorer
from portal_api.aws import session as aws_session
from portal_api.config import load_collector_settings, load_settings
from portal_api.cost import collector as collector_module
from portal_api.cost import snapshot as snap
from portal_api.cost import view
from portal_api.cost.collector import Collector
from portal_api.read_scope import FLEET, ReadScope, cost_tenants
from tests import cost_world
from tests import read_scope_world as w
from tests.conftest import BASE_ENV, FakeClient, FakeClients, make_service, runtime_bundle
from tests.cost_fakes import FakeAssumed, FakeBudgets, FakeCostExplorer, FakePayer, Line, budget, line
from tests.cost_scene import CELLS, ONE, TABLE, TWO, Scene, tagged
from tests.fakes import FakeDynamo, client_error
from tests.test_api import event
from tests.test_cost_view import ALPHA as ALPHA_FACTS
from tests.test_cost_view import READ_CELLS, agent, collected, facts_of, summary

# --- COST-1: one account, two tenants, two Regions ----------------------------------------------------------

SHARED = "222222222222"
EU, US = "eu-west-1", "us-east-1"
WS1 = ReadScope(all_tenants=False, tenants=frozenset({"ws1"}))
WS2 = ReadScope(all_tenants=False, tenants=frozenset({"ws2"}))
BOTH = ReadScope(all_tenants=False, tenants=frozenset({"ws1", "ws2"}))


def _arn(region: str, name: str) -> str:
    return f"arn:aws:bedrock-agentcore:{region}:{SHARED}:runtime/{name}"


ALPHA = _arn(EU, "alpha_agent-AAAAAAAAAA")  # of ws1, in its own Region, tagged as its own
STRAY = _arn(EU, "stray_agent-SSSSSSSSSS")  # in the Region of ws1, tagged as the agent of ws2
BETA = _arn(US, "beta_agent-BBBBBBBBBB")  # of ws2, in its own Region
BARE_ONE = _arn(EU, "assistant_one-1111111111")  # no tenant-id, in the Region of ws1
BARE_TWO = _arn(US, "assistant_two-2222222222")  # no tenant-id, in the Region of ws2


def _id(arn: str) -> str:
    return arn.rsplit("/", 1)[-1]


class RegionClients(FakeClients):
    """As ``FakeClients``, with the clients of a cell kept by account and Region: one account, two Regions."""

    def cell(self, cell: Any, service: str) -> Any:
        self.cell_calls.append((cell.account_id, service))
        client = self.clients.get((cell.account_id, cell.region, service))
        if client is None:
            raise RuntimeError(f"no fake for {cell.account_id}/{cell.region}/{service}")
        return client


class TwoRegions:
    """An account whose cells are of ``ws1`` in one Region and of ``ws2`` in another, with cost collected once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tenants: tuple[str, ...] = ("ws1", "ws2")) -> None:
        w.patch_aws(monkeypatch)
        places = {"ws1": ("alpha-agent", EU), "ws2": ("beta-agent", US)}
        cells = [
            {
                "tenantId": tenant,
                "agentId": places[tenant][0],
                "environment": "nonprod",
                "accountId": SHARED,
                "region": places[tenant][1],
                "readerRoleArn": f"arn:aws:iam::{SHARED}:role/agenticai-portal-reader",
                "accountAlias": "shared-place",
                "cost": True,
            }
            for tenant in tenants
        ]
        env = {**BASE_ENV, "PORTAL_CELLS": json.dumps(cells), "PORTAL_COST_TABLE": cost_world.TABLE}
        self.settings = load_settings(env)
        self.dynamo = FakeDynamo()
        self.eu, self.us = FakeClient(), FakeClient()
        for control in (self.eu, self.us):
            control.runtimes, control.gateways, control.policies = [], [], {}
        registry = FakeClient()
        registry.records, registry.summaries, registry.full = [], [], {}
        self.clients = RegionClients(
            {
                ("platform", "agent-registry-control"): registry,
                ("platform", "dynamodb"): self.dynamo,
                (SHARED, EU, "bedrock-agentcore-control"): self.eu,
                (SHARED, US, "bedrock-agentcore-control"): self.us,
            }
        )
        self.service = make_service(self.settings, self.clients, scope=None)
        self.ce = FakeCostExplorer(SHARED)
        self.assumed = FakeAssumed(self.dynamo)
        self.assumed.grant(cost_world.cost_role(SHARED), cost_world.EXTERNAL, ce=self.ce, budgets=FakeBudgets(SHARED))
        payer = FakePayer(dict.fromkeys(cost_world.TAGS, ("Active", "2020-01-01T00:00:00Z")))
        self.assumed.grant(cost_world.BILLING_ROLE, cost_world.BILLING_EXTERNAL, ce=payer)
        self.collector_env = {
            "PORTAL_ENV": "nonprod",
            "PORTAL_ACTION_ROLE": "cost-collector",
            "PORTAL_REGISTRY_REGION": EU,
            "PORTAL_COST_TABLE": cost_world.TABLE,
            "PORTAL_CELLS": json.dumps(
                [{**c, "externalId": cost_world.EXTERNAL, "costRoleArn": cost_world.cost_role(SHARED)} for c in cells]
            ),
            "PORTAL_BILLING_READER_ROLE_ARN": cost_world.BILLING_ROLE,
            "PORTAL_BILLING_READER_EXTERNAL_ID": cost_world.BILLING_EXTERNAL,
        }
        self.now = cost_world.COLLECTED

    def run(self, where: str, arn: str, **tags: str) -> None:
        """A Runtime in one of the two Regions, with the tags it carries (``agent_id="x"`` is ``agent-id``)."""
        control = self.eu if where == EU else self.us
        control.runtimes.append(runtime_bundle(arn, tags={k.replace("_", "-"): v for k, v in tags.items()}))

    def bill(self, amount: str, **tags: str) -> None:
        """Cost of the current month that carries these tags, somewhere in the account."""
        carried = {k.replace("_", "-"): v for k, v in tags.items()}
        self.ce.lines.append(Line(cost_world.TODAY, Decimal(amount), carried))

    def collect(self) -> None:
        settings = load_collector_settings(self.collector_env)
        Collector(settings, self.assumed, self.dynamo, now=lambda: self.now).run()  # type: ignore[arg-type]
        self.now += dt.timedelta(minutes=1)
        self.service.cache.clear()

    def cost(self, scope: ReadScope, arn: str) -> Any:
        return self.service.for_scope(scope).agent_cost(_id(arn))

    def get(self, path: str, claims: dict[str, str]) -> tuple[int, Any]:
        """One GET through the application, as a signed-in caller."""
        app = create_app()
        app.dependency_overrides[deps.get_service] = lambda: self.service
        app.dependency_overrides[config.get_settings] = lambda: self.settings
        response = Mangum(app, lifespan="off")(event(path, "GET", claims), None)
        return response["statusCode"], json.loads(response["body"])


def tagged_fleet(monkeypatch: pytest.MonkeyPatch) -> TwoRegions:
    """Scenario (a): a Runtime in the Region of ws1 that carries the two tags of the agent of ws2."""
    fleet = TwoRegions(monkeypatch)
    fleet.run(EU, ALPHA, agent_id="alpha-agent", tenant_id="ws1")
    fleet.run(EU, STRAY, agent_id="beta-agent", tenant_id="ws2")
    fleet.run(US, BETA, agent_id="beta-agent", tenant_id="ws2")
    fleet.bill("3.00", agent_id="alpha-agent", tenant_id="ws1")
    fleet.bill("500.00", agent_id="beta-agent", tenant_id="ws2")
    fleet.collect()
    return fleet


def bare_fleet(monkeypatch: pytest.MonkeyPatch, tenants: tuple[str, ...] = ("ws1", "ws2")) -> TwoRegions:
    """Scenario (b): no Runtime carries a tenant-id, and both tenants call their agent ``assistant``."""
    fleet = TwoRegions(monkeypatch, tenants)
    fleet.run(EU, BARE_ONE, agent_id="assistant")
    if "ws2" in tenants:
        fleet.run(US, BARE_TWO, agent_id="assistant")
    fleet.bill("3.00", agent_id="assistant")
    fleet.bill("500.00", agent_id="assistant")
    fleet.collect()
    return fleet


def figures(answer: Any) -> tuple[Any, ...]:
    return answer.month_to_date_usd, answer.previous_month_usd, answer.daily


def test_cost_1_a_runtime_that_carries_another_tenants_tags_is_not_shown_that_tenants_cost(monkeypatch):
    fleet = tagged_fleet(monkeypatch)
    # The developer of ws1 reads the Runtime: it runs in the Region of ws1, which the read scope decides by.
    assert _id(STRAY) in {e.agent.id for e in fleet.service.for_scope(WS1).inventory().agents}
    # Its cost is the whole cost of the agent of ws2 in the account. It is not shown, and neither is "no spend".
    answer = fleet.cost(WS1, STRAY)
    assert (answer.state, answer.detail) == ("not_attributable", view.NOT_ATTRIBUTABLE_DETAIL)
    assert figures(answer) == (None, None, [])
    assert "500" not in answer.model_dump_json()
    # The Runtime of ws2 itself is one the developer of ws1 does not read at all.
    with pytest.raises(Exception, match="Agent not found"):
        fleet.cost(WS1, BETA)
    # Twins: the tenant whose cost it is, a caller who holds both tenants, and a fleet reader are shown it.
    for scope in (WS2, BOTH, FLEET):
        shown = fleet.cost(scope, BETA)
        assert (shown.state, shown.month_to_date_usd) == ("ok", 500.0), scope
    for scope in (BOTH, FLEET):
        assert fleet.cost(scope, STRAY).month_to_date_usd == 500.0
    # Twin: a Runtime of ws1 that carries the tenant-id of ws1 is answered to ws1 as before.
    own = fleet.cost(WS1, ALPHA)
    assert (own.state, own.month_to_date_usd) == ("ok", 3.0)


def test_cost_1_cost_with_no_tenant_tag_in_an_account_of_two_tenants_is_not_one_tenants(monkeypatch):
    fleet = bare_fleet(monkeypatch)
    # 503.00 carries agent-id=assistant and no tenant-id: 3.00 of ws1 and 500.00 of ws2, in one row.
    for scope, arn in ((WS1, BARE_ONE), (WS2, BARE_TWO)):
        answer = fleet.cost(scope, arn)
        assert answer.state == "not_attributable" and figures(answer) == (None, None, []), scope
        assert "503" not in answer.model_dump_json()
    # What the other tenant bills later changes nothing the first is sent.
    before = fleet.cost(WS1, BARE_ONE).model_dump()
    fleet.bill("250.00", agent_id="assistant")
    fleet.collect()
    after = fleet.cost(WS1, BARE_ONE).model_dump()
    assert {k: v for k, v in after.items() if k != "collected_at"} == {
        k: v for k, v in before.items() if k != "collected_at"
    }
    # Twins: whoever holds every tenant of the account, and a fleet reader, are shown the row.
    assert fleet.cost(BOTH, BARE_ONE).month_to_date_usd == 753.0
    assert fleet.cost(FLEET, BARE_TWO).month_to_date_usd == 753.0


def test_cost_1_through_the_application_and_in_an_account_of_one_tenant_nothing_changes(monkeypatch):
    developer = {"sub": "dev-1", "cognito:groups": "[devs]"}  # developer, tenant ws1
    fleet = bare_fleet(monkeypatch)
    status, body = fleet.get(f"/cost/agents/{_id(BARE_ONE)}", developer)
    assert status == 200 and (body["state"], body["month_to_date_usd"], body["daily"]) == (
        "not_attributable",
        None,
        [],
    )
    assert body["detail"] == view.NOT_ATTRIBUTABLE_DETAIL and "503" not in json.dumps(body)
    # Twin: the same Runtime, tags and cost in an account that ws1 holds alone. The answer is the figure.
    alone = bare_fleet(monkeypatch, tenants=("ws1",))
    status, body = alone.get(f"/cost/agents/{_id(BARE_ONE)}", developer)
    assert status == 200 and (body["state"], body["month_to_date_usd"]) == ("ok", 503.0)


def test_cost_1_the_rule_is_decided_on_the_account_and_not_on_the_region():
    def told(tenant: str, account: str, region: str) -> dict[str, str]:
        reader = f"arn:aws:iam::{account}:role/agenticai-portal-reader"
        return {"tenantId": tenant, "agentId": f"{tenant}-agent", "environment": "nonprod"} | {
            "accountId": account,
            "region": region,
            "readerRoleArn": reader,
        }

    cells = load_settings(
        {
            **BASE_ENV,
            "PORTAL_CELLS": json.dumps(
                [told("ws1", SHARED, EU), told("ws2", SHARED, US), told("hub9", "333333333333", EU)]
            ),
        }
    ).cells
    # Several tenants in the account: the tag decides when it names one of them, else every one is needed.
    assert cost_tenants(cells, SHARED, "ws1") == {"ws1"} and cost_tenants(cells, SHARED, "ws2") == {"ws2"}
    assert cost_tenants(cells, SHARED, None) == {"ws1", "ws2"} == cost_tenants(cells, SHARED, "hub9")
    # One tenant in the account: that tenant, whatever the tag says.
    assert cost_tenants(cells, "333333333333", None) == {"hub9"} == cost_tenants(cells, "333333333333", "ws1")
    # An account with no cell: nobody but a fleet reader.
    assert cost_tenants(cells, "999999999999", "ws1") == frozenset()
    assert not WS1.holds_all(cost_tenants(cells, "999999999999", "ws1")) and FLEET.holds_all(frozenset())


def test_cost_1_a_withheld_answer_says_nothing_of_the_row(monkeypatch):
    """Whatever the row holds, and whether there is one: the answer is the same."""
    stored = collected()
    withheld = facts_of(ALPHA_FACTS, withheld=True)
    with_row = agent(stored, withheld)
    assert (with_row.state, figures(with_row)) == ("not_attributable", (None, None, []))
    without_row = agent(stored, replace(withheld, agent_tag="omega-agent"))
    assert without_row.state == "not_attributable"
    assert {with_row.detail, without_row.detail} == {view.NOT_ATTRIBUTABLE_DETAIL}
    # Twin: the same facts without the mark are the agent's figures, and "no spend" for the pair with no row.
    assert agent(stored, facts_of(ALPHA_FACTS)).month_to_date_usd == 3.75
    assert agent(stored, replace(facts_of(ALPHA_FACTS), agent_tag="omega-agent")).state == "no_spend"


# --- COST-2: an item of another collection is not added up under the last run's month -----------------------


def test_cost_2_an_item_the_last_run_did_not_read_is_not_counted_under_its_month():
    scene = Scene()
    # 20 September: both accounts are collected. The account of ws2 holds 900.00 for September.
    scene.now = dt.datetime(2026, 9, 20, 9, 0, tzinfo=dt.UTC)
    scene.ce[TWO].lines = [line("2026-09-10", "900.00", **tagged("beta-agent", "ws2"))]
    scene.budgets[TWO].budgets["agenticai-prod-ws2"] = budget("agenticai-prod-ws2", limit="777", value="ws2")
    scene.run()
    # Cost is taken off the cells of that account: the runs that follow name the other account alone.
    scene.cells = [c for c in scene.cells if c["accountId"] != TWO]
    scene.now = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
    scene.run()
    # Then cost is switched on again for it, and the read API reads its item before the next run.
    stored = cost_store.read(scene.dynamo, TABLE, [ONE, TWO])
    assert stored.accounts[TWO].month == "2026-09" and [a.account_id for a in stored.run.accounts] == [ONE]
    answer = summary(stored)
    assert (answer.state, answer.month) == ("ok", "2026-11")
    one, two = answer.accounts
    assert (two.account_alias, two.state, two.month_to_date_usd, two.previous_month_usd, two.collected_at) == (
        "place-two",
        "not_collected",
        None,
        None,
        None,
    )
    assert two.detail == "The collector has not read this account yet. It reads it at its next run."
    # The totals, the rows and the budgets are of the account the run read, and the answer says one is missing.
    assert answer.totals.model_dump() == {"month_to_date_usd": 34.9, "previous_month_usd": 34.0}
    assert {row.account_alias for row in answer.by_agent} == {"place-one"}
    assert "ws2" not in {row.value for row in answer.by_tenant}
    assert [b.name for b in answer.budgets] == ["agenticai-nonprod-hub9", "agenticai-nonprod-ws1"]
    assert "1 account(s) with a cost reader gave no figures, so their cost is in no total." in answer.warnings
    assert "900" not in answer.model_dump_json() and "777" not in answer.model_dump_json()
    # Twin: one run later the account is read again, and is in the totals of its month.
    scene.cells = [dict(c) for c in CELLS]
    scene.ce[TWO].lines = [line("2026-11-12", "8.50", **tagged("beta-agent", "ws2"))]
    scene.now += dt.timedelta(hours=12)
    scene.run()
    later = summary(cost_store.read(scene.dynamo, TABLE, [ONE, TWO]), now=scene.now)
    assert [a.state for a in later.accounts] == ["ok", "ok"] and later.totals.month_to_date_usd == 43.4


def test_cost_2_an_item_of_other_months_gives_no_figures_also_for_an_account_the_run_names():
    stored = collected()
    # The last run read the account and could not store it: what the table holds is of the months before.
    earlier = replace(stored.accounts[TWO], month="2026-10", previous_month="2026-09")
    listed = tuple(replace(a, stored=a.account_id != TWO) for a in stored.run.accounts)
    mixed = replace(stored, run=replace(stored.run, accounts=listed), accounts={**stored.accounts, TWO: earlier})
    answer = summary(mixed)
    two = answer.accounts[1]
    assert (two.state, two.error_code, two.month_to_date_usd, two.previous_month_usd) == (
        "error",
        "SnapshotOfOtherMonths",
        None,
        None,
    )
    assert two.detail == (
        "What is stored for this account is of other months than the last run's, so its figures are not shown "
        "with them. The next run that stores this account replaces it."
    )
    assert two.collected_at == earlier.collected_at
    assert answer.totals.model_dump() == {"month_to_date_usd": 34.9, "previous_month_usd": 34.0}
    assert not [said for said in answer.warnings if "from an earlier run" in said]
    assert not [b for b in answer.budgets if b.tenant_id == "ws2"]
    # Twin: an earlier item of the same two months is shown, and said to be from an earlier run.
    same = summary(replace(mixed, accounts=stored.accounts))
    assert same.accounts[1].state == "ok" and same.totals.month_to_date_usd == 43.4
    assert [said for said in same.warnings if "place-two: the figures shown for it are from an earlier run" in said]
    # The cost of one agent is the account's own, under the account's own months, as before.
    beta = facts_of(
        replace(ALPHA_FACTS, agent_id="recBeta00001", account_id=TWO, agent_tag="beta-agent", tenant_tag="ws2")
    )
    shown = agent(mixed, beta)
    assert (shown.state, shown.month, shown.previous_month) == ("ok", "2026-10", "2026-09")


# --- COST-3: a reading that was cut names no group ------------------------------------------------------------


def cut_scene(page_size: int | None) -> Scene:
    """Six agents of ws2 with 10.00 in October and 7.00 in November.

    With two groups to a page, ten of the twelve groups are read: October whole, and four of November.
    """
    scene = Scene()
    scene.payer.tags = dict.fromkeys(cost_world.TAGS, ("Active", "2026-09-01T00:00:00Z"))
    for ce in scene.ce.values():
        ce.active_since = None
    scene.ce[TWO].lines = [
        line(day, amount, **tagged(f"agent-{n}", "ws2"))
        for day, amount in (("2026-10-12", "10.00"), ("2026-11-12", "7.00"))
        for n in range(6)
    ]
    scene.ce[TWO].page_size = page_size
    return scene


def fifth(cells: Any = READ_CELLS) -> Any:
    return facts_of(replace(ALPHA_FACTS, agent_id="agent-5", account_id=TWO, agent_tag="agent-5", tenant_tag="ws2"))


def test_cost_3_a_group_of_a_reading_that_was_cut_is_not_shown_as_a_figure():
    stored = collected(cut_scene(page_size=2))
    table = stored.accounts[TWO].by_agent
    assert table.complete is False and table.unread == (Decimal("0"), Decimal("14.00"))
    # The row the collector kept for the sixth agent: October as it was read, and 0 for the November it was not.
    (row,) = [r for r in table.rows if r.first == "agent-5"]
    assert (row.previous, row.current) == (Decimal("10.00"), Decimal("0"))
    answer = agent(stored, fifth())
    assert (answer.state, answer.detail) == ("account_unreadable", view.READING_CUT_DETAIL)
    assert (answer.month_to_date_usd, answer.previous_month_usd, answer.daily) == (None, None, [])
    # An agent whose two months were both read is not shown either: nothing says which groups are whole.
    first = facts_of(replace(ALPHA_FACTS, agent_id="agent-0", account_id=TWO, agent_tag="agent-0", tenant_tag="ws2"))
    assert agent(stored, first).state == "account_unreadable"
    # The fleet answer names no group of that account: its tagged cost is one row "other", and the totals are whole.
    fleet = summary(stored)
    two = [r for r in fleet.by_agent if r.account_alias == "place-two"]
    assert [(r.agent_tag, r.folded, r.previous_month_usd, r.month_to_date_usd) for r in two] == [
        ("other", True, 60.0, 28.0)
    ]
    assert "ws2" not in {r.value for r in fleet.by_tenant}
    other = next(r for r in fleet.by_tenant if r.folded)
    assert (other.value, other.month_to_date_usd) == ("other", 28.0)
    assert fleet.accounts[1].month_to_date_usd == 42.0 and fleet.truncated is True
    assert (fleet.allocation["agent"].allocated_usd, fleet.allocation["agent"].not_read_usd) == (4.9 + 28.0, 14.0)
    # The other account was read whole: its groups are listed as before.
    assert {r.agent_tag for r in fleet.by_agent if r.account_alias == "place-one"} == {"alpha-agent", "hub-tools"}


def test_cost_3_twin_a_whole_reading_of_the_same_account_shows_every_group():
    stored = collected(cut_scene(page_size=None))
    assert stored.accounts[TWO].by_agent.complete is True
    answer = agent(stored, fifth())
    assert (answer.state, answer.month_to_date_usd, answer.previous_month_usd) == ("ok", 7.0, 10.0)
    fleet = summary(stored)
    two = [r for r in fleet.by_agent if r.account_alias == "place-two"]
    assert sorted(r.agent_tag for r in two) == [f"agent-{n}" for n in range(6)] and fleet.truncated is False
    # More groups than are kept as rows, all of them read: a kept row is a figure, a missing one is not "no spend".
    table = stored.accounts[TWO].by_agent
    kept = replace(table, rows=tuple(r for r in table.rows if r.first != "agent-5"), dropped=1)
    dropped = replace(stored, accounts={**stored.accounts, TWO: replace(stored.accounts[TWO], by_agent=kept)})
    assert (agent(dropped, fifth()).state, agent(dropped, fifth()).detail) == (
        "account_unreadable",
        view.ROWS_NOT_KEPT_DETAIL,
    )
    first = facts_of(replace(ALPHA_FACTS, agent_id="agent-0", account_id=TWO, agent_tag="agent-0", tenant_tag="ws2"))
    assert agent(dropped, first).month_to_date_usd == 7.0


# --- COST-6: an amount no cost can be ----------------------------------------------------------------------


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> w.World:
    return w.World(monkeypatch)


def rewrite(world: w.World, account: str, **changes: Any) -> None:
    """Change the stored document of one account, as whoever can write the table as the collector could."""
    item = world.dynamo.items[(f"COST#ACCOUNT#{account}", "LATEST")]
    item["data"] = {"S": json.dumps({**json.loads(item["data"]["S"]), **changes})}
    world.service.cache.clear()


def test_cost_6_a_stored_amount_no_cost_can_be_is_a_state_of_the_account_and_never_an_error_answer(world):
    alpha = f"/cost/agents/{w.REC_ALPHA}"
    rewrite(world, w.PLACE_ONE, total=["9" * 23, "1.00"])
    status, body = world.get("/cost/summary", w.FINOPS)
    assert status == 200 and body["state"] == "ok", body
    one, two = body["accounts"]
    assert (one["state"], one["error_code"], one["month_to_date_usd"], two["state"]) == (
        "error",
        "SnapshotNotReadable",
        None,
        "ok",
    )
    assert body["totals"]["month_to_date_usd"] == 42.75
    status, body = world.get(alpha, w.DEV1)
    assert status == 200 and (body["state"], body["month_to_date_usd"]) == ("account_unreadable", None)
    # Twin: the largest amount that is read is read, added up and shown.
    rewrite(world, w.PLACE_ONE, total=["999999999999999.5", "35.75"])
    status, body = world.get("/cost/summary", w.FINOPS)
    assert status == 200 and body["accounts"][0]["previous_month_usd"] == 999999999999999.5
    other = Decimal(str(body["accounts"][1]["previous_month_usd"]))
    assert other > 0 and body["totals"]["previous_month_usd"] == float(Decimal("999999999999999.5") + other)
    assert world.get(alpha, w.DEV1)[1]["state"] == "ok"


def test_cost_6_no_amount_of_the_stored_form_fails_to_round_and_no_other_form_is_taken():
    # The digits a figure can have never run out, whatever is added up.
    assert view.usd(Decimal("9" * 23)) == float("9" * 23)
    assert view.usd(Decimal("9" * 15) * 4000) == float(Decimal("9" * 15) * 4000)
    assert view.usd(Decimal("0.0000005")) == 0.0 and view.usd(Decimal("0.0000015")) == 0.000002  # half to even
    assert snap._amount("9" * 15 + "." + "1" * 30, "x") > 0
    for refused in ("9" * 16, "1e3", "NaN", "-" + "9" * 16, "1.", ".5", ""):
        with pytest.raises(snap.SnapshotError):
            snap._amount(refused, "x")
    assert snap._amount("-12.50", "x") == Decimal("-12.50")
    # The collector takes no amount of another form from a service: it would store what is not read back.
    with pytest.raises(costexplorer.MalformedAnswer):
        costexplorer._amount({"UnblendedCost": {"Amount": "9" * 16, "Unit": "USD"}})
    assert costexplorer._amount({"UnblendedCost": {"Amount": "9" * 15, "Unit": "USD"}})[0] == Decimal("9" * 15)
    assert budgets_reader._spend({"Amount": "9" * 16, "Unit": "USD"}) == (None, None)
    assert budgets_reader._spend({"Amount": "100.0", "Unit": "USD"}) == (Decimal("100.0"), "USD")
    scene = Scene()
    scene.ce[ONE].lines.append(line("2026-11-30", "9" * 16, **tagged("alpha-agent", "ws1")))
    scene.run()
    assert (scene.account(ONE).outcome, scene.account(ONE).error_code) == ("error", "MalformedAnswer")
    assert scene.account(TWO).outcome == "ok"


# --- COST-7: a budget that is not monthly ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "period"),
    [("QUARTERLY", "a quarter"), ("ANNUALLY", "a year"), ("DAILY", "a day"), ("CUSTOM", "one of its own")],
)
def test_cost_7_a_budget_that_is_not_monthly_shows_no_figure_and_says_its_period(unit, period):
    scene = Scene()
    scene.budgets[ONE].budgets["agenticai-nonprod-ws1"]["TimeUnit"] = unit
    stored = collected(scene)
    (read,) = [b for b in stored.accounts[ONE].budgets if b.name == "agenticai-nonprod-ws1"]
    assert (read.state, read.time_unit, read.limit, read.actual) == ("ok", unit, Decimal("100"), Decimal("40.5"))
    said = (
        f"The budget is not a monthly one: its period is {period}. Every figure here is of a month, so the figures "
        "of this budget are not shown beside them."
    )
    for row in (
        next(b for b in summary(stored).budgets if b.name == "agenticai-nonprod-ws1"),
        agent(stored).budget,
    ):
        assert (row.state, row.limit_usd, row.actual_usd, row.forecast_usd, row.used_pct) == (
            "ok",
            None,
            None,
            None,
            None,
        )
        assert row.note == said and row.filter_tag_key == "application-id"
    assert "100.0" not in agent(stored).budget.model_dump_json()


def test_cost_7_twins_a_monthly_budget_has_its_figures_and_one_that_states_no_period_has_none():
    monthly = collected()
    row = next(b for b in summary(monthly).budgets if b.name == "agenticai-nonprod-ws1")
    assert (row.limit_usd, row.actual_usd, row.forecast_usd, row.used_pct, row.note) == (100.0, 40.5, 81.0, 40.5, None)
    assert agent(monthly).budget.limit_usd == 100.0
    scene = Scene()
    del scene.budgets[ONE].budgets["agenticai-nonprod-ws1"]["TimeUnit"]
    unstated = next(b for b in summary(collected(scene)).budgets if b.name == "agenticai-nonprod-ws1")
    assert (unstated.limit_usd, unstated.note) == (None, view.BUDGET_PERIOD_UNKNOWN)
    assert snap.BUDGET_MONTHLY == "MONTHLY" and set(view.BUDGET_PERIODS) == {"DAILY", "QUARTERLY", "ANNUALLY", "CUSTOM"}


# --- COST-4: an account is stored as soon as it was read, and the time is watched before every request ------


def stored_now(scene: Scene, account: str) -> bool:
    return (f"COST#ACCOUNT#{account}", "LATEST") in scene.dynamo.items


def held_back(scene: Scene, account: str, then: Any = lambda: None) -> list[bool]:
    """Make the first request of one account wait until the other account's item is stored, or two seconds.

    Returns a list that then holds whether the other item was there. ``then`` is called before the request is answered.
    """
    other = TWO if account == ONE else ONE
    seen: list[bool] = []
    answer = scene.ce[account].get_cost_and_usage

    def slow(**kwargs: Any) -> Any:
        if not seen:
            deadline = time.monotonic() + 2
            while not stored_now(scene, other) and time.monotonic() < deadline:
                time.sleep(0.01)
            seen.append(stored_now(scene, other))
            then()
        return answer(**kwargs)

    scene.ce[account].get_cost_and_usage = slow
    return seen


def test_cost_4_what_was_read_for_one_account_is_stored_while_another_is_still_being_read():
    scene = Scene()
    seen = held_back(scene, ONE)
    run = scene.run()
    # The item of the quick account was in the table while the slow one had not yet been answered once.
    assert seen == [True]
    assert [a.outcome for a in run.accounts] == ["ok", "ok"] and scene.account(ONE).outcome == "ok"


def test_cost_4_an_account_the_time_runs_out_on_is_not_reached_and_the_others_are_stored():
    scene = Scene()
    left = {"seconds": 120.0}
    # The first request of the slow account takes so long that the function has 40 seconds left after it.
    held_back(scene, ONE, then=lambda: left.update(seconds=40.0))
    run = scene.collector().run(lambda: left["seconds"])
    assert {a.account_id: (a.outcome, a.stored) for a in run.accounts} == {
        ONE: ("not_reached", True),
        TWO: ("ok", True),
    }
    one = scene.account(ONE)
    # Its second reading was not begun. What it had read before is kept: the budgets, and the one request it sent.
    assert (one.outcome, one.error_code, one.total, one.by_agent, one.requests) == ("not_reached", None, None, None, 1)
    assert len(scene.ce[ONE].requests) == 1 and [b.state for b in one.budgets] == ["not_found", "ok"]
    assert scene.account(TWO).total == (Decimal("6.00"), Decimal("8.50"))
    # The run is stored, with the tag status, and counts the requests that were sent.
    assert scene.stored().run == run and run.payer_reader == "ok" and run.requests == 1 + 3 + 1
    answer = summary(scene.stored())
    assert (answer.accounts[0].state, answer.accounts[0].detail) == (
        "not_reached",
        "The collector's run ended before it came to this account. The next run reads it.",
    )
    assert answer.totals.month_to_date_usd == 8.5
    # Twin: with time to spare the same account is read whole.
    scene.now += dt.timedelta(hours=12)
    assert [a.outcome for a in scene.collector().run(lambda: 120.0).accounts] == ["ok", "ok"]


def test_cost_4_no_budget_is_asked_for_and_no_page_is_followed_once_the_time_is_out():
    scene = Scene()
    collector = scene.collector()
    one = collector.settings.accounts[0]
    when = collector_module.periods(scene.now.date())
    asked = len(scene.budgets[ONE].requests)
    found = collector._budgets(one, "us-east-1", lambda: False)
    assert [(b.name, b.state, b.error_code) for b in found] == [
        ("agenticai-nonprod-hub9", "error", "RunEnded"),
        ("agenticai-nonprod-ws1", "error", "RunEnded"),
    ]
    assert len(scene.budgets[ONE].requests) == asked
    row = view._budget_row(found[1], "place-one", {})
    assert (row.note, row.limit_usd) == ("The budget could not be read (RunEnded).", None)
    # A reading of several pages stops before the page the time runs out at.
    scene.ce[TWO].lines = [line("2026-11-12", "1.00", **tagged(f"agent-{n}", "ws2")) for n in range(8)]
    scene.ce[TWO].page_size = 2
    answers = iter([True, True, True, False])  # the account, its budget, the first page; not the second
    two = collector.collect_account(collector.settings.accounts[1], when, lambda: next(answers))
    assert (two.outcome, two.requests, len(scene.ce[TWO].requests)) == ("not_reached", 1, 1)
    # Twin: with time for every request the budgets are read and the reading is followed to its end.
    assert [b.state for b in collector._budgets(one, "us-east-1")] == ["not_found", "ok"]
    whole = collector.collect_account(collector.settings.accounts[1], when)
    assert (whole.outcome, whole.by_agent.complete, whole.requests) == ("ok", True, 4 + 1 + 4)


def test_cost_4_the_payer_account_is_not_asked_with_too_little_time_left_and_the_run_is_still_stored():
    scene = Scene()
    run = scene.collector().run(lambda: 20.0)
    assert (run.payer_reader, run.requests, scene.payer.requests) == ("RunEnded", 0, [])
    assert {a.outcome for a in run.accounts} == {"not_reached"} and scene.stored().run == run
    assert {(t.status, t.source) for t in run.tags} == {("unknown", "none")}
    assert any("(RunEnded)" in said for said in summary(scene.stored()).warnings)
    # Twin: with a little more than that it is asked, as it is whenever no clock is watched.
    scene.now += dt.timedelta(hours=12)
    assert scene.collector().run(lambda: 20.5).payer_reader == "ok" and len(scene.payer.requests) == 1
    scene.now += dt.timedelta(hours=12)
    assert scene.collector().run(None).payer_reader == "ok" and len(scene.payer.requests) == 2
    assert collector_module.TAG_RESERVE_SECONDS == 20.0 < collector_module.RESERVE_SECONDS


def test_cost_4_each_run_begins_where_the_run_before_ended(monkeypatch):
    order = collector_module.run_order
    assert order([], 7) == [] and order(["a"], 7) == ["a"]
    assert [order(["a", "b"], n) for n in range(3)] == [["a", "b"], ["b", "a"], ["a", "b"]]
    five = list("abcde")
    runs = [order(five, n) for n in range(6)]
    assert runs[0] == five and all(sorted(run) == five for run in runs)
    for before, after in zip(runs, runs[1:], strict=False):
        # The two accounts a run came to last are the first two of the next.
        assert after[:2] == before[-2:], (before, after)
    # Through the collector, one account at a time: the account the first run did not come to is read by the next.
    monkeypatch.setattr(collector_module, "ACCOUNT_WORKERS", 1)
    scene = Scene()
    left = {"seconds": 120.0}

    def out_of_time_after_one_account() -> None:
        """The function's time is out once three requests were answered: one account's three readings."""
        left["seconds"] = 120.0
        sent = {"count": 0}
        for explorer in scene.ce.values():
            answer = type(explorer).get_cost_and_usage.__get__(explorer)

            def counted(answer: Any = answer, **kwargs: Any) -> Any:
                sent["count"] += 1
                if sent["count"] == 3:
                    left["seconds"] = 10.0
                return answer(**kwargs)

            explorer.get_cost_and_usage = counted

    out_of_time_after_one_account()
    first = scene.collector().run(lambda: left["seconds"])
    reached = {a.account_id: a.outcome for a in first.accounts}
    assert sorted(reached.values()) == ["not_reached", "ok"]
    missed = next(account for account, outcome in reached.items() if outcome == "not_reached")
    scene.now += dt.timedelta(hours=12)
    out_of_time_after_one_account()
    second = scene.collector().run(lambda: left["seconds"])
    assert {a.account_id: a.outcome for a in second.accounts}[missed] == "ok"
    assert sorted(a.outcome for a in second.accounts) == ["not_reached", "ok"]
    # The run names the accounts in the order of the configuration, whatever order they were read in.
    assert [a.account_id for a in first.accounts] == [ONE, TWO] == [a.account_id for a in second.accounts]


# --- COST-5: a request to AWS Cost Explorer is sent once -----------------------------------------------------


def real_clients(**more: Any) -> aws_session.AwsClients:
    """The real client factory, with the role already assumed. No request leaves it: none is sent in these tests."""
    boto = boto3.session.Session(region_name="eu-west-1", aws_access_key_id="test", aws_secret_access_key="test")
    clients = aws_session.AwsClients(session=boto, home_region="eu-west-1", session_name="portal-cost", **more)
    held = {"AccessKeyId": "test-access-key-id", "SecretAccessKey": "s" * 40, "SessionToken": "token"}  # noqa: S106
    clients._credentials_for = lambda *args, **kwargs: held  # type: ignore[method-assign]
    return clients


def refusing(client: Any) -> list[str]:
    """Answer every request of a client with a server error before it is sent, and list the attempts."""
    attempts: list[str] = []

    def fail(request: Any, **kwargs: Any) -> AWSResponse:
        attempts.append(request.url)
        response = AWSResponse(request.url, 500, {}, None)
        response._content = b'{"__type": "InternalFailure", "message": "refused by the test"}'
        return response

    client.meta.events.register("before-send", fail)
    return attempts


def test_cost_5_a_request_to_cost_explorer_that_fails_is_not_sent_again(monkeypatch):
    monkeypatch.setattr("botocore.endpoint.time.sleep", lambda seconds: None)  # the SDK's wait between two tries
    role = cost_world.cost_role(ONE)
    once = real_clients(assumed_config=aws_session.ONE_ATTEMPT_CONFIG)
    explorer = once.assumed(role, cost_world.EXTERNAL, "us-east-1", "ce")
    assert explorer.meta.config.retries == {"total_max_attempts": 1, "mode": "standard"}
    assert (
        once.assumed(role, cost_world.EXTERNAL, "us-east-1", "budgets").meta.config.retries["total_max_attempts"] == 1
    )
    attempts, counted = refusing(explorer), []
    asked = {"account_id": ONE, "start": dt.date(2026, 10, 1), "end": dt.date(2026, 12, 1)}
    with pytest.raises(Exception, match="InternalFailure"):
        costexplorer.grouped(
            explorer,
            **asked,
            granularity="MONTHLY",
            tag_keys=("agent-id", "tenant-id"),
            on_request=lambda: counted.append(1),
        )
    # One request reached the service, and one is what the run counts and stores.
    assert (len(attempts), len(counted)) == (1, 1)
    # The timeouts are the ones every client has: a request that hangs ends within them, once.
    assert (explorer.meta.config.connect_timeout, explorer.meta.config.read_timeout) == (3, 10)
    # Twin: the clients of every other function send a request that fails up to four times, as before.
    plain = real_clients().assumed(role, cost_world.EXTERNAL, "us-east-1", "ce")
    again = refusing(plain)
    with pytest.raises(Exception, match="InternalFailure"):
        costexplorer.totals(plain, **asked)
    assert len(again) == 4 and plain.meta.config.retries["total_max_attempts"] == 4
    # The function's own clients, and the request that assumes a role, keep their retries.
    assert once.platform("dynamodb", "eu-west-1").meta.config.retries["total_max_attempts"] == 4
    assert once.platform("sts", "eu-west-1").meta.config.retries["total_max_attempts"] == 4


def test_cost_5_an_account_whose_reading_fails_is_stored_with_the_one_request_that_was_sent():
    scene = Scene()
    scene.ce[ONE].fail[1] = client_error("LimitExceededException")
    run = scene.run()
    one = scene.account(ONE)
    assert (one.outcome, one.error_code, one.requests, len(scene.ce[ONE].requests)) == (
        "error",
        "LimitExceededException",
        1,
        1,
    )
    # 1 for the account that failed, 3 for the other, 1 for the tag status: what was sent is what is counted.
    assert run.requests == 5 == len(scene.ce[ONE].requests) + len(scene.ce[TWO].requests) + len(scene.payer.requests)
    # Twin: the next run is the retry.
    del scene.ce[ONE].fail[1]
    scene.now += dt.timedelta(hours=12)
    assert [a.outcome for a in scene.run().accounts] == ["ok", "ok"]
