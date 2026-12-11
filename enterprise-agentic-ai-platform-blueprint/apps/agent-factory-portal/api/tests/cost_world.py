# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Billed cost for the three-tenant fleet of ``tests/read_scope_world.py``. Nothing touches the network.

The fleet's accounts are given a cost reader each, what was billed there,
and the budgets of their tenants, and the real collector is run over them
once: what the read API then serves is what a collection stores, in the
fleet's own table fake.

What is billed follows what runs: every Runtime and Tool Gateway that
carries an ``agent-id`` tag has cost under its own tags, and each account
has cost that carries no tag. So the snapshot of an account several tenants
share holds rows of each of them, and the properties of
``tests/test_read_scope_routes.py`` run over real figures: a caller of one
tenant must be sent nothing of another's.

The collection is dated once for a test run (``COLLECTED``), so two fleets
built in one run hold snapshots of the same moment and their answers can be
compared.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from decimal import Decimal
from typing import Any

from portal_api.config import load_collector_settings
from portal_api.cost import snapshot as snap
from portal_api.cost.collector import Collector
from tests.cost_fakes import FakeAssumed, FakeBudgets, FakeCostExplorer, FakePayer, Line, budget

TABLE = "agenticai-portal-cost-test"
EXTERNAL = "cost-external-id-0001"
BILLING_EXTERNAL = "billing-external-id-0001"
PAYER = "888888888888"
BILLING_ROLE = f"arn:aws:iam::{PAYER}:role/AgenticAI-PortalBillingTagReader-nonprod"
TAGS = ("agent-id", "tenant-id", "application-id", "cost-centre", "environment")
# One moment for every fleet of a test run: an hour ago, so that nothing is stale.
COLLECTED = dt.datetime.now(dt.UTC).replace(microsecond=0) - dt.timedelta(hours=1)
TODAY = COLLECTED.date()
LAST_MONTH = (TODAY.replace(day=1) - dt.timedelta(days=1)).replace(day=15)
# What each tagged resource costs, by its ``agent-id``: in the previous month, and in the current one.
BILLED = {
    "alpha-agent": ("3.00", "3.75"),
    "beta-agent": ("6.00", "8.50"),
    "gamma-agent": ("0", "1.50"),
    "delta-agent": ("0", "2.25"),
    "ws1-tools": ("0.50", "0.75"),
    "hub9-tools": ("1.00", "1.25"),
    "ws2-tools": ("0.25", "0.50"),
}
OTHERWISE = ("0", "1.00")
# What each account is billed for resources that carry no tag.
WITHOUT_TAGS = ("20.00", "30.00")
BUDGETS = {
    "agenticai-nonprod-ws1": budget("agenticai-nonprod-ws1", limit="100", actual="40.5", forecast="81", value="ws1"),
    "agenticai-nonprod-hub9": budget("agenticai-nonprod-hub9", limit="999", actual="77.7", forecast=None, value="hub9"),
    "agenticai-prod-ws2": budget("agenticai-prod-ws2", limit="250", actual="12", forecast="24", value="ws2"),
}


def cost_role(account: str) -> str:
    return f"arn:aws:iam::{account}:role/AgenticAI-PortalCostReader-nonprod"


def lines_of(resources: list[dict[str, Any]]) -> list[Line]:
    """What is billed in one account for these Runtimes and Tool Gateways, and for what carries no tag."""
    billed = [Line(LAST_MONTH, Decimal(WITHOUT_TAGS[0])), Line(TODAY, Decimal(WITHOUT_TAGS[1]))]
    for resource in resources:
        tags = resource.get("tags") or {}
        agent = tags.get("agent-id")
        if not agent:
            continue
        carried = {"agent-id": agent}
        if tags.get("tenant-id"):
            tenant = tags["tenant-id"]
            carried |= {"tenant-id": tenant, "application-id": tenant, "cost-centre": tags.get("cost-centre", "none")}
        before, now = BILLED.get(agent, OTHERWISE)
        billed += [Line(LAST_MONTH, Decimal(before), carried), Line(TODAY, Decimal(now), carried)]
    return billed


class Billing:
    """The cost side of one fleet: its accounts' fakes, and the collector over them."""

    def __init__(self, world: Any, cells: list[dict[str, Any]]) -> None:
        self.world = world
        self.assumed = FakeAssumed(world.dynamo)
        self.ce: dict[str, FakeCostExplorer] = {}
        self.budgets: dict[str, FakeBudgets] = {}
        self.payer = FakePayer(dict.fromkeys(TAGS, ("Active", "2020-01-01T00:00:00Z")))
        self.assumed.grant(BILLING_ROLE, BILLING_EXTERNAL, ce=self.payer)
        self.cells = [{**c, "externalId": EXTERNAL, "costRoleArn": cost_role(c["accountId"])} for c in cells]
        self.now = COLLECTED
        for account in sorted({c["accountId"] for c in cells}):
            names = {snap.budget_name(c["environment"], c["tenantId"]) for c in cells if c["accountId"] == account}
            self.ce[account] = FakeCostExplorer(account)
            # A copy for each fleet: a test that changes a budget changes it for its own fleet alone.
            self.budgets[account] = FakeBudgets(account, {n: copy.deepcopy(BUDGETS[n]) for n in names if n in BUDGETS})
            self.assumed.grant(cost_role(account), EXTERNAL, ce=self.ce[account], budgets=self.budgets[account])

    def environment(self) -> dict[str, str]:
        return {
            "PORTAL_ENV": "nonprod",
            "PORTAL_ACTION_ROLE": "cost-collector",
            "PORTAL_REGISTRY_REGION": "eu-west-1",
            "PORTAL_COST_TABLE": TABLE,
            "PORTAL_CELLS": json.dumps(self.cells),
            "PORTAL_BILLING_READER_ROLE_ARN": BILLING_ROLE,
            "PORTAL_BILLING_READER_EXTERNAL_ID": BILLING_EXTERNAL,
        }

    def bill(self) -> None:
        """Bill each account for what runs there now."""
        places = ((self.world.one, self.world.cell_one.account_id), (self.world.two, self.world.cell_two.account_id))
        for control, account in places:
            if account in self.ce:
                self.ce[account].lines = lines_of([*control.runtimes, *control.gateways])

    def forget(self) -> None:
        """Drop what was collected, and set the clock back: the next collection is dated like the first."""
        for key in [key for key in self.world.dynamo.items if key[0].startswith(snap.LEADING_KEY)]:
            del self.world.dynamo.items[key]
        self.now = COLLECTED
        self.world.service.cache.clear()

    def collect(self, bill: bool = True) -> snap.RunSnapshot:
        """One run of the collector, a minute after the last one, and the read API's cache emptied.

        ``bill=False`` leaves each account's lines as a test set them.
        """
        if bill:
            self.bill()
        settings = load_collector_settings(self.environment())
        run = Collector(settings, self.assumed, self.world.dynamo, now=lambda: self.now).run()  # type: ignore[arg-type]
        self.now += dt.timedelta(minutes=1)
        self.world.service.cache.clear()
        return run
