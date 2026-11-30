# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The cost snapshot: what the collector stores and the read API reads back. Pure rules, no AWS call.

The snapshot table holds two kinds of item, and each is replaced whole by
the next run of the collector. Nothing is kept beside them: AWS Cost
Explorer is the history.

- ``pk = COST#ACCOUNT#<account id>``, ``sk = LATEST``: what was read for one
  account (``AccountSnapshot``): how the read went, the account's total of
  the previous and of the current month, the cost grouped by ``agent-id``
  and ``tenant-id`` and by ``application-id`` and ``cost-centre``, the last
  30 days by ``agent-id`` and ``tenant-id``, and the budgets of its cells.
- ``pk = COST#RUN``, ``sk = LATEST``: the last run that finished
  (``RunSnapshot``): when it ran, the interval it is run at, the status of
  each cost allocation tag, and how the read of each account went.

Every partition key begins with ``COST#``: the collector's role may write
under that leading key and the read API's role may read under it, and the
table holds nothing else.

An item carries its document as one JSON string (``data``), the name of the
document's form (``schema``) and the time it describes (``at``), which is
what a later write is compared with. Amounts are kept as the decimal text
AWS Cost Explorer sent, never as a binary fraction.

Reading back is strict: a document that is not wholly of the form this
module writes raises ``SnapshotError`` and nothing of it is used. The
collector's role may put any item under its partition, so the read API does
not take what it finds there on trust.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

SCHEMA_ACCOUNT = "agenticai.portal-cost-account/1"
SCHEMA_RUN = "agenticai.portal-cost-run/1"

LEADING_KEY = "COST#"
RUN_KEY = "COST#RUN"
ACCOUNT_KEY_PREFIX = "COST#ACCOUNT#"
LATEST = "LATEST"
# The attributes of an item beside its key.
AT_ATTRIBUTE = "at"
SCHEMA_ATTRIBUTE = "schema"
DATA_ATTRIBUTE = "data"
# Amazon DynamoDB refuses an item above 400 KB. An item the collector would write above this is
# not written, and the run says so: nothing is cut to make it fit.
MAX_ITEM_BYTES = 350_000

# What every figure is: the metric that is asked for, and the record types that are left out.
METRIC = "UnblendedCost"
EXCLUDED_RECORD_TYPES: tuple[str, ...] = ("Credit", "Refund", "Tax")
# The only currency a figure is shown in. An account that is answered for in another is not added up.
SUPPORTED_UNIT = "USD"

# The cost allocation tags of the blueprint. The first four are the ones cost is grouped by; the
# fifth is reported with its status only, because a request groups by two tags at most.
TAG_AGENT = "agent-id"
TAG_TENANT = "tenant-id"
TAG_APPLICATION = "application-id"
TAG_COST_CENTRE = "cost-centre"
TAG_ENVIRONMENT = "environment"
GROUPED_TAG_KEYS: tuple[str, ...] = (TAG_AGENT, TAG_TENANT, TAG_APPLICATION, TAG_COST_CENTRE)
STATUS_ONLY_TAG_KEYS: tuple[str, ...] = (TAG_ENVIRONMENT,)
TAG_KEYS: tuple[str, ...] = GROUPED_TAG_KEYS + STATUS_ONLY_TAG_KEYS

# How the read of one account went.
OK = "ok"
ROLE_MISSING = "role_missing"  # the cost reader role could not be assumed
COST_EXPLORER_DENIED = "cost_explorer_denied"  # the role was assumed, and AWS Cost Explorer refused the read
DATA_UNAVAILABLE = "data_unavailable"  # AWS Cost Explorer has no data to give yet
ERROR = "error"  # anything else, with the error code
NOT_REACHED = "not_reached"  # the run ended before it came to this account
OUTCOMES: tuple[str, ...] = (OK, ROLE_MISSING, COST_EXPLORER_DENIED, DATA_UNAVAILABLE, ERROR, NOT_REACHED)
# Said in place of an AWS error code, with the outcome ``error``, for what is not a failed call.
UNIT_NOT_SUPPORTED = "UnitNotUSD"  # AWS Cost Explorer answered in another currency
ITEM_TOO_LARGE = "SnapshotTooLarge"  # the account has more tag groups than one item can hold
NOT_A_SNAPSHOT = "SnapshotNotReadable"  # what is stored for the account is not of the stored form
MISSING = "SnapshotMissing"  # the last run names the account, and no item of it is stored
# What is stored for the account is of other months than the last run's: its figures are of no
# month the answer names, and are not added to the figures of the accounts that run read.
OTHER_MONTHS = "SnapshotOfOtherMonths"

# The status of a cost allocation tag, and where it is known from.
ACTIVE, INACTIVE, NOT_SEEN, UNKNOWN = "active", "inactive", "not_seen", "unknown"
TAG_STATUSES: tuple[str, ...] = (ACTIVE, INACTIVE, NOT_SEEN, UNKNOWN)
SOURCE_PAYER, SOURCE_INFERRED, SOURCE_NONE = "payer", "inferred", "none"
TAG_SOURCES: tuple[str, ...] = (SOURCE_PAYER, SOURCE_INFERRED, SOURCE_NONE)
# How the read of the tag status in the payer account went, when it is not an error code.
PAYER_OK, PAYER_NOT_CONFIGURED = "ok", "not_configured"

# How the read of one budget went.
BUDGET_OK, BUDGET_NOT_FOUND, BUDGET_NOT_PERMITTED, BUDGET_ERROR = "ok", "not_found", "not_permitted", "error"
BUDGET_STATES: tuple[str, ...] = (BUDGET_OK, BUDGET_NOT_FOUND, BUDGET_NOT_PERMITTED, BUDGET_ERROR)
# The period of the budget the blueprint creates (``TimeUnit``). Every figure of the portal is of a
# month, so only such a budget is shown with figures.
BUDGET_MONTHLY = "MONTHLY"
# Said in place of an error code for a budget, and for the tag status of the payer account, that
# the run ended before: it was not asked for.
RUN_ENDED = "RunEnded"

_ACCOUNT_ID = re.compile(r"[0-9]{12}", re.ASCII)
_MONTH = re.compile(r"[0-9]{4}-[0-9]{2}", re.ASCII)
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
# A plain decimal number, as AWS Cost Explorer writes an amount: no exponent, no NaN, no infinity,
# and no more than fifteen digits before the point, which is more than any cost. The collector
# takes no amount of another form from a service, and nothing of another form is read back: every
# sum of such amounts can be rounded and shown (``view.usd``), whatever a writer of the table put there.
AMOUNT_PATTERN = r"-?[0-9]{1,15}(\.[0-9]{1,30})?"
_AMOUNT = re.compile(AMOUNT_PATTERN, re.ASCII)
_CODE = re.compile(r"[A-Za-z0-9_.:-]{1,128}", re.ASCII)

Amounts = tuple[Decimal, Decimal]  # of the previous month, of the current month
ZERO = Decimal(0)
NOTHING: Amounts = (ZERO, ZERO)


class SnapshotError(ValueError):
    """A stored document is not of the form this module writes. Nothing of it is used."""


def account_key(account_id: str) -> str:
    """The partition of one account's snapshot."""
    return f"{ACCOUNT_KEY_PREFIX}{account_id}"


def budget_name(environment: str, tenant_id: str) -> str:
    """The name the blueprint gives the budget of a tenant in one environment."""
    return f"agenticai-{environment}-{tenant_id}"


@dataclass(frozen=True)
class PairRow:
    """The cost that carries one value of each of two tags, in the two months. An empty value: no value."""

    first: str
    second: str
    previous: Decimal
    current: Decimal


@dataclass(frozen=True)
class CostTable:
    """One reading of an account's two months grouped by two tags, reduced to what is kept.

    ``rows`` are the groups with an amount, largest first, as many as are
    kept. ``allocated_first`` and ``allocated_second`` are sums over every
    group that was read, kept as a row or not: the cost that carries a value
    of the first tag, and of the second. So what the rows leave out of a
    tag's cost is the difference, and no figure changes with the number of
    rows that are kept. ``unread`` is what of the account's total was in
    groups that were not read (the reading was cut at its page limit), and
    ``complete`` is false then: for that part it is not known which tag
    values it carries.
    """

    keys: tuple[str, str]
    rows: tuple[PairRow, ...] = ()
    dropped: int = 0  # how many groups with an amount were read and are not kept as rows
    allocated_first: Amounts = NOTHING
    allocated_second: Amounts = NOTHING
    unread: Amounts = NOTHING
    complete: bool = True


@dataclass(frozen=True)
class DailySeries:
    """The cost of one pair of tag values, day by day: one amount for each of the snapshot's dates."""

    first: str
    second: str
    amounts: tuple[Decimal, ...]


@dataclass(frozen=True)
class BudgetRead:
    """One AWS Budgets budget of a cell, as far as it could be read."""

    name: str
    tenant_id: str
    environment: str
    state: str
    error_code: str | None = None
    limit: Decimal | None = None
    actual: Decimal | None = None
    forecast: Decimal | None = None
    unit: str | None = None
    time_unit: str | None = None
    # The tag keys the budget filters on, without the ``user:`` prefix. Empty when it filters on none.
    filter_tag_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class AccountSnapshot:
    """What one run read for one account. Only ``outcome`` ``ok`` carries figures."""

    account_id: str
    outcome: str
    collected_at: str
    alias: str | None = None
    error_code: str | None = None
    unit: str | None = None  # the currency AWS Cost Explorer answered in; null when the account has no cost
    previous_month: str = ""  # YYYY-MM
    month: str = ""  # YYYY-MM
    previous_estimated: bool = True
    month_estimated: bool = True
    total: Amounts | None = None
    by_agent: CostTable | None = None  # agent-id and tenant-id
    by_application: CostTable | None = None  # application-id and cost-centre
    daily_dates: tuple[str, ...] = ()  # YYYY-MM-DD, oldest first
    daily: tuple[DailySeries, ...] = ()  # agent-id and tenant-id
    # False when the daily reading was cut, or holds more pairs than are kept: a pair with no
    # series may then have had cost.
    daily_complete: bool = True
    budgets: tuple[BudgetRead, ...] = ()
    values_seen: tuple[str, ...] = ()  # the tag keys for which a value that is not empty came back
    requests: int = 0  # the requests this run made to AWS Cost Explorer for the account


@dataclass(frozen=True)
class TagStatus:
    key: str
    status: str
    source: str
    # When the payer account last activated or deactivated the tag, as it says it. Null when it
    # does not say, and whenever the status is not from the payer account.
    changed_at: str | None = None


@dataclass(frozen=True)
class RunAccount:
    account_id: str
    outcome: str
    alias: str | None = None
    error_code: str | None = None
    # False when the account's item could not be stored: what the table holds for it is older.
    stored: bool = True


@dataclass(frozen=True)
class RunSnapshot:
    """The last run of the collector that finished."""

    started_at: str
    finished_at: str
    interval_hours: int
    previous_month: str
    month: str
    tags: tuple[TagStatus, ...]
    # "ok", "not_configured", or the error code when the payer account's tag status could not be read.
    payer_reader: str
    accounts: tuple[RunAccount, ...] = ()
    requests: int = 0  # the requests the run made to AWS Cost Explorer, the tag status read included


@dataclass(frozen=True)
class Stored:
    """The snapshot as the read API read it: the last run, and what could be read of each account."""

    run: RunSnapshot | None = None
    accounts: Mapping[str, AccountSnapshot] = field(default_factory=dict)  # by account id
    # For an account whose item could not be read: the error code, by account id.
    unreadable: Mapping[str, str] = field(default_factory=dict)


# --- writing ------------------------------------------------------------------------------------------


def _text(amount: Decimal) -> str:
    """A decimal as plain text, without an exponent."""
    return format(amount, "f")


def _pair(amounts: Amounts) -> list[str]:
    return [_text(amounts[0]), _text(amounts[1])]


def _table_document(table: CostTable | None) -> dict[str, Any] | None:
    if table is None:
        return None
    return {
        "keys": list(table.keys),
        "rows": [[row.first, row.second, _text(row.previous), _text(row.current)] for row in table.rows],
        "dropped": table.dropped,
        "allocated_first": _pair(table.allocated_first),
        "allocated_second": _pair(table.allocated_second),
        "unread": _pair(table.unread),
        "complete": table.complete,
    }


def _budget_document(budget: BudgetRead) -> dict[str, Any]:
    return {
        "name": budget.name,
        "tenant_id": budget.tenant_id,
        "environment": budget.environment,
        "state": budget.state,
        "error_code": budget.error_code,
        "limit": None if budget.limit is None else _text(budget.limit),
        "actual": None if budget.actual is None else _text(budget.actual),
        "forecast": None if budget.forecast is None else _text(budget.forecast),
        "unit": budget.unit,
        "time_unit": budget.time_unit,
        "filter_tag_keys": list(budget.filter_tag_keys),
    }


def account_document(snapshot: AccountSnapshot) -> dict[str, Any]:
    """One account's snapshot as the document that is stored."""
    return {
        "schema": SCHEMA_ACCOUNT,
        "account_id": snapshot.account_id,
        "outcome": snapshot.outcome,
        "collected_at": snapshot.collected_at,
        "alias": snapshot.alias,
        "error_code": snapshot.error_code,
        "unit": snapshot.unit,
        "previous_month": snapshot.previous_month,
        "month": snapshot.month,
        "previous_estimated": snapshot.previous_estimated,
        "month_estimated": snapshot.month_estimated,
        "total": None if snapshot.total is None else _pair(snapshot.total),
        "by_agent": _table_document(snapshot.by_agent),
        "by_application": _table_document(snapshot.by_application),
        "daily_dates": list(snapshot.daily_dates),
        "daily": [[s.first, s.second, [_text(a) for a in s.amounts]] for s in snapshot.daily],
        "daily_complete": snapshot.daily_complete,
        "budgets": [_budget_document(budget) for budget in snapshot.budgets],
        "values_seen": list(snapshot.values_seen),
        "requests": snapshot.requests,
    }


def run_document(run: RunSnapshot) -> dict[str, Any]:
    """The run as the document that is stored."""
    return {
        "schema": SCHEMA_RUN,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "interval_hours": run.interval_hours,
        "previous_month": run.previous_month,
        "month": run.month,
        "tags": [
            {"key": tag.key, "status": tag.status, "source": tag.source, "changed_at": tag.changed_at}
            for tag in run.tags
        ],
        "payer_reader": run.payer_reader,
        "accounts": [
            {
                "account_id": account.account_id,
                "outcome": account.outcome,
                "alias": account.alias,
                "error_code": account.error_code,
                "stored": account.stored,
            }
            for account in run.accounts
        ],
        "requests": run.requests,
    }


def _item(partition_key: str, schema: str, at: str, document: dict[str, Any]) -> dict[str, Any]:
    """An item of the snapshot table. Raises ``SnapshotError`` when it would be too large to store."""
    data = json.dumps(document, separators=(",", ":"), sort_keys=True)
    if len(data.encode("utf-8")) > MAX_ITEM_BYTES:
        raise SnapshotError(f"a snapshot item of {len(data.encode('utf-8'))} bytes is too large to store")
    return {
        "pk": {"S": partition_key},
        "sk": {"S": LATEST},
        AT_ATTRIBUTE: {"S": at},
        SCHEMA_ATTRIBUTE: {"S": schema},
        DATA_ATTRIBUTE: {"S": data},
    }


def account_item(snapshot: AccountSnapshot) -> dict[str, Any]:
    """The item that holds one account's snapshot, dated by when the account was read."""
    return _item(account_key(snapshot.account_id), SCHEMA_ACCOUNT, snapshot.collected_at, account_document(snapshot))


def run_item(run: RunSnapshot) -> dict[str, Any]:
    """The item that holds the last run, dated by when the run started."""
    return _item(RUN_KEY, SCHEMA_RUN, run.started_at, run_document(run))


# --- reading back -------------------------------------------------------------------------------------


def _is(value: Any, kind: type, what: str) -> Any:
    # A boolean is an int in Python, and is never a number of a document.
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise SnapshotError(f"{what} is not of the form that is stored")
    return value


def _string(document: dict[str, Any], name: str, pattern: re.Pattern[str] | None = None, limit: int = 2048) -> str:
    value = _is(document.get(name), str, name)
    if len(value) > limit or (pattern is not None and not pattern.fullmatch(value)):
        raise SnapshotError(f"{name} is not of the form that is stored")
    return value


def _optional_string(
    document: dict[str, Any], name: str, pattern: re.Pattern[str] | None = None, limit: int = 2048
) -> str | None:
    return None if document.get(name) is None else _string(document, name, pattern, limit)


def _word(document: dict[str, Any], name: str, allowed: tuple[str, ...]) -> str:
    value = _string(document, name)
    if value not in allowed:
        raise SnapshotError(f"{name} holds a word this module does not write")
    return value


def _amount(value: Any, what: str) -> Decimal:
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        raise SnapshotError(f"{what} is not an amount")
    try:
        return Decimal(value)
    except InvalidOperation as exc:  # cannot happen for what the pattern accepts
        raise SnapshotError(f"{what} is not an amount") from exc


def _optional_amount(value: Any, what: str) -> Decimal | None:
    return None if value is None else _amount(value, what)


def _amounts(value: Any, what: str) -> Amounts:
    if not isinstance(value, list) or len(value) != 2:
        raise SnapshotError(f"{what} is not a pair of amounts")
    return (_amount(value[0], what), _amount(value[1], what))


def _count(value: Any, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise SnapshotError(f"{what} is not a count")
    return value


def _tag_value(value: Any, what: str) -> str:
    # A tag value is at most 256 characters; the folded row and an empty value are shorter still.
    if not isinstance(value, str) or len(value) > 512:
        raise SnapshotError(f"{what} is not a tag value")
    return value


def _table(value: Any, what: str) -> CostTable | None:
    if value is None:
        return None
    document = _is(value, dict, what)
    keys = _is(document.get("keys"), list, f"{what}.keys")
    if len(keys) != 2 or not all(isinstance(key, str) and key in GROUPED_TAG_KEYS for key in keys):
        raise SnapshotError(f"{what}.keys does not name two of the tags cost is grouped by")
    rows = []
    for row in _is(document.get("rows"), list, f"{what}.rows"):
        if not isinstance(row, list) or len(row) != 4:
            raise SnapshotError(f"{what}.rows holds something that is not a row")
        rows.append(
            PairRow(
                first=_tag_value(row[0], f"{what}.rows"),
                second=_tag_value(row[1], f"{what}.rows"),
                previous=_amount(row[2], f"{what}.rows"),
                current=_amount(row[3], f"{what}.rows"),
            )
        )
    return CostTable(
        keys=(keys[0], keys[1]),
        rows=tuple(rows),
        dropped=_count(document.get("dropped"), f"{what}.dropped"),
        allocated_first=_amounts(document.get("allocated_first"), f"{what}.allocated_first"),
        allocated_second=_amounts(document.get("allocated_second"), f"{what}.allocated_second"),
        unread=_amounts(document.get("unread"), f"{what}.unread"),
        complete=_is(document.get("complete"), bool, f"{what}.complete"),
    )


def _budget(value: Any) -> BudgetRead:
    document = _is(value, dict, "a budget")
    keys = _is(document.get("filter_tag_keys"), list, "filter_tag_keys")
    if not all(isinstance(key, str) and len(key) <= 256 for key in keys):
        raise SnapshotError("filter_tag_keys holds something that is not a tag key")
    return BudgetRead(
        name=_string(document, "name", limit=100),
        tenant_id=_string(document, "tenant_id", limit=128),
        environment=_string(document, "environment", limit=32),
        state=_word(document, "state", BUDGET_STATES),
        error_code=_optional_string(document, "error_code", _CODE),
        limit=_optional_amount(document.get("limit"), "limit"),
        actual=_optional_amount(document.get("actual"), "actual"),
        forecast=_optional_amount(document.get("forecast"), "forecast"),
        unit=_optional_string(document, "unit", limit=16),
        time_unit=_optional_string(document, "time_unit", limit=32),
        filter_tag_keys=tuple(keys),
    )


def account_from_document(document: Any) -> AccountSnapshot:
    """One account's snapshot from its stored document. Raises ``SnapshotError`` on anything else."""
    document = _is(document, dict, "the document")
    if document.get("schema") != SCHEMA_ACCOUNT:
        raise SnapshotError("the document is not an account snapshot of this form")
    dates = _is(document.get("daily_dates"), list, "daily_dates")
    if not all(isinstance(day, str) and _DAY.fullmatch(day) for day in dates):
        raise SnapshotError("daily_dates holds something that is not a day")
    series = []
    for item in _is(document.get("daily"), list, "daily"):
        if not isinstance(item, list) or len(item) != 3 or not isinstance(item[2], list) or len(item[2]) != len(dates):
            raise SnapshotError("daily holds something that is not a series of the snapshot's days")
        series.append(
            DailySeries(
                first=_tag_value(item[0], "daily"),
                second=_tag_value(item[1], "daily"),
                amounts=tuple(_amount(amount, "daily") for amount in item[2]),
            )
        )
    seen = _is(document.get("values_seen"), list, "values_seen")
    if not all(isinstance(key, str) and key in GROUPED_TAG_KEYS for key in seen):
        raise SnapshotError("values_seen names something that is not a tag cost is grouped by")
    total = document.get("total")
    return AccountSnapshot(
        account_id=_string(document, "account_id", _ACCOUNT_ID),
        outcome=_word(document, "outcome", OUTCOMES),
        collected_at=_string(document, "collected_at", limit=40),
        alias=_optional_string(document, "alias", limit=128),
        error_code=_optional_string(document, "error_code", _CODE),
        unit=_optional_string(document, "unit", limit=16),
        previous_month=_string(document, "previous_month", _MONTH),
        month=_string(document, "month", _MONTH),
        previous_estimated=_is(document.get("previous_estimated"), bool, "previous_estimated"),
        month_estimated=_is(document.get("month_estimated"), bool, "month_estimated"),
        total=None if total is None else _amounts(total, "total"),
        by_agent=_table(document.get("by_agent"), "by_agent"),
        by_application=_table(document.get("by_application"), "by_application"),
        daily_dates=tuple(dates),
        daily=tuple(series),
        daily_complete=_is(document.get("daily_complete"), bool, "daily_complete"),
        budgets=tuple(_budget(budget) for budget in _is(document.get("budgets"), list, "budgets")),
        values_seen=tuple(seen),
        requests=_count(document.get("requests"), "requests"),
    )


def run_from_document(document: Any) -> RunSnapshot:
    """The run from its stored document. Raises ``SnapshotError`` on anything else."""
    document = _is(document, dict, "the document")
    if document.get("schema") != SCHEMA_RUN:
        raise SnapshotError("the document is not a run of this form")
    tags = []
    for value in _is(document.get("tags"), list, "tags"):
        tag = _is(value, dict, "a tag")
        key = _string(tag, "key", limit=128)
        if key not in TAG_KEYS:
            raise SnapshotError("tags names a key that is not one of the blueprint's cost allocation tags")
        tags.append(
            TagStatus(
                key=key,
                status=_word(tag, "status", TAG_STATUSES),
                source=_word(tag, "source", TAG_SOURCES),
                changed_at=_optional_string(tag, "changed_at", limit=40),
            )
        )
    accounts = []
    for value in _is(document.get("accounts"), list, "accounts"):
        account = _is(value, dict, "an account")
        accounts.append(
            RunAccount(
                account_id=_string(account, "account_id", _ACCOUNT_ID),
                outcome=_word(account, "outcome", OUTCOMES),
                alias=_optional_string(account, "alias", limit=128),
                error_code=_optional_string(account, "error_code", _CODE),
                stored=_is(account.get("stored"), bool, "stored"),
            )
        )
    interval = _is(document.get("interval_hours"), int, "interval_hours")
    if not 1 <= interval <= 24 * 366:
        raise SnapshotError("interval_hours is not a number of hours")
    return RunSnapshot(
        started_at=_string(document, "started_at", limit=40),
        finished_at=_string(document, "finished_at", limit=40),
        interval_hours=interval,
        previous_month=_string(document, "previous_month", _MONTH),
        month=_string(document, "month", _MONTH),
        tags=tuple(tags),
        payer_reader=_string(document, "payer_reader", _CODE),
        accounts=tuple(accounts),
        requests=_count(document.get("requests"), "requests"),
    )


def _document_of(item: Any, schema: str, partition_key: str) -> Any:
    """The document an item carries, when the item is the one of this key and this form."""
    if not isinstance(item, dict):
        raise SnapshotError("the item is not of the form that is stored")

    def attribute(name: str) -> Any:
        value = item.get(name)
        return value.get("S") if isinstance(value, dict) else None

    if attribute("pk") != partition_key or attribute("sk") != LATEST or attribute(SCHEMA_ATTRIBUTE) != schema:
        raise SnapshotError("the item is not the snapshot of this key")
    data = attribute(DATA_ATTRIBUTE)
    if not isinstance(data, str) or len(data.encode("utf-8")) > 400_000:
        raise SnapshotError("the item holds no document")
    try:
        return json.loads(data)
    except ValueError as exc:
        raise SnapshotError("the item's document is not JSON") from exc


def account_from_item(item: Any, account_id: str) -> AccountSnapshot:
    """The snapshot of ``account_id`` from the item stored for it. Raises ``SnapshotError`` on anything else.

    The document must name the account its key names: an item of one
    account is never read as another's.
    """
    snapshot = account_from_document(_document_of(item, SCHEMA_ACCOUNT, account_key(account_id)))
    if snapshot.account_id != account_id:
        raise SnapshotError("the item's document is of another account")
    return snapshot


def run_from_item(item: Any) -> RunSnapshot:
    """The last run from the item stored for it. Raises ``SnapshotError`` on anything else."""
    return run_from_document(_document_of(item, SCHEMA_RUN, RUN_KEY))
