# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Read immutable, versioned Registry descriptor supplements from the Portal's private table."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import time
import zlib
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from portal_api.aws.session import error_code

log = logging.getLogger(__name__)
MAX_PAYLOAD = 320 * 1024
MAX_EXPANDED = 1024 * 1024
ENCODING = "zlib-json-v1"
BATCH_SIZE = 100


class CacheWarming(Exception):
    """More uncached records than a dashboard request can responsibly fetch interactively."""


@dataclass
class Lookup:
    client: Any
    table: str
    # Set on a fresh object per dashboard. Other reads can fall back for every miss.
    remaining_reads: int | None = None
    # The scheduled Lambda checks its remaining runtime before each batch continuation.
    can_read_batch: Callable[[], bool] | None = None

    def reserve(self, count: int) -> None:
        if self.remaining_reads is not None:
            if count > self.remaining_reads:
                raise CacheWarming
            self.remaining_reads -= count


def cache_key(registry_id: str, record: dict[str, Any]) -> str | None:
    stamp = record.get("updatedAt")
    if not isinstance(stamp, dt.datetime) or stamp.tzinfo is None:
        return None
    fields = [record.get(k) for k in ("registryArn", "recordId", "recordVersion", "status", "recordType")]
    if not all(isinstance(f, str) and f for f in fields):
        return None
    revision = [*fields, stamp.astimezone(dt.UTC).isoformat(timespec="microseconds")]
    digest = hashlib.sha256(json.dumps(revision).encode()).hexdigest()
    return f"v1#{registry_id}#{fields[1]}#{digest}"


def _supplement(record: dict[str, Any]) -> dict[str, Any]:
    # No tokens, caller identity or tenant-filtered results. Keep precisely the properties the
    # reader consumes in addition to live ListRegistryRecords summaries. Full discovery source
    # details may carry large endpoint configs; only the fields used by the mapper belong here.
    supplement: dict[str, Any] = {}
    descriptors = record.get("descriptors") or {}
    if "custom" in descriptors:
        supplement["descriptors"] = {"custom": descriptors["custom"]}
    if "statusReason" in record:
        supplement["statusReason"] = record["statusReason"]
    if "provenance" in record:
        rows = []
        for item in record["provenance"]:
            row = {k: item[k] for k in ("sourceId", "sourceType", "relation") if k in item}
            details = {}
            for kind in ("agentcoreRuntime", "agentcoreGateway"):
                source = (item.get("sourceDetails") or {}).get(kind) or {}
                if not source:
                    continue
                attrs = {k: source[k] for k in ("authorizerType", "protocolType") if k in source}
                for outer, inner in (
                    ("protocolConfiguration", "serverProtocol"),
                    ("workloadIdentityDetails", "workloadIdentityArn"),
                ):
                    value = (source.get(outer) or {}).get(inner)
                    if value is not None:
                        attrs[outer] = {inner: value}
                if (source.get("authorizerConfiguration") or {}).get("customJWTAuthorizer"):
                    attrs["authorizerConfiguration"] = {"customJWTAuthorizer": True}
                # Empty runtime details and nonempty details without an authorizer are distinct:
                # the latter imply AWS_IAM. Preserve that fact without storing unrelated data.
                details[kind] = attrs or {"sourceDetailsPresent": True}
            if details:
                row["sourceDetails"] = details
            rows.append(row)
        supplement["provenance"] = rows
    return supplement


def cache_item(registry_id: str, record: dict[str, Any], expires_at: int) -> dict[str, Any] | None:
    key = cache_key(registry_id, record)
    if key is None:
        return None
    try:
        payload = json.dumps(_supplement(record), separators=(",", ":"), allow_nan=False, ensure_ascii=False).encode()
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    if len(payload) > MAX_EXPANDED:
        return None
    encoded = {}
    if len(payload) > MAX_PAYLOAD:
        payload = zlib.compress(payload, level=6)
        if len(payload) > MAX_PAYLOAD:
            return None
        encoded["encoding"] = {"S": ENCODING}
    return {
        **encoded,
        "recordKey": {"S": key},
        "expiresAt": {"N": str(expires_at)},
        "payload": {"B": payload},
        "checksum": {"S": hashlib.sha256(payload).hexdigest()},
    }


def _batch_rows(lookup: Lookup, asked: list[str]) -> Iterator[dict[str, Any]]:
    # BatchGet may stop at its response-size limit. Continue if it made progress; halve a
    # stalled batch so a partition-size limit does not force live Registry reads. Cap the
    # number of additional attempts; an unavailable table must yield to the primary source.
    pending = [asked]
    for _ in range(8):
        if not pending or (lookup.can_read_batch and not lookup.can_read_batch()):
            return
        keys = pending.pop(0)
        request = {lookup.table: {"Keys": [{"recordKey": {"S": k}} for k in keys]}}
        response = lookup.client.batch_get_item(RequestItems=request)
        yield from response.get("Responses", {}).get(lookup.table, [])
        unprocessed = response.get("UnprocessedKeys", {}).get(lookup.table, {}).get("Keys", [])
        still_pending = {k.get("recordKey", {}).get("S") for k in unprocessed}
        left = [key for key in keys if key in still_pending]
        if left and len(left) < len(keys):
            pending.append(left)
        elif len(left) > 1:
            middle = len(left) // 2
            pending.extend((left[:middle], left[middle:]))


def cached_details(
    lookup: Lookup, registry_id: str, summaries: Sequence[dict[str, Any]], *, now: int | None = None
) -> dict[str, dict[str, Any]]:
    """BatchGet is unordered and may return fewer than requested; only validated fresh hits are applied."""
    by_key = {key: summary for summary in summaries if (key := cache_key(registry_id, summary))}
    keys = list(by_key)
    found = {}
    now = int(time.time()) if now is None else now
    for start in range(0, len(keys), BATCH_SIZE):
        asked = keys[start : start + BATCH_SIZE]
        try:
            rows = list(_batch_rows(lookup, asked))
        except (ClientError, BotoCoreError) as exc:
            log.warning("Registry descriptor cache lookup failed: %s", error_code(exc))
            break
        for item in rows:
            try:
                key = item["recordKey"]["S"]
                if key not in asked or int(item["expiresAt"]["N"]) <= now:
                    continue
                payload = item["payload"]["B"]
                if (
                    not isinstance(payload, bytes)
                    or len(payload) > MAX_PAYLOAD
                    or hashlib.sha256(payload).hexdigest() != item["checksum"]["S"]
                ):
                    continue
                if "encoding" in item:
                    if item["encoding"] != {"S": ENCODING}:
                        continue
                    decoder = zlib.decompressobj()
                    payload = decoder.decompress(payload, max_length=MAX_EXPANDED + 1)
                    if len(payload) > MAX_EXPANDED or not decoder.eof or decoder.unused_data:
                        continue
                fields = json.loads(payload)
                if not isinstance(fields, dict) or fields.keys() - {"descriptors", "provenance", "statusReason"}:
                    continue
                if ("descriptors" in fields and not isinstance(fields["descriptors"], dict)) or (
                    "provenance" in fields and not isinstance(fields["provenance"], list)
                ):
                    continue
                summary = by_key[key]
                found[summary["recordId"]] = {**summary, **fields}
            except (KeyError, TypeError, ValueError, zlib.error):
                continue
    return found
