# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Scheduled descriptor cache refresh. Registry and table names come only from this Lambda's configuration."""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from typing import Any

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from portal_api.aws import registry_cache
from portal_api.aws.session import ONE_ATTEMPT_CONFIG, _pace_registry_record_reads, _registry_pacer, error_code
from portal_api.logging_setup import set_log_level

log = logging.getLogger("portal_api.registry_cache_refresh")
TTL_SECONDS = 24 * 60 * 60
# Replace near-expiry rows on the schedule instead of letting a healthy cache expire all at once.
REFRESH_AHEAD = 60 * 60
RESERVE_MS = 35_000


def _verified_record(
    client: Any, registry_id: str, listed: dict[str, Any], full: dict[str, Any]
) -> dict[str, Any] | None:
    key = registry_cache.cache_key(registry_id, listed)
    if not key:
        return None
    if "recordVersion" in full:
        return full if registry_cache.cache_key(registry_id, full) == key else None
    # Get can omit the version that List requires. Bracket Get with two identical live
    # revisions and compare all mandatory common fields before borrowing that version.
    required = ("registryArn", "recordArn", "recordId", "name", "recordType", "status", "createdAt", "updatedAt")
    if not all(listed.get(field) is not None and full.get(field) == listed[field] for field in required):
        return None
    matched = client.list_registry_records(
        registryId=registry_id, filters=[{"name": "name", "values": [listed["name"]]}], maxResults=100
    )
    if matched.get("nextToken"):
        return None  # A bounded confirmation must cover the complete match.
    copies = [row for row in matched.get("registryRecords", []) if row.get("recordId") == full["recordId"]]
    if len(copies) != 1 or registry_cache.cache_key(registry_id, copies[0]) != key:
        return None
    return {**full, "recordVersion": listed["recordVersion"]}


def warm(
    registry_client: Any, table_client: Any, table: str, registries: list[str], remaining_ms: Callable[[], int]
) -> dict[str, int]:
    counts = {"checked": 0, "current": 0, "stored": 0, "skipped": 0, "errors": 0, "time_limited": 0}
    # A page from each configured registry in turn. A fresh run scans from the start and
    # skips stored revisions in batches, so a completed page costs no individual record reads.
    pages = [
        iter(
            registry_client.get_paginator("list_registry_records").paginate(
                registryId=rid, PaginationConfig={"PageSize": 100}
            )
        )
        for rid in registries
    ]
    pending = list(zip(registries, pages, strict=True))
    lookup = registry_cache.Lookup(table_client, table, can_read_batch=lambda: remaining_ms() >= RESERVE_MS)
    while pending:
        next_pages = []
        for registry_id, stream in pending:
            if remaining_ms() < RESERVE_MS:
                counts["time_limited"] = 1
                return counts
            try:
                page = next(stream, None)
            except (ClientError, BotoCoreError) as exc:
                log.warning("Registry cache list failed: %s", error_code(exc))
                counts["errors"] += 1
                continue
            if page is None:
                continue
            next_pages.append((registry_id, stream))
            now = int(time.time())
            summaries = page.get("registryRecords", [])
            current = registry_cache.cached_details(lookup, registry_id, summaries, now=now + REFRESH_AHEAD)
            counts["checked"] += len(summaries)
            counts["current"] += len(current)
            for summary in summaries:
                if summary["recordId"] in current:
                    continue
                if remaining_ms() < RESERVE_MS:
                    counts["time_limited"] = 1
                    return counts
                try:
                    full = registry_client.get_registry_record(registryId=registry_id, recordId=summary["recordId"])
                    if remaining_ms() < RESERVE_MS:
                        counts["time_limited"] = 1
                        return counts
                    verified = _verified_record(registry_client, registry_id, summary, full)
                    item = registry_cache.cache_item(registry_id, verified, now + TTL_SECONDS) if verified else None
                    if item is None:
                        counts["skipped"] += 1
                        continue
                    table_client.put_item(TableName=table, Item=item)
                    counts["stored"] += 1
                except (BotoCoreError, ClientError) as exc:
                    log.warning("Registry cache record refresh failed: %s", error_code(exc))
                    counts["errors"] += 1
        pending = next_pages
    return counts


def handler(event: Any, context: Any) -> dict[str, int]:
    set_log_level()
    registry_region = os.environ["PORTAL_REGISTRY_REGION"]
    table = os.environ["PORTAL_REGISTRY_CACHE_TABLE"]
    registries = list(
        dict.fromkeys(
            x
            for x in (
                os.environ["PORTAL_REGISTRY_ID"],
                os.environ.get("PORTAL_AGENT_REGISTRY_ID"),
                os.environ.get("PORTAL_DISCOVERY_REGISTRY_ID"),
            )
            if x
        )
    )
    interval_ms = int(os.environ.get("PORTAL_REGISTRY_GET_INTERVAL_MS", "400"))
    if not 0 <= interval_ms <= 1000:
        raise ValueError("Invalid registry read interval")
    registry_client = boto3.client("agent-registry-control", region_name=registry_region, config=ONE_ATTEMPT_CONFIG)
    if interval_ms:
        _pace_registry_record_reads(registry_client, _registry_pacer(interval_ms / 1000))
    table_client = boto3.client("dynamodb", region_name=os.environ["AWS_REGION"], config=ONE_ATTEMPT_CONFIG)
    counts = warm(registry_client, table_client, table, registries, context.get_remaining_time_in_millis)
    complete = not (counts["errors"] or counts["skipped"] or counts["time_limited"])
    # This operational heartbeat must reach the alarm even with a restrictive application log level.
    marker = "PORTAL_REGISTRY_CACHE_REFRESH_COMPLETE" if complete else "PORTAL_REGISTRY_CACHE_REFRESH_INCOMPLETE"
    print(marker, counts, flush=True)
    if counts["errors"]:
        raise RuntimeError(f"Registry cache refresh had {counts['errors']} read or write failures")
    return counts
