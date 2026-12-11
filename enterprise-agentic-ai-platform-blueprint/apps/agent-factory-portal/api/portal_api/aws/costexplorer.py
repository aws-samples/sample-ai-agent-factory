# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Cost Explorer reads of the cost collector. The read API does not import this module.

Every request to the AWS Cost Explorer API is billed, and each page of an
answer counts as a request (AWS Cost Explorer pricing and FAQ). So these
reads are made by the scheduled collector alone, with the cost reader role
of an account (``ce:GetCostAndUsage``) or with the billing tag reader of the
payer account (``ce:ListCostAllocationTags``), and every function here
counts the requests it made.

What a cost request asks for is fixed here, so that every figure of the
portal has one meaning:

- the metric is ``UnblendedCost``;
- the record types ``Credit``, ``Refund`` and ``Tax`` are left out;
- the linked account is the account itself. In a member account that
  changes nothing: it is given its own cost only. In the management account
  of an organization the same request without it returns the cost of every
  account of the organization (API reference, GetCostAndUsage);
- the groups are tag keys, two at most (the service's limit). A group's key
  comes back as ``<tag key>$<value>``, with nothing after the ``$`` for the
  cost that carries no value of the tag.

A grouped answer carries no total, so the total of an account is the sum of
its groups, or a request of its own without groups (``totals``) when the
groups were not all read.

The API has one endpoint for a partition (``ENDPOINT_REGION``), whatever
Region the portal runs in.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from portal_api.cost.snapshot import ACTIVE, AMOUNT_PATTERN, EXCLUDED_RECORD_TYPES, INACTIVE, METRIC, NOT_SEEN

MONTHLY, DAILY = "MONTHLY", "DAILY"
# The most pages one grouped reading follows. Each page is a billed request.
MAX_PAGES = 5
# The Region the client is made for: AWS Cost Explorer and AWS Budgets have one endpoint for a partition.
ENDPOINT_REGION = {"aws": "us-east-1", "aws-cn": "cn-northwest-1"}
USER_DEFINED = "UserDefined"

# The one form of an amount the snapshot holds: an answer with any other is used for nothing.
_AMOUNT = re.compile(AMOUNT_PATTERN, re.ASCII)
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", re.ASCII)
_INSTANT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(Z|[+-][0-9]{2}:[0-9]{2})", re.ASCII)


class MalformedAnswer(Exception):
    """An answer of the service is not of the form its API reference gives. Nothing of it is used.

    ``response`` carries a code in the shape of an AWS error, so that
    ``error_code`` names it.
    """

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.response = {"Error": {"Code": "MalformedAnswer"}}


def endpoint_region(partition: str, fallback: str) -> str:
    """The Region to make the client for. An unknown partition uses the portal's own Region."""
    return ENDPOINT_REGION.get(partition, fallback)


def cost_filter(account_id: str) -> dict[str, Any]:
    """The filter of every cost request: this account's own cost, without credits, refunds and tax."""
    return {
        "And": [
            {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account_id]}},
            {"Not": {"Dimensions": {"Key": "RECORD_TYPE", "Values": list(EXCLUDED_RECORD_TYPES)}}},
        ]
    }


@dataclass
class Reading:
    """One grouped reading: for each period (by its first day) the amount of each group of tag values."""

    amounts: dict[str, dict[tuple[str, ...], Decimal]] = field(default_factory=dict)
    estimated: dict[str, bool] = field(default_factory=dict)
    unit: str | None = None
    requests: int = 0
    # False when the reading stopped at its page limit: more groups exist than were read.
    complete: bool = True


def _amount(metrics: Any) -> tuple[Decimal, str | None]:
    """The amount and the unit of one metric value. Raises ``MalformedAnswer`` on anything else."""
    value = (metrics or {}).get(METRIC) if isinstance(metrics, dict) else None
    text = value.get("Amount") if isinstance(value, dict) else None
    if not isinstance(text, str) or not _AMOUNT.fullmatch(text):
        raise MalformedAnswer("an amount is not a plain decimal number")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:  # cannot happen for what the pattern accepts
        raise MalformedAnswer("an amount is not a plain decimal number") from exc
    unit = value.get("Unit")
    return amount, unit if isinstance(unit, str) and unit else None


def _period(result: Any) -> str:
    start = ((result.get("TimePeriod") or {}).get("Start")) if isinstance(result, dict) else None
    if not isinstance(start, str) or not _DAY.fullmatch(start[:10]):
        raise MalformedAnswer("a result names no period")
    return start[:10]


def _value(text: Any, tag_key: str) -> str:
    """The tag value of one group key, ``<tag key>$<value>``. Raises ``MalformedAnswer`` on any other form."""
    prefix = f"{tag_key}$"
    if not isinstance(text, str) or not text.startswith(prefix):
        raise MalformedAnswer("a group key is not of the form <tag key>$<value>")
    return text[len(prefix) :]


def _unit(reading: Reading, unit: str | None) -> None:
    if unit is None:
        return
    if reading.unit is not None and reading.unit != unit:
        raise MalformedAnswer("one answer holds amounts in two units")
    reading.unit = unit


def _request(account_id: str, start: dt.date, end: dt.date, granularity: str) -> dict[str, Any]:
    return {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": granularity,
        "Metrics": [METRIC],
        "Filter": cost_filter(account_id),
    }


def grouped(
    client: Any,
    *,
    account_id: str,
    start: dt.date,
    end: dt.date,
    granularity: str,
    tag_keys: tuple[str, ...],
    max_pages: int = MAX_PAGES,
    on_request: Callable[[], None] | None = None,
) -> Reading:
    """The account's cost from ``start`` to the day before ``end``, grouped by one or two tag keys.

    At most ``max_pages`` requests. When the service still names a next page
    after that, the reading is returned as far as it went, with ``complete``
    false: a caller must not take the sum of its groups for the total.

    ``on_request`` is called before each request is sent, so that a caller
    can count the requests of a reading that fails part of the way.
    """
    request = {
        **_request(account_id, start, end, granularity),
        "GroupBy": [{"Type": "TAG", "Key": k} for k in tag_keys],
    }
    reading = Reading()
    token: str | None = None
    while True:
        if on_request is not None:
            on_request()
        response = client.get_cost_and_usage(**request, **({"NextPageToken": token} if token else {}))
        reading.requests += 1
        for result in response.get("ResultsByTime") or []:
            period = _period(result)
            groups = reading.amounts.setdefault(period, {})
            reading.estimated[period] = reading.estimated.get(period, False) or result.get("Estimated") is True
            for group in result.get("Groups") or []:
                keys = group.get("Keys") if isinstance(group, dict) else None
                if not isinstance(keys, list) or len(keys) != len(tag_keys):
                    raise MalformedAnswer("a group does not carry one key for each tag it was grouped by")
                values = tuple(_value(text, tag_key) for text, tag_key in zip(keys, tag_keys, strict=True))
                amount, unit = _amount(group.get("Metrics"))
                _unit(reading, unit)
                groups[values] = groups.get(values, Decimal(0)) + amount
        token = response.get("NextPageToken") or None
        if token is None:
            return reading
        if reading.requests >= max_pages:
            reading.complete = False
            return reading


def totals(
    client: Any,
    *,
    account_id: str,
    start: dt.date,
    end: dt.date,
    granularity: str = MONTHLY,
    on_request: Callable[[], None] | None = None,
) -> Reading:
    """The account's total for each period, with no grouping. One request.

    The total of a period is under the empty group, ``()``. Asked only when
    a grouped reading was cut, so that what it did not read can be stated.
    """
    if on_request is not None:
        on_request()
    response = client.get_cost_and_usage(**_request(account_id, start, end, granularity))
    reading = Reading(requests=1)
    for result in response.get("ResultsByTime") or []:
        period = _period(result)
        reading.estimated[period] = result.get("Estimated") is True
        total = result.get("Total") if isinstance(result, dict) else None
        if total:
            amount, unit = _amount(total)
            _unit(reading, unit)
        else:
            amount = Decimal(0)  # a period with no cost carries no total
        reading.amounts[period] = {(): amount}
    return reading


def tag_statuses(client: Any, keys: tuple[str, ...]) -> dict[str, tuple[str, str | None]]:
    """For each key: whether it is an active cost allocation tag, and when that last changed. One request.

    Asked of the payer account, which is the only one that can answer. A key
    the payer account does not list has never been seen on a resource there
    (``not_seen``). The time is the service's ``LastUpdatedDate``: "the last
    date that the tag was either activated or deactivated".
    """
    response = client.list_cost_allocation_tags(TagKeys=list(keys), Type=USER_DEFINED)
    found: dict[str, tuple[str, str | None]] = {}
    for tag in response.get("CostAllocationTags") or []:
        if not isinstance(tag, dict) or tag.get("TagKey") not in keys or tag.get("Type") != USER_DEFINED:
            continue
        status = {"Active": ACTIVE, "Inactive": INACTIVE}.get(str(tag.get("Status")))
        if status is None:
            raise MalformedAnswer("a cost allocation tag is neither Active nor Inactive")
        changed = tag.get("LastUpdatedDate")
        found[tag["TagKey"]] = (status, changed if isinstance(changed, str) and _INSTANT.fullmatch(changed) else None)
    return {key: found.get(key, (NOT_SEEN, None)) for key in keys}
