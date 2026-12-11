# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""How the read API shows the cost snapshot. Pure rules, no AWS call, and every sentence in one place.

Two answers are built here from what the collector stored
(``portal_api/cost/snapshot.py``): the cost of the fleet, and the billed
cost of one agent. Neither can cause a call to AWS Cost Explorer.

**A figure that is not known is null, never zero.** Each answer carries a
state that says what its figures mean, and a sentence that says why:

- the feature is off (``disabled``), nothing was collected yet
  (``never_collected``), or what is stored could not be read
  (``snapshot_unreadable``);
- the last collection is older than twice the collector's interval
  (``stale``, or ``stale: true`` on an agent): the figures are shown, and
  said to be old;
- an account has no cost reader, its role could not be assumed, AWS Cost
  Explorer refused or had no data, or the run did not come to it;
- a tag is not an active cost allocation tag (``inactive``, ``not_seen``),
  or its status is not known (``unknown``): from a member account an
  inactive tag and an active tag with no tagged cost look alike, so the
  portal says ``unknown`` and never ``inactive`` unless the payer account
  said so. A dimension whose tag is not active has no allocation figure.

**Whose a row of cost is.** AWS Cost Explorer groups an account's cost by
the values of two tags, ``agent-id`` and ``tenant-id``. A row is an agent's
when the agent's Runtime runs in that account and carries exactly those two
values: the same ``agent-id``, and the same ``tenant-id`` or none on both.
The Runtime's tags are read by the cell reader, never taken from a
registration, so a registration cannot bring another tenant's cost into its
writer's view. Cost that carries the agent's ``agent-id`` and another
``tenant-id``, or none where the Runtime carries one, is not the agent's:
in an account several tenants share it can be another tenant's. The figure
is of the tag pair: when several Runtimes the caller reads carry the same
pair in one account, each of them shows it, and says how many share it.

**Who is shown a row.** A snapshot is of a whole account, in every Region,
and the read scope decides whose a Runtime is by its account and Region. So
the two can differ: in an account that tenants hold in different Regions, a
Runtime of one tenant's Region can carry the tags of another tenant's cost,
or none that says whose it is. A caller who reads by tenant is therefore
shown the cost under a Runtime's tags only when the tenants of the account,
in every Region, and the Runtime's own ``tenant-id`` tag say that it is of
tenants the caller holds (``read_scope.cost_tenants``). Otherwise the answer
is ``not_attributable`` and carries no figure, which also says that the
account holds another tenant. In an account of one tenant, and for a caller
who reads the fleet, nothing changes.

**Two readings of one tag.** Which row is an agent's is told by the value
under the exact key ``tenant-id``, the key the collector asks AWS Cost
Explorer to group by. Who is shown the row is told by the tenant the
Runtime's tags name (``authorities.tenant_tag``). The two differ for a
Runtime whose tags hold the key in more than one spelling: it names no
tenant, so the cost under its tags is shown only to a caller who holds
every tenant of the account, and the sentence of ``not_attributable`` then
says that this is why. How AWS Cost Explorer groups the cost of a resource
that carries the key in two spellings was not measured.

The cost of an agent is what is billed in the account of its Runtime.
What the agent uses in another account is not in the figure.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal

from portal_api.config import Cell
from portal_api.cost import snapshot as snap
from portal_api.mappers.common import parse_instant
from portal_api.models.cost import (
    AgentCost,
    AgentCostDay,
    AgentCostTag,
    CostAccountRow,
    CostAgentRow,
    CostAllocation,
    CostBudget,
    CostRow,
    CostSummary,
    CostTagRow,
    CostTotals,
    ResourceTagCount,
    ResourceTagCoverage,
)
from portal_api.models.portal import ReadScopeInfo

# The states of the fleet answer.
OK, STALE, NEVER_COLLECTED, DISABLED = "ok", "stale", "never_collected", "disabled"
SNAPSHOT_UNREADABLE = "snapshot_unreadable"
SUMMARY_STATES: tuple[str, ...] = (OK, STALE, NEVER_COLLECTED, DISABLED, SNAPSHOT_UNREADABLE)
# The states of one agent's answer, beside ok, disabled, never_collected and snapshot_unreadable.
NO_SPEND = "no_spend"
NO_RUNTIME, RUNTIME_NOT_READ = "no_runtime", "runtime_not_read"
NO_COST_READER, ACCOUNT_UNREADABLE = "no_cost_reader", "account_unreadable"
UNTAGGED, TAG_NOT_ACTIVE, TAG_STATUS_UNKNOWN = "untagged", "tag_not_active", "tag_status_unknown"
# The cost under the Runtime's tags could be another tenant's, so the caller is not shown it.
NOT_ATTRIBUTABLE = "not_attributable"
AGENT_STATES: tuple[str, ...] = (
    OK,
    NO_SPEND,
    DISABLED,
    NEVER_COLLECTED,
    SNAPSHOT_UNREADABLE,
    NO_RUNTIME,
    RUNTIME_NOT_READ,
    NO_COST_READER,
    ACCOUNT_UNREADABLE,
    UNTAGGED,
    NOT_ATTRIBUTABLE,
    TAG_NOT_ACTIVE,
    TAG_STATUS_UNKNOWN,
)
# The state of an account that has a cost reader and that no run has read yet.
NOT_COLLECTED = "not_collected"
ACCOUNT_STATES: tuple[str, ...] = (*snap.OUTCOMES, NOT_COLLECTED)

# A snapshot is stale when it is older than this many intervals of the collector.
STALE_INTERVALS = 2
# The name of the row that stands for the tagged cost beyond the rows that are kept.
OTHER = "other"
# The dimensions of the allocation, each with the tag it is read from and where that tag is in a table.
DIMENSIONS: tuple[tuple[str, str], ...] = (
    ("agent", snap.TAG_AGENT),
    ("tenant", snap.TAG_TENANT),
    ("application", snap.TAG_APPLICATION),
    ("cost_centre", snap.TAG_COST_CENTRE),
)
_SIX_PLACES = Decimal("0.000001")
# Wide enough for any sum of the amounts a snapshot can hold (``snapshot.AMOUNT_PATTERN``): rounding
# an amount to six places never fails for want of digits.
_ROUNDING = Context(prec=60, rounding=ROUND_HALF_EVEN)

LAG_NOTE = "AWS Cost Explorer data can be up to 24 hours behind, and the figures of the current month are an estimate."
COST_OVERVIEW_FORBIDDEN = "The cost overview requires the finops or platform role"
# Said to a caller who holds one of those roles and does not read the fleet. Both roles do today.
COST_OVERVIEW_NEEDS_FLEET = "The cost overview is of the whole fleet, and you read by tenant"

DISABLED_DETAIL = "Billed cost is not switched on in this deployment."
NEVER_COLLECTED_DETAIL = (
    "The cost collector has not stored a snapshot yet. It runs on a schedule, and the first figures appear "
    "after its first run."
)
STALE_DETAIL = (
    "The last collection finished more than {hours} hours ago, which is twice the collector's interval, so "
    "the figures can be out of date."
)
SNAPSHOT_UNREADABLE_DETAIL = "The stored cost snapshot could not be read ({code})."

# Why an account gave no figures, by its state. ``{code}`` is the error code and nothing else.
ACCOUNT_DETAILS: Mapping[str, str] = {
    snap.ROLE_MISSING: (
        "The cost reader role of this account could not be assumed ({code}). Either the account has not "
        "deployed the role, or the role does not trust this portal's collector with the external id it presents."
    ),
    snap.COST_EXPLORER_DENIED: (
        "AWS Cost Explorer refused the read ({code}). The refusal does not say why: the cost reader role lacks "
        "ce:GetCostAndUsage, AWS Cost Explorer has not been enabled for the account, or the payer account has "
        "switched off Cost Explorer access for member accounts."
    ),
    snap.DATA_UNAVAILABLE: (
        "AWS Cost Explorer has no data for this account yet ({code}). After AWS Cost Explorer is enabled, the "
        "current month appears in about 24 hours."
    ),
    snap.ERROR: "The cost of this account could not be read ({code}).",
    snap.NOT_REACHED: "The collector's run ended before it came to this account. The next run reads it.",
    NOT_COLLECTED: "The collector has not read this account yet. It reads it at its next run.",
}
# The same for the codes the portal writes itself in place of an AWS error code.
OWN_CODE_DETAILS: Mapping[str, str] = {
    snap.UNIT_NOT_SUPPORTED: (
        "AWS Cost Explorer answered for this account in a currency other than US dollars, which the portal "
        "does not show."
    ),
    snap.ITEM_TOO_LARGE: ("This account has more tag groups than one snapshot can hold, so nothing was stored for it."),
    snap.NOT_A_SNAPSHOT: "What is stored for this account is not a snapshot the portal can read.",
    snap.MISSING: "The last run names this account, and no snapshot of it is stored.",
    snap.OTHER_MONTHS: (
        "What is stored for this account is of other months than the last run's, so its figures are not "
        "shown with them. The next run that stores this account replaces it."
    ),
}

# What an operator can do about a tag, by its status. Null for an active tag.
WHAT_TO_DO: Mapping[str, str] = {
    snap.INACTIVE: (
        "Activate this tag as a cost allocation tag in the payer account. It can take up to 24 hours to take "
        "effect, and it applies to cost from then on unless a backfill is requested."
    ),
    snap.NOT_SEEN: (
        "The payer account does not list this tag key yet: a key appears there up to 24 hours after a "
        "resource that carries it was billed. Activate it as a cost allocation tag once it is listed."
    ),
    snap.UNKNOWN: (
        "A member account cannot read whether this tag is active, and no cost came back with a value of it. "
        "Either it is not activated in the payer account, or nothing that carries it has been billed yet. "
        "Deploy the billing tag reader in the payer account to know which."
    ),
}
WHAT_TO_DO_STATUS_ONLY = (
    "No figure is grouped by this tag, so its status is known only from the payer account. Deploy the "
    "billing tag reader there to read it."
)

PAYER_UNREADABLE = (
    "The status of the cost allocation tags could not be read from the payer account ({code}), so it is taken "
    "from the cost that came back."
)
ACTIVE_SINCE = (
    "The cost allocation tag(s) {keys} became active on {date}. Cost that was billed before that day carries "
    "none of their values and is counted as unallocated, unless a backfill was requested in the payer account."
)
ACCOUNTS_WITHOUT_FIGURES = "{count} account(s) with a cost reader gave no figures, so their cost is in no total."
NOT_STORED_WARNING = (
    "The last run could not store what it read for {aliases}: the figures shown for it are from an earlier run."
)
TRUNCATED_WARNING = (
    "More tag groups came back than the collector reads or keeps. The totals are whole. The tagged cost of "
    "the groups that are not listed is in the rows named other, and cost in groups that were not read is "
    "stated as not read."
)

BUDGET_FILTER_NOT_ACTIVE = (
    "The budget filters on a tag that is not an active cost allocation tag, so AWS Budgets counts no spend against it."
)
BUDGET_FILTER_UNKNOWN = (
    "The budget filters on the tag {key}, and it is not known whether that tag is an active cost allocation "
    "tag. If it is not, AWS Budgets counts no spend against the budget."
)
BUDGET_NOT_FOUND = (
    "The account has no budget named {name}. The cell's Workload stack creates one when it is given a "
    "notification address."
)
BUDGET_NOT_PERMITTED = "The cost reader role may not read this budget ({code})."
BUDGET_ERROR = "The budget could not be read ({code})."
BUDGET_NOT_IN_DOLLARS = "The budget is not in US dollars, so its figures are not shown."
BUDGET_NOT_MONTHLY = (
    "The budget is not a monthly one: its period is {period}. Every figure here is of a month, so the "
    "figures of this budget are not shown beside them."
)
BUDGET_PERIOD_UNKNOWN = (
    "The budget does not say what period it is for. Every figure here is of a month, so the figures of this "
    "budget are not shown beside them."
)
# The period of a budget that is not monthly, as it is said, by the word AWS Budgets has for it.
BUDGET_PERIODS: Mapping[str, str] = {
    "DAILY": "a day",
    "QUARTERLY": "a quarter",
    "ANNUALLY": "a year",
    "CUSTOM": "one of its own",
}

BASIS = (
    "Billed cost (the unblended cost AWS Cost Explorer reports) of the resources in the account of this "
    "agent's Runtime that carry {pair}. Credits, refunds and tax are left out. What the agent uses in "
    "another account, such as an inference profile or a Tool Gateway in the Platform account, is not in "
    "this figure."
)
BASIS_WITHOUT_TAGS = (
    "Billed cost is attributed by tags: the unblended cost of the resources in the account of the agent's "
    "Runtime that carry the Runtime's agent-id and tenant-id. Credits, refunds and tax are left out. What "
    "the agent uses in another account is not in the figure."
)
NO_RUNTIME_DETAIL = "This agent has no Runtime, so there are no tags to attribute billed cost by."
RUNTIME_NOT_READ_DETAIL = "{why} Billed cost is attributed by the tags of the Runtime, so none can be shown."
NO_COST_READER_DETAIL = (
    "The account of this agent's Runtime has no cost reader role, so its billed cost is not collected."
)
ACCOUNT_NOT_COLLECTED_DETAIL = (
    "The collector has not read the account of this agent's Runtime yet. It reads it at its next run."
)
ACCOUNT_UNREADABLE_DETAIL = "The cost of the account of this agent's Runtime could not be read. {detail}"
ROWS_NOT_KEPT_DETAIL = (
    "The account of this agent's Runtime has more tag groups than the collector reads or keeps, and the one "
    "of this agent is not among them, so its cost is not known."
)
READING_CUT_DETAIL = (
    "The account of this agent's Runtime has more tag groups than the collector reads. A month of this "
    "agent's cost may be among what was not read, so its cost is not known."
)
UNTAGGED_DETAIL = "This agent's Runtime carries no agent-id tag, so no billed cost can be attributed to it."
NOT_ATTRIBUTABLE_DETAIL = (
    "The account of this agent's Runtime holds cells of more than one tenant, and a figure is of the whole "
    "account, in every Region. The tenant-id tag of the Runtime names no tenant of that account that you hold, "
    "so the cost under its tags could be another tenant's. It is not shown to you."
)
# The same state, for a Runtime whose own tags are why it names no tenant.
SEVERAL_SPELLINGS_DETAIL = (
    "The account of this agent's Runtime holds cells of more than one tenant, and a figure is of the whole "
    "account, in every Region. The tags of the Runtime hold the tenant-id key in more than one spelling, so "
    "they name no tenant, and the cost under its tags could be another tenant's. It is not shown to you."
)
TAG_NOT_ACTIVE_DETAIL = (
    "{key} is not an active cost allocation tag in the payer account, so no cost carries a value of it and "
    "none can be attributed to this agent. {what_to_do}"
)
TAG_STATUS_UNKNOWN_DETAIL = (
    "It is not known whether {key} is an active cost allocation tag: either it is not activated in the payer "
    "account, or nothing that carries it has been billed yet. No cost with a value of it came back, so none "
    "can be attributed to this agent."
)
NO_SPEND_DETAIL = "No billed cost of {previous_month} or {month} carries {pair} in this account."
OK_DETAIL = "Billed cost that carries {pair} in this account, as the collector last read it."
SINCE_NOTE = (
    " The cost allocation tag(s) {keys} became active on {date}: cost that was billed before that day carries "
    "none of their values."
)
SHARED_NOTE = (
    " {count} other Runtime(s) you are shown carry the same tags in this account, and the figure is of all of them."
)
DAILY_NOT_KEPT_NOTE = " The daily figures of this account were not kept whole, so none are shown."


@dataclass(frozen=True)
class Source:
    """What the read API has of the snapshot for one answer.

    ``configured`` is false when the deployment names no snapshot table.
    ``stored`` is ``None`` when it does and the snapshot could not be read:
    ``error_code`` then says why.
    """

    configured: bool
    stored: snap.Stored | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class RuntimeFacts:
    """A Runtime a cell reader read, of an agent the caller reads: where it runs and its two tags."""

    agent_id: str
    runtime_arn: str
    account_id: str
    agent_tag: str | None
    # The value under the exact key ``tenant-id``, the key the collector groups billed cost by:
    # which row of cost is looked up.
    tenant_tag: str | None
    # The tenant its tags name (``authorities.tenant_tag``), which decides who is shown that row.
    # None where they name none: no such tag, or the key in more than one spelling.
    tenant: str | None = None
    several_spellings: bool = False  # its tags hold the ``tenant-id`` key in more than one spelling


@dataclass(frozen=True)
class AgentFacts:
    """What the read API knows of one agent, as far as its billed cost needs it."""

    agent_id: str
    has_runtime: bool  # the agent names a Runtime
    # Why the tags of its Runtime are not known, as a sentence. None when a cell reader read the Runtime.
    not_read: str | None = None
    account_id: str | None = None  # the account of the Runtime
    agent_tag: str | None = None
    tenant_tag: str | None = None
    budget_cell: Cell | None = None  # the configured cell of the agent's tenant, agent id and environment
    shared_with: int | None = None  # other Runtimes the caller reads with the same two tags in that account
    # True when the cost under the Runtime's tags, in its account, is not of tenants the caller holds
    # alone (``read_scope.cost_tenants``): no figure and no word about a row is then given.
    withheld: bool = False
    # The tags of its Runtime hold the ``tenant-id`` key in more than one spelling, so they name no
    # tenant. Said where the cost is withheld, as the reason.
    several_spellings: bool = False


# --- small rules -----------------------------------------------------------------------------------------


def usd(amount: Decimal) -> float:
    """An amount as the answers carry it: US dollars, six decimal places, and never a negative zero.

    Never raises for an amount of the stored form, or a sum of such: the
    two routes answer a state, and a figure that cannot be rounded would be
    an error answer instead.
    """
    return float(amount.quantize(_SIX_PLACES, context=_ROUNDING)) + 0.0


def alias_of(account_id: str, cells: Iterable[Cell], stored: str | None = None) -> str:
    """The name an account is shown under: its configured alias, else a masked label. Never the account id."""
    configured = next((c.account_alias for c in cells if c.account_id == account_id and c.account_alias), None)
    return configured or stored or f"account-{account_id[-4:]}"


def masked(account_id: str) -> str:
    """An account id cut to its last four digits."""
    return f"********{account_id[-4:]}"


def is_stale(collected_at: str | None, interval_hours: int, now: dt.datetime) -> bool:
    """Whether a reading is older than ``STALE_INTERVALS`` intervals of the collector. An unreadable time is stale."""
    at = parse_instant(collected_at)
    return at is None or now - at > dt.timedelta(hours=STALE_INTERVALS * interval_hours)


def account_detail(state: str, code: str | None) -> str | None:
    """Why an account gave no figures, as a sentence. ``None`` for an account that did."""
    if state == snap.OK:
        return None
    if code in OWN_CODE_DETAILS:
        return OWN_CODE_DETAILS[code]
    return ACCOUNT_DETAILS.get(state, ACCOUNT_DETAILS[snap.ERROR]).format(code=code or "no error code")


def pair_text(agent_tag: str, tenant_tag: str | None) -> str:
    """The two tags a figure is attributed by, as they are said."""
    tenant = f"{snap.TAG_TENANT}={tenant_tag}" if tenant_tag else f"no {snap.TAG_TENANT}"
    return f"{snap.TAG_AGENT}={agent_tag} and {tenant}"


def basis(agent_tag: str | None, tenant_tag: str | None) -> str:
    """What the figure of one agent covers, as a sentence."""
    return BASIS.format(pair=pair_text(agent_tag, tenant_tag)) if agent_tag else BASIS_WITHOUT_TAGS


def tag_coverage(runtimes: Iterable[tuple[str, bool, Mapping[str, str]]]) -> ResourceTagCoverage:
    """How many Runtimes carry each of the blueprint's cost allocation tags.

    ``runtimes``: the ARN of each Runtime the caller reads, whether a cell
    reader read it, and its tags. A Runtime that is named twice (two
    registrations of one Runtime) is counted once.
    """
    seen: dict[str, tuple[bool, Mapping[str, str]]] = {}
    for arn, readable, tags in runtimes:
        if arn not in seen or (readable and not seen[arn][0]):
            seen[arn] = (readable, tags)
    readable_tags = [tags for readable, tags in seen.values() if readable]
    return ResourceTagCoverage(
        runtimes_readable=len(readable_tags),
        runtimes_unreadable=len(seen) - len(readable_tags),
        by_key={
            key: ResourceTagCount(
                tagged=sum(1 for tags in readable_tags if tags.get(key)),
                untagged=sum(1 for tags in readable_tags if not tags.get(key)),
            )
            for key in snap.TAG_KEYS
        },
    )


def _statuses(run: snap.RunSnapshot) -> dict[str, snap.TagStatus]:
    """The status of every tag of the blueprint. A tag the run does not name is unknown."""
    named = {tag.key: tag for tag in run.tags}
    return {key: named.get(key, snap.TagStatus(key, snap.UNKNOWN, snap.SOURCE_NONE)) for key in snap.TAG_KEYS}


def _active_since(tag: snap.TagStatus) -> str | None:
    """When the payer account activated a tag, when it says so. ``None`` for anything else."""
    return tag.changed_at if tag.status == snap.ACTIVE and tag.source == snap.SOURCE_PAYER else None


def _since_within(run: snap.RunSnapshot, keys: Iterable[str]) -> dict[str, list[str]]:
    """Of ``keys``, those that became active after the first day the snapshot covers, by the day they did."""
    statuses = _statuses(run)
    first_day = f"{run.previous_month}-01"
    by_day: dict[str, list[str]] = {}
    for key in keys:
        since = _active_since(statuses[key])
        if since and since[:10] > first_day:
            by_day.setdefault(since[:10], []).append(key)
    return by_day


def _tag_rows(run: snap.RunSnapshot) -> list[CostTagRow]:
    rows = []
    for key, tag in _statuses(run).items():
        grouped = key in snap.GROUPED_TAG_KEYS
        what = WHAT_TO_DO.get(tag.status)
        if tag.status == snap.UNKNOWN and not grouped:
            what = WHAT_TO_DO_STATUS_ONLY
        rows.append(
            CostTagRow(
                key=key,
                status=tag.status,
                source=tag.source,
                what_to_do=what,
                active_since=_active_since(tag),
                grouped=grouped,
            )
        )
    return rows


def _budget_row(budget: snap.BudgetRead, account_alias: str, statuses: Mapping[str, snap.TagStatus]) -> CostBudget:
    """One budget as an answer carries it, with the sentence that says what its figures do not count."""
    row = CostBudget(
        name=budget.name,
        account_alias=account_alias,
        tenant_id=budget.tenant_id,
        environment=budget.environment,
        state=budget.state,
        error_code=budget.error_code,
    )
    if budget.state == snap.BUDGET_NOT_FOUND:
        row.note = BUDGET_NOT_FOUND.format(name=budget.name)
        return row
    if budget.state == snap.BUDGET_NOT_PERMITTED:
        row.note = BUDGET_NOT_PERMITTED.format(code=budget.error_code or "no error code")
        return row
    if budget.state != snap.BUDGET_OK:
        row.note = BUDGET_ERROR.format(code=budget.error_code or "no error code")
        return row
    if len(budget.filter_tag_keys) == 1:
        row.filter_tag_key = budget.filter_tag_keys[0]
        known = statuses.get(row.filter_tag_key)
        row.filter_tag_status = known.status if known is not None else snap.UNKNOWN
    if budget.unit not in (None, snap.SUPPORTED_UNIT):
        row.note = BUDGET_NOT_IN_DOLLARS
        return row
    if budget.time_unit != snap.BUDGET_MONTHLY:
        # A limit and a spend of a quarter or a year beside the figures of a month would be read as a
        # month's. The budget is named, and why it has no figure here.
        period = BUDGET_PERIODS.get(budget.time_unit or "")
        row.note = BUDGET_NOT_MONTHLY.format(period=period) if period else BUDGET_PERIOD_UNKNOWN
        return row
    row.limit_usd = None if budget.limit is None else usd(budget.limit)
    row.actual_usd = None if budget.actual is None else usd(budget.actual)
    row.forecast_usd = None if budget.forecast is None else usd(budget.forecast)
    if budget.limit and budget.actual is not None:
        row.used_pct = float(round(budget.actual / budget.limit * 100, 1))
    if row.filter_tag_status in (snap.INACTIVE, snap.NOT_SEEN):
        row.note = BUDGET_FILTER_NOT_ACTIVE
    elif row.filter_tag_status == snap.UNKNOWN:
        row.note = BUDGET_FILTER_UNKNOWN.format(key=row.filter_tag_key)
    return row


# --- the cost of the fleet -------------------------------------------------------------------------------


def _accounts_with_reader(cells: Iterable[Cell], stored: snap.Stored | None) -> set[str]:
    """The accounts that have a cost reader: as the cells say, and as the last run was configured."""
    known = {cell.account_id for cell in cells if cell.cost}
    if stored is not None and stored.run is not None:
        known |= {account.account_id for account in stored.run.accounts}
    return known


def _of_the_run(run: snap.RunSnapshot, account_id: str, snapshot: snap.AccountSnapshot | None) -> bool:
    """Whether an account's item is one the fleet answer can add up under the months of the last run.

    The run names the account, and the item is of the run's two months. An
    item of an account the run did not read is of an earlier collection,
    which the collector cannot remove: it can be of any month. So can the
    item of an account whose newer item could not be stored.
    """
    named = any(account.account_id == account_id for account in run.accounts)
    return (
        named and snapshot is not None and (snapshot.previous_month, snapshot.month) == (run.previous_month, run.month)
    )


def _account_row(
    account_id: str,
    listed: snap.RunAccount | None,
    snapshot: snap.AccountSnapshot | None,
    unreadable: str | None,
    cells: tuple[Cell, ...],
    months: tuple[str, str],
) -> CostAccountRow:
    """One account as the fleet answer lists it: its state in a word and a sentence, and its totals when it has them.

    ``months`` are the previous and the current month of the last run. An
    account that run did not read is ``not_collected`` whatever is stored
    for it, and an item of other months gives no figures.
    """
    stored_alias = (snapshot.alias if snapshot else None) or (listed.alias if listed else None)
    row = CostAccountRow(
        account_alias=alias_of(account_id, cells, stored_alias),
        account=masked(account_id),
        state=snap.ERROR,
        cells=sorted(cell.key for cell in cells if cell.account_id == account_id),
    )
    if listed is None:
        row.state = NOT_COLLECTED
    elif unreadable is not None:
        row.error_code = unreadable
    elif snapshot is None:
        row.error_code = snap.MISSING
    elif (snapshot.previous_month, snapshot.month) != months:
        row.error_code, row.collected_at = snap.OTHER_MONTHS, snapshot.collected_at
    else:
        row.state, row.error_code, row.collected_at = snapshot.outcome, snapshot.error_code, snapshot.collected_at
        if snapshot.outcome == snap.OK and snapshot.total is not None:
            row.previous_month_usd, row.month_to_date_usd = usd(snapshot.total[0]), usd(snapshot.total[1])
    row.detail = account_detail(row.state, row.error_code)
    return row


def _merged(rows: dict[str, list[Decimal]], value: str, previous: Decimal, current: Decimal) -> None:
    held = rows.setdefault(value, [Decimal(0), Decimal(0)])
    held[0] += previous
    held[1] += current


def _cost_rows(rows: dict[str, list[Decimal]], allocated: list[Decimal]) -> list[CostRow]:
    """The rows of one tag, largest first, and the row "other" for what of the tag's cost they leave out."""
    found = [
        CostRow(value=value, previous_month_usd=usd(amounts[0]), month_to_date_usd=usd(amounts[1]))
        for value, amounts in sorted(rows.items(), key=lambda item: (-abs(item[1][1]), -abs(item[1][0]), item[0]))
    ]
    listed = [sum((amounts[n] for amounts in rows.values()), Decimal(0)) for n in (0, 1)]
    left = (allocated[0] - listed[0], allocated[1] - listed[1])
    if usd(left[0]) or usd(left[1]):
        found.append(CostRow(value=OTHER, previous_month_usd=usd(left[0]), month_to_date_usd=usd(left[1]), folded=True))
    return found


def summary(
    source: Source,
    cells: tuple[Cell, ...],
    runtimes: Iterable[RuntimeFacts],
    coverage: ResourceTagCoverage,
    read_scope: ReadScopeInfo,
    now: dt.datetime,
) -> CostSummary:
    """The cost of the fleet, from the snapshot. ``runtimes`` are those of the agents the caller reads."""
    answer = CostSummary(
        state=DISABLED,
        detail=DISABLED_DETAIL,
        metric=snap.METRIC,
        currency=snap.SUPPORTED_UNIT,
        excludes=list(snap.EXCLUDED_RECORD_TYPES),
        lag_note=LAG_NOTE,
        resource_tag_coverage=coverage,
        read_scope=read_scope,
        allocation={name: CostAllocation(tag_key=key) for name, key in DIMENSIONS},
    )
    if not source.configured:
        return answer
    stored = source.stored
    # What the configuration alone says, and the last run when there is one: which accounts have a cost reader.
    with_reader = _accounts_with_reader(cells, stored)
    answer.accounts_without_cost_reader = sorted(
        {alias_of(cell.account_id, cells) for cell in cells if cell.account_id not in with_reader}
    )
    if stored is None:
        answer.state = SNAPSHOT_UNREADABLE
        answer.detail = SNAPSHOT_UNREADABLE_DETAIL.format(code=source.error_code or "no error code")
        answer.warnings.append(answer.detail)
        return answer
    run = stored.run
    if run is None:
        answer.state, answer.detail = NEVER_COLLECTED, NEVER_COLLECTED_DETAIL
        return answer

    stale = is_stale(run.finished_at, run.interval_hours, now)
    answer.state, answer.detail = OK, None
    if stale:
        answer.state = STALE
        answer.detail = STALE_DETAIL.format(hours=STALE_INTERVALS * run.interval_hours)
        answer.warnings.append(answer.detail)
    answer.collected_at, answer.interval_hours = run.finished_at, run.interval_hours
    answer.month, answer.previous_month = run.month, run.previous_month
    statuses = _statuses(run)
    answer.tags = _tag_rows(run)
    if run.payer_reader not in (snap.PAYER_OK, snap.PAYER_NOT_CONFIGURED):
        answer.warnings.append(PAYER_UNREADABLE.format(code=run.payer_reader))
    for day, keys in sorted(_since_within(run, snap.GROUPED_TAG_KEYS).items()):
        answer.warnings.append(ACTIVE_SINCE.format(keys=", ".join(keys), date=day))

    # The accounts: those of the last run, then those that have a cost reader and were not in it.
    listed = {account.account_id: account for account in run.accounts}
    order = [*listed, *sorted(with_reader - set(listed))]
    read: list[tuple[str, snap.AccountSnapshot]] = []
    months = (run.previous_month, run.month)
    for account_id in order:
        snapshot = stored.accounts.get(account_id)
        row = _account_row(
            account_id, listed.get(account_id), snapshot, stored.unreadable.get(account_id), cells, months
        )
        answer.accounts.append(row)
        # Nothing of an item that is not of this run's months is used: not its figures, which
        # would be counted under a month they are not of, and not its budgets either.
        if snapshot is not None and _of_the_run(run, account_id, snapshot):
            for budget in snapshot.budgets:
                answer.budgets.append(_budget_row(budget, row.account_alias, statuses))
            if row.state == snap.OK and snapshot.total is not None:
                read.append((row.account_alias, snapshot))
    without = sum(1 for row in answer.accounts if row.state != snap.OK)
    if without:
        answer.warnings.append(ACCOUNTS_WITHOUT_FIGURES.format(count=without))
    not_stored = [
        alias_of(account.account_id, cells, account.alias)
        for account in run.accounts
        if not account.stored and _of_the_run(run, account.account_id, stored.accounts.get(account.account_id))
    ]
    if not_stored:
        answer.warnings.append(NOT_STORED_WARNING.format(aliases=", ".join(sorted(not_stored))))
    if not read:
        return answer

    total = [sum((s.total[n] for _, s in read if s.total), Decimal(0)) for n in (0, 1)]
    answer.totals = CostTotals(previous_month_usd=usd(total[0]), month_to_date_usd=usd(total[1]))
    answer.estimated = any(snapshot.month_estimated for _, snapshot in read)

    # The Runtimes of the caller's agents, by the account they run in and their two tags.
    agents: dict[tuple[str, str, str], set[str]] = {}
    for runtime in runtimes:
        if runtime.agent_tag:
            key = (runtime.account_id, runtime.agent_tag, runtime.tenant_tag or "")
            agents.setdefault(key, set()).add(runtime.agent_id)

    allocated = {name: [Decimal(0), Decimal(0)] for name, _ in DIMENSIONS}
    not_read = {name: Decimal(0) for name, _ in DIMENSIONS}
    by_value: dict[str, dict[str, list[Decimal]]] = {name: {} for name, _ in DIMENSIONS}
    truncated = False
    for alias, snapshot in read:
        for table, first, second in (
            (snapshot.by_agent, "agent", "tenant"),
            (snapshot.by_application, "application", "cost_centre"),
        ):
            if table is None:
                continue
            truncated = truncated or not table.complete or table.dropped > 0
            for name, sums in ((first, table.allocated_first), (second, table.allocated_second)):
                allocated[name][0] += sums[0]
                allocated[name][1] += sums[1]
                not_read[name] += table.unread[1]
            # A reading that was cut names no group: a month of a group may be among what was not
            # read, and would show as 0.00. Its tagged cost is in the allocation, so in "other".
            for row in table.rows if table.complete else ():
                if row.second:
                    _merged(by_value[second], row.second, row.previous, row.current)
                if row.first and first != "agent":
                    _merged(by_value[first], row.first, row.previous, row.current)
        table = snapshot.by_agent
        if table is None or statuses[snap.TAG_AGENT].status != snap.ACTIVE:
            continue
        kept = [Decimal(0), Decimal(0)]
        for row in table.rows if table.complete else ():
            if not row.first:
                continue
            kept[0] += row.previous
            kept[1] += row.current
            matched = agents.get((snapshot.account_id, row.first, row.second), set())
            answer.by_agent.append(
                CostAgentRow(
                    agent_tag=row.first,
                    tenant_tag=row.second or None,
                    account_alias=alias,
                    agent_ref=next(iter(matched)) if len(matched) == 1 else None,
                    previous_month_usd=usd(row.previous),
                    month_to_date_usd=usd(row.current),
                )
            )
        left = (table.allocated_first[0] - kept[0], table.allocated_first[1] - kept[1])
        if usd(left[0]) or usd(left[1]):
            answer.by_agent.append(
                CostAgentRow(
                    agent_tag=OTHER,
                    account_alias=alias,
                    previous_month_usd=usd(left[0]),
                    month_to_date_usd=usd(left[1]),
                    folded=True,
                )
            )
    answer.by_agent.sort(key=lambda row: (row.folded, -abs(row.month_to_date_usd), row.agent_tag, row.account_alias))
    answer.truncated = truncated
    if truncated:
        answer.warnings.append(TRUNCATED_WARNING)

    for name, key in DIMENSIONS:
        if statuses[key].status != snap.ACTIVE:
            continue  # no figure at all: not even a zero
        spent = allocated[name][1]
        answer.allocation[name] = CostAllocation(
            tag_key=key,
            available=True,
            allocated_usd=usd(spent),
            unallocated_usd=usd(total[1] - spent - not_read[name]),
            not_read_usd=usd(not_read[name]),
            coverage_pct=float(round(spent / total[1] * 100, 1)) if total[1] > 0 else None,
        )
    if statuses[snap.TAG_TENANT].status == snap.ACTIVE:
        answer.by_tenant = _cost_rows(by_value["tenant"], allocated["tenant"])
    if statuses[snap.TAG_APPLICATION].status == snap.ACTIVE:
        answer.by_application = _cost_rows(by_value["application"], allocated["application"])
    if statuses[snap.TAG_COST_CENTRE].status == snap.ACTIVE:
        answer.by_cost_centre = _cost_rows(by_value["cost_centre"], allocated["cost_centre"])
    return answer


# --- the billed cost of one agent ----------------------------------------------------------------------


def _agent_budget(
    stored: snap.Stored, cells: tuple[Cell, ...], cell: Cell | None, statuses: Mapping[str, snap.TagStatus]
) -> CostBudget | None:
    """The budget of the agent's tenant in its environment, from the snapshot of its cell's account."""
    account = stored.accounts.get(cell.account_id) if cell is not None else None
    if cell is None or account is None:
        return None
    name = snap.budget_name(cell.environment, cell.tenant_id)
    found = next((budget for budget in account.budgets if budget.name == name), None)
    return None if found is None else _budget_row(found, alias_of(cell.account_id, cells, account.alias), statuses)


def agent_cost(source: Source, cells: tuple[Cell, ...], facts: AgentFacts, now: dt.datetime) -> AgentCost:
    """The billed cost of one agent, or the state that says why there is none to show."""
    answer = AgentCost(
        agent_id=facts.agent_id,
        state=DISABLED,
        detail=DISABLED_DETAIL,
        tag=AgentCostTag(key=snap.TAG_AGENT, value=facts.agent_tag),
        tenant_tag=AgentCostTag(key=snap.TAG_TENANT, value=facts.tenant_tag),
        basis=basis(facts.agent_tag, facts.tenant_tag),
        lag_note=LAG_NOTE,
        tag_shared_with=facts.shared_with if facts.agent_tag else None,
    )

    def said(state: str, detail: str) -> AgentCost:
        answer.state, answer.detail = state, detail
        return answer

    if not source.configured:
        return answer
    stored = source.stored
    if stored is None:
        return said(SNAPSHOT_UNREADABLE, SNAPSHOT_UNREADABLE_DETAIL.format(code=source.error_code or "no error code"))
    run = stored.run
    if run is None:
        return said(NEVER_COLLECTED, NEVER_COLLECTED_DETAIL)
    statuses = _statuses(run)
    answer.month, answer.previous_month = run.month, run.previous_month
    answer.collected_at = run.finished_at
    answer.stale = is_stale(run.finished_at, run.interval_hours, now)
    answer.budget = _agent_budget(stored, cells, facts.budget_cell, statuses)
    if not facts.has_runtime:
        return said(NO_RUNTIME, NO_RUNTIME_DETAIL)
    if facts.not_read is not None or facts.account_id is None:
        why = facts.not_read or "The account of this agent's Runtime is not known."
        return said(RUNTIME_NOT_READ, RUNTIME_NOT_READ_DETAIL.format(why=why))
    if facts.account_id not in _accounts_with_reader(cells, stored):
        answer.collected_at, answer.stale = None, False
        return said(NO_COST_READER, NO_COST_READER_DETAIL)
    unreadable = stored.unreadable.get(facts.account_id)
    if unreadable is not None:
        detail = account_detail(snap.ERROR, unreadable) or ""
        return said(ACCOUNT_UNREADABLE, ACCOUNT_UNREADABLE_DETAIL.format(detail=detail))
    account = stored.accounts.get(facts.account_id)
    if account is None:
        answer.collected_at, answer.stale = None, False
        return said(NEVER_COLLECTED, ACCOUNT_NOT_COLLECTED_DETAIL)
    answer.collected_at = account.collected_at
    answer.stale = is_stale(account.collected_at, run.interval_hours, now)
    answer.month, answer.previous_month = account.month, account.previous_month
    table = account.by_agent
    if account.outcome != snap.OK or table is None:
        detail = account_detail(account.outcome if account.outcome != snap.OK else snap.ERROR, account.error_code)
        return said(ACCOUNT_UNREADABLE, ACCOUNT_UNREADABLE_DETAIL.format(detail=detail or ""))
    if not facts.agent_tag:
        return said(UNTAGGED, UNTAGGED_DETAIL)
    if facts.withheld:
        # Before the rows are looked at: neither a figure nor "no spend" is said of a row that
        # could be another tenant's.
        return said(NOT_ATTRIBUTABLE, SEVERAL_SPELLINGS_DETAIL if facts.several_spellings else NOT_ATTRIBUTABLE_DETAIL)
    # The tags the figure is attributed by: agent-id, and tenant-id when the Runtime carries one.
    needed = [snap.TAG_AGENT, *([snap.TAG_TENANT] if facts.tenant_tag else [])]
    for key in needed:
        status = statuses[key].status
        if status == snap.UNKNOWN:
            return said(TAG_STATUS_UNKNOWN, TAG_STATUS_UNKNOWN_DETAIL.format(key=key))
        if status != snap.ACTIVE:
            return said(TAG_NOT_ACTIVE, TAG_NOT_ACTIVE_DETAIL.format(key=key, what_to_do=WHAT_TO_DO[status]))
    pair = pair_text(facts.agent_tag, facts.tenant_tag)
    notes = "".join(
        SINCE_NOTE.format(keys=", ".join(keys), date=day) for day, keys in sorted(_since_within(run, needed).items())
    )
    if not table.complete:
        # The reading was cut at its page limit. A group that was read holds 0 for a month whose
        # group was not, so no row of it is a figure: what was not read is said, never guessed.
        return said(ACCOUNT_UNREADABLE, READING_CUT_DETAIL)
    wanted = (facts.agent_tag, facts.tenant_tag or "")
    row = next((row for row in table.rows if (row.first, row.second) == wanted), None)
    if row is None:
        if table.dropped > 0:
            return said(ACCOUNT_UNREADABLE, ROWS_NOT_KEPT_DETAIL)
        detail = NO_SPEND_DETAIL.format(previous_month=account.previous_month, month=account.month, pair=pair)
        return said(NO_SPEND, detail + notes)
    answer.previous_month_usd, answer.month_to_date_usd = usd(row.previous), usd(row.current)
    series = next((s for s in account.daily if (s.first, s.second) == wanted), None)
    if series is not None:
        answer.daily = [
            AgentCostDay(date=day, usd=usd(amount))
            for day, amount in zip(account.daily_dates, series.amounts, strict=True)
        ]
    elif account.daily_complete:
        # Every pair with cost in those days has a series, so this one had none.
        answer.daily = [AgentCostDay(date=day, usd=0.0) for day in account.daily_dates]
    else:
        notes += DAILY_NOT_KEPT_NOTE
    if facts.shared_with:
        notes += SHARED_NOTE.format(count=facts.shared_with)
    return said(OK, OK_DETAIL.format(pair=pair) + notes)
