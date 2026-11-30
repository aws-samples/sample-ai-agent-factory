# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Response models of the billed cost reads.

Every field is always present. A figure that is not known, or that cannot
be attributed, is null and never zero: zero is an amount that was read.
Each answer says what it rests on: ``state`` and ``detail`` for the whole
answer, a state for each account, tag and budget, and ``collected_at`` for
how old the figures are. Amounts are US dollars, rounded to six decimal
places.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from portal_api.models.portal import ReadScopeInfo


class CostAccountRow(BaseModel):
    """One account with a cost reader, as the collector's last run left it."""

    account_alias: str  # the configured alias, else "account-" and the last four digits
    account: str  # the account id, masked to its last four digits
    # ok | role_missing | cost_explorer_denied | data_unavailable | error | not_reached | not_collected
    state: str
    error_code: str | None = None  # with every state but ok, not_reached and not_collected: the error code alone
    detail: str | None = None  # why the state is what it is, as a sentence; null for ok
    collected_at: str | None = None  # when this account was read; null when it was not
    month_to_date_usd: float | None = None  # null unless the state is ok
    previous_month_usd: float | None = None
    cells: list[str] = Field(default_factory=list)  # the cells configured for the account: tenant/agent/environment


class CostTagRow(BaseModel):
    """One cost allocation tag of the blueprint, and whether the payer account counts cost by it."""

    key: str
    status: str  # active | inactive | not_seen | unknown
    # payer: the payer account says so. inferred: a value of the tag came back with some cost.
    # none: nothing says.
    source: str
    what_to_do: str | None = None  # for a tag that is not active: what an operator can do, as a sentence
    # When the payer account activated the tag. Cost from before carries no value of it. Null
    # unless the status is active and the payer account says when.
    active_since: str | None = None
    # False for the one tag that is reported with its status only: no figure is grouped by it.
    grouped: bool = True


class CostAllocation(BaseModel):
    """How much of the cost of the current month carries a value of one tag. No figure unless the tag is active."""

    tag_key: str
    available: bool = False  # false when the tag is not active: every figure is then null, which is not zero
    allocated_usd: float | None = None  # cost that carries a value of the tag
    unallocated_usd: float | None = None  # cost that carries none
    # Cost in tag groups that were not read (a reading that was cut at its page limit): whether
    # it carries a value is not known. Zero when every group was read.
    not_read_usd: float | None = None
    coverage_pct: float | None = None  # allocated_usd as a share of the total; null when the total is not above zero


class CostAgentRow(BaseModel):
    """The cost that carries one value of ``agent-id`` and one of ``tenant-id`` in one account."""

    agent_tag: str
    tenant_tag: str | None = None  # null: the cost carries no tenant-id
    account_alias: str
    # Agent.id of the one agent whose Runtime runs in that account with exactly these two tags.
    # Null when there is none, or more than one.
    agent_ref: str | None = None
    month_to_date_usd: float
    previous_month_usd: float
    # True for the one row of an account that stands for the tagged cost beyond the rows that are
    # kept. Its agent_tag is "other".
    folded: bool = False


class CostRow(BaseModel):
    """The cost that carries one value of a tag, over every account that was read."""

    value: str
    month_to_date_usd: float
    previous_month_usd: float
    folded: bool = False  # true for the row "other": the tagged cost beyond the rows that are kept


class CostBudget(BaseModel):
    """The AWS Budgets budget of one tenant in one environment, as far as it could be read. Never changed here."""

    name: str
    account_alias: str
    tenant_id: str
    environment: str
    state: str  # ok | not_found | not_permitted | error
    error_code: str | None = None
    limit_usd: float | None = None
    actual_usd: float | None = None
    forecast_usd: float | None = None
    used_pct: float | None = None  # actual_usd as a share of limit_usd
    filter_tag_key: str | None = None  # the tag key the budget filters on, when it filters on exactly one
    filter_tag_status: str | None = None  # the status of that tag, as in CostTagRow.status
    note: str | None = None  # a sentence to show: why there are no figures, or what a figure does not count


class ResourceTagCount(BaseModel):
    tagged: int = 0
    untagged: int = 0


class ResourceTagCoverage(BaseModel):
    """How many of the Runtimes the caller reads carry each tag. Read from the Runtimes, not from billing."""

    runtimes_readable: int = 0  # Runtimes a cell reader read, so their tags are known
    runtimes_unreadable: int = 0  # Runtimes no cell reader read: their tags are not known
    by_key: dict[str, ResourceTagCount] = Field(default_factory=dict)


class CostTotals(BaseModel):
    month_to_date_usd: float | None = None
    previous_month_usd: float | None = None


class CostSummary(BaseModel):
    """The cost of the fleet, from the snapshot the collector stored. For the finops and platform roles."""

    # ok | stale (older than twice the interval) | never_collected | disabled | snapshot_unreadable
    state: str
    detail: str | None = None  # why the state is what it is, as a sentence; null for ok
    collected_at: str | None = None  # when the last run finished
    interval_hours: int | None = None
    month: str | None = None  # YYYY-MM, the current month of the snapshot; null when there is none
    previous_month: str | None = None
    currency: str = "USD"
    metric: str = "UnblendedCost"
    excludes: list[str] = Field(default_factory=list)  # the record types that are left out
    estimated: bool = True  # the figures of the current month are an estimate
    lag_note: str
    accounts: list[CostAccountRow] = Field(default_factory=list)
    # Aliases of the accounts of configured cells that have no cost reader. Empty when the state is disabled.
    accounts_without_cost_reader: list[str] = Field(default_factory=list)
    tags: list[CostTagRow] = Field(default_factory=list)
    totals: CostTotals = Field(default_factory=CostTotals)
    allocation: dict[str, CostAllocation] = Field(default_factory=dict)  # agent, tenant, application, cost_centre
    by_agent: list[CostAgentRow] = Field(default_factory=list)
    by_tenant: list[CostRow] = Field(default_factory=list)
    by_application: list[CostRow] = Field(default_factory=list)
    by_cost_centre: list[CostRow] = Field(default_factory=list)
    budgets: list[CostBudget] = Field(default_factory=list)
    # Filled whatever the state: it is read from the Runtimes and needs no cost reader.
    resource_tag_coverage: ResourceTagCoverage = Field(default_factory=ResourceTagCoverage)
    # More tag groups exist than were read, or than are kept as rows: see not_read_usd and the rows "other".
    truncated: bool = False
    warnings: list[str] = Field(default_factory=list)
    read_scope: ReadScopeInfo = Field(default_factory=ReadScopeInfo)


class AgentCostTag(BaseModel):
    key: str
    value: str | None = None  # the value on the agent's Runtime; null when it carries none or was not read


class AgentCostDay(BaseModel):
    date: str  # YYYY-MM-DD
    usd: float


class AgentCost(BaseModel):
    """The billed cost of one agent, with the state that says what the figures mean.

    Only ``ok`` carries figures. ``no_spend`` is an answer too: the tags are
    active and no cost carries them. Every other state says why there is no
    figure, and none of them is zero.
    """

    agent_id: str
    # ok | no_spend | disabled | never_collected | snapshot_unreadable | no_runtime | runtime_not_read |
    # no_cost_reader | account_unreadable | untagged | tag_not_active | tag_status_unknown
    state: str
    detail: str
    collected_at: str | None = None  # when the agent's account was read; null when it was not
    stale: bool = False  # the figures are older than twice the collector's interval
    tag: AgentCostTag = Field(default_factory=lambda: AgentCostTag(key="agent-id"))
    tenant_tag: AgentCostTag = Field(default_factory=lambda: AgentCostTag(key="tenant-id"))
    month: str | None = None  # YYYY-MM
    previous_month: str | None = None
    month_to_date_usd: float | None = None
    previous_month_usd: float | None = None
    daily: list[AgentCostDay] = Field(default_factory=list)  # the last 30 days, oldest first; empty without figures
    # The budget of the agent's tenant in its environment. Null when the agent belongs to no
    # configured cell, or the cell's account was not read.
    budget: CostBudget | None = None
    basis: str  # what the figure covers, as a sentence
    lag_note: str
    # How many other Runtimes the caller reads carry the same two tags in the same account: the
    # figure is of all of them. Null when the agent's tags are not known.
    tag_shared_with: int | None = None
