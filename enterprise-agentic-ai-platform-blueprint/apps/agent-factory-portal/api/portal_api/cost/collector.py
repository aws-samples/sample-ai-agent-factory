# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The cost collector: what the scheduled function does in one run. No request to the portal reaches it.

Every request to the AWS Cost Explorer API is billed. So the read API never
asks it anything: this function does, on a schedule, and the read API
serves what it stored (``portal_api/cost/snapshot.py``). What the feature
costs in Cost Explorer requests is then fixed by how often this function is
run, and not by how often the portal is used.

The function serves no route and takes nothing from the event that invokes
it: whoever may invoke it starts a run, exactly the run the schedule
starts, and each run is billed like any other. One run:

  1. For each account with a cost reader role, it assumes that role (with
     the external id of the account's cells) and asks AWS Cost Explorer
     three things about the account's own cost: the previous and the current
     month grouped by ``agent-id`` and ``tenant-id``, the same two months
     grouped by ``application-id`` and ``cost-centre``, and the last 30 days
     grouped by ``agent-id`` and ``tenant-id``. Each reading follows at most
     ``costexplorer.MAX_PAGES`` pages. The account's total is the sum of the
     first reading's groups, so there is no fourth request, unless that
     reading was cut: one request without groups then asks for the total,
     and what the groups did not cover is stated as not read, never guessed.
  2. With the same role it asks AWS Budgets for the budget of each cell of
     the account, by its exact name.
  3. It stores one item for the account, whatever the outcome: a role that
     cannot be assumed, a read that AWS Cost Explorer refuses, and data that
     is not available yet are states of the account, not failures of the
     run, and one account never stops another.
  4. It reads which cost allocation tags are active from the payer account,
     through the billing tag reader when one is configured. A member account
     cannot read that. Without the reader, or when it fails, a tag is known
     to be active only when a value of it came back with some cost, and is
     unknown otherwise: from a member account an inactive tag and an active
     tag with no tagged cost look alike.
  5. It stores one item for the run.

The run fails, so that the function's error alarm reports it, when its
configuration is refused, or when an item could not be stored: the portal
then goes on showing the snapshot it has, and says how old that is.

In an account it holds what the cost reader role gives it and nothing else:
``ce:GetCostAndUsage`` and ``budgets:ViewBudget``. It reads no Runtime, no
registry record and no audit event, and its own role may write the snapshot
table under the ``COST#`` leading key and can do nothing else.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from portal_api.aws import budgets, costexplorer
from portal_api.aws.parallel import pmap
from portal_api.aws.session import SESSION_COST, AwsClients, error_code
from portal_api.config import CollectorSettings, CostAccount, load_collector_settings
from portal_api.cost import snapshot as snap
from portal_api.cost import snapshot_writer

logger = logging.getLogger(__name__)

# How many groups of a monthly reading, and how many daily series, one account's item keeps.
# What is beyond stays in the totals and is said: see ``snapshot.CostTable``.
MAX_ROWS = 500
MAX_DAILY_SERIES = 200
DAILY_DAYS = 30
ACCOUNT_WORKERS = 4
# An account is not begun when the function has less time than this left: what is kept back is
# for the accounts that are being read, the tag status and the writes.
RESERVE_SECONDS = 45.0
# How the security token service says that a role may not be assumed. A role that does not exist
# and a role that does not trust the caller are answered the same way.
ASSUME_REFUSED = frozenset({"AccessDenied", "AccessDeniedException"})
# How AWS Cost Explorer refuses a read. The code does not say whether the role lacks the action,
# AWS Cost Explorer is not enabled for the account, or the payer account switched member access off.
COST_EXPLORER_REFUSED = frozenset({"AccessDeniedException", "AccessDenied"})
DATA_UNAVAILABLE = frozenset({"DataUnavailableException"})


class CollectionNotStored(Exception):
    """A run read what it could and one of its items could not be stored. The function fails, so that it is noticed."""


@dataclass(frozen=True)
class Periods:
    """The days one run asks about, in UTC. ``end`` is the first day that is not asked about."""

    previous_start: dt.date  # the first day of the previous month
    month_start: dt.date  # the first day of the current month
    end: dt.date  # tomorrow: today is asked about
    daily_start: dt.date  # the first of the last ``DAILY_DAYS`` days

    @property
    def previous_month(self) -> str:
        return self.previous_start.strftime("%Y-%m")

    @property
    def month(self) -> str:
        return self.month_start.strftime("%Y-%m")

    @property
    def daily_dates(self) -> tuple[str, ...]:
        days = (self.end - self.daily_start).days
        return tuple((self.daily_start + dt.timedelta(days=n)).isoformat() for n in range(days))


def periods(today: dt.date) -> Periods:
    """What a run on ``today`` asks about: the previous month, the current month to date, and the last 30 days."""
    month_start = today.replace(day=1)
    previous_start = (month_start - dt.timedelta(days=1)).replace(day=1)
    end = today + dt.timedelta(days=1)
    return Periods(previous_start, month_start, end, end - dt.timedelta(days=DAILY_DAYS))


def _sum(pairs: Any) -> snap.Amounts:
    previous, current = Decimal(0), Decimal(0)
    for before, now in pairs:
        previous += before
        current += now
    return previous, current


def _less(total: snap.Amounts, part: snap.Amounts) -> snap.Amounts:
    return total[0] - part[0], total[1] - part[1]


def by_pair(reading: costexplorer.Reading, when: Periods) -> dict[tuple[str, str], snap.Amounts]:
    """A monthly reading as one pair of amounts for each pair of tag values: of the previous month, of the current."""
    previous = reading.amounts.get(when.previous_start.isoformat(), {})
    current = reading.amounts.get(when.month_start.isoformat(), {})
    return {
        (key[0], key[1]): (previous.get(key, Decimal(0)), current.get(key, Decimal(0))) for key in {*previous, *current}
    }


def by_pair_total(whole: costexplorer.Reading, when: Periods) -> snap.Amounts:
    """The account's total of the two months, from a reading without groups."""
    return (
        whole.amounts.get(when.previous_start.isoformat(), {}).get((), Decimal(0)),
        whole.amounts.get(when.month_start.isoformat(), {}).get((), Decimal(0)),
    )


def reduce_table(
    keys: tuple[str, str],
    groups: dict[tuple[str, str], snap.Amounts],
    total: snap.Amounts,
    complete: bool,
    max_rows: int | None = None,
) -> snap.CostTable:
    """One monthly reading as the snapshot keeps it.

    ``groups`` are the groups that were read and ``total`` is the account's
    total. The rows are the groups with an amount, largest first by the
    current month, ``max_rows`` at most. The allocation sums are of every
    group that was read, so they do not change with the number of rows that
    are kept. ``unread`` is the part of the total that the groups do not
    cover, and it is stated only for a reading that was cut: a whole
    reading is the whole account, whatever the last digits of two
    groupings of the same cost add up to.
    """
    with_amount = [(pair, amounts) for pair, amounts in groups.items() if any(amounts)]
    with_amount.sort(key=lambda item: (-abs(item[1][1]), -abs(item[1][0]), item[0]))
    kept = with_amount[: MAX_ROWS if max_rows is None else max_rows]
    rows = tuple(snap.PairRow(first, second, before, now) for (first, second), (before, now) in kept)
    return snap.CostTable(
        keys=keys,
        rows=rows,
        dropped=len(with_amount) - len(kept),
        allocated_first=_sum(amounts for (first, _), amounts in groups.items() if first),
        allocated_second=_sum(amounts for (_, second), amounts in groups.items() if second),
        unread=snap.NOTHING if complete else _less(total, _sum(groups.values())),
        complete=complete,
    )


def reduce_daily(
    reading: costexplorer.Reading, dates: tuple[str, ...], max_series: int | None = None
) -> tuple[tuple[snap.DailySeries, ...], bool]:
    """A daily reading as one series for each pair of tag values, and whether every pair with cost has one.

    The largest ``max_series`` pairs are kept. A reading that was cut keeps
    no series at all: a day of a pair could be among what was not read, and
    a series with a gap that looks like a day without cost would be wrong.
    """
    if not reading.complete:
        return (), False
    pairs = {(key[0], key[1]) for groups in reading.amounts.values() for key in groups}
    series = []
    for pair in pairs:
        amounts = tuple(reading.amounts.get(day, {}).get(pair, Decimal(0)) for day in dates)
        if any(amounts):
            series.append(snap.DailySeries(pair[0], pair[1], amounts))
    series.sort(key=lambda s: (-sum(abs(a) for a in s.amounts), s.first, s.second))
    limit = MAX_DAILY_SERIES if max_series is None else max_series
    return tuple(series[:limit]), len(series) <= limit


def values_seen(keys: tuple[str, str], groups: dict[tuple[str, str], snap.Amounts]) -> set[str]:
    """The tag keys of a reading for which a value that is not empty came back, with or without an amount."""
    seen = set()
    if any(first for first, _ in groups):
        seen.add(keys[0])
    if any(second for _, second in groups):
        seen.add(keys[1])
    return seen


def infer_tags(accounts: list[snap.AccountSnapshot]) -> tuple[snap.TagStatus, ...]:
    """The tag statuses as the accounts' own readings give them, without the payer account.

    A tag for which some account returned a value is active: an inactive
    tag returns none. A tag for which no account did is unknown, never
    inactive: nothing tagged may have been billed yet. The tag that no
    reading is grouped by is always unknown here.
    """
    seen = {key for account in accounts if account.outcome == snap.OK for key in account.values_seen}
    return tuple(
        snap.TagStatus(key, snap.ACTIVE, snap.SOURCE_INFERRED)
        if key in seen
        else snap.TagStatus(key, snap.UNKNOWN, snap.SOURCE_NONE)
        for key in snap.TAG_KEYS
    )


def _label(account: CostAccount) -> str:
    """How an account is named in the function's log: its alias, else a masked label. Never the account id."""
    return account.alias or f"account-{account.account_id[-4:]}"


class _Requests:
    """Counts the requests one account's readings send to AWS Cost Explorer, a reading that fails included."""

    def __init__(self) -> None:
        self.count = 0

    def one(self) -> None:
        self.count += 1


def _now() -> dt.datetime:
    """The clock of the function: the days a run asks about and the times it stores. A test can set it."""
    return dt.datetime.now(dt.UTC)


class Collector:
    """One run of the collector over fixed settings.

    ``now`` is the clock every time of the run is read from. Without one it
    is the function's clock, ``_now``.
    """

    def __init__(
        self,
        settings: CollectorSettings,
        clients: AwsClients,
        dynamodb: Any,
        now: Callable[[], dt.datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.clients = clients
        self.dynamodb = dynamodb
        self.now = now if now is not None else (lambda: _now())

    def _stamp(self) -> str:
        """Now, in the one form every time of the snapshot is written in: it is compared as text."""
        return self.now().astimezone(dt.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")

    # --- one account --------------------------------------------------------------------

    def _failed(
        self,
        account: CostAccount,
        when: Periods,
        outcome: str,
        code: str | None,
        requests: int = 0,
        found: tuple[snap.BudgetRead, ...] = (),
    ) -> snap.AccountSnapshot:
        """The item of an account that gave no figures: how its read went, and the budgets when they were read."""
        return snap.AccountSnapshot(
            account_id=account.account_id,
            outcome=outcome,
            collected_at=self._stamp(),
            alias=account.alias,
            error_code=code,
            previous_month=when.previous_month,
            month=when.month,
            budgets=found,
            requests=requests,
        )

    def collect_account(
        self, account: CostAccount, when: Periods, time_left: Callable[[], bool] = lambda: True
    ) -> snap.AccountSnapshot:
        """What one account's cost reader gives, as the item that is stored for the account. Never raises."""
        if not time_left():
            return self._failed(account, when, snap.NOT_REACHED, None)
        region = costexplorer.endpoint_region(account.partition, self.settings.home_region)
        try:
            client = self.clients.assumed(account.role_arn, account.external_id, region, "ce")
        except Exception as exc:  # noqa: BLE001 - said as the account's outcome
            code = error_code(exc)
            logger.warning("The cost reader of %s could not be assumed: %s", _label(account), code)
            return self._failed(account, when, snap.ROLE_MISSING if code in ASSUME_REFUSED else snap.ERROR, code)
        # The budgets are another service's to give: they are read whatever AWS Cost Explorer answers.
        found = self._budgets(account, region)
        sent = _Requests()
        asked = {"account_id": account.account_id, "end": when.end, "on_request": sent.one}
        try:
            monthly = costexplorer.grouped(
                client,
                **asked,
                start=when.previous_start,
                granularity=costexplorer.MONTHLY,
                tag_keys=(snap.TAG_AGENT, snap.TAG_TENANT),
            )
            applications = costexplorer.grouped(
                client,
                **asked,
                start=when.previous_start,
                granularity=costexplorer.MONTHLY,
                tag_keys=(snap.TAG_APPLICATION, snap.TAG_COST_CENTRE),
            )
            daily = costexplorer.grouped(
                client,
                **asked,
                start=when.daily_start,
                granularity=costexplorer.DAILY,
                tag_keys=(snap.TAG_AGENT, snap.TAG_TENANT),
            )
            agent_groups = by_pair(monthly, when)
            total = _sum(agent_groups.values())
            unit = monthly.unit or applications.unit or daily.unit
            if not monthly.complete:
                # The groups are not the whole account: its total is asked for, once, without groups.
                whole = costexplorer.totals(client, **asked, start=when.previous_start)
                total = by_pair_total(whole, when)
                unit = unit or whole.unit
        except Exception as exc:  # noqa: BLE001 - said as the account's outcome
            code = error_code(exc)
            logger.warning("The cost of %s could not be read: %s", _label(account), code)
            outcome = snap.ERROR
            if code in COST_EXPLORER_REFUSED:
                outcome = snap.COST_EXPLORER_DENIED
            elif code in DATA_UNAVAILABLE:
                outcome = snap.DATA_UNAVAILABLE
            return self._failed(account, when, outcome, code, sent.count, found)
        if unit not in (None, snap.SUPPORTED_UNIT):
            # Every figure of the portal is in US dollars. Amounts in another currency are not
            # added to them, and are not shown as if they were dollars.
            return self._failed(account, when, snap.ERROR, snap.UNIT_NOT_SUPPORTED, sent.count, found)
        application_groups = by_pair(applications, when)
        series, daily_complete = reduce_daily(daily, when.daily_dates)
        seen = values_seen((snap.TAG_AGENT, snap.TAG_TENANT), agent_groups) | values_seen(
            (snap.TAG_APPLICATION, snap.TAG_COST_CENTRE), application_groups
        )
        estimated = {**applications.estimated, **monthly.estimated}
        return snap.AccountSnapshot(
            account_id=account.account_id,
            outcome=snap.OK,
            collected_at=self._stamp(),
            alias=account.alias,
            unit=unit,
            previous_month=when.previous_month,
            month=when.month,
            previous_estimated=estimated.get(when.previous_start.isoformat(), False),
            month_estimated=estimated.get(when.month_start.isoformat(), True),
            total=total,
            by_agent=reduce_table((snap.TAG_AGENT, snap.TAG_TENANT), agent_groups, total, monthly.complete),
            by_application=reduce_table(
                (snap.TAG_APPLICATION, snap.TAG_COST_CENTRE), application_groups, total, applications.complete
            ),
            daily_dates=when.daily_dates,
            daily=series,
            daily_complete=daily_complete,
            budgets=found,
            values_seen=tuple(key for key in snap.GROUPED_TAG_KEYS if key in seen),
            requests=sent.count,
        )

    def _budgets(self, account: CostAccount, region: str) -> tuple[snap.BudgetRead, ...]:
        """The budget of each cell of the account, by its exact name. A budget that cannot be read says so."""
        wanted = sorted({(cell.environment, cell.tenant_id) for cell in account.cells})
        try:
            client = self.clients.assumed(account.role_arn, account.external_id, region, "budgets")
        except Exception as exc:  # noqa: BLE001 - said on each budget
            code = error_code(exc)
            return tuple(
                snap.BudgetRead(
                    name=snap.budget_name(environment, tenant),
                    tenant_id=tenant,
                    environment=environment,
                    state=snap.BUDGET_ERROR,
                    error_code=code,
                )
                for environment, tenant in wanted
            )
        return tuple(
            budgets.read(client, account.account_id, snap.budget_name(environment, tenant), tenant, environment)
            for environment, tenant in wanted
        )

    # --- the tag status -----------------------------------------------------------------

    def tag_statuses(self, accounts: list[snap.AccountSnapshot]) -> tuple[tuple[snap.TagStatus, ...], str, int]:
        """The status of each tag, how the read of the payer account went, and the requests it took.

        From the payer account when a billing tag reader is configured and
        answers. Otherwise from what the accounts' own readings show
        (``infer_tags``), and the second value says why: ``not_configured``,
        or the error code of the read that failed.
        """
        role = self.settings.billing_reader_role_arn
        if not role:
            return infer_tags(accounts), snap.PAYER_NOT_CONFIGURED, 0
        asked = 0
        try:
            region = costexplorer.endpoint_region(role.split(":", 2)[1], self.settings.home_region)
            client = self.clients.assumed(role, self.settings.billing_reader_external_id, region, "ce")
            asked = 1
            found = costexplorer.tag_statuses(client, snap.TAG_KEYS)
        except Exception as exc:  # noqa: BLE001 - the accounts' own readings are used instead
            code = error_code(exc)
            logger.warning("The cost allocation tag status could not be read from the payer account: %s", code)
            return infer_tags(accounts), code, asked
        tags = tuple(snap.TagStatus(key, found[key][0], snap.SOURCE_PAYER, found[key][1]) for key in snap.TAG_KEYS)
        return tags, snap.PAYER_OK, asked

    # --- the run ------------------------------------------------------------------------

    def run(self, remaining_seconds: Callable[[], float] | None = None) -> snap.RunSnapshot:
        """Read every account, store what was read, and store the run. Raises ``CollectionNotStored``.

        ``remaining_seconds`` is the time the function has left. An account
        that is not begun in time is stored as ``not_reached`` and is read
        by the next run.
        """
        started = self._stamp()
        when = periods(self.now().astimezone(dt.UTC).date())

        def time_left() -> bool:
            return remaining_seconds is None or remaining_seconds() > RESERVE_SECONDS

        def collect(account: CostAccount) -> snap.AccountSnapshot:
            return self.collect_account(account, when, time_left)

        accounts = list(self.settings.accounts)
        read: list[snap.AccountSnapshot] = []
        for account, result in zip(accounts, pmap(collect, accounts, max_workers=ACCOUNT_WORKERS), strict=True):
            if isinstance(result, BaseException):  # collect_account answers; this is a fault of its own
                logger.error("%s was not read: %s", _label(account), error_code(result))
                result = self._failed(account, when, snap.ERROR, error_code(result))
            read.append(result)

        not_stored: list[str] = []
        listed = []
        for index, account in enumerate(read):
            stored, label = True, _label(accounts[index])
            try:
                try:
                    item = snap.account_item(account)
                except snap.SnapshotError:
                    # Nothing is cut to make an item fit: the account says that it could not be
                    # stored, and the run fails.
                    logger.error("The snapshot of %s is too large to store", label)
                    not_stored.append(snap.ITEM_TOO_LARGE)
                    account = read[index] = self._failed(
                        accounts[index], when, snap.ERROR, snap.ITEM_TOO_LARGE, account.requests, account.budgets
                    )
                    item = snap.account_item(account)
                if not snapshot_writer.put(self.dynamodb, self.settings.cost_table, item):
                    logger.warning("A newer snapshot of %s is stored; this one was not written", label)
            except Exception as exc:  # noqa: BLE001 - the other accounts are still stored, then the run fails
                stored = False
                not_stored.append(error_code(exc))
                logger.error("The snapshot of %s could not be stored: %s", label, error_code(exc))
            listed.append(
                snap.RunAccount(
                    account_id=account.account_id,
                    outcome=account.outcome,
                    alias=account.alias,
                    error_code=account.error_code,
                    stored=stored,
                )
            )

        tags, payer, tag_requests = self.tag_statuses(read)
        run = snap.RunSnapshot(
            started_at=started,
            finished_at=self._stamp(),
            interval_hours=self.settings.refresh_hours,
            previous_month=when.previous_month,
            month=when.month,
            tags=tags,
            payer_reader=payer,
            accounts=tuple(listed),
            requests=sum(account.requests for account in read) + tag_requests,
        )
        try:
            if not snapshot_writer.put(self.dynamodb, self.settings.cost_table, snap.run_item(run)):
                logger.warning("A newer run is already stored; this one was not written")
        except Exception as exc:  # noqa: BLE001
            logger.error("The run could not be stored: %s", error_code(exc))
            raise CollectionNotStored(f"the run could not be stored ({error_code(exc)})") from exc
        if not_stored:
            raise CollectionNotStored(f"{len(not_stored)} account snapshot(s) could not be stored ({not_stored[0]})")
        return run


# --- the function's entry point ---------------------------------------------------------

_clients: AwsClients | None = None


def lambda_handler(event: Any, context: Any) -> dict[str, Any]:
    """Entry point of the cost collector function: one run, whatever the event holds.

    The event is not read. The schedule sends one, and so can whoever may
    invoke the function; either way the run is the same, and nothing a
    caller writes into an event chooses an account, a period or a tag.

    A function whose ``PORTAL_ACTION_ROLE`` is not ``cost-collector``, or
    whose configuration is malformed, raises before it asks anything.
    """
    global _clients
    settings = load_collector_settings()
    if _clients is None:
        _clients = AwsClients(home_region=settings.home_region, session_name=SESSION_COST)
    collector = Collector(settings, _clients, _clients.platform("dynamodb", settings.home_region))
    remaining = getattr(context, "get_remaining_time_in_millis", None)
    run = collector.run((lambda: remaining() / 1000) if callable(remaining) else None)
    outcomes: dict[str, int] = {}
    for account in run.accounts:
        outcomes[account.outcome] = outcomes.get(account.outcome, 0) + 1
    summary = {
        "accounts": len(run.accounts),
        "outcomes": outcomes,
        "tag_status": run.payer_reader,
        "requests": run.requests,
    }
    logger.info("Cost collected: %s", summary)
    return summary
