# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Budgets reads of the cost collector. The read API does not import this module.

One operation, ``DescribeBudget``, for one budget by its exact name, with
the cost reader role of the budget's account (``budgets:ViewBudget``, which
that role holds on the budgets named ``agenticai-*`` and no others). The
list of an account's budgets is never asked for. Nothing here creates or
changes a budget: budgets are made by the cells' pipelines.

The budget of a cell is the one the blueprint's Workload stack creates when
it is given a notification address: ``agenticai-<environment>-<tenant id>``,
a monthly cost budget filtered on the ``application-id`` tag
(``packages/cost-allocation``). A cell without one answers ``not_found``,
which is a state and not a failure.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from portal_api.aws.session import error_code
from portal_api.cost.snapshot import (
    AMOUNT_PATTERN,
    BUDGET_ERROR,
    BUDGET_NOT_FOUND,
    BUDGET_NOT_PERMITTED,
    BUDGET_OK,
    BudgetRead,
)

COST_BUDGET = "COST"
NOT_FOUND = frozenset({"NotFoundException"})
NOT_PERMITTED = frozenset({"AccessDeniedException", "AccessDenied"})
# Said in place of an error code for a budget that was read and is not one this view can show.
NOT_A_COST_BUDGET = "NotACostBudget"
MALFORMED = "MalformedAnswer"
# How a budget names a user-defined tag in its filter: ``user:<key>$<value>``.
USER_TAG_PREFIX = "user:"

# The one form of an amount the snapshot holds: a spend of any other form is not one.
_AMOUNT = re.compile(AMOUNT_PATTERN, re.ASCII)


def describe(client: Any, account_id: str, name: str) -> dict[str, Any]:
    """The budget of this name in the account, as the service describes it. Raises as the service does."""
    response = client.describe_budget(AccountId=account_id, BudgetName=name, ShowFilterExpression=True)
    budget = response.get("Budget")
    return budget if isinstance(budget, dict) else {}


def _spend(value: Any) -> tuple[Decimal | None, str | None]:
    """The amount and the unit of one spend of a budget, or nothing when it holds none."""
    text = value.get("Amount") if isinstance(value, dict) else None
    if not isinstance(text, str) or not _AMOUNT.fullmatch(text):
        return None, None
    try:
        amount = Decimal(text)
    except InvalidOperation:  # cannot happen for what the pattern accepts
        return None, None
    unit = value.get("Unit")
    return amount, unit if isinstance(unit, str) and unit else None


def _tag_key(text: Any) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    key = text.split("$", 1)[0]
    return key.removeprefix(USER_TAG_PREFIX) or None


def _expression_keys(expression: Any, depth: int = 0) -> set[str]:
    """The tag keys a filter expression names, at any depth of And, Or and Not."""
    if not isinstance(expression, dict) or depth > 8:
        return set()
    keys: set[str] = set()
    tags = expression.get("Tags")
    key = _tag_key(tags.get("Key")) if isinstance(tags, dict) else None
    if key:
        keys.add(key)
    for name in ("And", "Or"):
        for inner in expression.get(name) or []:
            keys |= _expression_keys(inner, depth + 1)
    keys |= _expression_keys(expression.get("Not"), depth + 1)
    return keys


def filter_tag_keys(budget: dict[str, Any]) -> tuple[str, ...]:
    """The tag keys a budget filters on, without the ``user:`` prefix, sorted. Empty when it filters on none.

    A budget holds its filter in one of two forms: ``CostFilters``, where a
    tag is ``TagKeyValue: ["user:<key>$<value>"]`` (the form the blueprint's
    budget is created with), or ``FilterExpression``.
    """
    keys = _expression_keys(budget.get("FilterExpression"))
    filters = budget.get("CostFilters")
    for value in (filters.get("TagKeyValue") or []) if isinstance(filters, dict) else []:
        key = _tag_key(value)
        if key:
            keys.add(key)
    return tuple(sorted(keys))


def read(client: Any, account_id: str, name: str, tenant_id: str, environment: str) -> BudgetRead:
    """One budget as the snapshot holds it. Never raises: what went wrong is its state.

    ``not_found``: the account has no budget of this name. ``not_permitted``:
    the role may not read it. ``error``: anything else, with the error code,
    or a budget that is not a cost budget with a limit. A budget that states
    no actual spend yet is ``ok`` with none.
    """
    found = {"name": name, "tenant_id": tenant_id, "environment": environment}
    try:
        budget = describe(client, account_id, name)
    except Exception as exc:  # noqa: BLE001 - said as the budget's state
        code = error_code(exc)
        if code in NOT_FOUND:
            return BudgetRead(**found, state=BUDGET_NOT_FOUND)
        if code in NOT_PERMITTED:
            return BudgetRead(**found, state=BUDGET_NOT_PERMITTED, error_code=code)
        return BudgetRead(**found, state=BUDGET_ERROR, error_code=code)
    if budget.get("BudgetType") != COST_BUDGET:
        return BudgetRead(**found, state=BUDGET_ERROR, error_code=NOT_A_COST_BUDGET)
    limit, unit = _spend(budget.get("BudgetLimit"))
    spend = budget.get("CalculatedSpend") if isinstance(budget.get("CalculatedSpend"), dict) else {}
    actual, _ = _spend(spend.get("ActualSpend"))
    forecast, _ = _spend(spend.get("ForecastedSpend"))
    if limit is None:
        return BudgetRead(**found, state=BUDGET_ERROR, error_code=MALFORMED)
    time_unit = budget.get("TimeUnit")
    return BudgetRead(
        **found,
        state=BUDGET_OK,
        limit=limit,
        actual=actual,
        forecast=forecast,
        unit=unit,
        time_unit=time_unit if isinstance(time_unit, str) and time_unit else None,
        filter_tag_keys=filter_tag_keys(budget),
    )
