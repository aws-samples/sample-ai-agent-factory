# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Stand-ins for what the cost collector asks: AWS Cost Explorer, AWS Budgets and the roles it assumes.

Nothing here touches the network. Each fake checks every request against
the pinned SDK's model of its operation before it answers, so a request the
SDK would refuse fails the test that made it.

``FakeCostExplorer`` answers ``GetCostAndUsage`` from a list of billed
lines, as the API reference and the measurements of the design describe the
service:

- a filter is applied line by line (``And``, ``Or``, ``Not`` and the
  dimensions ``LINKED_ACCOUNT`` and ``RECORD_TYPE``);
- a group's key is ``<tag key>$<value>``; the cost that carries no value of
  a tag is under ``<tag key>$``; a tag that is not an active cost
  allocation tag returns that one group and no other, and cost from before
  a tag was activated carries no value of it;
- a grouped answer carries no total, and an answer without groups does;
- an answer comes a page at a time (``NextPageToken``), and every request
  is counted, because every request is billed;
- in the management account of an organization the lines of every account
  are there, unless the request filters on the linked account.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import boto3
from botocore.validate import validate_parameters

from tests.fakes import FakeDynamo, client_error

_MODELS: dict[str, Any] = {}


def model_of(service: str) -> Any:
    """The pinned SDK's model of one service. Made without a request: no credentials, no network."""
    if service not in _MODELS:
        client = boto3.client(service, region_name="us-east-1", aws_access_key_id="x", aws_secret_access_key="x")
        _MODELS[service] = client.meta.service_model
    return _MODELS[service]


def checked(service: str, operation: str, arguments: dict[str, Any]) -> None:
    """Refuse a request the pinned SDK would refuse."""
    validate_parameters(arguments, model_of(service).operation_model(operation).input_shape)


@dataclass(frozen=True)
class Line:
    """One billed line: a day, an amount, the tags of the resource, and what kind of record it is."""

    day: dt.date
    amount: Decimal
    tags: dict[str, str] = field(default_factory=dict)
    record_type: str = "Usage"
    account: str | None = None  # None: the account the fake stands for


def line(day: str, amount: str, record_type: str = "Usage", account: str | None = None, **tags: str) -> Line:
    """A billed line. Tags are given with underscores: ``agent_id="alpha"`` is the tag ``agent-id``."""
    return Line(
        day=dt.date.fromisoformat(day),
        amount=Decimal(amount),
        tags={key.replace("_", "-"): value for key, value in tags.items()},
        record_type=record_type,
        account=account,
    )


def _first_of_next_month(day: dt.date) -> dt.date:
    return (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1)


class FakeCostExplorer:
    """AWS Cost Explorer as the cost reader of one account is answered.

    ``lines``: what was billed. ``page_size``: how many groups one page
    holds; ``None`` gives every answer in one page. ``active_since``: for
    each tag key that is an active cost allocation tag, the day it became
    one; ``None`` means every key is active and always was. ``organization``:
    the account is the management account, so lines of other accounts are
    returned to a request that does not filter on the linked account.
    ``fail``: the number of a request (1 is the first), or ``"all"``, to the
    exception that request raises. ``answers``: a request number to a
    response that is returned as it is, for an answer the service should
    never give. Every request is recorded as it was sent.
    """

    def __init__(self, account_id: str, lines: Iterable[Line] = (), page_size: int | None = None) -> None:
        self.account_id = account_id
        self.lines: list[Line] = list(lines)
        self.page_size = page_size
        self.active_since: dict[str, dt.date] | None = None
        self.organization = False
        self.unit = "USD"
        # A period that ends after this day is an estimate. None: every period is.
        self.final_until: dt.date | None = None
        self.fail: dict[Any, Exception] = {}
        self.answers: dict[int, dict[str, Any]] = {}
        self.requests: list[dict[str, Any]] = []

    # --- what the service does with one request --------------------------------------------------------

    def _matches(self, entry: Line, expression: dict[str, Any]) -> bool:
        if "And" in expression:
            return all(self._matches(entry, inner) for inner in expression["And"])
        if "Or" in expression:
            return any(self._matches(entry, inner) for inner in expression["Or"])
        if "Not" in expression:
            return not self._matches(entry, expression["Not"])
        dimension = expression["Dimensions"]
        actual = {
            "LINKED_ACCOUNT": entry.account or self.account_id,
            "RECORD_TYPE": entry.record_type,
        }[dimension["Key"]]
        return actual in dimension["Values"]

    def _value(self, entry: Line, key: str) -> str:
        """The value of one tag as billing knows it: none for a tag that was not active when the line was billed."""
        if self.active_since is not None and (key not in self.active_since or entry.day < self.active_since[key]):
            return ""
        return entry.tags.get(key, "")

    def _periods(self, start: dt.date, end: dt.date, granularity: str) -> list[tuple[dt.date, dt.date]]:
        periods = []
        while start < end:
            following = start + dt.timedelta(days=1) if granularity == "DAILY" else _first_of_next_month(start)
            periods.append((start, min(following, end)))
            start = following
        return periods

    def get_cost_and_usage(self, **kwargs: Any) -> dict[str, Any]:
        checked("ce", "GetCostAndUsage", kwargs)
        self.requests.append(kwargs)
        number = len(self.requests)
        for key in (number, "all"):
            if key in self.fail:
                raise self.fail[key]
        if number in self.answers:
            return self.answers[number]
        assert kwargs["Metrics"] == ["UnblendedCost"]
        start = dt.date.fromisoformat(kwargs["TimePeriod"]["Start"])
        end = dt.date.fromisoformat(kwargs["TimePeriod"]["End"])
        expression = kwargs.get("Filter")
        own = [e for e in self.lines if self.organization or e.account in (None, self.account_id)]
        billed = [e for e in own if expression is None or self._matches(e, expression)]
        tag_keys = [group["Key"] for group in kwargs.get("GroupBy") or []]
        assert all(group["Type"] == "TAG" for group in kwargs.get("GroupBy") or [])
        periods = self._periods(start, end, kwargs["Granularity"])
        results = []
        flat: list[tuple[int, tuple[str, ...], Decimal]] = []
        for index, (first, after) in enumerate(periods):
            inside = [e for e in billed if first <= e.day < after]
            result: dict[str, Any] = {
                "TimePeriod": {"Start": first.isoformat(), "End": after.isoformat()},
                "Total": {},
                "Groups": [],
                "Estimated": self.final_until is None or after > self.final_until,
            }
            if tag_keys:
                groups: dict[tuple[str, ...], Decimal] = {}
                for entry in inside:
                    values = tuple(self._value(entry, key) for key in tag_keys)
                    groups[values] = groups.get(values, Decimal(0)) + entry.amount
                flat += [(index, values, amount) for values, amount in sorted(groups.items())]
            elif inside:
                result["Total"] = {"UnblendedCost": self._metric(sum((e.amount for e in inside), Decimal(0)))}
            results.append(result)
        offset = int(kwargs.get("NextPageToken") or 0)
        size = self.page_size or max(len(flat), 1)
        for index, values, amount in flat[offset : offset + size]:
            results[index]["Groups"].append(
                {
                    "Keys": [f"{key}${value}" for key, value in zip(tag_keys, values, strict=True)],
                    "Metrics": {"UnblendedCost": self._metric(amount)},
                }
            )
        response: dict[str, Any] = {
            "GroupDefinitions": [{"Type": "TAG", "Key": key} for key in tag_keys],
            "ResultsByTime": results,
            "DimensionValueAttributes": [],
        }
        if offset + size < len(flat):
            response["NextPageToken"] = str(offset + size)
        return response

    def _metric(self, amount: Decimal) -> dict[str, str]:
        return {"Amount": format(amount, "f"), "Unit": self.unit}

    def list_cost_allocation_tags(self, **kwargs: Any) -> dict[str, Any]:
        """As a member account is answered (measured): the list is the payer account's to give."""
        checked("ce", "ListCostAllocationTags", kwargs)
        raise client_error("AccessDeniedException", "ListCostAllocationTags")

    # --- what a test asks of the fake ----------------------------------------------------------------

    def total(self, start: str, end: str, filtered: bool = True) -> Decimal:
        """What a direct ``GetCostAndUsage`` without groups totals for a period, with the collector's filter or none."""
        first, after = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        return sum(
            (
                e.amount
                for e in self.lines
                if first <= e.day < after
                and (
                    not filtered
                    or (e.account in (None, self.account_id) and e.record_type not in ("Credit", "Refund", "Tax"))
                )
            ),
            Decimal(0),
        )


class FakePayer:
    """AWS Cost Explorer as the billing tag reader of the payer account is answered: the cost allocation tags.

    ``tags``: a tag key to its status (``Active`` or ``Inactive``) and the
    time the service gives as ``LastUpdatedDate``, or ``None`` when it gives
    none. A key that is not there has never been seen by the payer account.
    The role holds one action, so every other operation is refused.
    """

    def __init__(self, tags: dict[str, tuple[str, str | None]] | None = None) -> None:
        self.tags = dict(tags or {})
        self.fail: Exception | None = None
        self.requests: list[dict[str, Any]] = []

    def list_cost_allocation_tags(self, **kwargs: Any) -> dict[str, Any]:
        checked("ce", "ListCostAllocationTags", kwargs)
        self.requests.append(kwargs)
        if self.fail is not None:
            raise self.fail
        found = []
        for key, (status, changed) in self.tags.items():
            if "TagKeys" in kwargs and key not in kwargs["TagKeys"]:
                continue
            if kwargs.get("Status") not in (None, status) or kwargs.get("Type") not in (None, "UserDefined"):
                continue
            tag = {"TagKey": key, "Type": "UserDefined", "Status": status}
            if changed is not None:
                tag["LastUpdatedDate"] = changed
            found.append(tag)
        return {"CostAllocationTags": found}

    def get_cost_and_usage(self, **kwargs: Any) -> dict[str, Any]:
        raise client_error("AccessDeniedException", "GetCostAndUsage")


def budget(
    name: str,
    limit: str = "100",
    actual: str | None = "40.5",
    forecast: str | None = "81",
    tag: str | None = "application-id",
    value: str = "ws1",
    form: str = "CostFilters",
    kind: str = "COST",
    unit: str = "USD",
) -> dict[str, Any]:
    """A budget as ``DescribeBudget`` returns it, cut to what the collector reads.

    ``form`` is where the tag filter stands: ``CostFilters`` (the form the
    blueprint's budget is created with) or ``FilterExpression``.
    """
    spend: dict[str, Any] = {}
    if actual is not None:
        spend["ActualSpend"] = {"Amount": actual, "Unit": unit}
    if forecast is not None:
        spend["ForecastedSpend"] = {"Amount": forecast, "Unit": unit}
    found: dict[str, Any] = {
        "BudgetName": name,
        "BudgetType": kind,
        "TimeUnit": "MONTHLY",
        "BudgetLimit": {"Amount": limit, "Unit": unit},
        "CalculatedSpend": spend,
    }
    if tag is not None and form == "CostFilters":
        found["CostFilters"] = {"TagKeyValue": [f"user:{tag}${value}"]}
    elif tag is not None:
        found["FilterExpression"] = {
            "And": [
                {"Tags": {"Key": tag, "Values": [value], "MatchOptions": ["EQUALS"]}},
                {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": ["Credit"]}}},
            ]
        }
    return found


class FakeBudgets:
    """AWS Budgets as the cost reader of one account is answered.

    ``budgets``: a budget name to what ``DescribeBudget`` returns for it. A
    name that is not there answers as the service does for a budget that
    does not exist. The cost reader may read the budgets named
    ``agenticai-*`` and no others, so any other name is refused, and there
    is no operation that lists budgets: a collector that asked for the list
    would fail here. ``fail``: a budget name, or ``"all"``, to the exception
    the read raises.
    """

    def __init__(self, account_id: str, budgets: dict[str, dict[str, Any]] | None = None) -> None:
        self.account_id = account_id
        self.budgets = dict(budgets or {})
        self.fail: dict[str, Exception] = {}
        self.requests: list[dict[str, Any]] = []

    def describe_budget(self, **kwargs: Any) -> dict[str, Any]:
        checked("budgets", "DescribeBudget", kwargs)
        self.requests.append(kwargs)
        name = kwargs["BudgetName"]
        for key in (name, "all"):
            if key in self.fail:
                raise self.fail[key]
        if kwargs["AccountId"] != self.account_id or not name.startswith("agenticai-"):
            raise client_error("AccessDeniedException", "DescribeBudget")
        if name not in self.budgets:
            raise client_error("NotFoundException", "DescribeBudget")
        return {"Budget": self.budgets[name]}


class FakeAssumed:
    """Stands in for the collector's ``AwsClients``: the roles it can assume, and what each role's clients are.

    A role is assumed only with the external id it was granted with; any
    other attempt is refused as the security token service refuses it. With
    its own role the collector gets the snapshot table and nothing else: a
    request for any other client of the platform account fails the test.
    """

    def __init__(self, dynamodb: Any) -> None:
        self.dynamodb = dynamodb
        self.roles: dict[str, tuple[str | None, dict[str, Any]]] = {}
        self.calls: list[tuple[str, str | None, str, str]] = []  # role, external id, Region, service
        self.platform_calls: list[tuple[str, str]] = []

    def grant(self, role_arn: str, external_id: str | None, **clients: Any) -> None:
        self.roles[role_arn] = (external_id, clients)

    def platform(self, service: str, region: str) -> Any:
        self.platform_calls.append((service, region))
        assert service == "dynamodb", f"the collector asked for {service} with its own role"
        return self.dynamodb

    def assumed(
        self, role_arn: str, external_id: str | None, region: str, service: str, session_policy: str | None = None
    ) -> Any:
        self.calls.append((role_arn, external_id, region, service))
        held = self.roles.get(role_arn)
        if held is None or held[0] != external_id:
            raise client_error("AccessDenied", "AssumeRole")
        assert service in held[1], f"the collector asked for {service} with {role_arn}"
        return held[1][service]


class RecordingDynamo(FakeDynamo):
    """The fake table, which also records the table name of every write and read."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[tuple[str, str]] = []  # (operation, table name)

    def put_item(self, TableName: str, Item: dict, ConditionExpression: str, **expression: Any) -> dict[str, Any]:  # noqa: N803
        self.tables.append(("put_item", TableName))
        return super().put_item(TableName, Item, ConditionExpression, **expression)

    def get_paginator(self, operation: str) -> Any:
        pages = super().get_paginator(operation)
        table = self

        class Recorded:
            def paginate(self, **kwargs: Any) -> Any:
                table.tables.append(("query", kwargs["TableName"]))
                return pages.paginate(**kwargs)

        return Recorded()
