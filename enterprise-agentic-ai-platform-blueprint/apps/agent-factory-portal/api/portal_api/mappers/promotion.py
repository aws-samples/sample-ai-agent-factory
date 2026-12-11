# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The pre-promotion check of a Tool Gateway whose policy engine only logs. Pure rules, no AWS call.

Before a policy engine is switched from ``LOG_ONLY`` to ``ENFORCE``, the
check says what the engine decided while it only logged: how many requests
it would have allowed and denied, tool by tool. It reads the engine's
decision metrics (``portal_api.aws.cloudwatch.policy_decision_metrics``) and
nothing else.

What the check cannot say. The metrics name no caller, so a denial that a
test made on purpose cannot be told from a caller that would break, and
``clean`` covers only the requests that were made in the window. The check
states counts; a person decides.

The verdict, in this order:

1. ``not_applicable`` unless the gateway's mode is ``log_only``.
2. ``not_readable`` when the decisions could not be read, not in a way
   that lets them be counted for this gateway, or not completely. A warning
   says why.
3. ``no_traffic`` when the window holds no decision of the operation
   ``AuthorizeAction``, which decides a single action. The other operation,
   ``PartiallyAuthorizeActions``, decides several tools in one request: its
   decisions are counted and shown, and alone they do not make a window
   that says something about calls.
4. ``would_deny`` when any decision of the window was a denial, of either
   operation: a ``DenyDecisions`` or a ``NoDeterminingPolicies`` count.
5. ``clean`` otherwise.

``clean`` and ``no_traffic`` both say that something was not seen, and both
carry the same caveat (``LISTED_LATE``): a tool and operation that was
decided on for the first time in the last 15 minutes may not be among the
metrics the read finds, with whatever was decided, a denial included.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json

from portal_api.aws.cloudwatch import (
    ALLOW_DECISIONS,
    DECISION_DIMENSIONS,
    DENY_DECISIONS,
    MAX_DECISION_SERIES,
    MISMATCH_ERRORS,
    NO_DETERMINING_POLICIES,
    PolicyDecisions,
)
from portal_api.mappers.common import arn_resource_id, iso
from portal_api.mappers.mcp import NOT_READ, READER_NONE, GatewayEntry
from portal_api.models.portal import PromotionCheck, PromotionSources, PromotionToolRow, PromotionTotals

CLEAN, WOULD_DENY, NO_TRAFFIC = "clean", "would_deny", "no_traffic"
NOT_APPLICABLE, NOT_READABLE = "not_applicable", "not_readable"
LOG_ONLY = "log_only"
# The window, in days. ``ListMetrics`` finds no metric that reported nothing in the past two weeks.
MIN_DAYS, MAX_DAYS, DEFAULT_DAYS = 1, 14, 7
# The operation that decides a single action. The other, PartiallyAuthorizeActions, decides
# several tools in one request.
AUTHORIZE_ACTION = "AuthorizeAction"
# The metrics a verdict rests on, and the field of a row each of them is counted in.
_FIELDS = {ALLOW_DECISIONS: "allow", DENY_DECISIONS: "deny", NO_DETERMINING_POLICIES: "no_determining_policy"}
ACCESS_DENIED = frozenset({"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"})

REFERENCE = (
    "This Tool Gateway is not in a tenant you hold. Its decision counts cover every caller of the gateway, "
    "so they are not shown to you."
)
ENGINE_OUTSIDE_CELL = "The policy engine is outside this gateway's cell, so its decision metrics are not read."
REDEPLOY_READER = (
    "The reader role of this gateway's cell needs cloudwatch:ListMetrics and cloudwatch:GetMetricData. A reader "
    "that was deployed before this check existed lacks the first: redeploy the fleet reader stage of the cell."
)
NOT_ATTRIBUTABLE = (
    "{metric} is published for this policy engine with the dimensions {found}, and by no series with exactly "
    "{wanted}. Its counts cannot be told apart by gateway, mode and tool"
)
NOT_ALL_LISTED = (
    f"More than {MAX_DECISION_SERIES} series of {{metric}} are published for this policy engine "
    "and not all of them were read"
)
NOT_COMPLETE = "Amazon CloudWatch did not return all the data of {metric} for the window"
LISTED_LATE = (
    "A tool that was decided on for the first time in the last 15 minutes may not be in the metrics yet: its "
    "decisions, a denial included, are then not counted here."
)
PARTIAL_ONLY = (
    "Denials were counted only where several tools are decided in one request (PartiallyAuthorizeActions). "
    "No decision on a single action (AuthorizeAction) was counted."
)


def window(now: dt.datetime, days: int) -> tuple[dt.datetime, dt.datetime]:
    """The ``days`` days that end at the next whole hour after ``now``, in UTC.

    Whole hours, because the decisions are summed by the hour. The running
    hour is inside the window.
    """
    now = now.astimezone(dt.UTC)
    end = now.replace(minute=0, second=0, microsecond=0)
    if end < now:
        end += dt.timedelta(hours=1)
    return end - dt.timedelta(days=days), end


def _of(gateway: GatewayEntry) -> dict[str, str | None]:
    """The gateway, its mode, and its policy engine: never the engine of a gateway the caller does not hold."""
    return {
        "gateway_id": gateway.server.id,
        "engine_id": None if gateway.reference else arn_resource_id(gateway.policy_engine_arn),
        "mode": gateway.enforcement_mode,
    }


def _window(start: dt.datetime, end: dt.datetime, days: int) -> dict[str, str | int]:
    return {"from": iso(start) or "", "to": iso(end) or "", "days": days}


def not_applicable(gateway: GatewayEntry) -> PromotionCheck:
    """The answer for a gateway whose engine does not only log. Nothing was read for it.

    A gateway that no reader read has no known mode: the check does not
    apply as far as the portal can tell, and the answer says why the mode is
    not known.
    """
    warnings = [] if gateway.read else [gateway.server.detail or NOT_READ[READER_NONE]]
    return PromotionCheck(**_of(gateway), verdict=NOT_APPLICABLE, warnings=warnings)


def not_shown(gateway: GatewayEntry) -> PromotionCheck:
    """The answer for a gateway of a tenant the caller does not hold whose engine only logs. Nothing was read."""
    return PromotionCheck(**_of(gateway), verdict=NOT_READABLE, warnings=[REFERENCE])


def not_readable(
    gateway: GatewayEntry, start: dt.datetime, end: dt.datetime, days: int, warnings: list[str]
) -> PromotionCheck:
    """The answer when the decisions of the window could not be read. ``warnings`` says why."""
    return PromotionCheck(
        **_of(gateway),
        window=_window(start, end, days),
        verdict=NOT_READABLE,
        sources=PromotionSources(metrics="not_readable"),
        warnings=warnings,
    )


def refused(code: str) -> list[str]:
    """What to say when a read of the decision metrics failed with this error code."""
    reasons = [f"The decision metrics could not be read ({code})."]
    if code in ACCESS_DENIED:
        reasons.append(REDEPLOY_READER)
    return reasons


def _counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _unreadable(metric: str, decisions: PolicyDecisions) -> str | None:
    """Why the counts of one metric are not known, or ``None`` when they are."""
    if metric in decisions.truncated:
        return NOT_ALL_LISTED.format(metric=metric)
    if metric in decisions.unread:
        return NOT_ATTRIBUTABLE.format(
            metric=metric, found=", ".join(decisions.unread[metric]), wanted=", ".join(sorted(DECISION_DIMENSIONS))
        )
    if metric in decisions.incomplete:
        return NOT_COMPLETE.format(metric=metric)
    return None


def check(
    gateway: GatewayEntry, start: dt.datetime, end: dt.datetime, days: int, decisions: PolicyDecisions
) -> PromotionCheck:
    """The check of a gateway whose engine only logs, from the decisions that were read for the window.

    A decision metric whose counts are not known for this gateway (it is
    published in a way the read cannot attribute, not all of its series
    were listed, or the data of one of them did not come back whole) gives
    ``not_readable``: a count that was not read is never taken for zero.
    The same for ``MismatchErrors`` only leaves that one total null, with a
    warning.

    A tool name that the gateway's targets do not list is counted like any
    other, with ``listed: false``. ``tools_not_exercised`` holds the listed
    tools with no decision of either operation in the window.
    """
    blocked = [why for metric in _FIELDS if (why := _unreadable(metric, decisions)) is not None]
    if blocked:
        return not_readable(gateway, start, end, days, [f"{why}, so the check has no result." for why in blocked])
    listed = list(dict.fromkeys(gateway.listed_tool_names()))
    known = set(listed)
    rows: dict[tuple[str, str], PromotionToolRow] = {}
    mismatched = 0
    for count in decisions.counts:
        if count.metric == MISMATCH_ERRORS:
            mismatched += count.count
        elif count.metric in _FIELDS and count.count > 0:
            # A series that counted nothing in the window makes no row: its tool was not decided on.
            row = rows.setdefault(
                (count.tool_name, count.operation),
                PromotionToolRow(tool_name=count.tool_name, operation=count.operation, listed=count.tool_name in known),
            )
            field = _FIELDS[count.metric]
            setattr(row, field, getattr(row, field) + count.count)
    tools = [rows[key] for key in sorted(rows)]
    decided = {row.tool_name for row in tools}
    totals = PromotionTotals(
        allow=sum(row.allow for row in tools),
        deny=sum(row.deny for row in tools),
        no_determining_policy=sum(row.no_determining_policy for row in tools),
        mismatch_errors=mismatched,
    )
    calls = sum(row.allow + row.deny + row.no_determining_policy for row in tools if row.operation == AUTHORIZE_ACTION)
    denials = totals.deny + totals.no_determining_policy
    verdict = NO_TRAFFIC if calls == 0 else WOULD_DENY if denials > 0 else CLEAN

    warnings: list[str] = []
    mismatch_unknown = _unreadable(MISMATCH_ERRORS, decisions)
    if mismatch_unknown is not None:
        totals.mismatch_errors = None
        warnings.append(
            f"{mismatch_unknown}, so the number of requests that a policy could not be evaluated for is not known."
        )
    elif mismatched > 0:
        warnings.append(
            f"{_counted(mismatched, 'request', 'requests')} could not be evaluated against at least one policy."
        )
    if verdict == NO_TRAFFIC and denials > 0:
        warnings.append(PARTIAL_ONLY)
    if verdict in (NO_TRAFFIC, CLEAN):
        # Both say that something was not seen, and what is not listed yet is not seen either.
        warnings.append(LISTED_LATE)
    not_exercised = [name for name in listed if name not in decided]
    if not_exercised:
        one = len(not_exercised) == 1
        warnings.append(
            f"{_counted(len(not_exercised), 'tool that this gateway lists', 'tools that this gateway lists')} "
            f"had no decision in the window. The check says nothing about {'it' if one else 'them'}."
        )
    unlisted = sorted({row.tool_name for row in tools if not row.listed})
    if unlisted:
        warnings.append(
            f"{_counted(len(unlisted), 'tool name', 'tool names')} in the decisions "
            f"{'is' if len(unlisted) == 1 else 'are'} not listed by a target of this gateway."
        )
    result = PromotionCheck(
        **_of(gateway),
        window=_window(start, end, days),
        verdict=verdict,
        totals=totals,
        tools=tools,
        tools_not_exercised=not_exercised,
        sources=PromotionSources(metrics="ok"),
        warnings=warnings,
    )
    result.check_sha256 = check_sha256(result)
    return result


def check_sha256(document: PromotionCheck) -> str:
    """SHA-256 of a check as canonical JSON (sorted keys, no white space), without the hash itself.

    Equal for two checks of the same gateway, window and counts, and
    different as soon as one count differs.
    """
    body = document.model_dump(mode="json", exclude={"check_sha256"})
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
