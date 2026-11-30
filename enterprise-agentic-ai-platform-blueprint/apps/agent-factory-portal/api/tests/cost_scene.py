# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Two accounts with billed cost, a payer account, and the collector over them. Nothing touches the network.

``ONE`` is an account two tenants share (``ws1`` and ``hub9``), ``TWO`` is the
account of ``ws2`` alone. Each has a cost reader role the collector may
assume with the external id of its cells, and what was billed there in
October and November 2026. A run is made on 30 November 2026, so October is
the previous month and November the current one.

The five cost allocation tags of the blueprint are active from 29 October
2026 here unless a test says otherwise: cost from before that day carries
no tag value, as in an organization that activated its tags then.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any

from portal_api.aws import cost_store
from portal_api.config import CollectorSettings, load_collector_settings
from portal_api.cost import snapshot as snap
from portal_api.cost.collector import Collector
from tests.cost_fakes import (
    FakeAssumed,
    FakeBudgets,
    FakeCostExplorer,
    FakePayer,
    Line,
    RecordingDynamo,
    budget,
    line,
)

REGION = "eu-west-1"
ONE, TWO, PAYER = "222222222222", "333333333333", "999999999999"
TABLE = "agenticai-portal-cost-test"
EXTERNAL = "cost-external-id-0001"
BILLING_EXTERNAL = "billing-external-id-0001"
BILLING_ROLE = f"arn:aws:iam::{PAYER}:role/AgenticAI-PortalBillingTagReader-nonprod"
NOW = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
ACTIVATED = dt.date(2026, 10, 29)
ACTIVATED_AT = "2026-10-29T00:15:00Z"
TAGS = ("agent-id", "tenant-id", "application-id", "cost-centre", "environment")


def cost_role(account: str) -> str:
    return f"arn:aws:iam::{account}:role/AgenticAI-PortalCostReader-nonprod"


def cell(tenant: str, agent: str, account: str, environment: str = "nonprod", **more: Any) -> dict[str, Any]:
    return {
        "tenantId": tenant,
        "agentId": agent,
        "environment": environment,
        "accountId": account,
        "region": REGION,
        "readerRoleArn": f"arn:aws:iam::{account}:role/AgenticAI-PortalFleetReader-nonprod",
        "externalId": EXTERNAL,
        "accountAlias": {ONE: "place-one", TWO: "place-two"}.get(account),
        "costRoleArn": cost_role(account),
        **more,
    }


CELLS = [cell("ws1", "alpha-agent", ONE), cell("hub9", "hub-tools", ONE), cell("ws2", "beta-agent", TWO, "prod")]


def tagged(agent: str, tenant: str | None, centre: str | None = None) -> dict[str, str]:
    """The tags the blueprint puts on an agent's resources: the tenant also as ``application-id``."""
    tags = {"agent_id": agent}
    if tenant:
        tags |= {"tenant_id": tenant, "application_id": tenant, "cost_centre": centre or f"cc-{tenant}"}
    return tags


# What was billed in the shared account. The comments give the sums the tests state.
LINES_ONE: list[Line] = [
    # October (the previous month). Billed before the tags were activated: no tag value.
    line("2026-10-10", "10.00", **tagged("alpha-agent", "ws1")),
    line("2026-10-15", "20.00"),
    # October, after the activation: 3.00 for the agent of ws1, 1.00 for the tools of hub9.
    line("2026-10-30", "3.00", **tagged("alpha-agent", "ws1")),
    line("2026-10-31", "1.00", **tagged("hub-tools", "hub9")),
    # Not cost of the account's own use: left out of every figure.
    line("2026-10-20", "-5.00", "Credit"),
    line("2026-10-31", "3.00", "Tax"),
    # November (the current month): 3.75 for the agent of ws1, 0.75 for hub9, 30.00 with no tag.
    line("2026-11-29", "1.25", **tagged("alpha-agent", "ws1")),
    line("2026-11-30", "2.50", **tagged("alpha-agent", "ws1")),
    line("2026-11-29", "0.75", **tagged("hub-tools", "hub9")),
    line("2026-11-05", "12.00"),
    line("2026-11-20", "18.00"),
    # A resource that carries the agent's id and no tenant: not the agent's by the rule.
    line("2026-11-30", "0.40", agent_id="alpha-agent"),
    line("2026-11-10", "-1.00", "Refund"),
    line("2026-11-30", "2.20", "Tax"),
]
# The account of ws2 alone: one agent, tagged, and nothing else.
LINES_TWO: list[Line] = [
    line("2026-10-30", "6.00", **tagged("beta-agent", "ws2")),
    line("2026-11-12", "8.00", **tagged("beta-agent", "ws2")),
    line("2026-11-28", "0.50", **tagged("beta-agent", "ws2")),
]


class Scene:
    """The two accounts and the payer account, and one collector over them.

    ``billing``: whether the collector is configured with the billing tag
    reader of the payer account. ``cells``: the cells of the collector's
    configuration.
    """

    def __init__(self, cells: list[dict[str, Any]] | None = None, billing: bool = True, **env: str) -> None:
        self.cells = [dict(c) for c in (CELLS if cells is None else cells)]
        self.dynamo = RecordingDynamo()
        self.assumed = FakeAssumed(self.dynamo)
        # A copy of the lines for each scene: a test that bills more bills its own scene alone.
        self.ce = {ONE: FakeCostExplorer(ONE, list(LINES_ONE)), TWO: FakeCostExplorer(TWO, list(LINES_TWO))}
        self.budgets = {
            ONE: FakeBudgets(ONE, {"agenticai-nonprod-ws1": budget("agenticai-nonprod-ws1")}),
            TWO: FakeBudgets(TWO),
        }
        for account in (ONE, TWO):
            self.ce[account].active_since = dict.fromkeys(TAGS, ACTIVATED)
            self.ce[account].final_until = dt.date(2026, 11, 1)  # October is closed, November is an estimate
            self.assumed.grant(cost_role(account), EXTERNAL, ce=self.ce[account], budgets=self.budgets[account])
        self.payer = FakePayer(dict.fromkeys(TAGS, ("Active", ACTIVATED_AT)))
        self.assumed.grant(BILLING_ROLE, BILLING_EXTERNAL, ce=self.payer)
        self.billing = billing
        self.env = env
        self.now = NOW

    def environment(self, **changes: str | None) -> dict[str, str]:
        env = {
            "PORTAL_ENV": "nonprod",
            "PORTAL_ACTION_ROLE": "cost-collector",
            "PORTAL_REGISTRY_REGION": REGION,
            "PORTAL_COST_TABLE": TABLE,
            "PORTAL_CELLS": json.dumps(self.cells),
            **self.env,
        }
        if self.billing:
            env |= {
                "PORTAL_BILLING_READER_ROLE_ARN": BILLING_ROLE,
                "PORTAL_BILLING_READER_EXTERNAL_ID": BILLING_EXTERNAL,
            }
        for name, value in changes.items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        return env

    def settings(self, **changes: str | None) -> CollectorSettings:
        return load_collector_settings(self.environment(**changes))

    def collector(self, **changes: str | None) -> Collector:
        return Collector(self.settings(**changes), self.assumed, self.dynamo, now=lambda: self.now)  # type: ignore[arg-type]

    def run(self, **changes: str | None) -> snap.RunSnapshot:
        return self.collector(**changes).run()

    def stored(self) -> snap.Stored:
        """What the read API reads back from the table the collector wrote."""
        return cost_store.read(self.dynamo, TABLE)

    def account(self, account_id: str) -> snap.AccountSnapshot:
        return self.stored().accounts[account_id]


def amounts(*values: str) -> tuple[Decimal, ...]:
    return tuple(Decimal(value) for value in values)
