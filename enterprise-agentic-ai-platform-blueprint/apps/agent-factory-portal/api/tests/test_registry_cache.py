# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Shared registry cache identity, projections, batch boundaries, failures and scheduled refresh."""

import datetime as dt
import hashlib
import time
import zlib
from dataclasses import replace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

import registry_cache_handler as worker
from portal_api.aws import registry
from portal_api.aws import registry_cache as cache
from portal_api.aws.session import AwsClients
from portal_api.mappers import discovery
from tests import read_scope_world as w
from tests.conftest import T0, FakeClient


class Table:
    def __init__(self):
        self.items = {}
        self.batch_sizes = []

    def batch_get_item(self, RequestItems):  # noqa: N803
        table, spec = next(iter(RequestItems.items()))
        keys = [x["recordKey"]["S"] for x in spec["Keys"]]
        assert len(keys) <= 100 and len(set(keys)) == len(keys)
        self.batch_sizes.append(len(keys))
        return {"Responses": {table: [self.items[k] for k in reversed(keys) if k in self.items]}}

    def put_item(self, TableName, Item):  # noqa: N803
        self.items[Item["recordKey"]["S"]] = Item


def record(i, **extra):
    return {
        "recordId": f"{i:012d}",
        "registryArn": "arn:aws:agent-registry:us-east-1:111111111111:registry/example",
        "recordArn": f"arn:aws:agent-registry:us-east-1:111111111111:registry/example/record/{i:012d}",
        "recordVersion": "v1",
        "updatedAt": T0,
        "createdAt": T0,
        "status": "APPROVED",
        "recordType": "CUSTOM",
        "name": f"agent{i}",
        **extra,
    }


def test_2500_cached_records_require_no_individual_reads_preserve_order_and_refresh_live_status():
    records = [record(i, descriptors={"custom": {"data": str(i)}}, statusReason="approved") for i in range(2500)]
    summaries = [{k: v for k, v in r.items() if k not in ("descriptors", "statusReason")} for r in records]
    table = Table()
    for r in records:
        table.put_item("cache", cache.cache_item("rid", r, int(time.time()) + 86400))
    client = FakeClient({"list_registry_records": [{"registryRecords": summaries}]})
    lookup = cache.Lookup(table, "cache", 8)
    assert registry.list_records(client, "rid", lookup) == records
    assert table.batch_sizes == [100] * 25 and lookup.remaining_reads == 8
    # Fifteen readers in fresh processes would repeat this batch lookup; no process-local state is needed.
    changed = {**summaries[0], "status": "REJECTED"}
    client = FakeClient({"get_registry_record": {**changed, "statusReason": "new decision"}})
    got = registry.cached_records(client, "rid", [changed], cache.Lookup(table, "cache", 8))
    assert got[changed["recordId"]]["statusReason"] == "new decision"
    assert [name for name, _ in client.calls] == ["get_registry_record"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "DRAFT"),
        ("recordVersion", "v2"),
        ("updatedAt", T0 + dt.timedelta(microseconds=1)),
        ("registryArn", "another-arn"),
        ("recordType", "GATEWAY"),
        ("recordId", "other"),
    ],
)
def test_revision_requires_complete_fresh_metadata(field, value):
    row = record(1)
    assert cache.cache_key("rid", row) != cache.cache_key("rid", {**row, field: value})
    assert cache.cache_key("rid", {**row, "updatedAt": T0.replace(tzinfo=None)}) is None
    assert cache.cache_key("rid", row) == cache.cache_key(
        "rid", {**row, "updatedAt": T0.astimezone(dt.timezone(dt.timedelta(hours=3)))}
    )


def test_wrong_expired_oversize_unprocessed_and_corrupt_items_are_misses():
    row = record(1)
    item = cache.cache_item("rid", row, 100)
    assert item
    lookup = cache.Lookup(Mock(), "cache")
    for bad in (
        {**item, "recordKey": {"S": "foreign"}},
        {**item, "expiresAt": {"N": "2"}},
        {**item, "payload": {"B": b"wrong"}},
        {**item, "payload": {"B": b"X" * (cache.MAX_PAYLOAD + 1)}},
        {},
    ):
        lookup.client.batch_get_item.return_value = {"Responses": {"cache": [bad]}, "UnprocessedKeys": {}}
        assert cache.cached_details(lookup, "rid", [row], now=50) == {}
    lookup.client.batch_get_item.side_effect = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException"}}, "BatchGetItem"
    )
    assert cache.cached_details(lookup, "rid", [row], now=50) == {}
    assert (
        cache.cache_item("rid", {**row, "descriptors": {"custom": {"data": "X" * (1 + cache.MAX_EXPANDED)}}}, 100)
        is None
    )


def test_batch_response_size_limit_only_reissues_the_keys_dynamodb_left_out():
    rows = [record(i) for i in range(100)]
    table = Table()
    for row in rows:
        table.put_item("cache", cache.cache_item("rid", row, 100))
    original = table.batch_get_item

    def limited(RequestItems):
        keys = RequestItems["cache"]["Keys"]
        response = original({"cache": {"Keys": keys[:40]}})
        response["UnprocessedKeys"] = {"cache": {"Keys": keys[40:]}}
        return response

    table.batch_get_item = limited
    hits = cache.cached_details(cache.Lookup(table, "cache"), "rid", rows, now=50)
    assert len(hits) == 100 and table.batch_sizes == [40, 40, 20]


def test_discovery_cache_reports_identical_facts_without_storing_unused_source_configuration():
    rows = []
    for i, (kind, tag) in enumerate([("runtime", "agentcoreRuntime"), ("gateway", "agentcoreGateway")]):
        for j, details in enumerate(
            [
                {},
                {"privateValue": "never-store-me"},
                {
                    "authorizerConfiguration": {"customJWTAuthorizer": {"discoveryUrl": "never-store-me"}},
                    "protocolConfiguration": {"serverProtocol": "MCP"},
                    "workloadIdentityDetails": {"workloadIdentityArn": "known"},
                },
            ]
        ):
            rows.append(
                record(
                    i * 10 + j,
                    provenance=[
                        {
                            "sourceId": f"arn:aws:bedrock-agentcore:us-west-2:111111111111:{kind}/example-{i}{j}",
                            "sourceDetails": {tag: details},
                        }
                    ],
                )
            )
    table = Table()
    for row in rows:
        item = cache.cache_item("rid", row, 100)
        assert b"never-store-me" not in item["payload"]["B"]
        table.put_item("cache", item)
    summaries = [{k: v for k, v in row.items() if k != "provenance"} for row in rows]
    restored = cache.cached_details(cache.Lookup(table, "cache"), "rid", summaries, now=50)
    assert discovery.detections([restored[s["recordId"]] for s in summaries]) == discovery.detections(rows)


def test_dashboard_limits_direct_cache_misses_across_registries_then_recovers(monkeypatch):
    original = registry.list_records
    world = w.World(monkeypatch)
    world.service.settings = replace(world.settings, registry_cache_table="cache", cache_ttl_seconds=0)
    rows = [record(i) for i in range(20)]
    table = Table()
    client = FakeClient({"list_registry_records": [{"registryRecords": rows}]})
    monkeypatch.setattr(type(world.service), "_registry_client", lambda self: client)
    monkeypatch.setattr(world.service.clients, "descriptor_cache", lambda: table, raising=False)
    monkeypatch.setattr(registry, "list_records", original)
    code, body = world.get("/fleet/dashboard", w.PLATFORM)
    assert code == 200 and body["health"] and set(body["errors"]) == {"summary", "agents", "posture", "observed"}
    assert all("warming" in e for e in body["errors"].values())
    assert not any(method == "get_registry_record" for method, _ in client.calls)
    for row in rows:
        table.put_item("cache", cache.cache_item(world.settings.registry_id, row, int(time.time()) + 86400))
    code, body = world.get("/fleet/dashboard", w.PLATFORM)
    assert code == 200 and body["errors"] == {} and body["summary"] is not None


def test_worker_resumes_bounded_work_from_versioned_hits_and_ignores_a_revision_changed_during_read():
    rows = [record(i) for i in range(3)]
    live = {r["recordId"]: r for r in rows}
    client = FakeClient(
        {
            "list_registry_records": [{"registryRecords": rows}],
            "get_registry_record": lambda registryId, recordId: live[recordId],
        }
    )
    table = Table()
    first = worker.warm(client, table, "cache", ["rid"], lambda: 100000 if not table.items else 100)
    assert first["stored"] == 1 and first["time_limited"] == 1
    live[rows[1]["recordId"]] = {**rows[1], "status": "DRAFT"}
    second = worker.warm(client, table, "cache", ["rid"], lambda: 100000)
    assert second == {"checked": 3, "current": 1, "stored": 1, "skipped": 1, "errors": 0, "time_limited": 0}
    assert cache.cache_key("rid", rows[1]) not in table.items


@pytest.mark.parametrize("skipped,time_limited,errors", [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)])
def test_worker_uses_only_configured_resources_and_emits_completion_only_for_a_complete_pass(
    monkeypatch, capsys, skipped, time_limited, errors
):
    env = {
        "PORTAL_REGISTRY_ID": "platform",
        "PORTAL_AGENT_REGISTRY_ID": "platform",
        "PORTAL_DISCOVERY_REGISTRY_ID": "discovery",
        "PORTAL_REGISTRY_REGION": "us-east-1",
        "AWS_REGION": "us-west-2",
        "PORTAL_REGISTRY_CACHE_TABLE": "private",
        "PORTAL_REGISTRY_GET_INTERVAL_MS": "0",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    make = Mock(side_effect=["registry-client", "ddb-client"])
    counts = {"errors": errors, "skipped": skipped, "time_limited": time_limited}
    warm = Mock(return_value=counts)
    monkeypatch.setattr(worker.boto3, "client", make)
    monkeypatch.setattr(worker, "warm", warm)
    context = Mock()
    supplied = {"PORTAL_REGISTRY_ID": "injected", "table": "rogue"}
    if errors:
        with pytest.raises(RuntimeError, match="failures"):
            worker.handler(supplied, context)
    else:
        assert worker.handler(supplied, context) == counts
    marker = capsys.readouterr().out.split()[0]
    assert marker == (
        "PORTAL_REGISTRY_CACHE_REFRESH_INCOMPLETE" if any(counts.values()) else "PORTAL_REGISTRY_CACHE_REFRESH_COMPLETE"
    )
    warm.assert_called_once_with(
        "registry-client", "ddb-client", "private", ["platform", "discovery"], context.get_remaining_time_in_millis
    )
    assert [call.kwargs["region_name"] for call in make.call_args_list] == ["us-east-1", "us-west-2"]
    session = Mock()
    clients = AwsClients(session=session, home_region="us-east-1")
    assert clients.descriptor_cache() is clients.descriptor_cache()
    assert session.client.call_args.kwargs["region_name"] == "us-west-2"
    assert session.client.call_args.kwargs["config"].retries["total_max_attempts"] == 1


def test_dashboard_send_budget_propagates_to_workers_prevents_partial_cache_and_resets(monkeypatch):
    from portal_api.aws import deadline
    from portal_api.aws.cache import TTLCache
    from portal_api.aws.parallel import pmap

    # Advance only this module's clock; the shared pool must see the same deadline on each thread.
    clock = Mock(return_value=0)
    monkeypatch.setattr(deadline, "time", Mock(monotonic=clock))
    clients = AwsClients(session=Mock(), home_region="us-east-1")
    default = clients.platform("dynamodb", "us-east-1")
    client = Mock()
    clients._session.client.return_value = client
    local = TTLCache()
    with deadline.dashboard_budget(10):
        assert clients.platform("dynamodb", "us-east-1") is client and client is not default
        cfg = clients._session.client.call_args.kwargs["config"]
        assert cfg.retries["total_max_attempts"] == 1 and (cfg.connect_timeout, cfg.read_timeout) == (1, 2)
        client.meta.events.register_last.assert_called_once_with("before-send", deadline.before_send)
        clock.return_value = 8
        assert all(isinstance(x, deadline.ReadDeadlineExceeded) for x in pmap(lambda i: deadline.before_send(), [1, 2]))
        # Even a best-effort loader that handles an SDK exception cannot share its incomplete state.
        with pytest.raises(deadline.ReadDeadlineExceeded):
            local.get_or_load("fleet", 60, lambda: "partial")
    assert clients.platform("dynamodb", "us-east-1") is default
    assert local.get_or_load("fleet", 60, lambda: "recovered") == "recovered"


def test_dashboard_returns_retryable_section_errors_before_lambda_runs_out_of_time(monkeypatch):
    import json

    from tests.read_scope_world import event

    world = w.World(monkeypatch)
    context = Mock()
    context.get_remaining_time_in_millis.return_value = 1500
    response = world.handler(event("/fleet/dashboard", "GET", w.PLATFORM), context)
    body = json.loads(response["body"])
    assert response["statusCode"] == 200
    assert set(body["errors"]) == {"health", "agents", "summary", "posture", "observed"}
    assert all(body[k] is None and "Retry" in message for k, message in body["errors"].items())
    code, following = world.get("/fleet/dashboard", w.PLATFORM)
    assert code == 200 and following["errors"] == {} and following["agents"]


def test_optional_full_version_requires_matching_revisions_before_and_after_get():
    listed = record(1)
    full = {k: v for k, v in listed.items() if k != "recordVersion"}
    client = Mock()
    client.list_registry_records.return_value = {"registryRecords": [listed]}
    assert worker._verified_record(client, "rid", listed, full) == listed
    client.list_registry_records.assert_called_once_with(
        registryId="rid", filters=[{"name": "name", "values": [listed["name"]]}], maxResults=100
    )
    for field in ("recordArn", "updatedAt", "status", "recordId", "name", "createdAt", "registryArn", "recordType"):
        assert worker._verified_record(client, "rid", listed, {**full, field: "changed"}) is None
    assert client.list_registry_records.call_count == 1
    for response in (
        {"registryRecords": []},
        {"registryRecords": [listed, listed]},
        {"registryRecords": [listed], "nextToken": "more"},
        {"registryRecords": [{**listed, "recordVersion": "v2"}]},
    ):
        client.list_registry_records.return_value = response
        assert worker._verified_record(client, "rid", listed, full) is None
    assert worker._verified_record(client, "rid", listed, {**full, "recordVersion": "v2"}) is None


def test_large_valid_multibyte_descriptor_round_trips_and_decoder_enforces_limits():
    row = record(1, descriptors={"custom": {"data": "🛰" * 102400}})
    summary = {k: v for k, v in row.items() if k != "descriptors"}
    item = cache.cache_item("rid", row, 100)
    assert item["encoding"] == {"S": cache.ENCODING} and len(item["payload"]["B"]) <= cache.MAX_PAYLOAD
    table = Table()
    table.put_item("cache", item)
    lookup = cache.Lookup(table, "cache")
    assert cache.cached_details(lookup, "rid", [summary], now=50) == {row["recordId"]: row}
    for encoded in (
        item["payload"]["B"][:-1],
        item["payload"]["B"] + b"extra",
        zlib.compress(b"x" * (cache.MAX_EXPANDED + 1)),
    ):
        bad = {**item, "payload": {"B": encoded}, "checksum": {"S": hashlib.sha256(encoded).hexdigest()}}
        table.put_item("cache", bad)
        assert cache.cached_details(lookup, "rid", [summary], now=50) == {}
