# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What the two cost routes answer, as files the front end can read.

``tests/fixtures/wire-cost/*.json`` are answers of the application itself, on
the three-tenant fleet with a collection stored, in the states a screen has
to draw. They are checked in so that the front end writes its fixtures from
what the API sends, and not from a description of it. They are in a folder
of their own: ``tests/fixtures/wire`` is copied by a script of the front
end that knows its files by name.

This test holds each file equal to the answer. After a deliberate change
of an answer, write them again and review the difference::

    PORTAL_WRITE_WIRE_FIXTURES=1 .venv/bin/python -m pytest tests/test_cost_wire.py

Nothing is replaced in an answer: the collection is dated 30 November 2026,
and so is the moment the answers are asked for, an hour later.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any

import pytest

from portal_api import service as service_module
from portal_api.cost import view
from portal_api.models.cost import AgentCost, CostSummary
from tests import cost_world
from tests import read_scope_world as w
from tests.fakes import client_error
from tests.read_scope_world import World

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wire-cost"
COLLECTED = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
ASKED = COLLECTED + dt.timedelta(hours=1)
ALPHA = f"/cost/agents/{w.REC_ALPHA}"


class Fleet:
    """Builds the fleet with its collection dated ``COLLECTED``. ``asked`` is the read API's clock."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.asked = ASKED
        monkeypatch.setattr(cost_world, "COLLECTED", COLLECTED)
        monkeypatch.setattr(cost_world, "TODAY", COLLECTED.date())
        monkeypatch.setattr(cost_world, "LAST_MONTH", dt.date(2026, 10, 15))
        monkeypatch.setattr(service_module, "_now", lambda: self.asked)

    def __call__(self, **options: Any) -> World:
        return World(self.monkeypatch, **options)


@pytest.fixture
def fleet(monkeypatch: pytest.MonkeyPatch) -> Fleet:
    return Fleet(monkeypatch)


def _tags_not_active(world: World) -> None:
    """The payer account says that no tag is active, and billing returns no tag value."""
    world.billing.payer.tags = dict.fromkeys(cost_world.TAGS, ("Inactive", None))
    for ce in world.billing.ce.values():
        ce.active_since = {}
    world.billing.forget()
    world.billing.collect()


def _no_payer_account(world: World) -> None:
    """The payer account cannot be asked, and nothing that is billed carries a tag value."""
    world.billing.payer.fail = client_error("AccessDeniedException")
    for ce in world.billing.ce.values():
        ce.active_since = {}
    world.billing.forget()
    world.billing.collect()


def _degraded(world: World) -> None:
    """One account whose role cannot be assumed, tags that became active this month, and a budget that is missing."""
    del world.billing.assumed.roles[cost_world.cost_role(w.PLACE_ONE)]
    world.billing.payer.tags = dict.fromkeys(cost_world.TAGS, ("Active", "2026-11-29T00:15:00Z"))
    for ce in world.billing.ce.values():
        ce.active_since = dict.fromkeys(cost_world.TAGS, dt.date(2026, 11, 29))
    del world.billing.budgets[w.PLACE_TWO].budgets["agenticai-prod-ws2"]
    world.billing.forget()
    world.billing.collect()


def answers_of(fleet: Fleet) -> dict[str, Any]:
    """Each file's answer: file name to the body the application sent."""
    found: dict[str, Any] = {}

    def take(name: str, world: World, path: str, claims: dict[str, str]) -> None:
        status, body = world.get(path, claims)
        assert status == 200, (name, status, body)
        found[name] = body

    collected = fleet()
    take("cost-summary.ok.json", collected, "/cost/summary", w.FINOPS)
    take("agent-cost.ok.json", collected, ALPHA, w.DEV1)
    take("agent-cost.no-runtime.json", collected, f"/cost/agents/{w.REC_OMEGA}", w.DEV1)
    take("agent-cost.runtime-not-read.json", collected, f"/cost/agents/{w.ROGUE_ID}", w.SECURITY)
    # The same collection, asked for a day and a half later: old, and said to be old.
    fleet.asked = COLLECTED + dt.timedelta(hours=36)
    take("cost-summary.stale.json", collected, "/cost/summary", w.FINOPS)
    take("agent-cost.stale.json", collected, ALPHA, w.DEV1)
    fleet.asked = ASKED
    # And with the table refusing the read.
    collected.service.cache.clear()
    collected.dynamo.fail_query = True
    take("cost-summary.snapshot-unreadable.json", collected, "/cost/summary", w.FINOPS)
    take("agent-cost.snapshot-unreadable.json", collected, ALPHA, w.DEV1)
    collected.dynamo.fail_query = False

    inactive = fleet()
    _tags_not_active(inactive)
    take("cost-summary.tags-not-active.json", inactive, "/cost/summary", w.FINOPS)
    take("agent-cost.tag-not-active.json", inactive, ALPHA, w.DEV1)

    alone = fleet()
    _no_payer_account(alone)
    take("cost-summary.tag-status-unknown.json", alone, "/cost/summary", w.FINOPS)
    take("agent-cost.tag-status-unknown.json", alone, ALPHA, w.DEV1)

    degraded = fleet()
    _degraded(degraded)
    take("cost-summary.account-not-read.json", degraded, "/cost/summary", w.FINOPS)
    take("agent-cost.account-unreadable.json", degraded, ALPHA, w.DEV1)
    take("agent-cost.active-since.json", degraded, f"/cost/agents/{w.REC_BETA}", w.DEV2)

    waiting = fleet()
    waiting.billing.forget()
    take("cost-summary.never-collected.json", waiting, "/cost/summary", w.FINOPS)
    take("agent-cost.never-collected.json", waiting, ALPHA, w.DEV1)

    off = fleet(billed=False)
    take("cost-summary.disabled.json", off, "/cost/summary", w.FINOPS)
    take("agent-cost.disabled.json", off, ALPHA, w.DEV1)
    return found


def rendered(answer: Any) -> str:
    return json.dumps(answer, indent=2) + "\n"


@pytest.fixture
def answers(fleet: Fleet) -> dict[str, Any]:
    return answers_of(fleet)


def test_each_file_is_what_the_application_answers(answers):
    if os.environ.get("PORTAL_WRITE_WIRE_FIXTURES") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, answer in answers.items():
            (FIXTURES / name).write_text(rendered(answer), encoding="utf-8")
    assert sorted(path.name for path in FIXTURES.glob("*.json")) == sorted(answers)
    for name, answer in answers.items():
        assert (FIXTURES / name).read_text(encoding="utf-8") == rendered(answer), (
            f"{name} is not what the API answers now. If the change is meant, write the files again "
            "(see the top of this file) and tell the front end."
        )


def test_the_files_show_the_states_a_screen_has_to_draw(answers):
    summaries = {name: body for name, body in answers.items() if name.startswith("cost-summary.")}
    agents = {name: body for name, body in answers.items() if name.startswith("agent-cost.")}
    # Every answer has every field of its model, null where there is nothing: a screen reads no absent field.
    for body in summaries.values():
        assert set(body) == set(CostSummary.model_fields)
    for body in agents.values():
        assert set(body) == set(AgentCost.model_fields)
    assert {body["state"] for body in summaries.values()} == set(view.SUMMARY_STATES)
    assert {body["state"] for body in agents.values()} == {
        "ok",
        "no_runtime",
        "runtime_not_read",
        "tag_not_active",
        "tag_status_unknown",
        "account_unreadable",
        "never_collected",
        "snapshot_unreadable",
        "disabled",
    }
    stale = summaries["cost-summary.stale.json"]
    assert (stale["state"], stale["totals"]) == ("stale", summaries["cost-summary.ok.json"]["totals"])
    assert (agents["agent-cost.stale.json"]["state"], agents["agent-cost.stale.json"]["stale"]) == ("ok", True)
    assert summaries["cost-summary.snapshot-unreadable.json"]["detail"].endswith("(InternalServerError).")
    # Only ok carries figures. Everywhere else they are null, and no day is listed.
    for name, body in agents.items():
        figures = (body["month_to_date_usd"], body["previous_month_usd"], body["daily"])
        assert (figures == (None, None, [])) is (body["state"] != "ok"), name
        assert body["detail"] and body["basis"] and body["lag_note"] == view.LAG_NOTE
    ok = summaries["cost-summary.ok.json"]
    assert ok["totals"] == {"month_to_date_usd": 78.5, "previous_month_usd": 50.75}
    assert {tag["status"] for tag in ok["tags"]} == {"active"} and ok["warnings"] == []
    # Tags that are not active: every allocation figure is null, and each tag says what to do.
    inactive = summaries["cost-summary.tags-not-active.json"]
    assert {(tag["status"], tag["source"]) for tag in inactive["tags"]} == {("inactive", "payer")}
    assert all(tag["what_to_do"] for tag in inactive["tags"])
    for allocation in inactive["allocation"].values():
        assert (allocation["available"], allocation["allocated_usd"], allocation["coverage_pct"]) == (False, None, None)
    assert inactive["totals"]["month_to_date_usd"] == 78.5 and inactive["by_agent"] == []
    # No payer account and no tagged cost: unknown, never inactive, and the warning names the error code.
    unknown = summaries["cost-summary.tag-status-unknown.json"]
    assert {(tag["status"], tag["source"]) for tag in unknown["tags"]} == {("unknown", "none")}
    assert any("(AccessDeniedException)" in said for said in unknown["warnings"])
    # An account that could not be read, a budget that is missing, and tags that became active this month.
    degraded = summaries["cost-summary.account-not-read.json"]
    assert [(a["account_alias"], a["state"]) for a in degraded["accounts"]] == [
        ("place-one", "role_missing"),
        ("place-two", "ok"),
    ]
    assert degraded["totals"]["month_to_date_usd"] == 42.75
    assert [budget["state"] for budget in degraded["budgets"]] == ["not_found"]
    assert any("cost-centre became active on 2026-11-29" in said for said in degraded["warnings"])
    assert {tag["active_since"] for tag in degraded["tags"]} == {"2026-11-29T00:15:00Z"}
    since = agents["agent-cost.active-since.json"]
    # Last month's cost was billed before the tags were active: it carries no value of them.
    assert (since["state"], since["month_to_date_usd"], since["previous_month_usd"]) == ("ok", 8.5, 0.0)
    assert "became active on 2026-11-29" in since["detail"]
    # The states with no snapshot behind them.
    assert summaries["cost-summary.never-collected.json"]["collected_at"] is None
    disabled = summaries["cost-summary.disabled.json"]
    assert disabled["resource_tag_coverage"]["runtimes_readable"] == 5 and disabled["accounts"] == []
    # No file holds a full account id.
    for name, body in answers.items():
        text = json.dumps(body)
        assert w.PLACE_ONE not in text and w.PLACE_TWO not in text, name
