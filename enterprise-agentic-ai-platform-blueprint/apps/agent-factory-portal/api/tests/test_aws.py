# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS access modules against botocore Stubber (no network)."""

from __future__ import annotations

import datetime as dt
from threading import Barrier
from unittest.mock import Mock

import boto3
import pytest
from botocore import endpoint
from botocore.awsrequest import AWSResponse
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError
from botocore.stub import Stubber

from portal_api.aws import agentcore, cloudwatch, deadline, guardrails, parallel, registry, session
from portal_api.aws.cache import TTLCache
from portal_api.aws.session import AwsClients, error_code
from portal_api.config import load_settings
from tests.conftest import BASE_ENV, CELL_ACCOUNT, PLATFORM_ACCOUNT, REGION, T0, FakeClient

CREDS = {"aws_access_key_id": "test", "aws_secret_access_key": "test"}


def _client(service: str):
    return boto3.client(service, region_name=REGION, **CREDS)


def test_the_policies_of_an_engine_are_read_with_their_statement_in_whichever_form_it_is_stored():
    """POLICY-1. The pinned SDK models a policy's definition as one of cedar, policy and policyGeneration."""
    client = _client("bedrock-agentcore-control")
    definition = client.meta.service_model.shape_for("PolicyDefinition")
    assert sorted(definition.members) == ["cedar", "policy", "policyGeneration"]
    assert list(definition.members["cedar"].members) == list(definition.members["policy"].members) == ["statement"]
    assert "statement" not in definition.members["policyGeneration"].members
    assert agentcore.STATEMENT_FORMS == ("cedar", "policy")
    engine = "ws1_engine-klmnopqrst"
    permit = 'permit(principal, action == AgentCore::Action::"tool-echo", resource);'
    forbid = 'forbid (principal, action == AgentCore::Action::"tool-echo", resource) when guardrails { "pii" };'

    def stored(name: str, definition: dict) -> dict:
        policy_id = f"{name}-abcdefghij"
        arn = f"arn:aws:bedrock-agentcore:{REGION}:{CELL_ACCOUNT}:policy-engine/{engine}/policy/{policy_id}"
        return {
            "policyId": policy_id,
            "name": name,
            "policyEngineId": engine,
            "createdAt": T0,
            "updatedAt": T0,
            "policyArn": arn,
            "status": "ACTIVE",
            "definition": definition,
            "statusReasons": [],
        }

    listed = [
        stored("as_cedar", {"cedar": {"statement": permit}}),
        stored("as_policy", {"policy": {"statement": forbid}}),
        stored(
            "generated",
            {
                "policyGeneration": {
                    "policyGenerationId": "gen-abcdefghij",
                    "policyGenerationAssetId": "asset-abcdefghij",
                }
            },
        ),
    ]
    with Stubber(client) as stub:
        stub.add_response("list_policies", {"policies": listed}, {"policyEngineId": engine})
        # Only the one whose list entry holds no statement is read on its own.
        stub.add_response(
            "get_policy",
            stored("generated", {"policy": {"statement": forbid}}),
            {"policyEngineId": engine, "policyId": "generated-abcdefghij"},
        )
        policies = agentcore.list_policies(client, engine)
        stub.assert_no_pending_responses()
    assert [agentcore.policy_statement(policy) for policy in policies] == [
        ("cedar", permit),
        ("policy", forbid),
        ("policy", forbid),
    ]
    # What holds no statement says so, whatever form it is in.
    for odd in (
        None,
        {},
        {"definition": None},
        {"definition": {"policyGeneration": {}}},
        {"definition": {"cedar": {}}},
    ):
        assert agentcore.policy_statement(odd) == (None, "")


def test_registry_service_is_available_in_the_pinned_sdk():
    operations = set(_client("agent-registry-control").meta.service_model.operation_names)
    assert {"ListRegistryRecords", "GetRegistryRecord"} <= operations


@pytest.mark.parametrize("interval", [0, 667])
def test_reader_paces_registry_http_attempts_including_retries_only_for_get(monkeypatch, interval):
    now = 100.0
    attempts = []
    responses = iter([429, 200, 200, 200, 200])

    def advance(seconds):
        nonlocal now
        now += seconds

    def respond(request, **_):
        attempts.append(now)
        status = next(responses)
        raw = Mock()
        raw.stream.return_value = [b"{}"]
        return AWSResponse(
            request.url, status, {"x-amzn-errortype": "ThrottlingException"} if status == 429 else {}, raw
        )

    monkeypatch.setattr(session, "monotonic", lambda: now)
    monkeypatch.setattr(session, "sleep", advance)
    clients = AwsClients(session=boto3.session.Session(region_name=REGION, **CREDS), registry_get_interval_ms=interval)
    client = clients.platform("agent-registry-control", REGION)
    assert clients.platform("agent-registry-control", REGION) is client
    client.meta.events.register("before-send", respond)
    # The standard SDK retry handler processes a real modeled 429. Skip only its random
    # backoff, so the worst-case zero-backoff retry must still obey the portal's spacing.
    monkeypatch.setattr(endpoint.time, "sleep", lambda _: None)
    args = {"registryId": "REGISTRYID000001", "recordId": "recAAAAAAAAA1"}
    client.get_registry_record(**args)
    client.list_registry_records(registryId=args["registryId"])
    client.get_registry_record(**args)
    advance(10)
    client.get_registry_record(**args)
    step = interval / 1000
    assert attempts == pytest.approx([100, 100 + step, 100 + step, 100 + 2 * step, 110 + 2 * step])


def test_registry_list_records_paginates_and_fetches_descriptors():
    client = _client("agent-registry-control")
    arn = f"arn:aws:agent-registry:{REGION}:{PLATFORM_ACCOUNT}:registry/REGISTRYID000001"

    def summary(record_id: str) -> dict:
        return {
            "registryArn": arn,
            "recordArn": f"{arn}/record/{record_id}",
            "recordId": record_id,
            "name": record_id,
            "recordType": "CUSTOM",
            "recordVersion": "1.0.0",
            "status": "APPROVED",
            "createdAt": T0,
            "updatedAt": T0,
        }

    with Stubber(client) as stub:
        stub.add_response(
            "list_registry_records",
            {"registryRecords": [summary("recAAAAAAAAA1")], "nextToken": "n" * 40},
            {"registryId": "REGISTRYID000001"},
        )
        stub.add_response(
            "list_registry_records",
            {"registryRecords": [summary("recAAAAAAAAA2")]},
            {"registryId": "REGISTRYID000001", "nextToken": "n" * 40},
        )
        for record_id in ("recAAAAAAAAA1", "recAAAAAAAAA2"):
            stub.add_response(
                "get_registry_record",
                {**summary(record_id), "descriptors": {"custom": {"data": '{"schemaVersion":"s/1"}'}}},
                {"registryId": "REGISTRYID000001", "recordId": record_id},
            )
        # Fetches run on a pool; Stubber is strict about order, so run them in sequence here.
        import portal_api.aws.registry as module

        original = module.pmap
        module.pmap = lambda fn, items, max_workers=8: [fn(i) for i in items]
        try:
            records = registry.list_records(client, "REGISTRYID000001")
        finally:
            module.pmap = original
        stub.assert_no_pending_responses()
    assert [r["recordId"] for r in records] == ["recAAAAAAAAA1", "recAAAAAAAAA2"]
    assert all(r["descriptors"]["custom"]["data"] for r in records)
    assert all("ResponseMetadata" not in r for r in records)


@pytest.mark.parametrize("lookup", ["list_records", "get_records"])
def test_bulk_registry_reads_use_two_workers_and_preserve_partial_results(monkeypatch, lookup):
    ids = ["first", "second", "unreadable", "last"]
    summaries = [{"recordId": record_id} for record_id in ids]
    first_pair = Barrier(2, timeout=5)
    pool = Mock(wraps=parallel.ThreadPoolExecutor)
    monkeypatch.setattr(parallel, "ThreadPoolExecutor", pool)

    def read(**params):
        assert params["registryId"] == "registry"
        record_id = params["recordId"]
        if record_id in ids[:2]:
            first_pair.wait()  # Both reads must be in flight together.
        if record_id == "unreadable":
            raise RuntimeError("unavailable")
        return {"recordId": record_id, "name": record_id, "ResponseMetadata": {}}

    client = FakeClient({"list_registry_records": [{"registryRecords": summaries}], "get_registry_record": read})
    full = {i: {"recordId": i, "name": i} for i in ids if i != "unreadable"}
    if lookup == "list_records":
        records = registry.list_records(client, "registry")
        assert records == [full.get(s["recordId"], s) for s in summaries]
        assert [r["recordId"] for r in records if isinstance(r, registry.UnreadRecord)] == ["unreadable"]
    else:
        assert registry.get_records(client, "registry", ids) == full
    assert pool.call_count == 1
    assert pool.call_args.kwargs["max_workers"] == 2
    assert sorted(params["recordId"] for name, params in client.calls if name == "get_registry_record") == sorted(ids)


def test_describe_alarms_uses_the_prefix_and_both_alarm_types():
    client = _client("cloudwatch")
    with Stubber(client) as stub:
        stub.add_response(
            "describe_alarms",
            {
                "MetricAlarms": [{"AlarmName": "agenticai-nonprod-ws1-travel-agent-errors", "StateValue": "OK"}],
                "CompositeAlarms": [{"AlarmName": "agenticai-nonprod-ws1-travel-agent-health", "StateValue": "ALARM"}],
            },
            {"AlarmNamePrefix": "agenticai-nonprod-ws1-travel-agent", "AlarmTypes": ["MetricAlarm", "CompositeAlarm"]},
        )
        alarms = cloudwatch.describe_alarms(client, "agenticai-nonprod-ws1-travel-agent")
        stub.assert_no_pending_responses()
    assert [a["StateValue"] for a in alarms] == ["OK", "ALARM"]


def test_entered_alarm_since_reads_state_update_history():
    since, until = T0, T0 + dt.timedelta(hours=24)
    expected = {
        "AlarmName": "a-1",
        "AlarmTypes": ["MetricAlarm", "CompositeAlarm"],
        "HistoryItemType": "StateUpdate",
        "StartDate": since,
        "EndDate": until,
    }
    for summaries, outcome in [
        (["Alarm updated from OK to ALARM", "Alarm updated from ALARM to OK"], True),
        (["Alarm updated from INSUFFICIENT_DATA to OK"], False),
        ([], False),
    ]:
        client = _client("cloudwatch")
        with Stubber(client) as stub:
            stub.add_response(
                "describe_alarm_history",
                {"AlarmHistoryItems": [{"AlarmName": "a-1", "HistorySummary": s} for s in summaries]},
                expected,
            )
            assert cloudwatch.entered_alarm_since(client, "a-1", since, until) is outcome


def test_get_metric_data_sums_series_per_day_and_averages_latency():
    day = dt.datetime(2026, 1, 15, tzinfo=dt.UTC)
    client = FakeClient(
        {
            "get_metric_data": [
                {
                    "MetricDataResults": [
                        {"Id": "m_invocations", "Timestamps": [day], "Values": [3.0]},
                        {"Id": "m_invocations", "Timestamps": [day], "Values": [2.0]},
                        {"Id": "m_latency", "Timestamps": [day], "Values": [100.0]},
                        {"Id": "m_latency", "Timestamps": [day], "Values": [300.0]},
                    ]
                }
            ]
        }
    )
    series = cloudwatch.get_metric_data(client, [{"Id": "m_invocations"}], day, day + dt.timedelta(days=1))
    assert series == {"m_invocations": {"2026-01-15": 5.0}, "m_latency": {"2026-01-15": 200.0}}


def test_guardrails_are_filtered_by_tag():
    summaries = [
        {"id": "aaa111", "arn": "arn:aws:bedrock:eu-west-1:111111111111:guardrail/aaa111", "name": "tagged"},
        {"id": "bbb222", "arn": "arn:aws:bedrock:eu-west-1:111111111111:guardrail/bbb222", "name": "untagged"},
        {"id": "ccc333", "arn": "arn:aws:bedrock:eu-west-1:111111111111:guardrail/ccc333", "name": "other-value"},
    ]
    tags = {
        summaries[0]["arn"]: [{"key": "agenticai:blueprint", "value": "true"}],
        summaries[1]["arn"]: [],
        summaries[2]["arn"]: [{"key": "agenticai:blueprint", "value": "false"}],
    }
    client = FakeClient(
        {
            "list_guardrails": [{"guardrails": summaries}],
            "list_tags_for_resource": lambda resourceARN: {"tags": tags[resourceARN]},  # noqa: N803
        }
    )
    assert [g["id"] for g in guardrails.list_tagged(client, "agenticai:blueprint", "true")] == ["aaa111"]


def test_guardrails_without_a_tag_key_lists_all_and_reads_no_tags():
    summaries = [{"id": "aaa111", "arn": "arn-1", "name": "one"}, {"id": "bbb222", "arn": "arn-2", "name": "two"}]
    client = FakeClient({"list_guardrails": [{"guardrails": summaries}]})
    assert [g["id"] for g in guardrails.list_tagged(client, "", "")] == ["aaa111", "bbb222"]
    assert "list_tags_for_resource" not in [name for name, _ in client.calls]


def test_cell_credentials_are_assumed_with_external_id_and_cached_until_near_expiry():
    settings = load_settings(BASE_ENV)
    cell = settings.cells[0]
    clients = AwsClients(session=boto3.session.Session(region_name=REGION, **CREDS), home_region=REGION)
    sts = clients.platform("sts", REGION)

    def credentials(key: str, minutes: int) -> dict:
        return {
            "Credentials": {
                "AccessKeyId": key,
                "SecretAccessKey": "s" * 40,
                "SessionToken": "t" * 40,
                "Expiration": dt.datetime.now(dt.UTC) + dt.timedelta(minutes=minutes),
            }
        }

    expected = {
        "RoleArn": f"arn:aws:iam::{CELL_ACCOUNT}:role/agenticai-portal-reader",
        "RoleSessionName": "portal-reader",
        "DurationSeconds": 900,
        "ExternalId": "portal-ext-id",
    }
    with Stubber(sts) as stub:
        stub.add_response("assume_role", credentials("ASIAFIRSTFIRSTFIRST1", 4), expected)
        stub.add_response("assume_role", credentials("ASIASECONDSECONDSEC2", 15), expected)
        first = clients.cell(cell, "cloudwatch")  # expires inside the refresh margin
        second = clients.cell(cell, "cloudwatch")  # so this assumes again
        third = clients.cell(cell, "cloudwatch")  # and this reuses the cached session
        stub.assert_no_pending_responses()
    assert first is not second
    assert second is third
    assert second.meta.region_name == REGION


def test_cell_without_external_id_omits_it():
    settings = load_settings(BASE_ENV)
    clients = AwsClients(session=boto3.session.Session(region_name=REGION, **CREDS), home_region=REGION)
    sts = clients.platform("sts", REGION)
    with Stubber(sts) as stub:
        stub.add_response(
            "assume_role",
            {
                "Credentials": {
                    "AccessKeyId": "ASIAFIRSTFIRSTFIRST1",
                    "SecretAccessKey": "s" * 40,
                    "SessionToken": "t" * 40,
                    "Expiration": dt.datetime.now(dt.UTC) + dt.timedelta(minutes=15),
                }
            },
            {
                "RoleArn": settings.cells[1].reader_role_arn,
                "RoleSessionName": "portal-reader",
                "DurationSeconds": 900,
            },
        )
        clients.cell(settings.cells[1], "logs")
        stub.assert_no_pending_responses()


def test_ttl_cache_expires_and_never_caches_failures():
    now = [0.0]
    cache = TTLCache(clock=lambda: now[0])
    calls = []

    def loader():
        calls.append(1)
        return len(calls)

    assert cache.get_or_load("k", 30, loader) == 1
    assert cache.get_or_load("k", 30, loader) == 1
    now[0] = 31
    assert cache.get_or_load("k", 30, loader) == 2
    assert cache.get_or_load("off", 0, loader) == 3
    assert cache.get_or_load("off", 0, loader) == 4

    def failing():
        raise RuntimeError("boom")

    for _ in range(2):
        try:
            cache.get_or_load("bad", 30, failing)
        except RuntimeError:
            pass
    assert cache.get_or_load("bad", 30, lambda: "ok") == "ok"


def test_ttl_cache_keeps_a_value_for_the_time_the_value_itself_asks_for():
    now = [0.0]
    cache = TTLCache(clock=lambda: now[0])
    answers = iter(["could not read", "read", "read again", "nothing", "after nothing"])

    def loader():
        return next(answers)

    def lifetime(value: str) -> float:
        return {"could not read": 60, "nothing": 0}.get(value, 10_000)

    # An answer that says it could not read is kept for its own, shorter time.
    assert cache.get_or_load("k", 900, loader, ttl_for=lifetime) == "could not read"
    now[0] = 59
    assert cache.get_or_load("k", 900, loader, ttl_for=lifetime) == "could not read"
    now[0] = 61
    assert cache.get_or_load("k", 900, loader, ttl_for=lifetime) == "read"
    # Twin: a good answer is kept for the whole time, and never longer than it, whatever it asks for.
    now[0] = 61 + 899
    assert cache.get_or_load("k", 900, loader, ttl_for=lifetime) == "read"
    now[0] = 61 + 901
    assert cache.get_or_load("k", 900, loader, ttl_for=lifetime) == "read again"
    # A value that asks for no time is not kept, and what it replaced is not served after it.
    assert cache.get_or_load("k", 900, loader, refresh=True, ttl_for=lifetime) == "nothing"
    assert cache.get_or_load("k", 900, loader, ttl_for=lifetime) == "after nothing"
    # With the cache off nothing is kept, whatever the value asks for.
    off = iter([1, 2])
    assert cache.get_or_load("off", 0, lambda: next(off), ttl_for=lambda _: 900) == 1
    assert cache.get_or_load("off", 0, lambda: next(off), ttl_for=lambda _: 900) == 2


def test_error_code_never_returns_the_message():
    from botocore.exceptions import ClientError

    error = ClientError({"Error": {"Code": "AccessDenied", "Message": "arn:aws:iam::111111111111:role/x"}}, "Op")
    assert error_code(error) == "AccessDenied"
    assert error_code(ValueError("secret")) == "ValueError"


# --- lifecycle: retire, and review attestations in the audit table --------------------------------


def test_the_pinned_sdk_knows_the_retired_status_and_its_reason():
    model = _client("agent-registry-control").meta.service_model.operation_model("UpdateRegistryRecordStatus")
    members = model.input_shape.members
    assert {"registryId", "recordId", "status", "statusReason"} <= set(members)
    assert "DEPRECATED" in members["status"].enum


def test_retire_sends_the_status_call_the_sdk_accepts():
    from portal_api.actions import approver

    client = _client("agent-registry-control")
    arn = f"arn:aws:agent-registry:{REGION}:{PLATFORM_ACCOUNT}:registry/REGISTRYID000001"
    with Stubber(client) as stub:
        stub.add_response(
            "update_registry_record_status",
            {
                "registryArn": arn,
                "recordArn": f"{arn}/record/recAAAAAAAAA1",
                "recordId": "recAAAAAAAAA1",
                "status": "DEPRECATED",
                "statusReason": "x" * 255,
                "updatedAt": T0,
            },
            {
                "registryId": "REGISTRYID000001",
                "recordId": "recAAAAAAAAA1",
                "status": "DEPRECATED",
                "statusReason": "x" * 255,  # cut to what the registry stores
            },
        )
        # A change that is taken at once reads nothing: the stub holds no answer for a read.
        approver.set_status(
            client, "REGISTRYID000001", "recAAAAAAAAA1", "DEPRECATED", "x" * 1000, as_decided=lambda record: True
        )
        stub.assert_no_pending_responses()


def test_the_pinned_sdk_does_not_send_a_status_change_again_after_a_conflict():
    """Which is why the approver function does it itself (``approver.set_status``)."""
    from botocore.awsrequest import AWSResponse
    from botocore.retries import standard

    from portal_api.actions import approver
    from portal_api.aws.session import BOTO_CONFIG

    assert BOTO_CONFIG.retries["mode"] == "standard"
    model = _client("agent-registry-control").meta.service_model.operation_model("UpdateRegistryRecordStatus")
    (conflict,) = [shape for shape in model.error_shapes if shape.name == approver.CONFLICT]
    assert conflict.metadata["error"]["httpStatusCode"] == 409 and "retryable" not in conflict.metadata

    def sent_again_by_the_sdk(code: str, status: int) -> bool:
        context = standard.RetryContext(
            attempt_number=1,
            operation_model=model,
            parsed_response={"Error": {"Code": code, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": status}},
            http_response=AWSResponse("https://registry.invalid", status, {}, None),
        )
        return standard.StandardRetryConditions().is_retryable(context)

    assert not sent_again_by_the_sdk(approver.CONFLICT, 409)
    # The check does tell the two apart: an answer that says to slow down is the SDK's to repeat.
    assert sent_again_by_the_sdk("ThrottlingException", 429)


def test_a_conflict_as_the_pinned_sdk_raises_it_is_sent_again_while_the_record_is_as_decided():
    from portal_api.actions import approver

    client = _client("agent-registry-control")
    arn = f"arn:aws:agent-registry:{REGION}:{PLATFORM_ACCOUNT}:registry/REGISTRYID000001"
    ids = {"registryId": "REGISTRYID000001", "recordId": "recAAAAAAAAA1"}
    change = {**ids, "status": "APPROVED", "statusReason": "Reviewed."}
    record = {
        "registryArn": arn,
        "recordArn": f"{arn}/record/recAAAAAAAAA1",
        "recordId": "recAAAAAAAAA1",
        "name": "agent-ws1-travel-agent-nonprod",
        "recordType": "CUSTOM",
        "status": "PENDING_APPROVAL",
        "createdAt": T0,
        "updatedAt": T0,
    }
    taken = {
        "registryArn": arn,
        "recordArn": f"{arn}/record/recAAAAAAAAA1",
        "recordId": "recAAAAAAAAA1",
        "status": "APPROVED",
        "statusReason": "Reviewed.",
        "updatedAt": T0,
    }
    pauses: list[float] = []
    seen: list[str] = []

    def as_decided(read: dict) -> bool:
        seen.append(read["status"])
        return read["status"] == "PENDING_APPROVAL"

    with Stubber(client) as stub:
        # The code and the status the service's model gives the error, and the words that were measured.
        stub.add_client_error(
            "update_registry_record_status",
            service_error_code="ConflictException",
            service_message="Concurrent update detected. Please retry.",
            http_status_code=409,
            expected_params=change,
        )
        stub.add_response("get_registry_record", record, ids)
        stub.add_response("get_registry_record", record, ids)
        stub.add_response("update_registry_record_status", taken, change)
        approver.set_status(
            client,
            ids["registryId"],
            ids["recordId"],
            "APPROVED",
            "Reviewed.",
            as_decided=as_decided,
            sleep=pauses.append,
        )
        stub.assert_no_pending_responses()
    assert pauses == [0.4] and seen == ["PENDING_APPROVAL", "PENDING_APPROVAL"]


def _attestation_item(at: str, record_id: str = "recAAAAAAAAA1", sort_key: str | None = None) -> dict:
    return {
        "pk": {"S": "REVIEWS"},
        "sk": {"S": sort_key or f"RECORD#{record_id}"},
        "kind": {"S": "review"},
        "at": {"S": at},
        "record_id": {"S": record_id},
        "next_review_by": {"S": "2027-06-01"},
        "reviewed_by": {"S": "ann-1"},
        "reviewed_by_label": {"S": "Ann Approver"},
        "reviewed_by_role": {"S": "approver"},
        "reason": {"S": "Reviewed."},
        "request_id": {"S": "r1"},
    }


def test_attestations_are_read_page_by_page_with_real_query_requests():
    """Two reads of the one partition: the latest of every record, then the ones written before that."""
    from portal_api.aws import audit

    client = _client("dynamodb")

    def request(prefix: str) -> dict:
        return {
            "TableName": "agenticai-portal-audit-test",
            "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
            "ExpressionAttributeValues": {":pk": {"S": "REVIEWS"}, ":prefix": {"S": prefix}},
            "ConsistentRead": True,
            "ScanIndexForward": False,
        }

    latest, newer, older = "2026-09-01T10:00:00.000000Z", "2026-06-01T10:00:00.000000Z", "2026-01-01T10:00:00.000000Z"
    earlier = {at: _attestation_item(at, sort_key=f"EVENT#{at}#recAAAAAAAAA1") for at in (newer, older)}
    last_key = {"pk": {"S": "REVIEWS"}, "sk": earlier[newer]["sk"]}

    def stub_the_reads(stub: Stubber, pages: int) -> None:
        stub.add_response("query", {"Items": [_attestation_item(latest)]}, request("RECORD#"))
        stub.add_response("query", {"Items": [earlier[newer]], "LastEvaluatedKey": last_key}, request("EVENT#"))
        if pages > 1:
            following = {**request("EVENT#"), "ExclusiveStartKey": last_key}
            stub.add_response("query", {"Items": [earlier[older]]}, following)

    with Stubber(client) as stub:
        stub_the_reads(stub, 2)
        found, truncated = audit.query_attestations(client, "agenticai-portal-audit-test")
        stub.assert_no_pending_responses()
    assert [a.at for a in found] == [latest, newer, older] and truncated is False
    assert (found[0].record_id, found[0].next_review_by, found[0].reviewed_by_label) == (
        "recAAAAAAAAA1",
        "2027-06-01",
        "Ann Approver",
    )

    # Bounded: after the last allowed page of a read it stops, and says that more was left unread.
    with Stubber(client) as stub:
        stub_the_reads(stub, 1)
        found, truncated = audit.query_attestations(client, "agenticai-portal-audit-test", max_pages=1)
        stub.assert_no_pending_responses()
    assert [a.at for a in found] == [latest, newer] and truncated is True


def test_an_attestation_is_written_with_a_put_the_sdk_accepts_and_replaces_only_an_older_one():
    from botocore.exceptions import ClientError

    from portal_api.actions import audit_writer

    client = _client("dynamodb")
    at = "2026-06-01T10:00:00.000000Z"
    expected = {
        "TableName": "agenticai-portal-audit-test",
        "Item": _attestation_item(at),
        # One item for a record. It is written when no attestation is stored or the stored one is older.
        "ConditionExpression": "attribute_not_exists(#at) OR #at < :at",
        "ExpressionAttributeNames": {"#at": "at"},
        "ExpressionAttributeValues": {":at": {"S": at}},
    }
    arguments = {
        "at": at,
        "record_id": "recAAAAAAAAA1",
        "next_review_by": "2027-06-01",
        "reviewed_by": "ann-1",
        "reviewed_by_label": "Ann Approver",
        "reviewed_by_role": "approver",
        "reason": "Reviewed.",
        "request_id": "r1",
    }
    with Stubber(client) as stub:
        stub.add_response("put_item", {}, expected)
        assert audit_writer.put_attestation(client, "agenticai-portal-audit-test", **arguments) is True
        # The condition refused it: what is stored is not older. That is an answer, not a failure.
        stub.add_client_error("put_item", "ConditionalCheckFailedException", expected_params=expected)
        assert audit_writer.put_attestation(client, "agenticai-portal-audit-test", **arguments) is False
        # Anything else is a failure, and is raised.
        stub.add_client_error("put_item", "ProvisionedThroughputExceededException", expected_params=expected)
        try:
            audit_writer.put_attestation(client, "agenticai-portal-audit-test", **arguments)
        except ClientError as exc:
            assert error_code(exc) == "ProvisionedThroughputExceededException"
        else:
            raise AssertionError("a write that failed must not be reported as done")
        stub.assert_no_pending_responses()


@pytest.mark.parametrize("timeout", [ConnectTimeoutError, ReadTimeoutError])
def test_dashboard_policy_facts_retries_only_the_timed_out_read_once(timeout):
    client = Mock()
    client.get_resource_policy.side_effect = [timeout(endpoint_url="example"), {}]
    with deadline.dashboard_budget(20):
        assert agentcore.policy_facts(client, "runtime") == (False, False)
    assert [c.kwargs for c in client.get_resource_policy.call_args_list] == [{"resourceArn": "runtime"}] * 2
    assert [c[0] for c in client.mock_calls] == ["get_resource_policy"] * 2


def test_dashboard_policy_facts_stays_unknown_on_two_timeouts_or_a_denied_read():
    client = Mock()
    client.get_resource_policy.side_effect = ReadTimeoutError(endpoint_url="example")
    with deadline.dashboard_budget(20):
        assert agentcore.policy_facts(client, "runtime") == (None, None)
    assert client.get_resource_policy.call_count == 2
    client.reset_mock()
    client.get_resource_policy.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "GetResourcePolicy"
    )
    with deadline.dashboard_budget(20):
        assert agentcore.policy_facts(client, "runtime") == (None, None)
    client.get_resource_policy.assert_called_once_with(resourceArn="runtime")


def test_policy_read_does_not_retry_outside_dashboard_or_when_the_first_attempt_uses_its_budget(monkeypatch):
    client = Mock()
    client.get_resource_policy.side_effect = ReadTimeoutError(endpoint_url="example")
    assert agentcore.policy_facts(client, "runtime") == (None, None)
    client.get_resource_policy.assert_called_once_with(resourceArn="runtime")
    client.reset_mock()
    clock = Mock(return_value=100)
    monkeypatch.setattr(deadline, "time", Mock(monotonic=clock))

    def timeout(**_):
        clock.return_value = 118
        raise ReadTimeoutError(endpoint_url="example")

    client.get_resource_policy.side_effect = timeout
    with deadline.dashboard_budget(20):
        assert agentcore.policy_facts(client, "runtime") == (None, None)
        with pytest.raises(deadline.ReadDeadlineExceeded):
            deadline.check()
    client.get_resource_policy.assert_called_once_with(resourceArn="runtime")
