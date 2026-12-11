"""DynamoDB-backed Prompt Management Library store — Phase 3 Gap 3H.

A reusable, versioned catalog of system prompts. Authors create a named prompt
once, then append new versions over time and pin a default. At deploy time a
runtime config can reference a library prompt instead of inlining the body, so
prompt iteration is decoupled from agent redeploys.

Mirrors the storage patterns of ``registry_store.py`` (org_id PK + slugified
prompt_name SK, owner_sub GSI, Decimal helpers, lazy singleton).

Table layout (``PromptLibraryTable``):
  PK  ``org_id``       — organisation scope (single "default-org" until Gap 2E
                          wires real Cognito-group-backed orgs)
  SK  ``prompt_name``  — URL-safe, unique-within-org slug
  GSI ``owner_sub-prompt_name-index`` — list-by-author

Tenant model (see routers/prompts.py):
  - Visibility is owner OR same org (prompts have no public tier).
  - Mutations (update/delete/add-version/promote) require
    ``owner_sub == caller`` via ``assert_owner`` in the router layer.
  - Cross-tenant access returns 404 (existence-non-disclosure).

Versioning model:
  - ``versions`` is a list of dicts stored inline on the single prompt item,
    each ``{version_id, body, created_at, created_by}``.
  - ``default_version_id`` points at the version used when a consumer resolves
    the prompt without an explicit version.
  - Every mutation compares the owner, incarnation and revision of the entry
    already authorized by the caller. Concurrent edits fail rather than lose
    versions or transfer authorization to a replacement item.

RISK — item size:
  ``versions`` is a list attribute on one DDB item. The 400KB item limit caps total history.
  Bodies are capped at 10000 chars (matching ``RuntimeConfig.system_prompt``).
  A separate versions table would be required for high-concurrency or very
  large histories — out of scope for this gap.
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pydantic import BaseModel, ConfigDict, Field

from app.services.owned_slug import EntryOwnershipConflict, catalog_mutation_fence

logger = logging.getLogger(__name__)


DEFAULT_ORG_ID = "default-org"

# Match RuntimeConfig.system_prompt max_length so a resolved body always fits.
MAX_BODY_LEN = 10000


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


class PromptVersion(BaseModel):
    """A single immutable version of a prompt body."""

    model_config = ConfigDict(populate_by_name=True)

    version_id: str
    body: str = Field(min_length=1, max_length=MAX_BODY_LEN)
    created_at: str = ""
    created_by: str = ""


class PromptEntry(BaseModel):
    """A named prompt in the org library with an inline version history."""

    model_config = ConfigDict(populate_by_name=True)

    org_id: str = Field(default=DEFAULT_ORG_ID)
    prompt_name: str = Field(min_length=1, max_length=128)
    owner_sub: str = Field(min_length=1)
    display_name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    tags: list[str] = Field(default_factory=list)
    versions: list[PromptVersion] = Field(default_factory=list)
    default_version_id: str | None = None
    created_at: str = ""
    updated_at: str = ""
    entry_id: str = ""
    revision: int = Field(default=0, ge=0)


def slugify(name: str) -> str:
    """Turn a display name into a URL-safe slug.

    Lowercase, non-alnum → hyphen, collapse repeats, trim, max 128.
    """
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()
    s = re.sub(r"-{2,}", "-", s)
    return s[:128] or "prompt"


def new_prompt_version_id() -> str:
    """Return a 32-char lowercase hex id, sortable by creation time.

    Same shape as ``agent_versions_store.new_version_id``: 12 hex chars of
    millisecond epoch + 20 hex chars of random. No external dependency.
    """
    ms = int(time.time() * 1000)
    return f"{ms:012x}{secrets.token_hex(10)}"


# ---------------------------------------------------------------------------
# Decimal helpers (shared shape with the other stores)
# ---------------------------------------------------------------------------


def _floats_to_decimals(obj):
    if isinstance(obj, float):
        if obj != 0.0 and abs(obj) < 1e-130:
            return Decimal("0")
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {k: _floats_to_decimals(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_floats_to_decimals(v) for v in obj]
    return obj


def _decimals_to_floats(obj):
    if isinstance(obj, Decimal):
        # Keep ints as ints for any counters.
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _decimals_to_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_decimals_to_floats(v) for v in obj]
    return obj


def _serialize(entry: PromptEntry) -> dict:
    item = entry.model_dump(mode="json")
    # GSI keys can't be NULL — strip None.
    item = {k: v for k, v in item.items() if v is not None}
    return _floats_to_decimals(item)


def _deserialize(item: dict) -> PromptEntry:
    return PromptEntry.model_validate(_decimals_to_floats(dict(item)))


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class PromptLibraryStore:
    """CRUD + version management for the PromptLibrary DDB table."""

    def __init__(self, table_name: str, region: str) -> None:
        self._table_name = table_name
        self._region = region
        self._table = boto3.resource("dynamodb", region_name=region).Table(table_name)

    # -- writes ----------------------------------------------------------

    def put(self, entry: PromptEntry, *, expected_entry: PromptEntry | None = None) -> PromptEntry:
        """Create, or replace exactly the authorized incarnation/revision."""
        # A previously loaded entry can carry its own compare-and-set token.
        # Fresh create requests have no id and must never overwrite a row.
        expected_entry = expected_entry or (entry if entry.entry_id else None)
        if expected_entry is None:
            condition = "attribute_not_exists(#pk)"
            names, values = {"#pk": "org_id"}, {}
        else:
            self._check_key(entry.org_id, entry.prompt_name, expected_entry)
            if entry.owner_sub != expected_entry.owner_sub:
                raise EntryOwnershipConflict("Prompt ownership cannot be changed.")
            condition, names, values = catalog_mutation_fence(expected_entry)
        entry.entry_id = (
            expected_entry.entry_id if expected_entry and expected_entry.entry_id else secrets.token_hex(16)
        )
        entry.revision = expected_entry.revision + 1 if expected_entry else 0
        now = datetime.now(timezone.utc).isoformat()
        entry.created_at = expected_entry.created_at if expected_entry else (entry.created_at or now)
        entry.updated_at = now
        try:
            self._table.put_item(
                Item=_serialize(entry),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                **({"ExpressionAttributeValues": values} if values else {}),
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise EntryOwnershipConflict("The prompt changed or its name is already in use.") from exc
            raise
        logger.info(
            "Wrote prompt %s/%s (versions=%d, default=%s)",
            entry.org_id,
            entry.prompt_name,
            len(entry.versions),
            entry.default_version_id,
        )
        return entry

    @staticmethod
    def _check_key(org_id: str, prompt_name: str, expected_entry: PromptEntry) -> None:
        if expected_entry.org_id != org_id or expected_entry.prompt_name != prompt_name:
            raise EntryOwnershipConflict("The authorized prompt does not match this name.")

    def update(
        self, org_id: str, prompt_name: str, updates: dict, *, expected_entry: PromptEntry | None
    ) -> PromptEntry | None:
        """Patch top-level metadata fields (display_name/description/tags)."""
        if expected_entry is None:
            return None
        self._check_key(org_id, prompt_name, expected_entry)
        if not set(updates) <= {"display_name", "description", "tags"}:
            raise ValueError("Only prompt metadata can be updated.")
        updated = PromptEntry.model_validate(expected_entry.model_dump() | updates)
        return self.put(updated, expected_entry=expected_entry)

    def add_version(
        self,
        org_id: str,
        prompt_name: str,
        body: str,
        created_by: str,
        *,
        expected_entry: PromptEntry | None,
    ) -> str | None:
        """Append a new version and return its version_id.

        Returns ``None`` without an authorized entry. The atomic write rejects
        deletion, recreation, ownership changes and concurrent edits.
        """
        if expected_entry is None:
            return None
        self._check_key(org_id, prompt_name, expected_entry)
        if created_by != expected_entry.owner_sub:
            raise EntryOwnershipConflict("Only the prompt owner can add a version.")
        existing = expected_entry.model_copy(deep=True)
        version_id = new_prompt_version_id()
        version = PromptVersion(
            version_id=version_id,
            body=body,
            created_at=datetime.now(timezone.utc).isoformat(),
            created_by=created_by,
        )
        existing.versions.append(version)
        # First version added to an empty prompt becomes the default.
        if not existing.default_version_id:
            existing.default_version_id = version_id
        self.put(existing, expected_entry=expected_entry)
        return version_id

    def promote(self, org_id: str, prompt_name: str, version_id: str, *, expected_entry: PromptEntry | None) -> bool:
        """Point ``default_version_id`` at *version_id*.

        Returns False if the prompt or the target version doesn't exist.
        """
        if expected_entry is None:
            return False
        self._check_key(org_id, prompt_name, expected_entry)
        existing = expected_entry.model_copy(deep=True)
        if not any(v.version_id == version_id for v in existing.versions):
            return False
        existing.default_version_id = version_id
        self.put(existing, expected_entry=expected_entry)
        return True

    def delete(self, org_id: str, prompt_name: str, *, expected_entry: PromptEntry) -> bool:
        """Delete the prompt; RAISES when DynamoDB refuses (F-34, see registry_store.delete)."""
        self._check_key(org_id, prompt_name, expected_entry)
        condition, names, values = catalog_mutation_fence(expected_entry)
        try:
            self._table.delete_item(
                Key={"org_id": org_id, "prompt_name": prompt_name},
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise EntryOwnershipConflict("The prompt changed. Reload it before deleting.") from exc
            raise
        logger.info("Deleted prompt %s/%s", org_id, prompt_name)
        return True

    # -- reads -----------------------------------------------------------

    def get(self, org_id: str, prompt_name: str) -> PromptEntry | None:
        resp = self._table.get_item(Key={"org_id": org_id, "prompt_name": prompt_name}, ConsistentRead=True)
        item = resp.get("Item")
        return _deserialize(item) if item else None

    def list_for_org(self, org_id: str) -> list[PromptEntry]:
        """Every prompt in the org (the router filters by visibility + caller)."""
        items: list[dict] = []
        kwargs: dict = {"KeyConditionExpression": Key("org_id").eq(org_id)}
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return [_deserialize(i) for i in items]

    def list_for_owner(self, owner_sub: str) -> list[PromptEntry]:
        items: list[dict] = []
        kwargs: dict = {
            "IndexName": "owner_sub-prompt_name-index",
            "KeyConditionExpression": Key("owner_sub").eq(owner_sub),
        }
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return [_deserialize(i) for i in items]

    def resolve_body(self, org_id: str, prompt_name: str, version_id: str | None = None) -> str | None:
        """Return the body for *version_id* (or the default version).

        Returns ``None`` if the prompt, the requested version, or the default
        version can't be found. Does NOT enforce tenant visibility — that is
        the caller's responsibility (the router + deploy hook both
        visibility-check before calling this).
        """
        entry = self.get(org_id, prompt_name)
        if entry is None:
            return None
        target = version_id or entry.default_version_id
        if not target:
            return None
        for v in entry.versions:
            if v.version_id == target:
                return v.body
        return None


# ---------------------------------------------------------------------------
# Lazy singleton from env
# ---------------------------------------------------------------------------

_prompt_library_store: PromptLibraryStore | None = None


def get_prompt_library_store() -> PromptLibraryStore:
    global _prompt_library_store
    if _prompt_library_store is None:
        import os

        _prompt_library_store = PromptLibraryStore(
            table_name=os.environ.get("PROMPT_LIBRARY_TABLE_NAME", "PromptLibrary"),
            region=os.environ.get("APP_AWS_REGION", os.environ.get("AWS_REGION", "us-east-1")),
        )
    return _prompt_library_store
