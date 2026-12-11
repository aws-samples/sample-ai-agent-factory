# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The cost collector: what it asks AWS Cost Explorer and AWS Budgets, what it stores, and how each failure is said.

Every refusal sits beside the case that is served. The fakes check each
request against the pinned SDK's model before they answer
(``tests/cost_fakes.py``).
"""

from __future__ import annotations

import ast
import datetime as dt
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from portal_api.aws import budgets as budgets_reader
from portal_api.aws import cost_store, costexplorer
from portal_api.aws import session as aws_session
from portal_api.config import ConfigError, load_collector_settings
from portal_api.cost import collector as collector_module
from portal_api.cost import snapshot as snap
from portal_api.cost import snapshot_writer
from portal_api.cost.collector import (
    CollectionNotStored,
    Collector,
    Periods,
    infer_tags,
    periods,
    reduce_daily,
    reduce_table,
)
from tests.cost_fakes import FakeBudgets, FakeCostExplorer, budget, line, model_of
from tests.cost_scene import (
    ACTIVATED_AT,
    BILLING_EXTERNAL,
    BILLING_ROLE,
    CELLS,
    EXTERNAL,
    ONE,
    PAYER,
    REGION,
    TABLE,
    TAGS,
    TWO,
    Scene,
    amounts,
    cell,
    cost_role,
    tagged,
)
from tests.fakes import client_error
from tests.test_posture import not_in_the_sdk
from tests.test_sweeper_role import LeadingKeys

D = Decimal


@pytest.fixture
def scene() -> Scene:
    return Scene()


# --- 1. what a run asks about ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "previous", "month", "end", "daily"),
    [
        ("2026-11-30", "2026-10-01", "2026-11-01", "2026-12-01", "2026-11-01"),
        ("2026-11-15", "2026-10-01", "2026-11-01", "2026-11-16", "2026-10-17"),
        # The first day of a month: the current month is that one day.
        ("2026-12-01", "2026-11-01", "2026-12-01", "2026-12-02", "2026-11-02"),
        # January: the previous month is December of the year before.
        ("2027-01-10", "2026-12-01", "2027-01-01", "2027-01-11", "2026-12-12"),
        # After a February of 28 days and of 29.
        ("2027-03-01", "2027-02-01", "2027-03-01", "2027-03-02", "2027-01-31"),
        ("2028-03-31", "2028-02-01", "2028-03-01", "2028-04-01", "2028-03-02"),
    ],
)
def test_a_run_asks_about_the_previous_month_the_current_month_and_the_last_thirty_days(
    today, previous, month, end, daily
):
    when = periods(dt.date.fromisoformat(today))
    assert when == Periods(*(dt.date.fromisoformat(day) for day in (previous, month, end, daily)))
    assert (when.previous_month, when.month) == (previous[:7], month[:7])
    dates = when.daily_dates
    assert len(dates) == 30 and dates[0] == daily and dates[-1] == today


def test_every_cost_request_is_of_the_accounts_own_cost_without_credits_refunds_and_tax(scene):
    scene.run()
    for account in (ONE, TWO):
        requests = scene.ce[account].requests
        assert len(requests) == 3
        for request in requests:
            assert request["Metrics"] == ["UnblendedCost"]
            assert request["Filter"] == {
                "And": [
                    {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account]}},
                    {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit", "Refund", "Tax"]}}},
                ]
            }
            assert "NextPageToken" not in request and "BillingViewArn" not in request
        monthly, applications, daily = requests
        assert (monthly["Granularity"], monthly["TimePeriod"]) == (
            "MONTHLY",
            {"Start": "2026-10-01", "End": "2026-12-01"},
        )
        assert monthly["GroupBy"] == [{"Type": "TAG", "Key": "agent-id"}, {"Type": "TAG", "Key": "tenant-id"}]
        assert (applications["Granularity"], applications["TimePeriod"]) == (
            monthly["Granularity"],
            monthly["TimePeriod"],
        )
        assert applications["GroupBy"] == [
            {"Type": "TAG", "Key": "application-id"},
            {"Type": "TAG", "Key": "cost-centre"},
        ]
        assert (daily["Granularity"], daily["TimePeriod"]) == ("DAILY", {"Start": "2026-11-01", "End": "2026-12-01"})
        assert daily["GroupBy"] == monthly["GroupBy"]
    # The words every figure is said with are the ones that were asked for.
    assert (snap.METRIC, snap.EXCLUDED_RECORD_TYPES) == ("UnblendedCost", ("Credit", "Refund", "Tax"))


def test_the_fake_answers_in_the_shape_the_sdk_gives(scene):
    """The answers the collector is tested on hold no field the pinned SDK's model of the answer lacks."""
    scene.run()
    ce = scene.ce[ONE]
    output = model_of("ce").operation_model("GetCostAndUsage").output_shape
    for request in ce.requests:
        answer = FakeCostExplorer(ONE, ce.lines).get_cost_and_usage(**request)
        assert not_in_the_sdk(answer, output) == []
        assert answer["ResultsByTime"]
    described = {"Budget": budget("agenticai-nonprod-ws1")}
    assert not_in_the_sdk(described, model_of("budgets").operation_model("DescribeBudget").output_shape) == []
    listed = scene.payer.list_cost_allocation_tags(TagKeys=list(TAGS))
    assert not_in_the_sdk(listed, model_of("ce").operation_model("ListCostAllocationTags").output_shape) == []
    # Twin: the check does find a field the model lacks.
    assert not_in_the_sdk(
        {"Budget": {"NoSuchField": 1}}, model_of("budgets").operation_model("DescribeBudget").output_shape
    )


# --- 2. what is stored for an account ------------------------------------------------------------------------


def test_the_two_months_are_grouped_by_agent_and_tenant_and_by_application_and_cost_centre(scene):
    run = scene.run()
    one = scene.account(ONE)
    assert (one.outcome, one.error_code, one.unit, one.alias) == ("ok", None, "USD", "place-one")
    assert (one.previous_month, one.month) == ("2026-10", "2026-11") == (run.previous_month, run.month)
    # October is closed and November is an estimate, as the service says it.
    assert (one.previous_estimated, one.month_estimated) == (False, True)
    assert one.total == amounts("34.00", "34.90")
    table = one.by_agent
    assert table.keys == ("agent-id", "tenant-id") and table.complete and table.dropped == 0
    assert {(r.first, r.second): (r.previous, r.current) for r in table.rows} == {
        ("", ""): amounts("30.00", "30.00"),
        ("alpha-agent", "ws1"): amounts("3.00", "3.75"),
        ("hub-tools", "hub9"): amounts("1.00", "0.75"),
        ("alpha-agent", ""): amounts("0", "0.40"),
    }
    # Largest first by the current month.
    assert [r.first for r in table.rows] == ["", "alpha-agent", "hub-tools", "alpha-agent"]
    assert (table.allocated_first, table.allocated_second) == (amounts("4.00", "4.90"), amounts("4.00", "4.50"))
    assert table.unread == amounts("0", "0")
    applications = one.by_application
    assert applications.keys == ("application-id", "cost-centre")
    assert {(r.first, r.second): (r.previous, r.current) for r in applications.rows} == {
        ("", ""): amounts("30.00", "30.40"),
        ("ws1", "cc-ws1"): amounts("3.00", "3.75"),
        ("hub9", "cc-hub9"): amounts("1.00", "0.75"),
    }
    assert applications.allocated_first == applications.allocated_second == amounts("4.00", "4.50")
    assert one.values_seen == ("agent-id", "tenant-id", "application-id", "cost-centre")
    assert one.requests == 3
    two = scene.account(TWO)
    assert (two.total, two.alias) == (amounts("6.00", "8.50"), "place-two")
    assert [(r.first, r.second) for r in two.by_agent.rows] == [("beta-agent", "ws2")]


def test_the_total_is_what_a_direct_request_with_the_same_period_and_filter_totals(scene):
    """The live check, offline: the stored total equals an ungrouped reading of the same months, to the cent."""
    scene.run()
    for account in (ONE, TWO):
        ce = scene.ce[account]
        stored = scene.account(account).total
        assert stored == (ce.total("2026-10-01", "2026-11-01"), ce.total("2026-11-01", "2026-12-01"))
        # Twin: without the filter the same months total something else in the account that has credits and tax.
        unfiltered = (ce.total("2026-10-01", "2026-11-01", False), ce.total("2026-11-01", "2026-12-01", False))
        assert (unfiltered != stored) is (account == ONE)
    assert scene.ce[ONE].total("2026-10-01", "2026-11-01", False) == D("32.00")


def test_in_the_management_account_only_its_own_cost_is_read(scene):
    """There the service returns every account's cost, unless the request names the linked account."""
    ce = scene.ce[ONE]
    ce.organization = True
    ce.lines = [*ce.lines, line("2026-11-11", "500.00", account=TWO, **tagged("beta-agent", "ws2"))]
    scene.run()
    assert scene.account(ONE).total == amounts("34.00", "34.90")
    assert ("beta-agent", "ws2") not in {(r.first, r.second) for r in scene.account(ONE).by_agent.rows}
    # Twin: the same request without the linked account does hold the other account's cost.
    request = {k: v for k, v in ce.requests[0].items() if k != "Filter"}
    groups = [g for r in ce.get_cost_and_usage(**request)["ResultsByTime"] for g in r["Groups"]]
    assert ["agent-id$beta-agent", "tenant-id$ws2"] in [g["Keys"] for g in groups]


def test_the_last_thirty_days_are_kept_day_by_day_for_each_pair_of_tags(scene):
    scene.run()
    one = scene.account(ONE)
    assert len(one.daily_dates) == 30 and (one.daily_dates[0], one.daily_dates[-1]) == ("2026-11-01", "2026-11-30")
    assert one.daily_complete
    series = {(s.first, s.second): dict(zip(one.daily_dates, s.amounts, strict=True)) for s in one.daily}
    assert set(series) == {("", ""), ("alpha-agent", "ws1"), ("hub-tools", "hub9"), ("alpha-agent", "")}
    alpha = {day: amount for day, amount in series[("alpha-agent", "ws1")].items() if amount}
    assert alpha == {"2026-11-29": D("1.25"), "2026-11-30": D("2.50")}
    assert {day for day, amount in series[("", "")].items() if amount} == {"2026-11-05", "2026-11-20"}
    # A day without cost is a zero of the series, not a gap.
    assert series[("alpha-agent", "ws1")]["2026-11-01"] == 0


def test_a_tag_that_is_not_active_returns_no_value_and_proves_nothing(scene):
    """Measured: an inactive tag, and an active tag with no tagged cost, both come back as one empty group."""
    scene.ce[ONE].active_since = {}  # no key is an active cost allocation tag
    scene.run()
    one = scene.account(ONE)
    assert [(r.first, r.second, r.previous, r.current) for r in one.by_agent.rows] == [("", "", D("34.00"), D("34.90"))]
    assert one.by_agent.allocated_first == one.by_agent.allocated_second == amounts("0", "0")
    assert one.values_seen == () and one.total == amounts("34.00", "34.90")
    # Twin: the other account's tags are active, and it shows them.
    assert scene.account(TWO).values_seen == ("agent-id", "tenant-id", "application-id", "cost-centre")


# --- 3. pages, and the limit on them ---------------------------------------------------------------------


def many_agents(count: int) -> list[Any]:
    return [line("2026-11-12", "1.00", **tagged(f"agent-{n:03}", "ws1")) for n in range(count)]


def test_every_page_of_an_answer_is_followed_and_counted(scene):
    scene.ce[TWO].page_size = 1
    scene.ce[TWO].lines = [*scene.ce[TWO].lines, line("2026-11-13", "1.00", **tagged("gamma-agent", "ws2"))]
    scene.run()
    two = scene.account(TWO)
    # The reading by agent has three groups (two agents in November, one in October): three pages.
    # The reading by application has two, and the daily one three.
    tokens = [r.get("NextPageToken") for r in scene.ce[TWO].requests]
    assert tokens == [None, "1", "2", None, "1", None, "1", "2"]
    assert {(r.first, r.second): (r.previous, r.current) for r in two.by_agent.rows} == {
        ("beta-agent", "ws2"): amounts("6.00", "8.50"),
        ("gamma-agent", "ws2"): amounts("0", "1.00"),
    }
    assert two.total == amounts("6.00", "9.50") and two.by_agent.complete and two.daily_complete
    assert two.requests == len(scene.ce[TWO].requests) == 3 + 2 + 3
    # Twin: with every answer in one page the same figures take three requests.
    scene.ce[TWO].page_size = None
    scene.ce[TWO].requests.clear()
    scene.now += dt.timedelta(hours=12)
    scene.run()
    assert scene.account(TWO).total == two.total and scene.account(TWO).requests == 3


def test_a_reading_stops_at_five_pages_and_what_it_did_not_read_is_stated_not_guessed(scene):
    ce = scene.ce[TWO]
    ce.lines = many_agents(12)  # twelve groups, two to a page: six pages
    ce.page_size = 2
    scene.run()
    two = scene.account(TWO)
    monthly = [r for r in ce.requests if r["Granularity"] == "MONTHLY"]
    by_agent = [r for r in monthly if r.get("GroupBy", [{}])[0].get("Key") == "agent-id"]
    assert len(by_agent) == costexplorer.MAX_PAGES == 5
    # One more request, without groups, for the account's total: it is whole.
    (whole,) = [r for r in monthly if "GroupBy" not in r]
    assert whole["TimePeriod"] == {"Start": "2026-10-01", "End": "2026-12-01"} and "Filter" in whole
    assert two.total == amounts("0", "12.00")
    assert (two.by_agent.complete, len(two.by_agent.rows)) == (False, 10)
    # Ten groups were read. The other two are in the total, and nowhere as a tagged or an untagged amount.
    assert two.by_agent.allocated_first == amounts("0", "10.00") and two.by_agent.unread == amounts("0", "2.00")
    # The reading by application and cost centre was whole: one group.
    assert two.by_application.complete and two.by_application.unread == amounts("0", "0")
    # The daily reading was cut too, and keeps no series: a gap must not look like a day without cost.
    assert (two.daily, two.daily_complete) == ((), False)
    assert two.requests == len(ce.requests) == 5 + 1 + 5 + 1
    # Twin: exactly five pages are a whole reading, and no request asks for a total.
    ce.lines, ce.requests = many_agents(10), []
    scene.now += dt.timedelta(hours=12)
    scene.run()
    two = scene.account(TWO)
    assert two.by_agent.complete and two.by_agent.unread == amounts("0", "0") and len(two.by_agent.rows) == 10
    assert not [r for r in ce.requests if "GroupBy" not in r] and two.daily_complete and len(two.daily) == 10


def test_more_groups_than_are_kept_stay_in_the_sums_and_are_counted():
    groups = {(f"agent-{n:02}", "ws1"): (D(0), D(n + 1)) for n in range(8)} | {("", ""): (D(5), D(100))}
    whole = reduce_table(("agent-id", "tenant-id"), groups, (D(5), D(136)), True)
    cut = reduce_table(("agent-id", "tenant-id"), groups, (D(5), D(136)), True, max_rows=3)
    assert (len(whole.rows), whole.dropped) == (9, 0) and (len(cut.rows), cut.dropped) == (3, 6)
    assert [r.first for r in cut.rows] == ["", "agent-07", "agent-06"]  # the largest of the current month
    # The sums are of every group that was read, whatever number of rows is kept.
    assert cut.allocated_first == whole.allocated_first == (D(0), D(36))
    assert cut.unread == whole.unread == (D(0), D(0))
    # A group with no amount in either month is not a row, and is not counted as dropped.
    empty = reduce_table(("agent-id", "tenant-id"), {("x", "y"): (D(0), D(0))}, (D(0), D(0)), True)
    assert (empty.rows, empty.dropped) == ((), 0)
    # A reading that was cut states what its groups do not cover.
    partial = reduce_table(("agent-id", "tenant-id"), groups, (D(5), D(150)), False)
    assert (partial.complete, partial.unread) == (False, (D(0), D(14)))


def test_the_daily_series_are_kept_for_the_largest_pairs_and_say_when_some_are_left_out():
    reading = costexplorer.Reading(
        amounts={
            "2026-11-01": {("a", "t"): D(1), ("b", "t"): D(5)},
            "2026-11-02": {("a", "t"): D(2), ("c", "t"): D(0)},
        }
    )
    dates = ("2026-11-01", "2026-11-02", "2026-11-03")
    series, complete = reduce_daily(reading, dates)
    assert complete and [(s.first, s.amounts) for s in series] == [("b", (D(5), D(0), D(0))), ("a", (D(1), D(2), D(0)))]
    kept, complete = reduce_daily(reading, dates, max_series=1)
    assert not complete and [s.first for s in kept] == ["b"]
    # A reading that was cut keeps nothing.
    reading.complete = False
    assert reduce_daily(reading, dates) == ((), False)


# --- 4. an account that cannot be read is a state, and never stops another ----------------------------------


def outcome_of(scene: Scene, account: str = ONE) -> tuple[str, str | None]:
    found = scene.account(account)
    return found.outcome, found.error_code


def test_a_role_that_cannot_be_assumed_is_role_missing(scene):
    del scene.assumed.roles[cost_role(ONE)]
    run = scene.run()
    assert outcome_of(scene) == ("role_missing", "AccessDenied")
    one = scene.account(ONE)
    assert (one.total, one.by_agent, one.daily, one.budgets, one.requests) == (None, None, (), (), 0)
    assert scene.ce[ONE].requests == [] and scene.budgets[ONE].requests == []
    # The other account is read as if nothing had happened, and the run says both.
    assert outcome_of(scene, TWO) == ("ok", None)
    assert [(a.account_id, a.outcome, a.error_code, a.stored) for a in run.accounts] == [
        (ONE, "role_missing", "AccessDenied", True),
        (TWO, "ok", None, True),
    ]


def test_a_role_that_asks_for_another_external_id_is_role_missing(scene):
    cells = [{**c, "externalId": "another-external-id"} if c["accountId"] == ONE else c for c in CELLS]
    wrong = Scene(cells=cells)
    wrong.run()
    assert outcome_of(wrong) == ("role_missing", "AccessDenied") and outcome_of(wrong, TWO) == ("ok", None)
    assert (cost_role(ONE), "another-external-id", "us-east-1", "ce") in wrong.assumed.calls
    # Twin: with the external id the role was deployed with, the same account is read.
    scene.run()
    assert outcome_of(scene) == ("ok", None)
    assert (cost_role(ONE), EXTERNAL, "us-east-1", "ce") in scene.assumed.calls


@pytest.mark.parametrize(
    ("raised", "outcome", "code"),
    [
        (client_error("AccessDeniedException", "GetCostAndUsage"), "cost_explorer_denied", "AccessDeniedException"),
        (client_error("DataUnavailableException", "GetCostAndUsage"), "data_unavailable", "DataUnavailableException"),
        (client_error("LimitExceededException", "GetCostAndUsage"), "error", "LimitExceededException"),
        (client_error("BillExpirationException", "GetCostAndUsage"), "error", "BillExpirationException"),
        (TimeoutError("no answer"), "error", "TimeoutError"),
    ],
)
def test_what_cost_explorer_refuses_is_the_accounts_state_and_the_other_account_is_still_read(
    scene, raised, outcome, code
):
    scene.ce[ONE].fail["all"] = raised
    run = scene.run()
    assert outcome_of(scene) == (outcome, code)
    one = scene.account(ONE)
    assert (one.total, one.by_agent, one.by_application, one.daily) == (None, None, None, ())
    assert one.requests == 1  # the request that was refused was sent
    # The budgets are another service's to give: they were read all the same.
    assert [b.state for b in one.budgets] == ["not_found", "ok"]
    assert outcome_of(scene, TWO) == ("ok", None) and scene.account(TWO).total == amounts("6.00", "8.50")
    assert {a.account_id: a.outcome for a in run.accounts} == {ONE: outcome, TWO: "ok"}


def test_a_reading_that_fails_part_of_the_way_gives_no_figures_and_counts_what_it_sent(scene):
    scene.ce[ONE].fail[3] = client_error("LimitExceededException", "GetCostAndUsage")  # the daily reading
    scene.run()
    one = scene.account(ONE)
    assert (one.outcome, one.error_code, one.total, one.requests) == ("error", "LimitExceededException", None, 3)
    # Twin: the same account without the failure.
    del scene.ce[ONE].fail[3]
    scene.now += dt.timedelta(hours=12)
    scene.run()
    assert outcome_of(scene) == ("ok", None)


@pytest.mark.parametrize(
    "broken",
    [
        {"Keys": ["agent-id$a"], "Metrics": {"UnblendedCost": {"Amount": "1", "Unit": "USD"}}},  # one key for two tags
        {"Keys": ["a", "tenant-id$t"], "Metrics": {"UnblendedCost": {"Amount": "1", "Unit": "USD"}}},  # no "<key>$"
        {"Keys": ["agent-id$a", "tenant-id$t"], "Metrics": {"UnblendedCost": {"Amount": "NaN", "Unit": "USD"}}},
        {"Keys": ["agent-id$a", "tenant-id$t"], "Metrics": {"UnblendedCost": {"Amount": "1e3", "Unit": "USD"}}},
        {"Keys": ["agent-id$a", "tenant-id$t"], "Metrics": {"BlendedCost": {"Amount": "1", "Unit": "USD"}}},
        {"Keys": ["agent-id$a", "tenant-id$t"], "Metrics": {}},
    ],
)
def test_an_answer_that_is_not_of_the_documented_form_is_used_for_nothing(scene, broken):
    good = {"Keys": ["agent-id$a", "tenant-id$t"], "Metrics": {"UnblendedCost": {"Amount": "1.5", "Unit": "USD"}}}

    def answer(group: dict[str, Any]) -> dict[str, Any]:
        period = {"Start": "2026-11-01", "End": "2026-12-01"}
        return {"ResultsByTime": [{"TimePeriod": period, "Groups": [group], "Total": {}, "Estimated": True}]}

    scene.ce[ONE].answers[1] = answer(broken)
    scene.run()
    assert outcome_of(scene) == ("error", "MalformedAnswer") and scene.account(ONE).total is None
    # Twin: the same answer with a group of the documented form is read.
    scene.ce[ONE].answers[1] = answer(good)
    scene.ce[ONE].requests.clear()
    scene.now += dt.timedelta(hours=12)
    scene.run()
    assert outcome_of(scene) == ("ok", None) and scene.account(ONE).total == amounts("0", "1.5")


def test_an_account_that_is_answered_in_another_currency_gives_no_figures(scene):
    scene.ce[ONE].unit = "CNY"
    scene.run()
    assert outcome_of(scene) == ("error", "UnitNotUSD") and scene.account(ONE).total is None
    assert outcome_of(scene, TWO) == ("ok", None)
    # Twin: one answer in two units is not added up either.
    mixed = {
        "ResultsByTime": [
            {
                "TimePeriod": {"Start": "2026-11-01", "End": "2026-12-01"},
                "Groups": [
                    {
                        "Keys": ["agent-id$a", "tenant-id$"],
                        "Metrics": {"UnblendedCost": {"Amount": "1", "Unit": "USD"}},
                    },
                    {
                        "Keys": ["agent-id$b", "tenant-id$"],
                        "Metrics": {"UnblendedCost": {"Amount": "1", "Unit": "CNY"}},
                    },
                ],
            }
        ]
    }
    scene.ce[TWO].answers[1] = mixed
    scene.ce[TWO].requests.clear()
    scene.now += dt.timedelta(hours=12)
    scene.run()
    assert outcome_of(scene, TWO) == ("error", "MalformedAnswer")


def test_an_account_with_no_cost_at_all_is_read_as_zero_and_not_as_a_failure(scene):
    scene.ce[TWO].lines = []
    scene.run()
    two = scene.account(TWO)
    assert (two.outcome, two.total, two.unit) == ("ok", amounts("0", "0"), None)
    assert two.by_agent.rows == () and two.daily == () and two.daily_complete and two.values_seen == ()


# --- 5. the status of the tags ------------------------------------------------------------------------------


def statuses(run: snap.RunSnapshot) -> dict[str, tuple[str, str, str | None]]:
    return {tag.key: (tag.status, tag.source, tag.changed_at) for tag in run.tags}


def test_the_payer_account_says_which_tags_are_active_and_since_when(scene):
    run = scene.run()
    assert run.payer_reader == "ok"
    assert statuses(run) == dict.fromkeys(TAGS, ("active", "payer", ACTIVATED_AT))
    (request,) = scene.payer.requests
    assert request == {"TagKeys": list(TAGS), "Type": "UserDefined"}
    assert (BILLING_ROLE, BILLING_EXTERNAL, "us-east-1", "ce") in scene.assumed.calls
    # Six requests for the two accounts, and the one that asked for the tag status.
    assert run.requests == 7


def test_the_payer_account_says_inactive_and_not_seen(scene):
    scene.payer.tags = {
        "agent-id": ("Active", ACTIVATED_AT),
        "tenant-id": ("Inactive", "2026-10-01T08:00:00Z"),
        "application-id": ("Inactive", None),
        # cost-centre and environment: the payer account has never seen the key.
    }
    assert statuses(scene.run()) == {
        "agent-id": ("active", "payer", ACTIVATED_AT),
        "tenant-id": ("inactive", "payer", "2026-10-01T08:00:00Z"),
        "application-id": ("inactive", "payer", None),
        "cost-centre": ("not_seen", "payer", None),
        "environment": ("not_seen", "payer", None),
    }


def test_without_the_payer_account_a_tag_is_active_only_when_a_value_of_it_came_back(scene):
    alone = Scene(billing=False)
    run = alone.run()
    assert run.payer_reader == "not_configured" and alone.payer.requests == []
    assert not [call for call in alone.assumed.calls if call[0] == BILLING_ROLE]
    # The four tags cost is grouped by came back with values. No reading is grouped by the fifth.
    assert statuses(run) == {
        **dict.fromkeys(TAGS[:4], ("active", "inferred", None)),
        "environment": ("unknown", "none", None),
    }
    assert run.requests == 6
    # Twin: with no tagged cost anywhere nothing is known. Unknown, never inactive.
    for ce in alone.ce.values():
        ce.active_since = {}
    alone.now += dt.timedelta(hours=12)
    assert statuses(alone.run()) == dict.fromkeys(TAGS, ("unknown", "none", None))


def test_a_value_seen_in_one_account_is_enough_and_an_account_that_failed_proves_nothing():
    def account(account_id: str, outcome: str, seen: tuple[str, ...]) -> snap.AccountSnapshot:
        return snap.AccountSnapshot(account_id=account_id, outcome=outcome, collected_at="x", values_seen=seen)

    found = {t.key: t.status for t in infer_tags([account(ONE, "ok", ()), account(TWO, "ok", ("agent-id",))])}
    assert found == {**dict.fromkeys(TAGS, "unknown"), "agent-id": "active"}
    failed = {t.key: t.status for t in infer_tags([account(ONE, "error", ("agent-id",))])}
    assert failed == dict.fromkeys(TAGS, "unknown")


@pytest.mark.parametrize(
    ("break_it", "code"),
    [
        (lambda scene: scene.assumed.roles.pop(BILLING_ROLE), "AccessDenied"),
        (
            lambda scene: setattr(scene.payer, "fail", client_error("AccessDeniedException", "ListCostAllocationTags")),
            "AccessDeniedException",
        ),
        (lambda scene: scene.payer.tags.update({"agent-id": ("Pending", None)}), "MalformedAnswer"),
    ],
)
def test_a_payer_account_that_cannot_be_read_leaves_what_the_cost_shows_and_says_why(scene, break_it, code):
    break_it(scene)
    run = scene.run()
    assert run.payer_reader == code
    assert statuses(run)["agent-id"] == ("active", "inferred", None)
    assert statuses(run)["environment"] == ("unknown", "none", None)
    # The accounts were read all the same.
    assert [a.outcome for a in run.accounts] == ["ok", "ok"]


def test_a_member_account_is_never_asked_for_the_tag_status(scene):
    """It is refused there (measured), so the collector asks the payer account or nobody."""
    with pytest.raises(Exception, match="AccessDeniedException"):
        scene.ce[ONE].list_cost_allocation_tags(TagKeys=["agent-id"])
    scene.run()
    assert all("TagKeys" not in request for account in (ONE, TWO) for request in scene.ce[account].requests)


# --- 6. budgets -------------------------------------------------------------------------------------------


def test_the_budget_of_each_cell_is_read_by_its_exact_name(scene):
    scene.run()
    one = {b.name: b for b in scene.account(ONE).budgets}
    assert sorted(one) == ["agenticai-nonprod-hub9", "agenticai-nonprod-ws1"]
    found = one["agenticai-nonprod-ws1"]
    assert (found.state, found.tenant_id, found.environment) == ("ok", "ws1", "nonprod")
    assert (found.limit, found.actual, found.forecast, found.unit) == (D("100"), D("40.5"), D("81"), "USD")
    assert (found.time_unit, found.filter_tag_keys, found.error_code) == ("MONTHLY", ("application-id",), None)
    missing = one["agenticai-nonprod-hub9"]
    assert (missing.state, missing.limit, missing.actual, missing.error_code) == ("not_found", None, None, None)
    assert [(b.name, b.state) for b in scene.account(TWO).budgets] == [("agenticai-prod-ws2", "not_found")]
    assert scene.budgets[ONE].requests == [
        {"AccountId": ONE, "BudgetName": "agenticai-nonprod-hub9", "ShowFilterExpression": True},
        {"AccountId": ONE, "BudgetName": "agenticai-nonprod-ws1", "ShowFilterExpression": True},
    ]
    # Two cells of one tenant and environment have one budget, and it is asked for once.
    twice = Scene(cells=[*CELLS, cell("ws2", "gamma-agent", TWO, "prod")])
    twice.run()
    assert [r["BudgetName"] for r in twice.budgets[TWO].requests] == ["agenticai-prod-ws2"]


@pytest.mark.parametrize(
    ("raised", "state", "code"),
    [
        (client_error("NotFoundException", "DescribeBudget"), "not_found", None),
        (client_error("AccessDeniedException", "DescribeBudget"), "not_permitted", "AccessDeniedException"),
        (client_error("ThrottlingException", "DescribeBudget"), "error", "ThrottlingException"),
        (client_error("InternalErrorException", "DescribeBudget"), "error", "InternalErrorException"),
    ],
)
def test_a_budget_that_cannot_be_read_says_so_and_fails_nothing(scene, raised, state, code):
    scene.budgets[ONE].fail["agenticai-nonprod-ws1"] = raised
    scene.run()
    found = {b.name: b for b in scene.account(ONE).budgets}["agenticai-nonprod-ws1"]
    assert (found.state, found.error_code, found.limit) == (state, code, None)
    # The account's cost was read all the same.
    assert outcome_of(scene) == ("ok", None)


@pytest.mark.parametrize(
    ("described", "expected"),
    [
        (budget("b", form="FilterExpression"), ("ok", ("application-id",))),
        (budget("b", tag=None), ("ok", ())),
        (budget("b", tag="team", form="FilterExpression"), ("ok", ("team",))),
        (budget("b", actual=None, forecast=None), ("ok", ("application-id",))),
        (budget("b", kind="USAGE"), ("error", ())),
        ({k: v for k, v in budget("b").items() if k != "BudgetLimit"}, ("error", ())),
    ],
)
def test_what_is_read_of_a_budget(described, expected):
    fake = FakeBudgets(ONE, {"agenticai-nonprod-ws1": described})
    found = budgets_reader.read(fake, ONE, "agenticai-nonprod-ws1", "ws1", "nonprod")
    assert (found.state, found.filter_tag_keys) == expected
    if described.get("BudgetType") == "USAGE":
        assert found.error_code == "NotACostBudget"
    if "BudgetLimit" not in described:
        assert found.error_code == "MalformedAnswer"
    if not described["CalculatedSpend"]:
        # A budget that states no spend yet is read, with none: not with a zero.
        assert (found.state, found.limit, found.actual, found.forecast) == ("ok", D("100"), None, None)


def test_the_tag_keys_a_budget_filters_on_are_read_from_either_form():
    both = {
        "CostFilters": {"TagKeyValue": ["user:application-id$ws1", "user:team$a$b"], "Service": ["Amazon Bedrock"]},
        "FilterExpression": {
            "Or": [{"Tags": {"Key": "cost-centre", "Values": ["x"]}}, {"Not": {"Tags": {"Key": "user:env"}}}]
        },
    }
    assert budgets_reader.filter_tag_keys(both) == ("application-id", "cost-centre", "env", "team")
    assert budgets_reader.filter_tag_keys({}) == () and budgets_reader.filter_tag_keys({"CostFilters": None}) == ()


def test_the_collector_asks_for_no_budget_but_the_blueprints_and_never_for_the_list(scene):
    """The cost reader may read the budgets named agenticai-* only, and there is nothing here that lists."""
    assert snap.budget_name("prod", "ws2") == "agenticai-prod-ws2"
    scene.run()
    names = [r["BudgetName"] for account in (ONE, TWO) for r in scene.budgets[account].requests]
    assert names and all(name.startswith("agenticai-") for name in names)
    assert not hasattr(scene.budgets[ONE], "describe_budgets")
    # Twin: a name outside that pattern is refused by the role, as the fake stands for it.
    with pytest.raises(Exception, match="AccessDeniedException"):
        scene.budgets[ONE].describe_budget(AccountId=ONE, BudgetName="another-budget")


# --- 7. what is written, and where ------------------------------------------------------------------------


def test_one_item_for_each_account_and_one_for_the_run_under_the_cost_leading_key(scene):
    run = scene.run()
    assert sorted(scene.dynamo.items) == [
        (f"COST#ACCOUNT#{ONE}", "LATEST"),
        (f"COST#ACCOUNT#{TWO}", "LATEST"),
        ("COST#RUN", "LATEST"),
    ]
    assert scene.dynamo.tables == [("put_item", TABLE)] * 3
    assert scene.assumed.platform_calls == []  # the table client is handed to the collector, in its home Region
    item = scene.dynamo.items[("COST#RUN", "LATEST")]
    assert set(item) == {"pk", "sk", "at", "schema", "data"}
    assert (item["schema"]["S"], item["at"]["S"]) == ("agenticai.portal-cost-run/1", run.started_at)
    assert run.started_at == run.finished_at == "2026-11-30T09:00:00.000000Z"
    assert (run.interval_hours, run.month, run.previous_month) == (12, "2026-11", "2026-10")
    document = json.loads(item["data"]["S"])
    assert document["accounts"] == [
        {"account_id": ONE, "alias": "place-one", "outcome": "ok", "error_code": None, "stored": True},
        {"account_id": TWO, "alias": "place-two", "outcome": "ok", "error_code": None, "stored": True},
    ]
    # Amounts are stored as the decimal text the service sent.
    account = json.loads(scene.dynamo.items[(f"COST#ACCOUNT#{TWO}", "LATEST")]["data"]["S"])
    assert account["total"] == ["6.00", "8.50"] and account["by_agent"]["rows"] == [
        ["beta-agent", "ws2", "6.00", "8.50"]
    ]
    # What the read API reads back is what was stored.
    stored = scene.stored()
    assert stored.run == run and sorted(stored.accounts) == [ONE, TWO] and stored.unreadable == {}


def test_the_next_run_replaces_each_item_and_an_older_run_never_replaces_a_newer_one(scene):
    scene.run()
    first = scene.account(TWO)
    scene.ce[TWO].lines = [*scene.ce[TWO].lines, line("2026-11-30", "1.00", **tagged("beta-agent", "ws2"))]
    scene.now += dt.timedelta(hours=12)
    second = scene.run()
    assert len(scene.dynamo.items) == 3 and len(scene.dynamo.replaced) == 3
    assert scene.account(TWO).total == amounts("6.00", "9.50") and scene.stored().run == second
    assert scene.account(TWO).collected_at > first.collected_at
    # A run with an earlier clock (a write that arrives late) changes nothing.
    scene.now -= dt.timedelta(hours=6)
    scene.ce[TWO].lines = []
    scene.run()
    assert scene.account(TWO).total == amounts("6.00", "9.50") and scene.stored().run == second
    assert len(scene.dynamo.replaced) == 3


def test_the_write_carries_the_condition_and_no_other_write_exists():
    writer = Path(snapshot_writer.__file__).read_text(encoding="utf-8")
    tree = ast.parse(writer)
    called = [n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    # One request to the service, and it is the write. ``get`` reads the error code of a write that was refused.
    assert [name for name in called if name != "get"] == ["put_item"]
    assert 'ConditionExpression="attribute_not_exists(#at) OR #at < :at"' in writer
    assert "TableName=table" in writer
    # It knows the form of a snapshot item and nothing else of the portal: not the audit table, not a role.
    imported = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported == {"__future__", "typing", "botocore.exceptions", "portal_api.cost.snapshot"}
    assert not [n for n in ast.walk(tree) if isinstance(n, ast.Import)]
    collector = Path(collector_module.__file__).read_text(encoding="utf-8")
    assert "put_item" not in collector and collector.count("snapshot_writer.put(") == 2


def test_the_collector_keeps_to_the_leading_key_of_its_role(scene):
    """Its role may write under COST#* and read nothing. A whole run stays inside that."""
    scene.dynamo = scene.assumed.dynamodb = guarded = LeadingKeys({}, write=("COST#",), read=())
    scene.run()
    assert guarded.denied == [] and len(guarded.items) == 3 and "query" not in guarded.calls
    # Twin: a role that may write under another key is refused, and the run fails loudly.
    scene.dynamo = scene.assumed.dynamodb = refused = LeadingKeys({}, write=("RECORD#",), read=())
    scene.now += dt.timedelta(hours=12)
    with pytest.raises(CollectionNotStored, match="AccessDeniedException"):
        scene.run()
    assert refused.items == {} and [operation for operation, _ in refused.denied] == ["PutItem"] * 3


def refuse_writes_of(table: Any, partition_key: str) -> None:
    """Make every write of one item fail. By its key, not by its number: the accounts are stored as each is read."""
    write = table.put_item

    def put_item(**kwargs: Any) -> Any:
        if kwargs["Item"]["pk"]["S"] == partition_key:
            raise client_error("ProvisionedThroughputExceededException", "PutItem")
        return write(**kwargs)

    table.put_item = put_item


def test_a_run_that_cannot_store_an_item_fails_and_still_stores_the_others(scene):
    refuse_writes_of(scene.dynamo, f"COST#ACCOUNT#{ONE}")
    with pytest.raises(CollectionNotStored, match="1 account snapshot"):
        scene.run()
    assert sorted(pk for pk, _ in scene.dynamo.items) == [f"COST#ACCOUNT#{TWO}", "COST#RUN"]
    listed = {a.account_id: a.stored for a in scene.stored().run.accounts}
    assert listed == {ONE: False, TWO: True}
    # A run that cannot be stored fails too.
    late = Scene()
    refuse_writes_of(late.dynamo, "COST#RUN")
    with pytest.raises(CollectionNotStored, match="the run could not be stored"):
        late.run()
    assert sorted(pk for pk, _ in late.dynamo.items) == [f"COST#ACCOUNT#{ONE}", f"COST#ACCOUNT#{TWO}"]
    # Twin: a run with every write through returns the run it stored.
    assert Scene().run().accounts[0].stored is True


def test_an_account_with_more_than_one_item_can_hold_says_so_and_nothing_is_cut(scene, monkeypatch):
    monkeypatch.setattr(snap, "MAX_ITEM_BYTES", 2_000)
    scene.ce[TWO].lines = many_agents(60)
    with pytest.raises(CollectionNotStored, match="SnapshotTooLarge"):
        scene.run()
    two = scene.account(TWO)
    assert (two.outcome, two.error_code, two.total, two.by_agent) == ("error", "SnapshotTooLarge", None, None)
    assert two.requests == 3 and [b.state for b in two.budgets] == ["not_found"]
    # Twin: the same account under the real limit is stored whole.
    monkeypatch.setattr(snap, "MAX_ITEM_BYTES", 350_000)
    scene.now += dt.timedelta(hours=12)
    scene.run()
    assert scene.account(TWO).outcome == "ok" and len(scene.account(TWO).by_agent.rows) == 60


def test_an_account_that_is_not_begun_in_time_is_said_and_left_to_the_next_run(scene):
    assert collector_module.RESERVE_SECONDS == 45.0
    # The function has no more than the time it keeps back: no account is begun.
    run = scene.collector().run(lambda: 45.0)
    assert {a.account_id: a.outcome for a in run.accounts} == {ONE: "not_reached", TWO: "not_reached"}
    two = scene.account(TWO)
    assert (two.outcome, two.error_code, two.total, two.budgets, two.requests) == ("not_reached", None, None, (), 0)
    assert scene.ce[ONE].requests == [] and scene.ce[TWO].requests == []
    assert not [call for call in scene.assumed.calls if call[0] in (cost_role(ONE), cost_role(TWO))]
    # The run itself is stored, with what it knows: the tag status, which takes one request.
    assert run.payer_reader == "ok" and run.requests == 1 and scene.stored().run == run
    # One account that begins in time beside one that does not.
    collector = scene.collector()
    one, two_settings = collector.settings.accounts
    when = periods(scene.now.date())
    assert collector.collect_account(one, when, lambda: True).outcome == "ok"
    assert collector.collect_account(two_settings, when, lambda: False).outcome == "not_reached"
    # Twin: with a little more time than it keeps back, both are read.
    scene.now += dt.timedelta(hours=12)
    assert [a.outcome for a in scene.collector().run(lambda: 45.5).accounts] == ["ok", "ok"]
    assert [a.outcome for a in scene.collector().run(None).accounts] == ["ok", "ok"]  # no clock to watch


# --- 8. the configuration ---------------------------------------------------------------------------------


def test_the_collectors_settings(scene):
    settings = scene.settings()
    assert (settings.env, settings.home_region, settings.cost_table, settings.refresh_hours) == (
        "nonprod",
        REGION,
        TABLE,
        12,
    )
    assert (settings.billing_reader_role_arn, settings.billing_reader_external_id) == (BILLING_ROLE, BILLING_EXTERNAL)
    one, two = settings.accounts
    assert (one.account_id, one.role_arn, one.external_id, one.alias, one.partition) == (
        ONE,
        cost_role(ONE),
        EXTERNAL,
        "place-one",
        "aws",
    )
    assert [c.key for c in one.cells] == ["ws1/alpha-agent/nonprod", "hub9/hub-tools/nonprod"]
    assert [c.key for c in two.cells] == ["ws2/beta-agent/prod"]
    assert scene.settings(PORTAL_COST_REFRESH_HOURS="6").refresh_hours == 6
    # A cell that names no cost reader is in no account of the collector.
    bare = {k: v for k, v in cell("ws3", "gamma-agent", "444444444444").items() if k != "costRoleArn"}
    assert [a.account_id for a in Scene(cells=[*CELLS, bare]).settings().accounts] == [ONE, TWO]
    assert Scene(cells=[bare]).settings().accounts == ()
    # Without the payer account's reader both of its values are absent.
    alone = Scene(billing=False).settings()
    assert (alone.billing_reader_role_arn, alone.billing_reader_external_id) == (None, None)


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"PORTAL_ACTION_ROLE": None}, "PORTAL_ACTION_ROLE is not set"),
        ({"PORTAL_ACTION_ROLE": "sweeper"}, "PORTAL_ACTION_ROLE must be cost-collector"),
        ({"PORTAL_ACTION_ROLE": "containment"}, "PORTAL_ACTION_ROLE must be cost-collector"),
        ({"PORTAL_ENV": "staging"}, "PORTAL_ENV must be nonprod or prod"),
        ({"PORTAL_REGISTRY_REGION": None}, "PORTAL_REGISTRY_REGION is not set"),
        ({"PORTAL_COST_TABLE": None}, "PORTAL_COST_TABLE is not set"),
        ({"PORTAL_COST_TABLE": "a b"}, "PORTAL_COST_TABLE is missing or malformed"),
        ({"PORTAL_CELLS": None}, "PORTAL_CELLS is not set"),
        ({"PORTAL_COST_REFRESH_HOURS": "soon"}, "PORTAL_COST_REFRESH_HOURS must be an integer"),
        ({"PORTAL_COST_REFRESH_HOURS": "0"}, "PORTAL_COST_REFRESH_HOURS must be between 1 and 168"),
        ({"PORTAL_COST_REFRESH_HOURS": "169"}, "PORTAL_COST_REFRESH_HOURS must be between 1 and 168"),
        ({"PORTAL_BILLING_READER_ROLE_ARN": "arn:aws:iam::1:role/x"}, "PORTAL_BILLING_READER_ROLE_ARN is missing"),
        ({"PORTAL_BILLING_READER_EXTERNAL_ID": None}, "PORTAL_BILLING_READER_ROLE_ARN is set but"),
        ({"PORTAL_BILLING_READER_ROLE_ARN": None}, "PORTAL_BILLING_READER_EXTERNAL_ID is set but"),
        ({"PORTAL_BILLING_READER_EXTERNAL_ID": "a b"}, "PORTAL_BILLING_READER_EXTERNAL_ID is missing or malformed"),
    ],
)
def test_a_configuration_the_collector_refuses(scene, changes, said):
    with pytest.raises(ConfigError, match=said):
        scene.settings(**changes)
    # Twin: the configuration it was changed from is accepted.
    assert scene.settings().cost_table == TABLE


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"costRoleArn": cost_role(TWO)}, "costRoleArn is not in the cell account"),
        ({"costRoleArn": cost_role(ONE).replace("arn:aws:", "arn:aws-cn:")}, "not in the partition of readerRoleArn"),
        ({"costRoleArn": cost_role(ONE) + "\n"}, "costRoleArn is missing or malformed"),
        ({"costRoleArn": f"arn:aws:iam::{ONE}:role/AgenticAI-PortalFleetReader-nonprod"}, "must not be another role"),
        ({"cost": "yes"}, "cost must be true or false"),
    ],
)
def test_a_cost_reader_that_the_cells_name_wrongly_is_refused(scene, change, said):
    cells = [{**CELLS[0], **change}, *CELLS[1:]]
    with pytest.raises(ConfigError, match=said):
        Scene(cells=cells).settings()


def test_one_account_has_one_cost_reader_and_one_external_id(scene):
    other_role = [{**CELLS[0], "costRoleArn": cost_role(ONE) + "-2"}, *CELLS[1:]]
    other_id = [{**CELLS[0], "externalId": "another-external-id"}, *CELLS[1:]]
    for cells in (other_role, other_id):
        with pytest.raises(ConfigError, match="more than one cost reader role or external id for one account"):
            Scene(cells=cells).settings()
    # Twin: two accounts may differ in both.
    apart = [*CELLS[:2], {**CELLS[2], "externalId": "another-external-id"}]
    assert [a.external_id for a in Scene(cells=apart).settings().accounts] == [EXTERNAL, "another-external-id"]


def test_the_read_api_and_the_other_functions_take_the_same_cells(scene):
    """The flag and the role of a cost reader are part of a cell for every function. Only the collector uses a role."""
    from portal_api.config import load_action_settings, load_settings
    from tests.conftest import BASE_ENV

    cells = [{**CELLS[0], "cost": True}, CELLS[2]]
    env = {**BASE_ENV, "PORTAL_CELLS": json.dumps(cells)}
    read = load_settings(env)
    assert [(c.cost, c.cost_role_arn) for c in read.cells] == [(True, cost_role(ONE)), (False, cost_role(TWO))]
    assert load_action_settings({**env, "PORTAL_ACTION_ROLE": "registrar"}).cells == read.cells
    assert read.cost_table is None and load_settings({**env, "PORTAL_COST_TABLE": TABLE}).cost_table == TABLE
    with pytest.raises(ConfigError, match="PORTAL_COST_TABLE is missing or malformed"):
        load_settings({**env, "PORTAL_COST_TABLE": "a b"})


# --- 9. the function ----------------------------------------------------------------------------------------


class Context:
    def get_remaining_time_in_millis(self) -> int:
        return 120_000


# How the handler asked for its clients with an assumed role to be made, at each start of the function.
configured: list[Any] = []


@pytest.fixture
def entry(scene, monkeypatch):
    """The collector function's handler over the scene's accounts and table."""
    made: list[tuple[str, str]] = []
    configured.clear()

    class Clients:
        def __init__(self, home_region: str, session_name: str, assumed_config: Any = None) -> None:
            made.append((home_region, session_name))
            configured.append(assumed_config)

        def platform(self, service: str, region: str) -> Any:
            assert (service, region) == ("dynamodb", REGION)
            return scene.dynamo

        def assumed(self, *args: Any, **kwargs: Any) -> Any:
            return scene.assumed.assumed(*args, **kwargs)

    monkeypatch.setattr(collector_module, "AwsClients", Clients)
    monkeypatch.setattr(collector_module, "_clients", None)
    # The function's clock is the scene's: what a run asks about depends on the day, and these
    # tests say the same on every day they are run.
    monkeypatch.setattr(collector_module, "_now", lambda: scene.now)
    for name, value in scene.environment().items():
        monkeypatch.setenv(name, value)
    return made


def test_the_function_runs_once_under_a_session_name_of_its_own(scene, entry):
    answer = collector_module.lambda_handler({}, Context())
    assert answer == {"accounts": 2, "outcomes": {"ok": 2}, "tag_status": "ok", "requests": 7}
    assert entry == [(REGION, "portal-cost")] and aws_session.SESSION_COST == "portal-cost"
    # Its clients with a cost reader role are made to send every request once (COST-5).
    assert configured == [aws_session.ONE_ATTEMPT_CONFIG]
    assert len(scene.dynamo.items) == 3
    # The run is dated by the function's clock, and asks about the months of that day.
    stored = scene.stored().run
    assert (stored.finished_at, stored.previous_month, stored.month) == (
        "2026-11-30T09:00:00.000000Z",
        "2026-10",
        "2026-11",
    )
    # The clients are made once for an execution environment.
    collector_module.lambda_handler({}, Context())
    assert entry == [(REGION, "portal-cost")]


@pytest.mark.parametrize(
    "event",
    [
        None,
        {},
        "run",
        {"account": TWO, "start": "2020-01-01", "tags": ["x"], "force": True},
        {"Records": [{"body": json.dumps({"accounts": [PAYER]})}]},
        {"detail-type": "Scheduled Event", "source": "aws.events", "time": "2020-01-01T00:00:00Z"},
    ],
)
def test_nothing_in_the_event_chooses_what_is_asked(scene, entry, event):
    collector_module.lambda_handler(event, Context())
    asked = [json.dumps(r, sort_keys=True) for account in (ONE, TWO) for r in scene.ce[account].requests]
    plain = Scene()
    plain.run()
    assert asked == [json.dumps(r, sort_keys=True) for account in (ONE, TWO) for r in plain.ce[account].requests]
    assert sorted(scene.assumed.calls) == sorted(plain.assumed.calls)


def test_the_functions_clock_is_the_time_of_day_in_utc(scene, monkeypatch):
    """What the tests of the function set aside: without a clock of its own a run is dated now, and asks about today."""
    before = dt.datetime.now(dt.UTC)
    read = collector_module._now()
    assert read.utcoffset() == dt.timedelta(0) and before <= read <= dt.datetime.now(dt.UTC)
    # A collector that is given no clock reads the function's, each time it needs the time.
    made = Collector(scene.settings(), scene.assumed, scene.dynamo)  # type: ignore[arg-type]
    assert before <= made.now() <= dt.datetime.now(dt.UTC)
    monkeypatch.setattr(collector_module, "_now", lambda: scene.now)
    assert made.now() == scene.now
    # Twin: a collector that is given a clock keeps it.
    fixed = Collector(scene.settings(), scene.assumed, scene.dynamo, now=lambda: scene.now)  # type: ignore[arg-type]
    monkeypatch.setattr(collector_module, "_now", lambda: before)
    assert fixed.now() == scene.now


def test_a_function_that_is_configured_as_something_else_asks_nothing(scene, entry, monkeypatch):
    monkeypatch.setenv("PORTAL_ACTION_ROLE", "sweeper")
    with pytest.raises(ConfigError, match="PORTAL_ACTION_ROLE must be cost-collector"):
        collector_module.lambda_handler({}, Context())
    assert scene.assumed.calls == [] and scene.dynamo.items == {}
    # Twin: configured as the collector, it runs.
    monkeypatch.setenv("PORTAL_ACTION_ROLE", "cost-collector")
    assert collector_module.lambda_handler({}, Context())["accounts"] == 2


def test_the_handler_file_is_the_collectors_and_loads_no_web_framework():
    import subprocess
    import sys
    from pathlib import Path

    root = Path(collector_module.__file__).resolve().parents[2]
    script = (
        "import sys, cost_handler\n"
        "from portal_api.cost import collector\n"
        "assert cost_handler.handler is collector.lambda_handler\n"
        "heavy = sorted(m for m in sys.modules if m.split('.')[0] in "
        "('fastapi', 'starlette', 'mangum', 'pydantic', 'jwt'))\n"
        "assert not heavy, heavy\n"
        "assert 'portal_api.service' not in sys.modules and 'portal_api.app' not in sys.modules\n"
        "print('ok')\n"
    )
    result = subprocess.run([sys.executable, "-c", script], cwd=root, capture_output=True, text=True, check=False)  # noqa: S603
    assert (result.returncode, result.stdout.strip()) == (0, "ok"), result.stderr
    copied = next(line for line in (root / "build.sh").read_text().splitlines() if line.startswith("cp handler.py"))
    assert "cost_handler.py" in copied.split()


def test_the_roles_are_assumed_from_the_home_region_and_the_billing_clients_are_made_for_the_partitions_endpoint():
    """With the real client factory: the request that assumes the role, and where the two clients point."""
    credentials = {
        "AccessKeyId": "ASIAEXAMPLEEXAMPLE00",
        "SecretAccessKey": "secret",
        "SessionToken": "token",
        "Expiration": dt.datetime.now(dt.UTC) + dt.timedelta(minutes=15),
    }
    boto = boto3.session.Session(region_name=REGION, aws_access_key_id="test", aws_secret_access_key="test")
    clients = aws_session.AwsClients(session=boto, home_region=REGION, session_name=aws_session.SESSION_COST)
    request = {
        "RoleArn": cost_role(ONE),
        "RoleSessionName": "portal-cost",
        "DurationSeconds": 900,
        "ExternalId": EXTERNAL,
    }
    with Stubber(clients.platform("sts", REGION)) as stub:
        stub.add_response("assume_role", {"Credentials": credentials}, request)
        region = costexplorer.endpoint_region("aws", REGION)
        explorer = clients.assumed(cost_role(ONE), EXTERNAL, region, "ce")
        # The same credentials serve the second client: the role is assumed once.
        budgets_client = clients.assumed(cost_role(ONE), EXTERNAL, region, "budgets")
        stub.assert_no_pending_responses()
    assert clients.platform("sts", REGION).meta.region_name == REGION
    assert explorer.meta.endpoint_url == "https://ce.us-east-1.amazonaws.com"
    assert budgets_client.meta.endpoint_url == "https://budgets.amazonaws.com"
    assert costexplorer.endpoint_region("aws-cn", REGION) == "cn-northwest-1"
    assert costexplorer.endpoint_region("aws-iso", REGION) == REGION  # an unknown partition: the portal's own Region
    # A collector over the real factory hands these settings on.
    settings = load_collector_settings(Scene().environment())
    assert Collector(settings, clients, None).settings.home_region == REGION


# --- 10. the snapshot is read back strictly ------------------------------------------------------------------


def test_a_snapshot_reads_back_as_it_was_written(scene):
    scene.run()
    for account in (ONE, TWO):
        stored = scene.account(account)
        assert snap.account_from_document(json.loads(json.dumps(snap.account_document(stored)))) == stored
    run = scene.stored().run
    assert snap.run_from_document(json.loads(json.dumps(snap.run_document(run)))) == run
    # A negative amount, and one with many places, come back exactly.
    odd = snap.AccountSnapshot(
        account_id=ONE,
        outcome="ok",
        collected_at="2026-11-30T09:00:00.000000Z",
        previous_month="2026-10",
        month="2026-11",
        total=(D("-0.0000000001"), D("12345678901234.1234567890")),
    )
    assert snap.account_from_item(snap.account_item(odd), ONE) == odd


def changed(document: dict[str, Any], path: tuple[Any, ...], value: Any) -> dict[str, Any]:
    copy = json.loads(json.dumps(document))
    target = copy
    for key in path[:-1]:
        target = target[key]
    if value is ...:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return copy


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema",), "agenticai.portal-cost-account/2"),
        (("account_id",), "22222222222"),
        (("account_id",), "２２２２２２２２２２２２"),  # digits of another script
        (("outcome",), "fine"),
        (("outcome",), ...),
        (("month",), "2026-11-30"),
        (("total",), ["1.0"]),
        (("total", 0), "NaN"),
        (("total", 0), "1e5"),
        (("total", 0), 34.0),
        (("total", 0), "Infinity"),
        (("by_agent", "keys"), ["agent-id", "team"]),
        (("by_agent", "rows", 0), ["a", "b", "1.0"]),
        (("by_agent", "rows", 0, 2), None),
        (("by_agent", "dropped"), -1),
        (("by_agent", "dropped"), True),
        (("by_agent", "complete"), "yes"),
        (("by_agent", "unread"), ...),
        (("daily_dates", 0), "yesterday"),
        (("daily", 0, 2), ["1.0"]),
        (("budgets", 0, "state"), "maybe"),
        (("budgets", 0, "limit"), 100),
        (("values_seen",), ["team"]),
        (("requests",), "3"),
        (("month_estimated",), 1),
    ],
)
def test_an_account_document_that_is_not_of_the_stored_form_is_refused(scene, path, value):
    scene.run()
    good = snap.account_document(scene.account(ONE))
    with pytest.raises(snap.SnapshotError):
        snap.account_from_document(changed(good, path, value))
    # Twin: unchanged, the same document is read.
    assert snap.account_from_document(changed(good, ("alias",), "another")).alias == "another"


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("schema",), "agenticai.portal-cost-account/1"),
        (("started_at",), None),
        (("interval_hours",), "12"),
        (("interval_hours",), 0),
        (("interval_hours",), True),
        (("tags", 0, "key"), "team"),
        (("tags", 0, "status"), "pending"),
        (("tags", 0, "source"), "guess"),
        (("accounts", 0, "account_id"), "x"),
        (("accounts", 0, "outcome"), "fine"),
        (("accounts", 0, "stored"), "yes"),
        (("payer_reader",), "a code with spaces"),
        (("requests",), -1),
    ],
)
def test_a_run_document_that_is_not_of_the_stored_form_is_refused(scene, path, value):
    good = snap.run_document(scene.run())
    with pytest.raises(snap.SnapshotError):
        snap.run_from_document(changed(good, path, value))
    assert snap.run_from_document(changed(good, ("requests",), 9)).requests == 9


def test_an_item_is_read_only_as_the_snapshot_of_its_own_key(scene):
    scene.run()
    item = scene.dynamo.items[(f"COST#ACCOUNT#{ONE}", "LATEST")]
    assert snap.account_from_item(item, ONE).account_id == ONE
    for wrong in (
        {**item, "pk": {"S": f"COST#ACCOUNT#{TWO}"}},  # stored under another account's key
        {**item, "sk": {"S": "OLDER"}},
        {**item, "schema": {"S": "agenticai.portal-cost-run/1"}},
        {**item, "data": {"S": "{not json"}},
        {**item, "data": {"N": "1"}},
        {k: v for k, v in item.items() if k != "data"},
        "an item",
    ):
        with pytest.raises(snap.SnapshotError):
            snap.account_from_item(wrong, ONE)
    # An item of one account is never read as another's, even under that account's key.
    moved = {**item, "pk": {"S": f"COST#ACCOUNT#{TWO}"}}
    with pytest.raises(snap.SnapshotError, match="another account"):
        snap.account_from_item(moved, TWO)
    with pytest.raises(snap.SnapshotError):
        snap.run_from_item(item)


def test_the_store_reads_one_item_for_each_key_and_an_item_it_cannot_read_stops_no_other(scene):
    scene.run()
    scene.dynamo.tables.clear()
    stored = scene.stored()
    assert scene.dynamo.tables == [("query", TABLE)] * 3
    assert scene.dynamo.queried == ["COST#RUN", f"COST#ACCOUNT#{ONE}", f"COST#ACCOUNT#{TWO}"]
    assert all(prefix == "LATEST" for _, prefix in scene.dynamo.prefixes)
    assert sorted(stored.accounts) == [ONE, TWO]
    # An account's item that is not a snapshot is said for that account alone.
    scene.dynamo.items[(f"COST#ACCOUNT#{ONE}", "LATEST")]["data"] = {"S": "{}"}
    broken = scene.stored()
    assert broken.unreadable == {ONE: "SnapshotNotReadable"} and sorted(broken.accounts) == [TWO]
    # An account the run names with nothing stored is in neither list.
    del scene.dynamo.items[(f"COST#ACCOUNT#{ONE}", "LATEST")]
    missing = scene.stored()
    assert missing.unreadable == {} and sorted(missing.accounts) == [TWO]
    # An account that is asked for beside those of the run is read when it has an item.
    assert sorted(cost_store.read(scene.dynamo, TABLE, [TWO, "444444444444"]).accounts) == [TWO]
    # With no run stored nothing is read and nothing is said.
    del scene.dynamo.items[("COST#RUN", "LATEST")]
    assert scene.stored() == snap.Stored()
    # A run that is not of the stored form is raised: nothing can be said then.
    scene.dynamo.items[("COST#RUN", "LATEST")] = {**snap.run_item(Scene().run()), "data": {"S": "[]"}}
    with pytest.raises(snap.SnapshotError):
        scene.stored()


def test_the_words_of_the_snapshot_are_the_inventorys_tag_keys():
    from portal_api.mappers import agents as agent_mapper

    assert (snap.TAG_AGENT, snap.TAG_TENANT, snap.TAG_APPLICATION, snap.TAG_COST_CENTRE, snap.TAG_ENVIRONMENT) == (
        agent_mapper.TAG_AGENT,
        agent_mapper.TAG_TENANT,
        agent_mapper.TAG_APPLICATION,
        agent_mapper.TAG_COST_CENTRE,
        agent_mapper.TAG_ENVIRONMENT,
    )
    assert snap.TAG_KEYS == TAGS and snap.GROUPED_TAG_KEYS == TAGS[:4] and snap.STATUS_ONLY_TAG_KEYS == TAGS[4:]
    assert snap.account_key(ONE) == f"COST#ACCOUNT#{ONE}" and snap.RUN_KEY == "COST#RUN"
    assert snap.account_key(ONE).startswith(snap.LEADING_KEY) and snap.RUN_KEY.startswith(snap.LEADING_KEY)
