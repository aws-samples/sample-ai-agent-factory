# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Agent Registry reads (platform account, the function's own role)."""

from __future__ import annotations

import logging
from typing import Any

from portal_api.aws import registry_cache
from portal_api.aws.parallel import pmap
from portal_api.aws.session import error_code, paginate

logger = logging.getLogger(__name__)

# Bulk reads share the account's regional GetRegistryRecord quota with interactive
# reads and other invocations. Keep their fan-out small and let the SDK retry.
REGISTRY_READ_WORKERS = 2


class UnreadRecord(dict[str, Any]):
    """A list summary whose full record could not be read."""


def list_records(client: Any, registry_id: str, lookup: registry_cache.Lookup | None = None) -> list[dict[str, Any]]:
    """Every record in the registry, each with its descriptors.

    The list operation returns summaries without descriptors, so each record is
    fetched once. A record that cannot be fetched is kept as its summary.
    """
    summaries = paginate(client, "list_registry_records", "registryRecords", registryId=registry_id)

    if lookup is None:
        records = get_records(client, registry_id, [s["recordId"] for s in summaries])
    else:
        records = cached_records(client, registry_id, summaries, lookup)
    return [records.get(s["recordId"]) or UnreadRecord(s) for s in summaries]


def cached_records(
    client: Any, registry_id: str, summaries: list[dict[str, Any]], lookup: registry_cache.Lookup
) -> dict[str, dict[str, Any]]:
    """A shared hit enriches only this live summary; a miss uses the authoritative Get operation."""
    found = registry_cache.cached_details(lookup, registry_id, summaries)
    missing = list(dict.fromkeys(s["recordId"] for s in summaries if s["recordId"] not in found))
    lookup.reserve(len(missing))
    if missing:
        found.update(get_records(client, registry_id, missing))
    return found


def list_summaries(client: Any, registry_id: str) -> list[dict[str, Any]]:
    """Record summaries only. A summary carries the record's provenance summary but no descriptors."""
    return paginate(client, "list_registry_records", "registryRecords", registryId=registry_id)


def get_records(client: Any, registry_id: str, record_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Full records by id, for the ids that can be read."""

    def fetch(record_id: str) -> dict[str, Any]:
        record = client.get_registry_record(registryId=registry_id, recordId=record_id)
        record.pop("ResponseMetadata", None)
        return record

    found: dict[str, dict[str, Any]] = {}
    for record_id, result in zip(record_ids, pmap(fetch, record_ids, max_workers=REGISTRY_READ_WORKERS), strict=True):
        if isinstance(result, BaseException):
            logger.warning("Registry record could not be read: %s", error_code(result))
        else:
            found[record_id] = result
    return found
