# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Amazon CloudWatch alarm and metric reads (cell accounts, reader role)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from portal_api.aws.logs import safe_runtime_arn
from portal_api.aws.session import paginate

NAMESPACE = "AWS/Bedrock-AgentCore"
_ALARM_TYPES = ["MetricAlarm", "CompositeAlarm"]

# The decision metrics a policy engine publishes, by default, for every request it evaluates.
ALLOW_DECISIONS, DENY_DECISIONS = "AllowDecisions", "DenyDecisions"
NO_DETERMINING_POLICIES, MISMATCH_ERRORS = "NoDeterminingPolicies", "MismatchErrors"
POLICY_DECISION_METRICS = (ALLOW_DECISIONS, DENY_DECISIONS, NO_DETERMINING_POLICIES, MISMATCH_ERRORS)
# The three that say how a request was decided. Where one of them is listed for a tool and an
# operation, the other two are read for that tool and operation as well, listed or not.
VERDICT_METRICS = (ALLOW_DECISIONS, DENY_DECISIONS, NO_DETERMINING_POLICIES)
# The status of a ``GetMetricData`` result that holds every data point of the window. The others
# (``PartialData``, ``InternalError``, ``Forbidden``) hold an incomplete set, or none.
COMPLETE = "Complete"
# The one set of dimensions a decision is read under: for one tool, one operation, one gateway
# and one mode of the engine. A metric is published under narrower sets too (totals of the same
# requests), which are not added to these.
DECISION_DIMENSIONS = frozenset({"Mode", "OperationName", "PolicyEngine", "TargetResource", "ToolName"})
MODE_LOG_ONLY = "LOG_ONLY"  # the value of the Mode dimension while the engine only logs
DECISION_PERIOD_SECONDS = 3600
# How many series of one metric are listed for an engine before the read gives up: four pages.
# It also bounds the data read. A series that is kept is 24 data points for each day of the
# window, so 500 of them over 14 days are 168,000 data points in one request, and the account's
# GetMetricData quota is 396,000 data points a second for a window that starts more than three
# hours ago.
MAX_DECISION_SERIES = 2000

# name -> (metric, statistic)
RUNTIME_METRICS: dict[str, tuple[str, str]] = {
    "invocations": ("Invocations", "Sum"),
    "system_errors": ("SystemErrors", "Sum"),
    "user_errors": ("UserErrors", "Sum"),
    "throttles": ("Throttles", "Sum"),
    "latency": ("Latency", "Average"),
}


def describe_alarms(client: Any, name_prefix: str) -> list[dict[str, Any]]:
    """Metric and composite alarms whose name starts with ``name_prefix``."""
    alarms: list[dict[str, Any]] = []
    paginator = client.get_paginator("describe_alarms")
    for page in paginator.paginate(AlarmNamePrefix=name_prefix, AlarmTypes=_ALARM_TYPES):
        alarms.extend(page.get("MetricAlarms") or [])
        alarms.extend(page.get("CompositeAlarms") or [])
    return alarms


def entered_alarm_since(client: Any, alarm_name: str, since: dt.datetime, until: dt.datetime) -> bool:
    """True when the alarm's state history shows a transition to ALARM in the window."""
    items = paginate(
        client,
        "describe_alarm_history",
        "AlarmHistoryItems",
        AlarmName=alarm_name,
        AlarmTypes=_ALARM_TYPES,
        HistoryItemType="StateUpdate",
        StartDate=since,
        EndDate=until,
    )
    return any(str(item.get("HistorySummary", "")).rstrip().endswith("to ALARM") for item in items)


def runtime_metric_queries(runtime_arn: str, query_prefix: str, period_seconds: int) -> list[dict[str, Any]]:
    """GetMetricData queries for one runtime.

    A SEARCH expression is used so every endpoint of the runtime is included
    without knowing its name. The ARN is validated before it is interpolated.
    """
    arn = safe_runtime_arn(runtime_arn)
    queries = []
    for key, (metric, stat) in RUNTIME_METRICS.items():
        expression = (
            f"SEARCH('{{{NAMESPACE},Resource,Operation,Name}} "
            f'Resource="{arn}" MetricName="{metric}"\', \'{stat}\', {int(period_seconds)})'
        )
        queries.append({"Id": f"{query_prefix}_{key}", "Expression": expression, "ReturnData": True})
    return queries


def get_metric_data(
    client: Any,
    queries: list[dict[str, Any]],
    start: dt.datetime,
    end: dt.datetime,
    statuses: dict[str, str] | None = None,
) -> dict[str, dict[str, float]]:
    """Run the queries and return ``{query id: {ISO date: value}}``.

    A SEARCH can return several series under one id (one per endpoint); their
    values are summed per day, which is exact for counts and an approximation
    for averages.

    ``statuses``, when given, is filled with the status the service gave
    each query id last (``StatusCode``; empty when it gave none). A result
    that is ``PartialData`` on one page is completed by a later page, so the
    last one counts. A query that no page answered has no entry.
    """
    series: dict[str, dict[str, float]] = {}
    counts: dict[str, dict[str, int]] = {}
    # GetMetricData accepts at most 500 queries per request.
    for offset in range(0, len(queries), 500):
        paginator = client.get_paginator("get_metric_data")
        for page in paginator.paginate(
            MetricDataQueries=queries[offset : offset + 500], StartTime=start, EndTime=end, ScanBy="TimestampAscending"
        ):
            for result in page.get("MetricDataResults") or []:
                if statuses is not None:
                    statuses[result["Id"]] = str(result.get("StatusCode") or "")
                bucket = series.setdefault(result["Id"], {})
                seen = counts.setdefault(result["Id"], {})
                for timestamp, value in zip(result.get("Timestamps") or [], result.get("Values") or [], strict=False):
                    day = timestamp.date().isoformat()
                    bucket[day] = bucket.get(day, 0.0) + float(value)
                    seen[day] = seen.get(day, 0) + 1
    for query_id, bucket in series.items():
        if query_id.endswith("_latency"):
            for day in bucket:
                bucket[day] = bucket[day] / max(counts[query_id][day], 1)
    return series


def runtime_activity(client: Any, runtime_arns: list[str], days: int) -> dict[str, str | None]:
    """For each Runtime, the last day (ISO date) it was invoked in the window, or ``None`` if it was not.

    One GetMetricData request covers up to 500 Runtimes, so this is one call per
    cell account, not one per agent. A Runtime missing from the result could not be read.
    """
    end = dt.datetime.now(dt.UTC)
    start = (end - dt.timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    queries = []
    for index, arn in enumerate(runtime_arns):
        expression = (
            f"SEARCH('{{{NAMESPACE},Resource,Operation,Name}} "
            f'Resource="{safe_runtime_arn(arn)}" MetricName="Invocations"\', \'Sum\', 86400)'
        )
        queries.append({"Id": f"a{index}_invocations", "Expression": expression, "ReturnData": True})
    series = get_metric_data(client, queries, start, end) if queries else {}
    activity: dict[str, str | None] = {}
    for index, arn in enumerate(runtime_arns):
        invoked = [day for day, value in (series.get(f"a{index}_invocations") or {}).items() if value > 0]
        activity[arn] = max(invoked) if invoked else None
    return activity


@dataclass(frozen=True)
class DecisionCount:
    """How much one decision metric counted in a window, for one tool and one operation."""

    metric: str  # one of POLICY_DECISION_METRICS
    tool_name: str  # as the service names the tool: <target>___<tool>
    operation: str  # the service's own word: AuthorizeAction | PartiallyAuthorizeActions
    count: int


@dataclass(frozen=True)
class PolicyDecisions:
    """What a policy engine's decision metrics hold for one gateway in a window, while the engine only logged."""

    counts: tuple[DecisionCount, ...] = ()
    # A metric that is published for the engine, and by no series that carries exactly
    # DECISION_DIMENSIONS: the names of the dimensions it was found with. Its counts are not known.
    unread: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The metrics whose series were not all listed (MAX_DECISION_SERIES). Their counts are incomplete.
    truncated: tuple[str, ...] = ()
    # The metrics of which a series was asked for and its data did not come back whole: the
    # service answered that series with a status other than ``Complete``, or not at all. Their
    # counts are not known.
    incomplete: tuple[str, ...] = ()


def policy_decision_metrics(
    client: Any, engine_id: str, gateway_names: Collection[str], start: dt.datetime, end: dt.datetime
) -> PolicyDecisions:
    """The decisions a policy engine logged for one gateway in ``[start, end)`` while it did not enforce.

    ``ListMetrics`` finds the series: for each decision metric, those the
    engine (dimension ``PolicyEngine``) has published. This is how a tool
    name is found that the gateway's own configuration does not list.
    ``ListMetrics`` returns no metric that has reported nothing in the past
    two weeks, and a new metric can take up to 15 minutes to be listed, so
    the window should be 14 days at most.

    Of those, only the series with exactly ``DECISION_DIMENSIONS`` are read,
    where ``Mode`` is ``LOG_ONLY`` and ``TargetResource`` is one of
    ``gateway_names`` (the gateway's id; its ARN is accepted too). One
    ``GetMetricData`` request for 500 of them sums each over the window, by
    the hour. ``start`` and ``end`` should be whole hours.

    **A first denial is a new metric.** A tool that has only ever been
    allowed has an ``AllowDecisions`` series and no other, and its first
    denial makes one that ``ListMetrics`` may not list for 15 minutes.
    ``GetMetricData`` returns a metric at once. So for every tool and
    operation of which one of ``VERDICT_METRICS`` is listed, the other two
    are asked for too, under the same dimension values: listed or not, a
    denial of that tool and operation is counted. What stays out is a tool
    and operation of which nothing is listed yet.

    A metric that the engine publishes and that has no series with exactly
    those dimensions cannot be attributed to a gateway, a mode or a tool by
    this read. It is named in ``unread`` and its counts are left out: the
    caller must not take them for zero. The same holds for a metric of
    which a series was asked for and did not come back whole
    (``incomplete``): the service answers each series with a status, and
    only ``Complete`` says that every data point of the window is there.
    Any failure raises.
    """
    wanted = frozenset(gateway_names)
    series: dict[tuple[str, str, str], dict[str, str]] = {}
    unread: dict[str, tuple[str, ...]] = {}
    truncated: list[str] = []
    for metric in POLICY_DECISION_METRICS:
        pages = client.get_paginator("list_metrics").paginate(
            Namespace=NAMESPACE,
            MetricName=metric,
            Dimensions=[{"Name": "PolicyEngine", "Value": engine_id}],
            PaginationConfig={"MaxItems": MAX_DECISION_SERIES},
        )
        published = [
            {str(d.get("Name")): str(d.get("Value")) for d in listed.get("Dimensions") or []}
            for page in pages
            for listed in page.get("Metrics") or []
        ]
        exact = [dimensions for dimensions in published if dimensions.keys() == DECISION_DIMENSIONS]
        if getattr(pages, "resume_token", None):
            # The list was cut: what it holds is counted, and nothing is concluded from what it lacks.
            truncated.append(metric)
        elif published and not exact:
            unread[metric] = tuple(sorted({name for dimensions in published for name in dimensions}))
        for dimensions in exact:
            if dimensions["Mode"] == MODE_LOG_ONLY and dimensions["TargetResource"] in wanted:
                # Kept by metric, tool and operation: were the gateway named by its id in one
                # series and by its ARN in another, the same requests would not be counted twice.
                series[(metric, dimensions["ToolName"], dimensions["OperationName"])] = dimensions
    # The other ways the same tool and operation can have been decided, whether they are listed yet or not.
    for (metric, tool, operation), dimensions in list(series.items()):
        if metric in VERDICT_METRICS:
            for other in VERDICT_METRICS:
                series.setdefault((other, tool, operation), dimensions)
    keys = sorted(series)
    queries = [
        {
            "Id": f"d{index}",
            "MetricStat": {
                "Metric": {
                    "Namespace": NAMESPACE,
                    "MetricName": key[0],
                    "Dimensions": [{"Name": name, "Value": series[key][name]} for name in sorted(series[key])],
                },
                "Period": DECISION_PERIOD_SECONDS,
                "Stat": "Sum",
            },
            "ReturnData": True,
        }
        for index, key in enumerate(keys)
    ]
    statuses: dict[str, str] = {}
    sums = get_metric_data(client, queries, start, end, statuses) if queries else {}
    counts = tuple(
        DecisionCount(
            metric=key[0], tool_name=key[1], operation=key[2], count=round(sum(sums.get(f"d{i}", {}).values()))
        )
        for i, key in enumerate(keys)
    )
    # A series whose data did not come back whole has a sum that is too low, or none: never a zero.
    short = {key[0] for i, key in enumerate(keys) if statuses.get(f"d{i}") != COMPLETE}
    return PolicyDecisions(
        counts=counts,
        unread=unread,
        truncated=tuple(truncated),
        incomplete=tuple(metric for metric in POLICY_DECISION_METRICS if metric in short),
    )
