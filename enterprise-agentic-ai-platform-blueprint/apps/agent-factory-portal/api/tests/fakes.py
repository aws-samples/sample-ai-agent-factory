# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""In-memory stand-ins for the registry and the audit table.

The registry fake follows the status transitions observed against a live
AWS Agent Registry: a new or updated record passes through CREATING or
UPDATING and settles in DRAFT, only a pending record can be approved from
DRAFT's side, DEPRECATED is terminal, and names are not unique.
"""

from __future__ import annotations

import datetime as dt
import itertools
from typing import Any

from botocore.exceptions import ClientError

_SERVER_ERRORS = ("InternalServerException", "InternalServerError", "InternalFailure", "ServiceUnavailableException")


def client_error(code: str, operation: str = "Operation", status: int | None = None) -> ClientError:
    """An error as the service answers one: with the HTTP status that goes with the code."""
    if status is None:
        status = 500 if code in _SERVER_ERRORS else 429 if "Throttl" in code else 400
    response = {"Error": {"Code": code, "Message": "simulated"}, "ResponseMetadata": {"HTTPStatusCode": status}}
    return ClientError(response, operation)


class FakePages:
    def __init__(self, pages: list[dict[str, Any]], seen: list[str] | None = None) -> None:
        self.pages = pages
        self.seen = seen

    def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
        if self.seen is not None and "registryId" in kwargs:
            self.seen.append(kwargs["registryId"])
        return self.pages


class FakeRegistry:
    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []
        self.registry_ids: list[str] = []  # registryId of every read
        self.fail: dict[str, str] = {}  # operation -> error code to raise once
        # operation -> what its next calls meet, one entry a call: an error code to raise, None for a
        # call that is served, or a function that is called first (something happens to a record at
        # that moment) and returns one of the two.
        self.script: dict[str, list[Any]] = {}
        self._ids = itertools.count(1)
        self.clock = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.UTC)

    def _enter(self, operation: str) -> None:
        self.calls.append(operation)
        if operation in self.fail:
            raise client_error(self.fail.pop(operation), operation)
        if self.script.get(operation):
            outcome = self.script[operation].pop(0)
            if callable(outcome):
                outcome = outcome()
            if outcome is not None:
                raise client_error(outcome, operation)

    def _record(self, record_id: str, operation: str) -> dict[str, Any]:
        if record_id not in self.records:
            raise client_error("ResourceNotFoundException", operation)
        return self.records[record_id]

    def _touch(self, record: dict[str, Any]) -> None:
        self.clock += dt.timedelta(seconds=1)
        record["updatedAt"] = self.clock

    def seed(self, name: str, data: str, status: str = "DRAFT", version: str = "1.0.0") -> str:
        record_id = f"rec{next(self._ids):09d}"
        self.records[record_id] = {
            "recordId": record_id,
            "name": name,
            "recordType": "CUSTOM",
            "descriptors": {"custom": {"data": data}},
            "recordVersion": version,
            "status": status,
            "createdAt": self.clock,
            "updatedAt": self.clock,
        }
        return record_id

    # --- reads ---------------------------------------------------------------

    def get_registry_record(self, registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_registry_record")
        self.registry_ids.append(registryId)
        record = self._record(recordId, "GetRegistryRecord")
        snapshot = {**record, "ResponseMetadata": {}}
        if record["status"] in ("CREATING", "UPDATING"):
            record["status"] = "DRAFT"  # settles by the next read
        return snapshot

    def get_paginator(self, operation: str) -> FakePages:
        self._enter(operation)
        summaries = [{k: v for k, v in r.items() if k != "descriptors"} for r in self.records.values()]
        return FakePages([{"registryRecords": summaries}], self.registry_ids)

    # --- registrar writes ------------------------------------------------------

    def create_registry_record(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("create_registry_record")
        record_id = self.seed(
            kwargs["name"], kwargs["descriptors"]["custom"]["data"], "CREATING", kwargs["recordVersion"]
        )
        self.records[record_id]["createArgs"] = kwargs
        return {
            "recordArn": f"arn:aws:agent-registry:eu-west-1:111111111111:registry/REG/record/{record_id}",
            "status": "CREATING",
        }

    def update_registry_record(self, registryId: str, recordId: str, descriptors: dict, recordVersion: str) -> dict:  # noqa: N803
        self._enter("update_registry_record")
        record = self._record(recordId, "UpdateRegistryRecord")
        if record["status"] == "DEPRECATED":
            raise client_error("ValidationException", "UpdateRegistryRecord")
        record["descriptors"] = {
            "custom": {"data": descriptors["optionalValue"]["custom"]["optionalValue"]["data"]["optionalValue"]}
        }
        record["recordVersion"] = recordVersion
        record["status"] = "UPDATING"
        record.pop("statusReason", None)
        self._touch(record)
        return {"status": "UPDATING"}

    def submit_registry_record_for_approval(self, registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("submit_registry_record_for_approval")
        record = self._record(recordId, "SubmitRegistryRecordForApproval")
        if record["status"] in ("CREATING", "UPDATING"):
            raise client_error("ConflictException", "SubmitRegistryRecordForApproval")
        if record["status"] not in ("DRAFT", "PENDING_APPROVAL"):
            raise client_error("ValidationException", "SubmitRegistryRecordForApproval")
        record["status"] = "PENDING_APPROVAL"
        self._touch(record)
        return {"status": "PENDING_APPROVAL"}

    def delete_registry_record(self, registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("delete_registry_record")
        self._record(recordId, "DeleteRegistryRecord")
        del self.records[recordId]
        return {}

    # --- approver write -----------------------------------------------------------

    def update_registry_record_status(self, registryId: str, recordId: str, status: str, statusReason: str) -> dict:  # noqa: N803
        self._enter("update_registry_record_status")
        record = self._record(recordId, "UpdateRegistryRecordStatus")
        allowed = {
            "APPROVED": ("PENDING_APPROVAL", "REJECTED", "APPROVED"),
            "REJECTED": ("PENDING_APPROVAL", "APPROVED", "REJECTED"),
            "DEPRECATED": ("DRAFT", "PENDING_APPROVAL", "APPROVED", "REJECTED"),
        }
        if len(statusReason) > 255 or record["status"] not in allowed.get(status, ()):
            raise client_error("ValidationException", "UpdateRegistryRecordStatus")
        record["status"] = status
        record["statusReason"] = statusReason
        self._touch(record)
        return {"status": status}


# The sort-key prefixes of events: a record's history has the first, a Runtime's containment both.
EVENT_RANGES = ("EVENT#", "OTHER#")

# The only two conditions a write of the portal carries.
APPEND_ONLY = "attribute_not_exists(pk)"
KEEP_LATEST = "attribute_not_exists(#at) OR #at < :at"


class FakeDynamo:
    """A table that is written with a condition and queried by partition. Nothing else exists.

    Every write is append-only, with one exception: the item that holds a
    record's latest review attestation (``REVIEWS`` / ``RECORD#<record id>``)
    may be replaced by one that was attested later. ``replaced`` lists the
    keys of the items that were, so a test can show that nothing else is.

    A query is served the way the service serves one: only the items whose
    sort key begins with the prefix the caller named, a page at a time, each
    of at most the page size the caller asked for, and only when the caller
    asks for the next page. ``pages_read`` and ``items_read`` count what was
    actually handed out, so a test can show that a read stopped early.
    """

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], dict[str, Any]] = {}
        self.calls: list[str] = []
        self.fail_put_numbers: set[int] = set()  # 1-based indices of put_item calls that fail
        self.fail_query = False
        self.pages_read = 0
        self.items_read = 0
        self.queried: list[str] = []  # the partition key of every query, in order
        self.prefixes: list[tuple[str, str]] = []  # the partition key and sort-key prefix of every query
        self.replaced: list[tuple[str, str]] = []  # the key of every item a later write replaced
        self._puts = 0

    def put_item(self, TableName: str, Item: dict, ConditionExpression: str, **expression: Any) -> dict[str, Any]:  # noqa: N803
        self.calls.append("put_item")
        self._puts += 1
        if self._puts in self.fail_put_numbers:
            raise client_error("ProvisionedThroughputExceededException", "PutItem")
        key = (Item["pk"]["S"], Item["sk"]["S"])
        stored = self.items.get(key)
        if ConditionExpression == APPEND_ONLY:
            assert not expression  # noqa: S101
            allowed = stored is None
        else:
            # As the service evaluates it: a comparison with an attribute the item lacks is false.
            assert ConditionExpression == KEEP_LATEST  # noqa: S101
            assert set(expression) == {"ExpressionAttributeNames", "ExpressionAttributeValues"}  # noqa: S101
            assert expression["ExpressionAttributeNames"] == {"#at": "at"}  # noqa: S101
            (name,) = expression["ExpressionAttributeValues"]
            assert name == ":at"  # noqa: S101
            newer = expression["ExpressionAttributeValues"][":at"]["S"]
            allowed = stored is None or "at" not in stored or stored["at"]["S"] < newer
        if not allowed:
            raise client_error("ConditionalCheckFailedException", "PutItem")
        if stored is not None:
            self.replaced.append(key)
        self.items[key] = Item
        return {}

    def get_paginator(self, operation: str) -> Any:
        assert operation == "query"  # noqa: S101
        table = self

        class Pages:
            def paginate(self, **kwargs: Any) -> Any:
                table.calls.append("query")
                if table.fail_query:
                    raise client_error("InternalServerError", "Query")
                assert kwargs["ConsistentRead"] is True  # noqa: S101
                assert kwargs["KeyConditionExpression"] == "pk = :pk AND begins_with(sk, :prefix)"  # noqa: S101
                pk = kwargs["ExpressionAttributeValues"][":pk"]["S"]
                prefix = kwargs["ExpressionAttributeValues"][":prefix"]["S"]
                table.queried.append(pk)
                table.prefixes.append((pk, prefix))
                rows = [item for (p, sk), item in table.items.items() if p == pk and sk.startswith(prefix)]
                rows.sort(key=lambda item: item["sk"]["S"], reverse=not kwargs.get("ScanIndexForward", True))
                return table._serve(rows, (kwargs.get("PaginationConfig") or {}).get("PageSize"))

        return Pages()

    def _serve(self, rows: list[dict[str, Any]], page_size: int | None) -> Any:
        """The pages of one query, handed out one at a time as the caller iterates."""
        size = page_size or max(len(rows), 1)
        offset = 0
        while True:
            page = rows[offset : offset + size]
            offset += len(page)
            self.pages_read += 1
            self.items_read += len(page)
            # As the service does: a page that was cut at the page size says that there may be more,
            # even when the next page then turns out to be empty.
            if len(page) == size and page_size is not None:
                yield {"Items": page, "LastEvaluatedKey": {"pk": page[-1]["pk"], "sk": page[-1]["sk"]}}
            else:
                yield {"Items": page}
                return

    def events(self) -> list[dict[str, str]]:
        """Every stored audit event as plain strings, oldest first: what the histories hold.

        Both ranges of a Runtime's containment history: the events that can
        change who holds a containment (``EVENT#``) and every other
        (``OTHER#``), in the order they were written.
        """
        rows = self._rows(lambda pk, sk: pk != "REVIEWS" and sk.startswith(EVENT_RANGES))
        return sorted(rows, key=lambda row: row["sk"].split("#", 1)[1])

    def settling(self) -> list[dict[str, str]]:
        """Of those, the events a release reads to find who holds a containment: the ``EVENT#`` range."""
        return [row for row in self.events() if row["sk"].startswith("EVENT#")]

    def others(self) -> list[dict[str, str]]:
        """Of those, the events that cannot change who holds a containment: the ``OTHER#`` range."""
        return [row for row in self.events() if row["sk"].startswith("OTHER#")]

    def attestations(self) -> list[dict[str, str]]:
        """What the ``REVIEWS`` partition holds as plain strings, oldest first: one attestation for a record."""
        return sorted(self._rows(lambda pk, sk: pk == "REVIEWS"), key=lambda item: item["at"])

    def claims(self) -> list[dict[str, str]]:
        """Every stored item that is neither: the sweeps the sweeper has claimed, and the marks."""
        return self._rows(lambda pk, sk: pk != "REVIEWS" and not sk.startswith(EVENT_RANGES))

    def _rows(self, wanted: Any) -> list[dict[str, str]]:
        rows = sorted(self.items.values(), key=lambda item: item["sk"]["S"])
        return [{k: v["S"] for k, v in row.items()} for row in rows if wanted(row["pk"]["S"], row["sk"]["S"])]


class FakePipelines:
    """A stand-in for the AWS CodePipeline client: the executions of each pipeline, and their actions.

    ``executions``: pipeline name to its execution summaries, or to an
    exception that listing them raises. A pipeline that is not named answers
    as the service does for one that does not exist. ``gates``: execution id
    to the status of its ``EvaluationGate`` action; an execution that is not
    named has none. ``action_failures``: execution id to an exception that
    listing its actions raises. Every request is recorded.
    """

    def __init__(
        self,
        executions: dict[str, Any] | None = None,
        gates: dict[str, str] | None = None,
        action_failures: dict[str, Exception] | None = None,
    ) -> None:
        self.executions = executions or {}
        self.gates = gates or {}
        self.action_failures = action_failures or {}
        self.listed: list[str] = []  # the pipeline of every list of executions, in order
        self.limits: list[int] = []  # how many executions each of those lists asked for
        self.action_reads: list[tuple[str, str]] = []  # (pipeline, execution id) of every list of actions

    def list_pipeline_executions(self, pipelineName: str, maxResults: int = 100) -> dict[str, Any]:  # noqa: N803
        self.listed.append(pipelineName)
        self.limits.append(maxResults)
        found = self.executions.get(pipelineName)
        if found is None:
            raise client_error("PipelineNotFoundException", "ListPipelineExecutions")
        if isinstance(found, Exception):
            raise found
        return {"pipelineExecutionSummaries": list(found)[:maxResults]}

    def get_paginator(self, operation: str) -> Any:
        if operation != "list_action_executions":
            raise AssertionError(f"unexpected paginator {operation}")
        fake = self

        class Pages:
            def paginate(self, pipelineName: str, filter: dict[str, str], **more: Any) -> list[dict[str, Any]]:  # noqa: A002, N803
                execution_id = filter["pipelineExecutionId"]
                fake.action_reads.append((pipelineName, execution_id))
                if execution_id in fake.action_failures:
                    raise fake.action_failures[execution_id]
                # Two pages, as for an execution with many actions: the gate is on the second.
                pages = [{"actionExecutionDetails": [{"actionName": "Synth", "status": "Succeeded"}]}]
                if execution_id in fake.gates:
                    gate = {"actionName": "EvaluationGate", "status": fake.gates[execution_id]}
                    pages.append({"actionExecutionDetails": [{"actionName": "Deploy"}, gate]})
                return pages

        return Pages()


def execution(
    execution_id: str,
    status: str = "Succeeded",
    started: dt.datetime | None = None,
    revision: str | None = "0123456789abcdef0123456789abcdef01234567",
    summary: str | None = "Add the returns tool",
) -> dict[str, Any]:
    """One pipeline execution summary, as ``ListPipelineExecutions`` returns it."""
    started = started or dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.UTC)
    item: dict[str, Any] = {
        "pipelineExecutionId": execution_id,
        "status": status,
        "startTime": started,
        "lastUpdateTime": started + dt.timedelta(minutes=9),
        "trigger": {"triggerType": "Webhook"},
    }
    if revision is not None:
        source: dict[str, Any] = {"actionName": "Source", "revisionId": revision}
        if summary is not None:
            source["revisionSummary"] = summary
        item["sourceRevisions"] = [source]
    return item


class FakeDecisionMetrics:
    """A stand-in for the Amazon CloudWatch client of a cell account: the decision metrics of its policy engines.

    ``series``: every metric the account has published, each as ``(metric
    name, dimensions, {time: value})``. ``ListMetrics`` answers as the
    service does: the metrics of that name whose dimensions include every
    dimension asked for, a page at a time, and no more than ``MaxItems``.
    ``GetMetricData`` answers a query for one metric with the data points of
    the series that has exactly its dimensions, inside the window asked for,
    and with the status of the result, as the service does: ``Complete`` for
    a series it returned whole, also one that holds no data point.

    ``not_yet_listed``: series the account has published that ``ListMetrics``
    does not return yet (the service takes up to 15 minutes to list a new
    metric). ``GetMetricData`` returns their data at once.

    ``status``: a metric name to the status its results carry in place of
    ``Complete`` (``InternalError``, ``PartialData``, ``Forbidden``); such a
    result holds no data point. ``unanswered``: the metrics whose queries get
    no result at all. ``data_pages``: with 2, the data of a request comes
    in two pages: the first holds the older half of each series and says
    ``PartialData``, the second holds the rest and says ``Complete``.

    Every other request is answered by ``other`` (a ``FakeClient``), so the
    reads the inventory makes with the same client still work. ``fail``: an
    operation to the exception it raises. Every request is recorded.
    """

    def __init__(self, series: Any = (), other: Any = None, page_size: int = 500) -> None:
        self.series: list[tuple[str, dict[str, str], dict[dt.datetime, float]]] = list(series)
        self.not_yet_listed: list[tuple[str, dict[str, str], dict[dt.datetime, float]]] = []
        self.status: dict[str, str] = {}
        self.unanswered: set[str] = set()
        self.data_pages = 1
        self.other = other
        self.page_size = page_size
        self.fail: dict[str, Exception] = {}
        self.listed: list[dict[str, Any]] = []  # the arguments of every ListMetrics request
        # Of every GetMetricData request for decision metrics: its queries, start and end.
        self.read: list[tuple[list[dict[str, Any]], dt.datetime, dt.datetime]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self.other, name)

    def get_paginator(self, operation: str) -> Any:
        fake = self

        class ListedPages:
            """The pages of one list, and whether it was cut short, as the SDK's page iterator says it."""

            def __init__(self, pages: list[dict[str, Any]], resume_token: str | None) -> None:
                self.pages, self.resume_token = pages, resume_token

            def __iter__(self) -> Any:
                return iter(self.pages)

        class ListMetrics:
            def paginate(self, **kwargs: Any) -> ListedPages:
                fake.listed.append(kwargs)
                if "list_metrics" in fake.fail:
                    raise fake.fail["list_metrics"]
                wanted = kwargs.get("Dimensions") or []
                found = [
                    {
                        "Namespace": kwargs["Namespace"],
                        "MetricName": name,
                        "Dimensions": [{"Name": key, "Value": value} for key, value in dimensions.items()],
                    }
                    for name, dimensions, _ in fake.series
                    if name == kwargs["MetricName"]
                    and all(
                        f["Name"] in dimensions and dimensions[f["Name"]] == f.get("Value", dimensions[f["Name"]])
                        for f in wanted
                    )
                ]
                limit = (kwargs.get("PaginationConfig") or {}).get("MaxItems")
                kept = found[:limit] if limit else found
                size = fake.page_size
                pages = [{"Metrics": kept[i : i + size]} for i in range(0, len(kept), size)] or [{"Metrics": []}]
                return ListedPages(pages, "more" if len(found) > len(kept) else None)

        class MetricData:
            def paginate(self, **kwargs: Any) -> Any:
                queries = kwargs["MetricDataQueries"]
                if not any("MetricStat" in query for query in queries):
                    return fake.other.get_paginator("get_metric_data").paginate(**kwargs)
                start, end = kwargs["StartTime"], kwargs["EndTime"]
                fake.read.append((queries, start, end))
                if "get_metric_data" in fake.fail:
                    raise fake.fail["get_metric_data"]
                pages: list[list[dict[str, Any]]] = [[] for _ in range(fake.data_pages)]
                for query in queries:
                    metric = query["MetricStat"]["Metric"]
                    if metric["MetricName"] in fake.unanswered:
                        continue
                    asked = {d["Name"]: d["Value"] for d in metric["Dimensions"]}
                    points: dict[dt.datetime, float] = {}
                    for name, dimensions, values in (*fake.series, *fake.not_yet_listed):
                        if name == metric["MetricName"] and dimensions == asked:
                            for at, value in values.items():
                                if start <= at < end:
                                    points[at] = points.get(at, 0.0) + value
                    ordered = sorted(points)
                    status = fake.status.get(metric["MetricName"], "Complete")
                    if status != "Complete":
                        ordered = []  # a result that is not whole: here, with nothing in it
                    cut = len(ordered) // 2 if fake.data_pages == 2 else len(ordered)
                    for number, part in enumerate([ordered[:cut], ordered[cut:]][: fake.data_pages]):
                        last = number == fake.data_pages - 1
                        pages[number].append(
                            {
                                "Id": query["Id"],
                                "Timestamps": part,
                                "Values": [points[at] for at in part],
                                "StatusCode": status if last else "PartialData",
                            }
                        )
                return [{"MetricDataResults": results} for results in pages]

        if operation == "list_metrics":
            return ListMetrics()
        if operation == "get_metric_data":
            return MetricData()
        return self.other.get_paginator(operation)


# --- the security services and the data stores of one cell account -------------------------------------


def threat(
    finding_id: str,
    role: str,
    severity: float = 8.0,
    *,
    account: str,
    title: str | None = None,
    finding_type: str = "Impact:IAMUser/AnomalousBehavior",
    user_type: str = "AssumedRole",
    archived: bool = False,
    updated: dt.datetime | None = None,
) -> dict[str, Any]:
    """One Amazon GuardDuty finding as ``GetFindings`` returns it, cut to the fields the portal reads.

    ``role`` is the user name of the identity the finding names: for an
    assumed role, the name of the role. ``updated`` defaults to now, so the
    finding is inside the window the portal reads.
    """
    updated = updated or dt.datetime.now(dt.UTC)
    return {
        "Id": finding_id,
        "AccountId": account,
        "Type": finding_type,
        "Title": title or f"Unusual activity by {role}.",
        "Severity": severity,
        "UpdatedAt": updated.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "Resource": {
            "ResourceType": "AccessKey",
            "AccessKeyDetails": {"UserName": role, "UserType": user_type, "PrincipalId": f"AROAEXAMPLE:{role}"},
        },
        "Service": {"Archived": archived},
    }


def attack_sequence(
    finding_id: str,
    *roles: str,
    account: str,
    severity: float = 9.0,
    finding_type: str = "AttackSequence:IAM/CompromisedCredentials",
    user_type: str = "AssumedRole",
    actor_account: str | None = None,
    actors: bool = True,
    archived: bool = False,
    updated: dt.datetime | None = None,
) -> dict[str, Any]:
    """One Amazon GuardDuty attack sequence as ``GetFindings`` returns it, cut to the fields the portal reads.

    Such a finding has no access key of its own: its resource is the
    sequence, and the identities are inside it, as actors (each with the
    account it belongs to) and as the access keys among its resources.
    ``roles`` are the user names of those identities. ``actors=False``
    gives a sequence that lists none, and names them among its resources
    alone.
    """
    updated = updated or dt.datetime.now(dt.UTC)
    owner = actor_account or account
    return {
        "Id": finding_id,
        "AccountId": account,
        "Type": finding_type,
        "Title": f"Potential credential compromise of {user_type}/{'/'.join(roles)}.",
        "Severity": severity,
        "UpdatedAt": updated.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "Resource": {"ResourceType": "AttackSequence"},
        "Service": {
            "Archived": archived,
            "Detection": {
                "Sequence": {
                    "Uid": f"sequence-{finding_id}",
                    "Description": "A sequence of actions that indicates a potential credential compromise.",
                    "Actors": [
                        {
                            "Id": f"actor-{role}",
                            "User": {
                                "Name": role,
                                "Uid": f"AROAEXAMPLE:{role}",
                                "Type": user_type,
                                "Account": {"Uid": owner},
                            },
                        }
                        for role in (roles if actors else ())
                    ],
                    "Resources": [
                        {
                            "Uid": f"AROAEXAMPLE:{role}",
                            "ResourceType": "ACCESS_KEY",
                            "AccountId": owner,
                            "Data": {
                                "AccessKey": {
                                    "PrincipalId": f"AROAEXAMPLE:{role}",
                                    "UserName": role,
                                    "UserType": user_type,
                                }
                            },
                        }
                        for role in roles
                    ],
                    "Signals": [
                        {
                            "Uid": f"signal-{finding_id}",
                            "Type": "FINDING",
                            "Name": "Discovery:IAMUser/AnomalousBehavior",
                        }
                    ],
                }
            },
        },
    }


def control_finding(
    control: str,
    resource_arn: str,
    status: str = "FAILED",
    *,
    severity: str = "HIGH",
    workflow: str = "NEW",
    record_state: str = "ACTIVE",
    product: str = "securityhub",
    standard: str | None = None,
) -> dict[str, Any]:
    """One AWS Security Hub finding in the AWS Security Finding Format, cut to the fields the portal reads."""
    parts = resource_arn.split(":")
    region, account = parts[3], parts[4]
    where = f"{standard}/{control}" if standard else f"security-control/{control}"
    return {
        "Id": f"arn:aws:securityhub:{region}:{account}:{where}/finding/{control.lower()}-{len(resource_arn)}",
        "ProductArn": f"arn:aws:securityhub:{region}::product/aws/{product}",
        "GeneratorId": where,
        "Title": f"{control} should hold",
        "UpdatedAt": "2026-06-01T10:00:00.000Z",
        "RecordState": record_state,
        "Severity": {"Label": severity if status == "FAILED" else "INFORMATIONAL"},
        "Compliance": {"Status": status, **({} if standard else {"SecurityControlId": control})},
        "Workflow": {"Status": workflow},
        "Resources": [{"Type": "AwsBedrockAgentCoreRuntime", "Id": resource_arn}],
    }


class FakeCellServices:
    """A stand-in for the clients of one cell account that the posture and data-access reads use.

    One object answers for Amazon GuardDuty, AWS Security Hub, Amazon
    Inspector, IAM Access Analyzer, AWS Config, IAM, Amazon S3 and Amazon
    Bedrock, and for the Memory reads of Amazon Bedrock AgentCore. It
    filters, sorts and pages as each service does, so a request that asks
    for the wrong thing gets the wrong answer. Every request is recorded in
    ``calls`` as ``(operation, arguments)``. ``fail`` maps an operation to
    the exception it raises. What the account does not hold does not exist.
    """

    def __init__(self, account_id: str, region: str = "eu-west-1") -> None:
        self.account_id, self.region = account_id, region
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: dict[str, Exception] = {}
        # Amazon GuardDuty: a detector, its status and features, and the findings it holds.
        self.detector: str | None = "detector0123456789abcdef"
        self.detector_status = "ENABLED"
        self.ai_protection = False
        self.threats: list[dict[str, Any]] = []
        # AWS Security Hub: whether the account is subscribed, and its findings.
        self.security_hub = True
        self.controls: list[dict[str, Any]] = []
        # Amazon Inspector: what it covers, and its findings. An entry with an "account" is of a
        # member account, which the delegated administrator of an organization also lists.
        self.coverage: list[dict[str, Any]] = []
        self.vulnerabilities: list[dict[str, Any]] = []
        # IAM Access Analyzer: the analyzers of this account and Region, and the findings of the first.
        self.analyzers: list[dict[str, Any]] = []
        self.access_findings: list[dict[str, Any]] = []
        # AWS Config: whether it records, and the rule results by Runtime id.
        self.recording = False
        self.rule_results: dict[str, list[dict[str, Any]]] = {}
        # IAM: for each role name, its inline policies by name and its attached policies by ARN.
        self.inline: dict[str, dict[str, Any]] = {}
        self.attached: dict[str, dict[str, Any]] = {}
        # The stores: bucket tags by bucket name (None: no tag set), knowledge base tags by ARN,
        # Memory resources by id, guardrails by ARN.
        self.buckets: dict[str, dict[str, str] | None] = {}
        self.knowledge_bases: dict[str, dict[str, str]] = {}
        self.memories: dict[str, dict[str, Any]] = {}
        self.guardrails: dict[str, dict[str, Any]] = {}

    def operations(self) -> list[str]:
        return [operation for operation, _ in self.calls]

    @staticmethod
    def _not_here(operation: str) -> ClientError:
        """What a service answers about a resource this account does not hold."""
        return client_error("ResourceNotFoundException", operation, 404)

    def _enter(self, operation: str, arguments: dict[str, Any]) -> None:
        self.calls.append((operation, arguments))
        if operation in self.fail:
            raise self.fail[operation]

    @staticmethod
    def _page(items: list[Any], size: int, token: str | None) -> tuple[list[Any], str | None]:
        start = int(token or 0)
        page = items[start : start + size]
        return page, str(start + size) if start + size < len(items) else None

    # --- Amazon GuardDuty ---------------------------------------------------------------------------

    def list_detectors(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("list_detectors", kwargs)
        return {"DetectorIds": [self.detector] if self.detector else []}

    def get_detector(self, DetectorId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_detector", {"DetectorId": DetectorId})
        assert DetectorId == self.detector  # noqa: S101
        status = "ENABLED" if self.ai_protection else "DISABLED"
        return {"Status": self.detector_status, "Features": [{"Name": "AI_PROTECTION", "Status": status}]}

    def _threats_matching(self, criterion: dict[str, Any]) -> list[dict[str, Any]]:
        def field(finding: dict[str, Any], name: str) -> Any:
            """The value a criterion reads, by its place in the finding. A finding without it has none.

            Only attributes ``ListFindings`` documents are known here. Nothing
            inside a sequence is among them: the service cannot be asked by
            an identity of an attack sequence, and neither can this.
            """
            key = finding["Resource"].get("AccessKeyDetails") or {}
            if name not in (
                "accountId",
                "service.archived",
                "resource.accessKeyDetails.userName",
                "resource.accessKeyDetails.userType",
                "resource.resourceType",
                "type",
                "updatedAt",
            ):
                raise client_error("BadRequestException", "ListFindings", 400)
            return {
                "accountId": finding["AccountId"],
                "service.archived": "true" if finding["Service"]["Archived"] else "false",
                "resource.accessKeyDetails.userName": key.get("UserName"),
                "resource.accessKeyDetails.userType": key.get("UserType"),
                "resource.resourceType": finding["Resource"].get("ResourceType"),
                "type": finding["Type"],
                "updatedAt": int(dt.datetime.fromisoformat(finding["UpdatedAt"]).timestamp() * 1000),
            }[name]

        def holds(finding: dict[str, Any]) -> bool:
            for name, condition in criterion.items():
                value = field(finding, name)
                if "Equals" in condition and value not in condition["Equals"]:
                    return False
                if "GreaterThanOrEqual" in condition and value < condition["GreaterThanOrEqual"]:
                    return False
            return True

        return [finding for finding in self.threats if holds(finding)]

    def list_findings(self, **kwargs: Any) -> dict[str, Any]:
        if "DetectorId" not in kwargs:
            return self._list_vulnerabilities(**kwargs)
        self._enter("guardduty.list_findings", kwargs)
        assert kwargs["DetectorId"] == self.detector and kwargs["MaxResults"] <= 50  # noqa: S101
        found = self._threats_matching(kwargs["FindingCriteria"]["Criterion"])
        if kwargs.get("SortCriteria") == {"AttributeName": "severity", "OrderBy": "DESC"}:
            found = sorted(found, key=lambda finding: -finding["Severity"])
        page, token = self._page(found, kwargs["MaxResults"], kwargs.get("NextToken"))
        return {"FindingIds": [finding["Id"] for finding in page], **({"NextToken": token} if token else {})}

    def get_findings(self, **kwargs: Any) -> dict[str, Any]:
        if "DetectorId" not in kwargs:
            return self._get_control_findings(**kwargs)
        self._enter("guardduty.get_findings", kwargs)
        assert len(kwargs["FindingIds"]) <= 50  # noqa: S101
        return {"Findings": [finding for finding in self.threats if finding["Id"] in kwargs["FindingIds"]]}

    def get_findings_statistics(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("get_findings_statistics", kwargs)
        assert kwargs["GroupBy"] == "SEVERITY" and "FindingStatisticTypes" not in kwargs  # noqa: S101
        by_severity: dict[float, int] = {}
        for finding in self._threats_matching(kwargs["FindingCriteria"]["Criterion"]):
            by_severity[finding["Severity"]] = by_severity.get(finding["Severity"], 0) + 1
        groups = [{"Severity": severity, "TotalFindings": count} for severity, count in sorted(by_severity.items())]
        return {"FindingStatistics": {"GroupedBySeverity": groups}}

    # --- AWS Security Hub ---------------------------------------------------------------------------

    def _get_control_findings(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("securityhub.get_findings", kwargs)
        if not self.security_hub:
            raise client_error("InvalidAccessException", "GetFindings")
        filters = kwargs["Filters"]
        assert all(len(values) <= 20 for values in filters.values()) and kwargs["MaxResults"] <= 100  # noqa: S101
        states = [f["Value"] for f in filters.get("RecordState", [])]
        resources = [f["Value"] for f in filters.get("ResourceId", [])]
        found = [
            finding
            for finding in self.controls
            if (not states or finding["RecordState"] in states)
            and (not resources or any(r["Id"] in resources for r in finding["Resources"]))
        ]
        page, token = self._page(found, kwargs["MaxResults"], kwargs.get("NextToken"))
        return {"Findings": page, **({"NextToken": token} if token else {})}

    # --- Amazon Inspector ---------------------------------------------------------------------------

    @staticmethod
    def _wanted(criteria: dict[str, Any], name: str) -> list[str]:
        return [f["value"] for f in criteria.get(name, []) if f["comparison"] == "EQUALS"]

    def list_coverage(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("list_coverage", kwargs)
        criteria = kwargs["filterCriteria"]
        repositories, tags = self._wanted(criteria, "ecrRepositoryName"), self._wanted(criteria, "ecrImageTags")
        accounts = self._wanted(criteria, "accountId")
        found = [
            covered
            for covered in self.coverage
            if covered["repository"] in repositories
            and (not tags or set(tags) & set(covered["tags"]))
            and (not accounts or covered.get("account", self.account_id) in accounts)
        ]
        page, token = self._page(found, kwargs["maxResults"], kwargs.get("nextToken"))
        resources = [
            {
                "resourceType": "AWS_ECR_CONTAINER_IMAGE",
                "accountId": c.get("account", self.account_id),
                "resourceId": (
                    f"arn:aws:ecr:{self.region}:{c.get('account', self.account_id)}:"
                    f"repository/{c['repository']}/{c['digest']}"
                ),
                "scanStatus": {"statusCode": c.get("status", "ACTIVE"), "reason": c.get("reason", "SUCCESSFUL")},
            }
            for c in page
        ]
        return {"coveredResources": resources, **({"nextToken": token} if token else {})}

    def _list_vulnerabilities(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("inspector2.list_findings", kwargs)
        criteria = kwargs["filterCriteria"]
        repositories = self._wanted(criteria, "ecrImageRepositoryName")
        tags, digests = self._wanted(criteria, "ecrImageTags"), self._wanted(criteria, "ecrImageHash")
        severities, statuses = self._wanted(criteria, "severity"), self._wanted(criteria, "findingStatus")
        accounts = self._wanted(criteria, "awsAccountId")
        found = [
            finding
            for finding in self.vulnerabilities
            if finding["repository"] in repositories
            and (not tags or finding.get("tag") in tags)
            and (not digests or finding.get("digest") in digests)
            and finding["severity"] in severities
            and finding.get("status", "ACTIVE") in statuses
            and (not accounts or finding.get("account", self.account_id) in accounts)
        ]
        page, token = self._page(found, kwargs["maxResults"], kwargs.get("nextToken"))
        findings = [
            {
                "findingArn": f"arn:aws:inspector2:{self.region}:{self.account_id}:finding/{f['id']}",
                "type": "PACKAGE_VULNERABILITY",
                "title": f"{f['id']} - openssl",
                "severity": f["severity"],
                "status": f.get("status", "ACTIVE"),
                "packageVulnerabilityDetails": {"vulnerabilityId": f["id"]},
            }
            for f in page
        ]
        return {"findings": findings, **({"nextToken": token} if token else {})}

    # --- IAM Access Analyzer, and the lists that are read through a paginator --------------------------

    def get_paginator(self, operation: str) -> Any:
        fake = self

        class Pages:
            def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
                fake._enter(operation, kwargs)
                if operation == "list_analyzers":
                    return [{"analyzers": list(fake.analyzers)}]
                if operation == "list_role_policies":
                    return [{"PolicyNames": list(fake.inline.get(kwargs["RoleName"], {}))}]
                if operation == "list_attached_role_policies":
                    arns = list(fake.attached.get(kwargs["RoleName"], {}))
                    return [
                        {"AttachedPolicies": [{"PolicyName": arn.rsplit("/", 1)[-1], "PolicyArn": arn} for arn in arns]}
                    ]
                raise AssertionError(f"unexpected paginator {operation}")

        if operation in ("list_analyzers", "list_role_policies", "list_attached_role_policies"):
            return Pages()
        raise AssertionError(f"unexpected paginator {operation}")

    def list_findings_v2(self, **kwargs: Any) -> dict[str, Any]:
        """The active findings about roles, and with a ``resource`` criterion only those about its ARNs.

        ``resource`` is a filter key of the operation (IAM User Guide, "IAM
        Access Analyzer filter keys"), and a criterion takes up to 20 values.
        ``refuses_resource``: an analyzer that answers such a request with a
        validation error.
        """
        self._enter("list_findings_v2", kwargs)
        criteria = dict(kwargs["filter"])
        resources = criteria.pop("resource", None)
        assert criteria == {"resourceType": {"eq": ["AWS::IAM::Role"]}, "status": {"eq": ["ACTIVE"]}}  # noqa: S101
        active = [f for f in self.access_findings if f.get("status", "ACTIVE") == "ACTIVE"]
        if resources is not None:
            assert set(resources) == {"eq"} and 1 <= len(resources["eq"]) <= 20  # noqa: S101
            if getattr(self, "refuses_resource", False):
                raise client_error("ValidationException", "ListFindingsV2", 400)
            active = [f for f in active if f.get("resource") in resources["eq"]]
        page, token = self._page(active, kwargs["maxResults"], kwargs.get("nextToken"))
        return {"findings": page, **({"nextToken": token} if token else {})}

    # --- AWS Config -----------------------------------------------------------------------------------

    def describe_configuration_recorder_status(self) -> dict[str, Any]:
        self._enter("describe_configuration_recorder_status", {})
        return {"ConfigurationRecordersStatus": [{"name": "default", "recording": True}] if self.recording else []}

    def get_compliance_details_by_resource(self, ResourceType: str, ResourceId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_compliance_details_by_resource", {"ResourceType": ResourceType, "ResourceId": ResourceId})
        assert ResourceType == "AWS::BedrockAgentCore::Runtime"  # noqa: S101
        return {"EvaluationResults": list(self.rule_results.get(ResourceId, []))}

    # --- IAM ------------------------------------------------------------------------------------------

    def get_role_policy(self, RoleName: str, PolicyName: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_role_policy", {"RoleName": RoleName, "PolicyName": PolicyName})
        return {"RoleName": RoleName, "PolicyName": PolicyName, "PolicyDocument": self.inline[RoleName][PolicyName]}

    def _attached_document(self, arn: str) -> Any:
        return next(documents[arn] for documents in self.attached.values() if arn in documents)

    def get_policy(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("iam.get_policy", kwargs)
        self._attached_document(kwargs["PolicyArn"])
        return {"Policy": {"Arn": kwargs["PolicyArn"], "DefaultVersionId": "v3"}}

    def get_policy_version(self, PolicyArn: str, VersionId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_policy_version", {"PolicyArn": PolicyArn, "VersionId": VersionId})
        assert VersionId == "v3"  # noqa: S101
        return {"PolicyVersion": {"Document": self._attached_document(PolicyArn), "VersionId": VersionId}}

    # --- the stores -----------------------------------------------------------------------------------

    def get_bucket_tagging(self, Bucket: str, ExpectedBucketOwner: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_bucket_tagging", {"Bucket": Bucket, "ExpectedBucketOwner": ExpectedBucketOwner})
        if ExpectedBucketOwner != self.account_id or Bucket not in self.buckets:
            raise client_error("AccessDenied", "GetBucketTagging", 403)
        tags = self.buckets[Bucket]
        if tags is None:
            raise client_error("NoSuchTagSet", "GetBucketTagging", 404)
        return {"TagSet": [{"Key": key, "Value": value} for key, value in tags.items()]}

    def list_tags_for_resource(self, **kwargs: Any) -> dict[str, Any]:
        """The three operations of this name, told apart as the SDK does: by the parameter and by the ARN.

        The control plane of Amazon Bedrock takes ``resourceARN`` and serves
        models, guardrails and jobs. It does not serve a knowledge base:
        the ARN is outside what the operation accepts, and the answer is a
        validation error. A knowledge base's tags are read from Agents for
        Amazon Bedrock, which takes ``resourceArn`` and answers a map, as
        the control plane of Amazon Bedrock AgentCore does for a Memory.
        """
        if "resourceARN" in kwargs:
            arn = kwargs["resourceARN"]
            self._enter("bedrock.control.list_tags_for_resource", kwargs)
            if ":knowledge-base/" in arn:
                raise client_error("ValidationException", "ListTagsForResource", 400)
            raise self._not_here("ListTagsForResource")  # this account holds no model, guardrail or job tags
        arn = kwargs["resourceArn"]
        if ":knowledge-base/" in arn:
            self._enter("bedrock_agent.list_tags_for_resource", kwargs)
            if arn not in self.knowledge_bases:
                raise self._not_here("ListTagsForResource")
            return {"tags": dict(self.knowledge_bases[arn])}
        memory = next((m for m in self.memories.values() if m["arn"] == arn), None)
        self._enter("memory.list_tags_for_resource", kwargs)
        if memory is None:
            raise self._not_here("ListTagsForResource")
        return {"tags": dict(memory.get("tags", {}))}

    def get_memory(self, **kwargs: Any) -> dict[str, Any]:
        self._enter("get_memory", kwargs)
        memory = self.memories.get(kwargs["memoryId"])
        if memory is None:
            raise client_error("ResourceNotFoundException", "GetMemory", 404)
        if memory.get("needs_key") and kwargs.get("view") != "without_decryption":
            raise client_error("AccessDeniedException", "GetMemory", 403)
        return {"memory": {key: value for key, value in memory.items() if key not in ("tags", "needs_key")}}

    def get_guardrail(self, **kwargs: Any) -> dict[str, Any]:
        identifier = kwargs["guardrailIdentifier"]
        self._enter("cell.get_guardrail", kwargs)
        if identifier not in self.guardrails:
            raise self._not_here("GetGuardrail")
        return dict(self.guardrails[identifier])


class FakeOrganization:
    """The part of an organization that the portal reads: targets, their parents, and the policies on them.

    Every policy the organization owns carries its ARN, as the service
    returns it: the account in that ARN is the organization's management
    account (``management``). The management account itself is a target
    too, directly under the root.
    """

    ORGANIZATION = "o-ab12cd34ef"

    def __init__(self, *accounts: str, management: str = "666666666666") -> None:
        """An organization whose accounts sit in one organizational unit under the root."""
        self.management = management
        self.parents: dict[str, tuple[str, str]] = {
            "ou-ab12-workloads": ("r-ab12", "ROOT"),
            management: ("r-ab12", "ROOT"),
        }
        self.attached: dict[str, list[dict[str, Any]]] = {
            "ou-ab12-workloads": [self.full_access()],
            "r-ab12": [self.full_access()],
            management: [self.full_access()],
        }
        for account in accounts:
            self.parents[account] = ("ou-ab12-workloads", "ORGANIZATIONAL_UNIT")
            self.attached[account] = [self.full_access()]
        self.contents: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: dict[str, Exception] = {}

    @staticmethod
    def full_access() -> dict[str, Any]:
        return {
            "Id": "p-FullAWSAccess",
            "Arn": "arn:aws:organizations::aws:policy/service_control_policy/p-FullAWSAccess",
            "Name": "FullAWSAccess",
            "Type": "SERVICE_CONTROL_POLICY",
            "AwsManaged": True,
        }

    def attach(self, target: str, policy_id: str, name: str, content: str) -> None:
        arn = f"arn:aws:organizations::{self.management}:policy/{self.ORGANIZATION}/service_control_policy/{policy_id}"
        summary = {"Id": policy_id, "Arn": arn, "Name": name, "Type": "SERVICE_CONTROL_POLICY", "AwsManaged": False}
        self.attached.setdefault(target, []).append(summary)
        self.contents[policy_id] = content

    def _enter(self, operation: str, arguments: dict[str, Any]) -> None:
        self.calls.append((operation, arguments))
        if operation in self.fail:
            raise self.fail[operation]

    def get_paginator(self, operation: str) -> Any:
        fake = self

        class Pages:
            def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
                fake._enter(operation, kwargs)
                if operation == "list_policies_for_target":
                    assert kwargs["Filter"] == "SERVICE_CONTROL_POLICY"  # noqa: S101
                    if kwargs["TargetId"] not in fake.attached:
                        raise client_error("TargetNotFoundException", "ListPoliciesForTarget")
                    return [{"Policies": list(fake.attached[kwargs["TargetId"]])}]
                assert operation == "list_parents"  # noqa: S101
                if kwargs["ChildId"] not in fake.parents:
                    raise client_error("ChildNotFoundException", "ListParents")
                parent, kind = fake.parents[kwargs["ChildId"]]
                return [{"Parents": [{"Id": parent, "Type": kind}]}]

        return Pages()

    def describe_policy(self, PolicyId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("describe_policy", {"PolicyId": PolicyId})
        if PolicyId not in self.contents:
            # As for an AWS managed policy, which the portal's role may not read.
            raise client_error("AccessDeniedException", "DescribePolicy")
        return {"Policy": {"PolicySummary": {"Id": PolicyId}, "Content": self.contents[PolicyId]}}
