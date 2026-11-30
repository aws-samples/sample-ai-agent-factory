# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""How the snapshot is shown: every state of the two answers, and whose a row of cost is. Pure, no AWS call.

The snapshots are the collector's own, made by a run over the two accounts
of ``tests/cost_scene.py``, so what is shown is what a collection stores.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from portal_api.config import Cell, load_settings
from portal_api.cost import snapshot as snap
from portal_api.cost import view
from portal_api.cost.view import AgentFacts, RuntimeFacts, Source
from portal_api.models.cost import AgentCost, CostSummary, ResourceTagCoverage
from portal_api.models.portal import ReadScopeInfo
from tests.conftest import BASE_ENV
from tests.cost_scene import ACTIVATED_AT, CELLS, NOW, ONE, TAGS, TWO, Scene, cell, line, tagged
from tests.fakes import client_error

THIRD = "444444444444"
FLEET = ReadScopeInfo(mode="fleet", tenants=[])
LATER = NOW + dt.timedelta(hours=1)
# The en dash and the em dash: no sentence of the portal holds either.
DASHES = {"\u2013", "\u2014"}


def cells_of(*cells: dict[str, Any], cost: tuple[str, ...] = (ONE, TWO)) -> tuple[Cell, ...]:
    """Cells as the read function is told them: a flag for an account with a cost reader, and no role."""
    told = [{k: v for k, v in c.items() if k != "costRoleArn"} | {"cost": c["accountId"] in cost} for c in cells]
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(told)}).cells


READ_CELLS = cells_of(*CELLS)
ALPHA = RuntimeFacts(
    "recAlpha0001", f"arn:aws:bedrock-agentcore:eu-west-1:{ONE}:runtime/alpha", ONE, "alpha-agent", "ws1"
)
HUB = RuntimeFacts("hubtools-HHHH", f"arn:aws:bedrock-agentcore:eu-west-1:{ONE}:runtime/hub", ONE, "hub-tools", "hub9")
BETA = RuntimeFacts("recBeta00001", f"arn:aws:bedrock-agentcore:eu-west-1:{TWO}:runtime/beta", TWO, "beta-agent", "ws2")
RUNTIMES = (ALPHA, HUB, BETA)


def collected(scene: Scene | None = None) -> snap.Stored:
    scene = scene or Scene()
    scene.run()
    return scene.stored()


@pytest.fixture
def stored() -> snap.Stored:
    return collected()


def summary(
    stored: snap.Stored | None,
    cells: tuple[Cell, ...] = READ_CELLS,
    runtimes: tuple[RuntimeFacts, ...] = RUNTIMES,
    now: dt.datetime = LATER,
    configured: bool = True,
    error_code: str | None = None,
) -> CostSummary:
    source = Source(configured=configured, stored=stored, error_code=error_code)
    return view.summary(source, cells, runtimes, ResourceTagCoverage(), FLEET, now)


def facts_of(runtime: RuntimeFacts, cells: tuple[Cell, ...] = READ_CELLS, **changes: Any) -> AgentFacts:
    tenant = runtime.tenant_tag
    base = AgentFacts(
        agent_id=runtime.agent_id,
        has_runtime=True,
        account_id=runtime.account_id,
        agent_tag=runtime.agent_tag,
        tenant_tag=tenant,
        budget_cell=next((c for c in cells if c.tenant_id == tenant and c.account_id == runtime.account_id), None),
        shared_with=0,
    )
    return replace(base, **changes)


def agent(
    stored: snap.Stored | None,
    facts: AgentFacts | None = None,
    cells: tuple[Cell, ...] = READ_CELLS,
    now: dt.datetime = LATER,
    configured: bool = True,
    error_code: str | None = None,
) -> AgentCost:
    source = Source(configured=configured, stored=stored, error_code=error_code)
    return view.agent_cost(source, cells, facts or facts_of(ALPHA, cells), now)


def figures(answer: AgentCost) -> tuple[Any, ...]:
    return answer.month_to_date_usd, answer.previous_month_usd, answer.daily


# --- the cost of the fleet -------------------------------------------------------------------------------


def test_the_fleet_answer_of_a_collection(stored):
    answer = summary(stored)
    assert (answer.state, answer.detail) == ("ok", None)
    assert (answer.collected_at, answer.interval_hours) == ("2026-11-30T09:00:00.000000Z", 12)
    assert (answer.month, answer.previous_month, answer.currency, answer.metric) == (
        "2026-11",
        "2026-10",
        "USD",
        "UnblendedCost",
    )
    assert answer.excludes == ["Credit", "Refund", "Tax"] and answer.estimated is True
    assert answer.lag_note == view.LAG_NOTE and answer.read_scope == FLEET
    assert [a.model_dump() for a in answer.accounts] == [
        {
            "account_alias": "place-one",
            "account": "********2222",
            "state": "ok",
            "error_code": None,
            "detail": None,
            "collected_at": "2026-11-30T09:00:00.000000Z",
            "month_to_date_usd": 34.9,
            "previous_month_usd": 34.0,
            "cells": ["hub9/hub-tools/nonprod", "ws1/alpha-agent/nonprod"],
        },
        {
            "account_alias": "place-two",
            "account": "********3333",
            "state": "ok",
            "error_code": None,
            "detail": None,
            "collected_at": "2026-11-30T09:00:00.000000Z",
            "month_to_date_usd": 8.5,
            "previous_month_usd": 6.0,
            "cells": ["ws2/beta-agent/prod"],
        },
    ]
    assert answer.accounts_without_cost_reader == []
    assert answer.totals.model_dump() == {"month_to_date_usd": 43.4, "previous_month_usd": 40.0}
    assert answer.truncated is False
    # No full account id anywhere in the answer.
    text = answer.model_dump_json()
    assert ONE not in text and TWO not in text


def test_the_tags_of_the_fleet_answer(stored):
    answer = summary(stored)
    assert [t.model_dump() for t in answer.tags] == [
        {
            "key": key,
            "status": "active",
            "source": "payer",
            "what_to_do": None,
            "active_since": ACTIVATED_AT,
            "grouped": key != "environment",
        }
        for key in TAGS
    ]
    # The tags became active inside the two months that are shown: that is said, once.
    assert answer.warnings == [
        "The cost allocation tag(s) agent-id, tenant-id, application-id, cost-centre became active on 2026-10-29. "
        "Cost that was billed before that day carries none of their values and is counted as unallocated, unless "
        "a backfill was requested in the payer account."
    ]
    # Twin: tags that were active before the previous month began need no such sentence.
    earlier = Scene()
    earlier.payer.tags = dict.fromkeys(TAGS, ("Active", "2026-09-30T23:59:59Z"))
    assert summary(collected(earlier)).warnings == []


def test_the_allocation_of_the_fleet_answer(stored):
    answer = summary(stored)
    assert {name: a.model_dump() for name, a in answer.allocation.items()} == {
        "agent": {
            "tag_key": "agent-id",
            "available": True,
            "allocated_usd": 13.4,
            "unallocated_usd": 30.0,
            "not_read_usd": 0.0,
            "coverage_pct": 30.9,
        },
        "tenant": {
            "tag_key": "tenant-id",
            "available": True,
            "allocated_usd": 13.0,
            "unallocated_usd": 30.4,
            "not_read_usd": 0.0,
            "coverage_pct": 30.0,
        },
        "application": {
            "tag_key": "application-id",
            "available": True,
            "allocated_usd": 13.0,
            "unallocated_usd": 30.4,
            "not_read_usd": 0.0,
            "coverage_pct": 30.0,
        },
        "cost_centre": {
            "tag_key": "cost-centre",
            "available": True,
            "allocated_usd": 13.0,
            "unallocated_usd": 30.4,
            "not_read_usd": 0.0,
            "coverage_pct": 30.0,
        },
    }
    # Allocated, unallocated and not read add up to the total, for every dimension.
    for allocation in answer.allocation.values():
        parts = allocation.allocated_usd + allocation.unallocated_usd + allocation.not_read_usd
        assert parts == pytest.approx(answer.totals.month_to_date_usd, abs=1e-6)


def test_the_rows_of_the_fleet_answer(stored):
    answer = summary(stored)
    assert [r.model_dump() for r in answer.by_agent] == [
        {
            "agent_tag": "beta-agent",
            "tenant_tag": "ws2",
            "account_alias": "place-two",
            "agent_ref": "recBeta00001",
            "month_to_date_usd": 8.5,
            "previous_month_usd": 6.0,
            "folded": False,
        },
        {
            "agent_tag": "alpha-agent",
            "tenant_tag": "ws1",
            "account_alias": "place-one",
            "agent_ref": "recAlpha0001",
            "month_to_date_usd": 3.75,
            "previous_month_usd": 3.0,
            "folded": False,
        },
        {
            "agent_tag": "hub-tools",
            "tenant_tag": "hub9",
            "account_alias": "place-one",
            "agent_ref": "hubtools-HHHH",
            "month_to_date_usd": 0.75,
            "previous_month_usd": 1.0,
            "folded": False,
        },
        # Cost that carries the agent's id and no tenant: its own row, and no agent's.
        {
            "agent_tag": "alpha-agent",
            "tenant_tag": None,
            "account_alias": "place-one",
            "agent_ref": None,
            "month_to_date_usd": 0.4,
            "previous_month_usd": 0.0,
            "folded": False,
        },
    ]
    expected = [("ws2", 8.5, 6.0), ("ws1", 3.75, 3.0), ("hub9", 0.75, 1.0)]
    assert [(r.value, r.month_to_date_usd, r.previous_month_usd) for r in answer.by_tenant] == expected
    assert [(r.value, r.month_to_date_usd, r.previous_month_usd) for r in answer.by_application] == expected
    assert [r.value for r in answer.by_cost_centre] == ["cc-ws2", "cc-ws1", "cc-hub9"]
    assert not [
        r for rows in (answer.by_tenant, answer.by_application, answer.by_cost_centre) for r in rows if r.folded
    ]


def test_a_row_is_an_agents_only_in_its_own_account_and_with_both_of_its_tags(stored):
    def refs(*runtimes: RuntimeFacts) -> dict[tuple[str, str | None, str], str | None]:
        rows = summary(stored, runtimes=runtimes).by_agent
        return {(r.agent_tag, r.tenant_tag, r.account_alias): r.agent_ref for r in rows}

    place = ("alpha-agent", "ws1", "place-one")
    assert refs(ALPHA)[place] == "recAlpha0001"
    # The same two tags on a Runtime of another account: not this row's agent.
    assert refs(replace(ALPHA, account_id=TWO))[place] is None
    # The same agent-id under another tenant, or with no tenant tag: not this row's agent.
    assert refs(replace(ALPHA, tenant_tag="hub9"))[place] is None
    assert refs(replace(ALPHA, tenant_tag=None))[place] is None
    # A Runtime with no tenant tag is the agent of the row that carries none.
    assert refs(replace(ALPHA, tenant_tag=None))[("alpha-agent", None, "place-one")] == "recAlpha0001"
    # Two agents with the same two tags in one account: the row is of both, and links to neither.
    assert refs(ALPHA, replace(ALPHA, agent_id="recOther0001", runtime_arn="arn:other"))[place] is None
    # A Runtime with no agent-id tag is no row's agent.
    assert set(refs(replace(ALPHA, agent_tag=None)).values()) == {None}


def test_the_budgets_of_the_fleet_answer(stored):
    answer = summary(stored)
    assert [b.model_dump() for b in answer.budgets] == [
        {
            "name": "agenticai-nonprod-hub9",
            "account_alias": "place-one",
            "tenant_id": "hub9",
            "environment": "nonprod",
            "state": "not_found",
            "error_code": None,
            "limit_usd": None,
            "actual_usd": None,
            "forecast_usd": None,
            "used_pct": None,
            "filter_tag_key": None,
            "filter_tag_status": None,
            "note": "The account has no budget named agenticai-nonprod-hub9. The cell's Workload stack creates one "
            "when it is given a notification address.",
        },
        {
            "name": "agenticai-nonprod-ws1",
            "account_alias": "place-one",
            "tenant_id": "ws1",
            "environment": "nonprod",
            "state": "ok",
            "error_code": None,
            "limit_usd": 100.0,
            "actual_usd": 40.5,
            "forecast_usd": 81.0,
            "used_pct": 40.5,
            "filter_tag_key": "application-id",
            "filter_tag_status": "active",
            "note": None,
        },
        {
            "name": "agenticai-prod-ws2",
            "account_alias": "place-two",
            "tenant_id": "ws2",
            "environment": "prod",
            "state": "not_found",
            "error_code": None,
            "limit_usd": None,
            "actual_usd": None,
            "forecast_usd": None,
            "used_pct": None,
            "filter_tag_key": None,
            "filter_tag_status": None,
            "note": "The account has no budget named agenticai-prod-ws2. The cell's Workload stack creates one "
            "when it is given a notification address.",
        },
    ]


def budget_row(status: str | None = "active", **budget: Any) -> Any:
    found = snap.BudgetRead(
        **{
            "name": "agenticai-nonprod-ws1",
            "tenant_id": "ws1",
            "environment": "nonprod",
            "state": "ok",
            "limit": Decimal("100"),
            "actual": Decimal("25"),
            "forecast": None,
            "unit": "USD",
            "time_unit": "MONTHLY",  # the budget the blueprint creates, as the collector stores it
            "filter_tag_keys": ("application-id",),
            **budget,
        }
    )
    statuses = {} if status is None else {"application-id": snap.TagStatus("application-id", status, "payer")}
    return view._budget_row(found, "place-one", statuses)


def test_what_a_budget_row_says():
    plain = budget_row()
    assert (plain.limit_usd, plain.actual_usd, plain.forecast_usd, plain.used_pct, plain.note) == (
        100.0,
        25.0,
        None,
        25.0,
        None,
    )
    # A budget that filters on a tag that is not active counts no spend: said beside its figures.
    for status in ("inactive", "not_seen"):
        row = budget_row(status)
        assert (row.filter_tag_status, row.note, row.actual_usd) == (status, view.BUDGET_FILTER_NOT_ACTIVE, 25.0)
    unknown = budget_row("unknown")
    assert unknown.note == view.BUDGET_FILTER_UNKNOWN.format(key="application-id")
    # A tag the portal keeps no status of is unknown, never taken for active.
    assert budget_row(None, filter_tag_keys=("team",)).filter_tag_status == "unknown"
    # A budget that filters on no tag, or on several, names none.
    assert (budget_row(filter_tag_keys=()).filter_tag_key, budget_row(filter_tag_keys=()).note) == (None, None)
    assert budget_row(filter_tag_keys=("a", "b")).filter_tag_key is None
    # No spend stated yet, and a limit of zero: no percentage, and never a division.
    assert (budget_row(actual=None).actual_usd, budget_row(actual=None).used_pct) == (None, None)
    assert budget_row(limit=Decimal("0")).used_pct is None
    # Figures in another currency are not shown as dollars.
    other = budget_row(unit="EUR")
    assert (other.limit_usd, other.actual_usd, other.note) == (None, None, view.BUDGET_NOT_IN_DOLLARS)
    refused = budget_row(state="not_permitted", error_code="AccessDeniedException", limit=None, actual=None)
    assert (refused.note, refused.limit_usd) == (
        "The cost reader role may not read this budget (AccessDeniedException).",
        None,
    )
    failed = budget_row(state="error", error_code="ThrottlingException", limit=None, actual=None)
    assert failed.note == "The budget could not be read (ThrottlingException)."


# --- the states of the fleet answer ------------------------------------------------------------------------


def test_a_deployment_without_the_feature_says_so_and_names_no_account():
    answer = summary(None, configured=False)
    assert (answer.state, answer.detail) == ("disabled", "Billed cost is not switched on in this deployment.")
    assert (answer.collected_at, answer.month, answer.previous_month, answer.interval_hours) == (None,) * 4
    assert answer.accounts == [] and answer.accounts_without_cost_reader == [] and answer.tags == []
    assert answer.totals.model_dump() == {"month_to_date_usd": None, "previous_month_usd": None}
    assert [(a.available, a.allocated_usd, a.unallocated_usd, a.coverage_pct) for a in answer.allocation.values()] == [
        (False, None, None, None)
    ] * 4
    assert sorted(answer.allocation) == ["agent", "application", "cost_centre", "tenant"]
    assert answer.lag_note and answer.excludes == ["Credit", "Refund", "Tax"]


def test_before_the_first_collection_the_answer_says_that_nothing_was_collected():
    answer = summary(snap.Stored(), cells=cells_of(*CELLS, cost=(ONE,)))
    assert (answer.state, answer.detail) == ("never_collected", view.NEVER_COLLECTED_DETAIL)
    assert answer.totals.month_to_date_usd is None and answer.accounts == [] and answer.tags == []
    # What the configuration says is already known: the account whose cells grant no cost reader.
    assert answer.accounts_without_cost_reader == ["place-two"]


def test_a_snapshot_that_cannot_be_read_is_said_with_the_error_code_alone():
    answer = summary(None, error_code="AccessDeniedException")
    assert answer.state == "snapshot_unreadable"
    assert answer.detail == "The stored cost snapshot could not be read (AccessDeniedException)."
    assert answer.warnings == [answer.detail] and answer.totals.month_to_date_usd is None and answer.accounts == []


def test_a_collection_older_than_twice_the_interval_is_stale_and_still_shown(stored):
    finished = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
    fresh = summary(stored, now=finished + dt.timedelta(hours=24))
    assert fresh.state == "ok" and not [w for w in fresh.warnings if "out of date" in w]
    stale = summary(stored, now=finished + dt.timedelta(hours=24, seconds=1))
    assert stale.state == "stale"
    assert stale.detail == (
        "The last collection finished more than 24 hours ago, which is twice the collector's interval, so the "
        "figures can be out of date."
    )
    assert stale.warnings[0] == stale.detail
    # The figures are the same: old, and said to be old.
    assert stale.totals == fresh.totals and stale.by_agent == fresh.by_agent
    # The interval is the one the collector ran with.
    six = Scene()
    six.env["PORTAL_COST_REFRESH_HOURS"] = "6"
    assert summary(collected(six), now=finished + dt.timedelta(hours=12, seconds=1)).state == "stale"
    assert summary(collected(six), now=finished + dt.timedelta(hours=12)).state == "ok"
    assert view.is_stale("not a time", 12, finished) is True


# --- accounts ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("break_it", "state", "code", "said"),
    [
        (
            lambda s: s.assumed.roles.pop(s.assumed.roles and next(iter(s.assumed.roles))),
            "role_missing",
            "AccessDenied",
            "The cost reader role of this account could not be assumed (AccessDenied). Either the account has not "
            "deployed the role, or the role does not trust this portal's collector with the external id it presents.",
        ),
        (
            lambda s: s.ce[ONE].fail.update(all=client_error("AccessDeniedException")),
            "cost_explorer_denied",
            "AccessDeniedException",
            "AWS Cost Explorer refused the read (AccessDeniedException). The refusal does not say why: the cost "
            "reader role lacks ce:GetCostAndUsage, AWS Cost Explorer has not been enabled for the account, or the "
            "payer account has switched off Cost Explorer access for member accounts.",
        ),
        (
            lambda s: s.ce[ONE].fail.update(all=client_error("DataUnavailableException")),
            "data_unavailable",
            "DataUnavailableException",
            "AWS Cost Explorer has no data for this account yet (DataUnavailableException). After AWS Cost Explorer "
            "is enabled, the current month appears in about 24 hours.",
        ),
        (
            lambda s: s.ce[ONE].fail.update(all=client_error("LimitExceededException")),
            "error",
            "LimitExceededException",
            "The cost of this account could not be read (LimitExceededException).",
        ),
        (
            lambda s: setattr(s.ce[ONE], "unit", "CNY"),
            "error",
            "UnitNotUSD",
            "AWS Cost Explorer answered for this account in a currency other than US dollars, which the portal "
            "does not show.",
        ),
    ],
)
def test_an_account_that_gave_no_figures_says_why_and_is_in_no_total(break_it, state, code, said):
    scene = Scene()
    break_it(scene)
    answer = summary(collected(scene))
    one, two = answer.accounts
    assert (one.account_alias, one.state, one.error_code, one.detail) == ("place-one", state, code, said)
    assert (one.month_to_date_usd, one.previous_month_usd) == (None, None)
    # The total is of the account that was read, and the answer says that one is missing from it.
    assert two.state == "ok" and answer.totals.model_dump() == {"month_to_date_usd": 8.5, "previous_month_usd": 6.0}
    assert "1 account(s) with a cost reader gave no figures, so their cost is in no total." in answer.warnings
    assert [r.account_alias for r in answer.by_agent] == ["place-two"]
    # Twin: with both accounts read, nothing is said and both are in the total.
    whole = summary(collected())
    assert whole.totals.month_to_date_usd == 43.4 and not [w for w in whole.warnings if "no figures" in w]


def test_with_no_account_read_there_is_no_total_and_no_allocation():
    scene = Scene()
    scene.assumed.roles.clear()
    answer = summary(collected(scene))
    assert [a.state for a in answer.accounts] == ["role_missing", "role_missing"]
    assert answer.totals.model_dump() == {"month_to_date_usd": None, "previous_month_usd": None}
    assert all(a.available is False and a.allocated_usd is None for a in answer.allocation.values())
    assert answer.by_agent == [] and answer.by_tenant == []
    # The tag status is what it is: nothing came back, and nothing is inferred from an account that failed.
    assert {t.status for t in answer.tags} == {"unknown"}


def test_accounts_the_run_did_not_come_to_or_has_not_seen(stored):
    cells = cells_of(*CELLS, cell("ws3", "gamma-agent", THIRD), cost=(ONE, TWO, THIRD))
    answer = summary(stored, cells=cells)
    third = answer.accounts[-1]
    assert (third.account_alias, third.account, third.state, third.error_code, third.collected_at) == (
        "account-4444",
        "********4444",
        "not_collected",
        None,
        None,
    )
    assert third.detail == "The collector has not read this account yet. It reads it at its next run."
    assert third.cells == ["ws3/gamma-agent/nonprod"] and answer.accounts_without_cost_reader == []
    # Without a cost reader the same account is not a row: it is named among those that have none.
    without = summary(stored, cells=cells_of(*CELLS, cell("ws3", "gamma-agent", THIRD)))
    assert [a.account_alias for a in without.accounts] == ["place-one", "place-two"]
    assert without.accounts_without_cost_reader == ["account-4444"]
    # An account the run ended before: its own word.
    reached = replace(stored.accounts[TWO], outcome="not_reached", total=None, by_agent=None, by_application=None)
    late = summary(replace(stored, accounts={**stored.accounts, TWO: reached}))
    assert (late.accounts[1].state, late.accounts[1].detail) == (
        "not_reached",
        "The collector's run ended before it came to this account. The next run reads it.",
    )


def test_an_account_whose_item_is_missing_or_unreadable_says_so(stored):
    gone = summary(replace(stored, accounts={TWO: stored.accounts[TWO]}))
    assert (gone.accounts[0].state, gone.accounts[0].error_code, gone.accounts[0].detail) == (
        "error",
        "SnapshotMissing",
        "The last run names this account, and no snapshot of it is stored.",
    )
    broken = summary(replace(stored, accounts={TWO: stored.accounts[TWO]}, unreadable={ONE: "SnapshotNotReadable"}))
    assert (broken.accounts[0].state, broken.accounts[0].error_code, broken.accounts[0].detail) == (
        "error",
        "SnapshotNotReadable",
        "What is stored for this account is not a snapshot the portal can read.",
    )
    refused = summary(replace(stored, accounts={TWO: stored.accounts[TWO]}, unreadable={ONE: "ThrottlingException"}))
    assert refused.accounts[0].detail == "The cost of this account could not be read (ThrottlingException)."
    for answer in (gone, broken, refused):
        assert answer.totals.month_to_date_usd == 8.5
    # An account whose item the last run could not store shows what an earlier run stored, and says so.
    listed = tuple(replace(a, stored=a.account_id != ONE) for a in stored.run.accounts)
    earlier = summary(replace(stored, run=replace(stored.run, accounts=listed)))
    assert earlier.accounts[0].state == "ok"
    assert (
        "The last run could not store what it read for place-one: the figures shown for it are from an earlier run."
        in earlier.warnings
    )


# --- tags that are not active ------------------------------------------------------------------------------


def with_payer(**tags: tuple[str, str | None]) -> snap.Stored:
    scene = Scene()
    scene.payer.tags = {**dict.fromkeys(TAGS, ("Active", "2026-09-01T00:00:00Z")), **tags}
    for ce in scene.ce.values():
        # What billing does with a tag that is not active: it returns no value of it.
        ce.active_since = {
            key: dt.date(2026, 9, 1) for key, (status, _) in scene.payer.tags.items() if status == "Active"
        }
    return collected(scene)


@pytest.mark.parametrize(
    ("status", "payer", "what"),
    [
        ("inactive", ("Inactive", None), view.WHAT_TO_DO["inactive"]),
        ("not_seen", None, view.WHAT_TO_DO["not_seen"]),
    ],
)
def test_a_dimension_whose_tag_is_not_active_has_no_figure_at_all(status, payer, what):
    scene = Scene()
    scene.payer.tags = dict.fromkeys(TAGS, ("Active", "2026-09-01T00:00:00Z"))
    if payer is None:
        del scene.payer.tags["tenant-id"]
    else:
        scene.payer.tags["tenant-id"] = payer
    for ce in scene.ce.values():
        ce.active_since = dict.fromkeys((k for k in TAGS if k != "tenant-id"), dt.date(2026, 9, 1))
    answer = summary(collected(scene))
    tag = {t.key: t for t in answer.tags}["tenant-id"]
    assert (tag.status, tag.source, tag.what_to_do, tag.active_since) == (status, "payer", what, None)
    tenant = answer.allocation["tenant"]
    assert tenant.model_dump() == {
        "tag_key": "tenant-id",
        "available": False,
        "allocated_usd": None,
        "unallocated_usd": None,
        "not_read_usd": None,
        "coverage_pct": None,
    }
    assert answer.by_tenant == []
    # Twin: the dimension whose tag is active has its figures, beside it.
    agents = answer.allocation["agent"]
    assert (agents.available, agents.allocated_usd, agents.unallocated_usd) == (True, 13.4, 30.0)
    assert answer.by_agent and all(row.tenant_tag is None for row in answer.by_agent)


def test_without_the_payer_account_a_tag_with_no_tagged_cost_is_unknown_and_has_no_figure():
    scene = Scene(billing=False)
    for ce in scene.ce.values():
        ce.active_since = {}
    answer = summary(collected(scene))
    assert {(t.key, t.status, t.source) for t in answer.tags} == {(key, "unknown", "none") for key in TAGS}
    assert {t.what_to_do for t in answer.tags if t.grouped} == {view.WHAT_TO_DO["unknown"]}
    (environment,) = [t for t in answer.tags if not t.grouped]
    assert (environment.key, environment.what_to_do) == ("environment", view.WHAT_TO_DO_STATUS_ONLY)
    assert all(a.available is False and a.allocated_usd is None for a in answer.allocation.values())
    assert answer.by_agent == [] and answer.by_tenant == [] and answer.by_application == []
    # The totals do not depend on any tag: they are there.
    assert answer.totals.month_to_date_usd == 43.4
    # Twin: with tagged cost the same deployment infers the four tags, and has their figures.
    inferred = summary(collected(Scene(billing=False)))
    assert {t.key: (t.status, t.source, t.active_since) for t in inferred.tags if t.grouped} == dict.fromkeys(
        TAGS[:4], ("active", "inferred", None)
    )
    assert inferred.allocation["agent"].allocated_usd == 13.4 and inferred.warnings == []


def test_a_payer_account_that_could_not_be_read_is_said(stored):
    scene = Scene()
    scene.payer.fail = client_error("AccessDeniedException")
    answer = summary(collected(scene))
    assert answer.warnings == [
        "The status of the cost allocation tags could not be read from the payer account (AccessDeniedException), "
        "so it is taken from the cost that came back."
    ]
    assert {t.source for t in answer.tags if t.grouped} == {"inferred"}
    assert not [w for w in summary(stored).warnings if "payer account (" in w]


# --- more groups than are read or kept ---------------------------------------------------------------------


def test_cost_in_groups_that_were_not_read_is_stated_and_the_rest_is_in_a_row_named_other(monkeypatch):
    scene = Scene()
    scene.payer.tags = dict.fromkeys(TAGS, ("Active", "2026-09-01T00:00:00Z"))
    scene.ce[TWO].lines = [line("2026-11-12", "1.00", **tagged(f"agent-{n:03}", "ws2")) for n in range(12)]
    scene.ce[TWO].page_size = 2  # six pages: the reading by agent stops at five, with ten groups
    answer = summary(collected(scene))
    assert answer.truncated is True and view.TRUNCATED_WARNING in answer.warnings
    # The totals are whole.
    assert answer.totals.month_to_date_usd == 34.9 + 12.0
    agents = answer.allocation["agent"]
    assert (agents.allocated_usd, agents.not_read_usd) == (4.9 + 10.0, 2.0)
    assert agents.allocated_usd + agents.unallocated_usd + agents.not_read_usd == pytest.approx(46.9)
    # The reading by application was whole: nothing of it is unread.
    assert answer.allocation["application"].not_read_usd == 0.0
    # Twin: a whole reading has nothing unread and no such warning.
    whole = summary(collected())
    assert whole.truncated is False and whole.allocation["agent"].not_read_usd == 0.0

    # More groups than are kept as rows: the tagged cost of the others is one row named other.
    from portal_api.cost import collector

    monkeypatch.setattr(collector, "MAX_ROWS", 3)
    many = Scene()
    many.payer.tags = scene.payer.tags
    many.ce[TWO].lines = [line("2026-11-12", f"{n + 1}.00", **tagged(f"agent-{n:03}", "ws2")) for n in range(6)]
    kept = summary(collected(many))
    assert kept.truncated is True
    two = [r for r in kept.by_agent if r.account_alias == "place-two"]
    assert [(r.agent_tag, r.month_to_date_usd, r.folded, r.agent_ref) for r in two] == [
        ("agent-005", 6.0, False, None),
        ("agent-004", 5.0, False, None),
        ("agent-003", 4.0, False, None),
        ("other", 6.0, True, None),  # the three that are not listed: 1 + 2 + 3
    ]
    # The allocation is of every group that was read, listed or not.
    assert kept.allocation["agent"].allocated_usd == pytest.approx(4.9 + 21.0)
    assert kept.allocation["agent"].not_read_usd == 0.0


# --- the tags of the Runtimes -----------------------------------------------------------------------------


def test_how_many_runtimes_carry_each_tag():
    full = {"agent-id": "a", "tenant-id": "t", "application-id": "t", "cost-centre": "c", "environment": "prod"}
    coverage = view.tag_coverage(
        [
            ("arn:1", True, full),
            ("arn:2", True, {"agent-id": "b", "tenant-id": ""}),
            ("arn:3", True, {}),
            ("arn:4", False, {}),  # no reader read it: its tags are not known
            ("arn:1", True, full),  # the same Runtime under a second registration: counted once
            ("arn:5", False, {}),
            ("arn:5", True, {"agent-id": "e"}),  # read after all: what was read counts
        ]
    )
    assert (coverage.runtimes_readable, coverage.runtimes_unreadable) == (4, 1)
    assert {key: (count.tagged, count.untagged) for key, count in coverage.by_key.items()} == {
        "agent-id": (3, 1),
        "tenant-id": (1, 3),
        "application-id": (1, 3),
        "cost-centre": (1, 3),
        "environment": (1, 3),
    }
    empty = view.tag_coverage([])
    assert (empty.runtimes_readable, empty.runtimes_unreadable) == (0, 0) and set(empty.by_key) == set(TAGS)
    # It is carried by the answer whatever the state.
    assert summary(None, configured=False).resource_tag_coverage == ResourceTagCoverage()


# --- the billed cost of one agent -------------------------------------------------------------------------


def test_the_cost_of_an_agent_is_the_cost_that_carries_both_tags_of_its_runtime(stored):
    answer = agent(stored)
    assert (answer.agent_id, answer.state, answer.stale) == ("recAlpha0001", "ok", False)
    assert (answer.month_to_date_usd, answer.previous_month_usd) == (3.75, 3.0)
    assert (answer.month, answer.previous_month, answer.collected_at) == (
        "2026-11",
        "2026-10",
        "2026-11-30T09:00:00.000000Z",
    )
    assert (answer.tag.model_dump(), answer.tenant_tag.model_dump()) == (
        {"key": "agent-id", "value": "alpha-agent"},
        {"key": "tenant-id", "value": "ws1"},
    )
    assert len(answer.daily) == 30 and (answer.daily[0].date, answer.daily[-1].date) == ("2026-11-01", "2026-11-30")
    assert {d.date: d.usd for d in answer.daily if d.usd} == {"2026-11-29": 1.25, "2026-11-30": 2.5}
    assert answer.detail == (
        "Billed cost that carries agent-id=alpha-agent and tenant-id=ws1 in this account, as the collector last "
        "read it. The cost allocation tag(s) agent-id, tenant-id became active on 2026-10-29: cost that was billed "
        "before that day carries none of their values."
    )
    assert answer.basis == (
        "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this agent's "
        "Runtime that carry agent-id=alpha-agent and tenant-id=ws1. Credits, refunds and tax are left out. What "
        "the agent uses in another account, such as an inference profile or a Tool Gateway in the Platform account, "
        "is not in this figure."
    )
    assert answer.lag_note == view.LAG_NOTE and answer.tag_shared_with == 0
    assert (answer.budget.name, answer.budget.state, answer.budget.limit_usd) == ("agenticai-nonprod-ws1", "ok", 100.0)
    # 0.40 carries the agent's id and no tenant, and 0.75 is another tenant's agent: neither is in the figure.
    assert answer.month_to_date_usd != 3.75 + 0.4


def test_cost_with_the_same_agent_id_and_another_tenant_or_none_is_not_the_agents(stored):
    # A Runtime of hub9 that carries the agent-id of the agent of ws1: the cost of ws1 is not shown for it.
    other = agent(stored, facts_of(replace(ALPHA, agent_id="x", tenant_tag="hub9")))
    assert (other.state, figures(other)) == ("no_spend", (None, None, []))
    assert other.detail.startswith(
        "No billed cost of 2026-10 or 2026-11 carries agent-id=alpha-agent and tenant-id=hub9 in this account."
    )
    # A Runtime with no tenant tag is given the cost that carries none, and not the cost of ws1.
    bare = agent(stored, facts_of(replace(ALPHA, tenant_tag=None)))
    assert (bare.state, bare.month_to_date_usd, bare.previous_month_usd) == ("ok", 0.4, 0.0)
    assert "agent-id=alpha-agent and no tenant-id" in bare.basis and "and no tenant-id" in bare.detail
    assert bare.tenant_tag.value is None
    # The same two tags in another account: that account's cost, which holds none of them.
    elsewhere = agent(stored, facts_of(replace(ALPHA, account_id=TWO)))
    assert (elsewhere.state, elsewhere.month_to_date_usd) == ("no_spend", None)
    # Twin: the agent itself.
    assert agent(stored).month_to_date_usd == 3.75


def test_an_agent_whose_tags_other_runtimes_share_says_how_many(stored):
    shared = agent(stored, facts_of(ALPHA, shared_with=2))
    assert shared.tag_shared_with == 2 and shared.state == "ok"
    assert shared.detail.endswith(
        " 2 other Runtime(s) you are shown carry the same tags in this account, and the figure is of all of them."
    )
    assert "other Runtime(s)" not in agent(stored).detail
    # Without an agent-id tag there is nothing to share.
    assert agent(stored, facts_of(ALPHA, agent_tag=None, shared_with=3)).tag_shared_with is None


STATES: dict[str, Any] = {
    "disabled": lambda stored: agent(None, configured=False),
    "snapshot_unreadable": lambda stored: agent(None, error_code="ThrottlingException"),
    "never_collected": lambda stored: agent(snap.Stored()),
    "no_runtime": lambda stored: agent(stored, AgentFacts(agent_id="recOmega0001", has_runtime=False)),
    "runtime_not_read": lambda stored: agent(
        stored,
        AgentFacts(
            agent_id="rogue",
            has_runtime=True,
            not_read="There is no reader in this agent's account, so what its Runtime is tagged with cannot be read.",
        ),
    ),
    "no_cost_reader": lambda stored: agent(
        stored, facts_of(replace(ALPHA, account_id=THIRD)), cells_of(*CELLS, cell("ws3", "gamma-agent", THIRD))
    ),
    "account_unreadable": lambda stored: agent(
        replace(stored, accounts={**stored.accounts, ONE: replace(stored.accounts[ONE], outcome="role_missing")})
    ),
    "untagged": lambda stored: agent(stored, facts_of(ALPHA, agent_tag=None, tenant_tag=None)),
    "not_attributable": lambda stored: agent(stored, facts_of(ALPHA, withheld=True)),
    "tag_not_active": lambda stored: agent(with_payer(**{"agent-id": ("Inactive", None)})),
    "tag_status_unknown": lambda stored: agent(
        replace(stored, run=replace(stored.run, tags=(), payer_reader="not_configured"))
    ),
    "no_spend": lambda stored: agent(
        stored, facts_of(replace(ALPHA, agent_id="recOmega0001", agent_tag="omega-agent"))
    ),
    "ok": lambda stored: agent(stored),
}


def test_every_state_of_an_agents_cost_is_reached():
    assert set(STATES) == set(view.AGENT_STATES)


@pytest.mark.parametrize("state", sorted(STATES))
def test_only_ok_carries_figures_and_every_state_says_why(stored, state):
    answer = STATES[state](stored)
    assert answer.state == state
    assert answer.detail and answer.basis and answer.lag_note
    if state == "ok":
        assert answer.month_to_date_usd is not None and answer.previous_month_usd is not None and answer.daily
    else:
        # A figure that is not known is null: never a zero, and no day of a series.
        assert figures(answer) == (None, None, [])
    dumped = answer.model_dump()
    assert set(dumped) == set(AgentCost.model_fields) and not DASHES & set(answer.detail)


def test_what_each_state_of_an_agents_cost_says(stored):
    said = {state: make(stored).detail for state, make in STATES.items()}
    assert said["disabled"] == "Billed cost is not switched on in this deployment."
    assert said["snapshot_unreadable"] == "The stored cost snapshot could not be read (ThrottlingException)."
    assert said["never_collected"] == view.NEVER_COLLECTED_DETAIL
    assert said["no_runtime"] == "This agent has no Runtime, so there are no tags to attribute billed cost by."
    assert said["runtime_not_read"] == (
        "There is no reader in this agent's account, so what its Runtime is tagged with cannot be read. Billed "
        "cost is attributed by the tags of the Runtime, so none can be shown."
    )
    assert said["no_cost_reader"] == (
        "The account of this agent's Runtime has no cost reader role, so its billed cost is not collected."
    )
    assert said["account_unreadable"] == (
        "The cost of the account of this agent's Runtime could not be read. The cost reader role of this account "
        "could not be assumed (no error code). Either the account has not deployed the role, or the role does not "
        "trust this portal's collector with the external id it presents."
    )
    assert said["untagged"] == (
        "This agent's Runtime carries no agent-id tag, so no billed cost can be attributed to it."
    )
    assert said["not_attributable"] == (
        "The account of this agent's Runtime holds cells of more than one tenant, and a figure is of the whole "
        "account, in every Region. The tenant-id tag of the Runtime names no tenant of that account that you hold, "
        "so the cost under its tags could be another tenant's. It is not shown to you."
    )
    assert said["tag_not_active"] == (
        "agent-id is not an active cost allocation tag in the payer account, so no cost carries a value of it and "
        "none can be attributed to this agent. Activate this tag as a cost allocation tag in the payer account. It "
        "can take up to 24 hours to take effect, and it applies to cost from then on unless a backfill is requested."
    )
    assert said["tag_status_unknown"] == (
        "It is not known whether agent-id is an active cost allocation tag: either it is not activated in the payer "
        "account, or nothing that carries it has been billed yet. No cost with a value of it came back, so none "
        "can be attributed to this agent."
    )
    assert said["no_spend"].startswith(
        "No billed cost of 2026-10 or 2026-11 carries agent-id=omega-agent and tenant-id=ws1 in this account."
    )


def test_no_spend_and_an_unknown_tag_are_told_apart():
    """With active tags, no row means no cost. Without a known status, no row means nothing."""
    omega = facts_of(replace(ALPHA, agent_id="recOmega0001", agent_tag="omega-agent"))
    known = agent(collected(), omega)
    assert known.state == "no_spend"
    # No payer account, and no cost came back with any tag value: nothing is known.
    nothing = Scene(billing=False)
    for ce in nothing.ce.values():
        ce.active_since = {}
    unknown = agent(collected(nothing), omega)
    assert unknown.state == "tag_status_unknown" and "agent-id" in unknown.detail
    # No payer account, and other agents' cost came back with values: the tag is active, so this is no spend.
    inferred = agent(collected(Scene(billing=False)), omega)
    assert inferred.state == "no_spend"


def test_the_tenant_tag_is_needed_only_when_the_runtime_carries_one():
    inactive_tenant = with_payer(**{"tenant-id": ("Inactive", None)})
    carried = agent(inactive_tenant)
    assert carried.state == "tag_not_active" and carried.detail.startswith("tenant-id is not an active cost")
    # A Runtime with no tenant tag is attributed by agent-id alone: 13.00 is every line of the agent since September.
    bare = agent(inactive_tenant, facts_of(replace(ALPHA, tenant_tag=None)))
    assert (bare.state, bare.month_to_date_usd, bare.previous_month_usd) == ("ok", 4.15, 13.0)
    # Unknown, for a tag the run names no status of.
    unnamed = replace(
        (stored := collected()), run=replace(stored.run, tags=tuple(t for t in stored.run.tags if t.key != "tenant-id"))
    )
    assert agent(unnamed).state == "tag_status_unknown" and "tenant-id" in agent(unnamed).detail
    assert agent(unnamed, facts_of(replace(ALPHA, tenant_tag=None))).state == "ok"


def test_the_agents_account_states(stored):
    def with_account(**changes: Any) -> AgentCost:
        return agent(replace(stored, accounts={**stored.accounts, ONE: replace(stored.accounts[ONE], **changes)}))

    refused = with_account(outcome="cost_explorer_denied", error_code="AccessDeniedException")
    assert refused.state == "account_unreadable" and "AWS Cost Explorer refused the read" in refused.detail
    # The budget is another service's: it is still shown.
    assert refused.budget is not None and refused.budget.state == "ok"
    assert with_account(outcome="not_reached").detail.endswith("The next run reads it.")
    unreadable = agent(replace(stored, unreadable={ONE: "SnapshotNotReadable"}))
    assert (unreadable.state, unreadable.detail) == (
        "account_unreadable",
        "The cost of the account of this agent's Runtime could not be read. What is stored for this account is "
        "not a snapshot the portal can read.",
    )
    # An account with a cost reader that no run has read: nothing collected for it yet.
    cells = cells_of(*CELLS, cell("ws3", "gamma-agent", THIRD), cost=(ONE, TWO, THIRD))
    new = agent(stored, facts_of(replace(ALPHA, account_id=THIRD), cells), cells)
    assert (new.state, new.detail, new.collected_at, new.stale) == (
        "never_collected",
        "The collector has not read the account of this agent's Runtime yet. It reads it at its next run.",
        None,
        False,
    )
    # An account with more groups than are read or kept, of which the agent's is not one: not "no spend".
    table = replace(stored.accounts[ONE].by_agent, rows=stored.accounts[ONE].by_agent.rows[:1], dropped=3)
    cut = with_account(by_agent=table)
    assert (cut.state, cut.detail) == ("account_unreadable", view.ROWS_NOT_KEPT_DETAIL)
    partial = with_account(by_agent=replace(table, dropped=0, complete=False))
    assert partial.state == "account_unreadable"
    # Twin: with every group read and kept, an agent with no row has no spend.
    assert with_account(by_agent=replace(table, dropped=0)).state == "no_spend"


def test_an_agents_figures_say_how_old_they_are(stored):
    read_at = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
    assert agent(stored, now=read_at + dt.timedelta(hours=24)).stale is False
    old = agent(stored, now=read_at + dt.timedelta(hours=25))
    assert (old.state, old.stale, old.month_to_date_usd) == ("ok", True, 3.75)
    # The time is the account's own: an account that an earlier run read is older than the last run.
    earlier = replace(stored.accounts[ONE], collected_at="2026-11-28T09:00:00.000000Z")
    aged = agent(replace(stored, accounts={**stored.accounts, ONE: earlier}))
    assert (aged.collected_at, aged.stale) == ("2026-11-28T09:00:00.000000Z", True)


def test_the_daily_figures_of_an_agent(stored):
    # A pair with cost in the months and none in the last thirty days: thirty zeros, not an empty list.
    account = stored.accounts[ONE]
    quiet = replace(account, daily=tuple(s for s in account.daily if s.first != "alpha-agent"))
    answer = agent(replace(stored, accounts={**stored.accounts, ONE: quiet}))
    assert answer.state == "ok" and len(answer.daily) == 30 and {d.usd for d in answer.daily} == {0.0}
    # A daily reading that was not kept whole: no series, and the answer says so.
    cut = replace(quiet, daily_complete=False)
    answer = agent(replace(stored, accounts={**stored.accounts, ONE: cut}))
    assert (answer.state, answer.daily, answer.month_to_date_usd) == ("ok", [], 3.75)
    assert answer.detail.endswith(" The daily figures of this account were not kept whole, so none are shown.")


def test_the_budget_of_an_agent_is_the_one_of_its_cell(stored):
    assert agent(stored).budget.name == "agenticai-nonprod-ws1"
    hub = agent(stored, facts_of(HUB))
    assert (hub.budget.name, hub.budget.state) == ("agenticai-nonprod-hub9", "not_found")
    # An agent of no configured cell has none, and so has an agent whose cell's account was not read.
    assert agent(stored, facts_of(ALPHA, budget_cell=None)).budget is None
    assert agent(replace(stored, accounts={TWO: stored.accounts[TWO]})).budget is None
    # It is shown beside a state that has no figures.
    assert agent(stored, AgentFacts("recOmega0001", False, budget_cell=READ_CELLS[0])).budget.state == "ok"


# --- amounts and wording -----------------------------------------------------------------------------------


def test_an_amount_is_dollars_to_six_places_and_never_a_negative_zero():
    assert view.usd(Decimal("39.1603300457")) == 39.16033
    assert view.usd(Decimal("0.0000004")) == 0.0 and view.usd(Decimal("0.0000005")) == 0.0  # half to even
    assert view.usd(Decimal("0.0000015")) == 0.000002
    assert str(view.usd(Decimal("-0.0000001"))) == "0.0" and view.usd(Decimal("-12.5")) == -12.5
    assert view.masked("123456789012") == "********9012"
    assert view.alias_of(ONE, READ_CELLS) == "place-one" and view.alias_of(THIRD, READ_CELLS) == "account-4444"
    assert view.alias_of(THIRD, READ_CELLS, "stored-alias") == "stored-alias"


def test_the_sentences_are_plain_and_name_nothing_of_another_tenant():
    """Every sentence is a constant of the one module. None holds a dash, and none a word the scope tests look for."""
    sentences = [
        value for name, value in vars(view).items() if name.isupper() and isinstance(value, str) and (" " in value)
    ]
    sentences += [
        text for name in ("ACCOUNT_DETAILS", "OWN_CODE_DETAILS", "WHAT_TO_DO") for text in getattr(view, name).values()
    ]
    assert len(sentences) > 35
    for sentence in sentences:
        assert not DASHES & set(sentence), sentence
        # ``untagged`` is a word the read scope tests take for the name of a Runtime nobody holds.
        assert "untagged" not in sentence.lower(), sentence
    assert view.COST_OVERVIEW_FORBIDDEN == "The cost overview requires the finops or platform role"
    # The module holds every sentence: the snapshot and the store hold none that a caller is sent.
    source = Path(view.__file__).read_text(encoding="utf-8")
    assert "boto" not in source and "client" not in source


def test_the_states_are_the_ones_the_contract_names():
    assert view.SUMMARY_STATES == ("ok", "stale", "never_collected", "disabled", "snapshot_unreadable")
    assert set(view.ACCOUNT_STATES) == {
        "ok",
        "role_missing",
        "cost_explorer_denied",
        "data_unavailable",
        "error",
        "not_reached",
        "not_collected",
    }
    assert set(view.ACCOUNT_DETAILS) == set(view.ACCOUNT_STATES) - {"ok"}
    assert [name for name, _ in view.DIMENSIONS] == ["agent", "tenant", "application", "cost_centre"]
    assert view.STALE_INTERVALS == 2 and view.OTHER == "other"
