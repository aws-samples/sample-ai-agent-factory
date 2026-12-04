"""DynamoDB-backed Agent Registry store — Phase 2 Gap 2A.

Org-wide catalog where users publish deployed agents (canvas snapshots) so
others can discover and clone them. Mirrors the storage patterns of
``tool_catalog_store.py`` and ``agent_versions_store.py``.

Table layout (``AgentRegistryTable``):
  PK  ``org_id``       — organisation scope (single "default-org" until Gap 2E
                          wires real Cognito-group-backed orgs)
  SK  ``agent_slug``   — URL-safe unique-within-org identifier
  GSI ``owner_sub-agent_slug-index`` — list-by-publisher
  GSI ``visibility-agent_slug-index`` — list public/org-visible entries

Tenant model:
  - ``visibility`` ∈ {private, org, public}. ``private`` is visible only to
    the owner_sub. ``org`` is visible to everyone in the same org_id.
    ``public`` is visible cross-org.
  - Mutations (update/delete/publish-new-version) require
    ``owner_sub == caller`` via ``assert_owner`` in the router layer.
  - ``clone`` copies the canvas snapshot into the caller's own workflow
    storage — it never mutates the registry entry, only bumps usage_count.
"""

from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.services.credential_scrub import strip_invalid_identity_secret_references
from app.services.integration_inventory import configuration_digest
from app.services.owned_slug import EntryOwnershipConflict, catalog_mutation_fence

logger = logging.getLogger(__name__)


DEFAULT_ORG_ID = "default-org"


# ---------------------------------------------------------------------------
# Model
# ---------------------------------------------------------------------------


class RegistryEntry(BaseModel):
    """A published agent in the org registry."""

    model_config = ConfigDict(populate_by_name=True)

    org_id: str = Field(default=DEFAULT_ORG_ID)
    agent_slug: str = Field(min_length=1, max_length=128)
    owner_sub: str = Field(min_length=1)
    display_name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    tags: list[str] = Field(default_factory=list)
    visibility: str = Field(default="org")  # private | org | public
    latest_version_id: str | None = None
    usage_count: int = 0
    canvas_snapshot: dict = Field(default_factory=dict)
    content_digest: str = ""
    source_runtime_name: str | None = None
    created_at: str = ""
    updated_at: str = ""
    entry_id: str = ""
    revision: int = Field(default=0, ge=0)
    # Two-persona approval workflow. CRITICAL: status defaults to 'approved' so
    # pre-existing rows (which have no status attribute) deserialize as approved
    # and DO NOT disappear from listings. New publishes explicitly set 'pending'.
    status: str = "approved"  # pending | approved | rejected
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    rejection_reason: str | None = None

    @field_validator("canvas_snapshot", mode="before")
    @classmethod
    def safe_identity_references(cls, value):
        return strip_invalid_identity_secret_references(value)

    @model_validator(mode="after")
    def bind_content_digest(self):
        self.content_digest = _snapshot_digest(self.canvas_snapshot)
        return self

    # Which catalog this row came from — "platform" (this DynamoDB table) or the
    # name of an external backend that projected it (see services/
    # registry_providers). Defaults to "platform" so every pre-existing row, which
    # has no such attribute, deserializes as a normal mutable platform entry.
    #
    # Load-bearing next to `status` above: a provider that projects an EXTERNAL
    # catalog into this model gets `status="approved"` for free from that default,
    # which would hand approval to anything the external system happens to list.
    # `source` is what lets the router refuse to treat a projected row as a
    # platform-reviewed one instead of trusting a defaulted field.
    source: str = "platform"


def slugify(name: str) -> str:
    """Turn a display name into a URL-safe slug.

    Lowercase, non-alnum → hyphen, collapse repeats, trim, max 128.
    """
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()
    s = re.sub(r"-{2,}", "-", s)
    return s[:128] or "agent"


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
        # Registry usage_count is an int; keep ints as ints.
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: _decimals_to_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_decimals_to_floats(v) for v in obj]
    return obj


def _snapshot_digest(snapshot: dict) -> str:
    # Dynamo stores 1 and 1.0 as the same number. Hash the representation read
    # back by this store so a publish response and later GET share a token.
    return configuration_digest(_decimals_to_floats(_floats_to_decimals(snapshot)))


def _serialize(entry: RegistryEntry) -> dict:
    item = entry.model_dump(mode="json")
    # GSI keys can't be NULL — strip None.
    item = {k: v for k, v in item.items() if v is not None}
    return _floats_to_decimals(item)


def _deserialize(item: dict) -> RegistryEntry:
    return RegistryEntry.model_validate(_decimals_to_floats(dict(item)))


def _deserialize_query_items(items: list[dict]) -> list[RegistryEntry]:
    """Isolate invalid historical records without granting them catalog authority.

    Query failures still propagate. Only model validation errors are isolated;
    no row data or validation details enter logs, and storage is left untouched.
    """
    entries = []
    invalid_count = 0
    for item in items:
        try:
            entries.append(_deserialize(item))
        except ValidationError:
            invalid_count += 1
    if invalid_count:
        logger.warning(
            "Registry query isolated %d invalid catalog row(s); operator quarantine required.",
            invalid_count,
        )
    return entries


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class RegistryStore:
    """CRUD + discovery queries for the AgentRegistry DDB table."""

    def __init__(self, table_name: str, region: str) -> None:
        self._table_name = table_name
        self._region = region
        self._table = boto3.resource("dynamodb", region_name=region).Table(table_name)

    # -- writes ----------------------------------------------------------

    def put(self, entry: RegistryEntry, *, expected_entry: RegistryEntry | None = None) -> RegistryEntry:
        """Create, or replace exactly the entry already authorized by the caller."""
        expected_entry = expected_entry or (entry if entry.entry_id else None)
        if expected_entry is None:
            condition, names, values = "attribute_not_exists(#pk)", {"#pk": "org_id"}, {}
        else:
            self._check_key(entry.org_id, entry.agent_slug, expected_entry)
            if entry.owner_sub != expected_entry.owner_sub:
                raise EntryOwnershipConflict("Registry ownership cannot be changed.")
            condition, names, values = catalog_mutation_fence(expected_entry)
        now = datetime.now(timezone.utc).isoformat()
        entry.created_at = expected_entry.created_at if expected_entry else (entry.created_at or now)
        entry.updated_at = now
        # model_copy(update=...) can bypass field validators.
        entry.canvas_snapshot = strip_invalid_identity_secret_references(entry.canvas_snapshot)
        entry.content_digest = _snapshot_digest(entry.canvas_snapshot)
        if expected_entry is not None and entry.status == "approved":
            # An unchanged republish may retain approval only while that exact
            # snapshot is still stored. A stale publisher cannot resurrect an
            # approved revision over a newer pending revision.
            names.update({"#canvas": "canvas_snapshot", "#status": "status"})
            values.update({":canvas": _floats_to_decimals(entry.canvas_snapshot), ":approved": "approved"})
            current_review = ["(attribute_not_exists(#status) OR #status = :approved)"]
            for alias, field, expected in (
                ("#reviewer", "reviewed_by", entry.reviewed_by),
                ("#reviewed_at", "reviewed_at", entry.reviewed_at),
            ):
                names[alias] = field
                if expected is None:
                    current_review.append(f"attribute_not_exists({alias})")
                else:
                    value_key = ":" + field
                    values[value_key] = expected
                    current_review.append(f"{alias} = {value_key}")
            condition += " AND #canvas = :canvas AND " + " AND ".join(current_review)
        entry.entry_id = (
            expected_entry.entry_id if expected_entry and expected_entry.entry_id else secrets.token_hex(16)
        )
        entry.revision = expected_entry.revision + 1 if expected_entry else 0
        try:
            self._table.put_item(
                Item=_serialize(entry),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                **({"ExpressionAttributeValues": values} if values else {}),
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise EntryOwnershipConflict("The registry entry changed or its name is already in use.") from exc
            raise
        logger.info(
            "Published registry entry %s/%s (visibility=%s)",
            entry.org_id,
            entry.agent_slug,
            entry.visibility,
        )
        return entry

    def update(
        self,
        org_id: str,
        agent_slug: str,
        updates: dict,
        *,
        expected_entry: RegistryEntry | None,
        expected_content_digest: str | None = None,
    ) -> RegistryEntry | None:
        if expected_entry is None:
            return None
        self._check_key(org_id, agent_slug, expected_entry)
        existing = expected_entry
        updates = dict(updates)
        if not set(updates) <= {
            "display_name",
            "description",
            "tags",
            "visibility",
            "status",
            "reviewed_by",
            "reviewed_at",
            "rejection_reason",
        }:
            raise ValueError("Only registry metadata and review state can be updated.")
        approving = updates.get("status") == "approved"
        if approving and expected_content_digest != existing.content_digest:
            raise EntryOwnershipConflict("The registry submission changed. Review it again before approval.")
        updates["updated_at"] = datetime.now(timezone.utc).isoformat()
        updates["entry_id"] = existing.entry_id or secrets.token_hex(16)
        updates["revision"] = existing.revision + 1
        condition, names, values = catalog_mutation_fence(existing)
        set_parts = []
        for i, (field, value) in enumerate(updates.items()):
            set_parts.append(f"#n{i} = :v{i}")
            names[f"#n{i}"] = field
            values[f":v{i}"] = _floats_to_decimals(value)
        if approving:
            # Compare the actual document, including legacy rows without a
            # digest attribute. Bind the review and write in one DynamoDB call.
            names["#canvas"] = "canvas_snapshot"
            values[":reviewed_canvas"] = _floats_to_decimals(existing.canvas_snapshot)
            condition += " AND #canvas = :reviewed_canvas"
        try:
            resp = self._table.update_item(
                Key={"org_id": org_id, "agent_slug": agent_slug},
                UpdateExpression="SET " + ", ".join(set_parts),
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
                ConditionExpression=condition,
                ReturnValues="ALL_NEW",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise EntryOwnershipConflict("The registry entry changed. Reload it before updating.") from exc
            raise
        return _deserialize(resp["Attributes"])

    @staticmethod
    def _check_key(org_id: str, agent_slug: str, expected_entry: RegistryEntry) -> None:
        if expected_entry.org_id != org_id or expected_entry.agent_slug != agent_slug:
            raise EntryOwnershipConflict("The authorized registry entry does not match this name.")

    def increment_usage(self, org_id: str, agent_slug: str, *, expected_entry: RegistryEntry | None) -> None:
        """Best-effort telemetry for exactly the clone-authorized entry.

        The owner/incarnation fence also requires an existing row. A deleted or
        malformed row is never recreated by an incidental usage update.
        """
        if expected_entry is None:
            return
        self._check_key(org_id, agent_slug, expected_entry)
        condition, names, values = catalog_mutation_fence(expected_entry)
        names["#display"] = "display_name"
        values.update({":one": 1, ":zero": 0, ":entry": expected_entry.entry_id or secrets.token_hex(16)})
        try:
            self._table.update_item(
                Key={"org_id": org_id, "agent_slug": agent_slug},
                UpdateExpression=("SET usage_count = if_not_exists(usage_count, :zero) + :one, #entry_id = :entry"),
                ConditionExpression=condition + " AND attribute_exists(#display)",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return
            logger.warning("increment_usage failed for %s/%s", org_id, agent_slug, exc_info=True)
        except Exception:
            logger.warning("increment_usage failed for %s/%s", org_id, agent_slug, exc_info=True)

    def delete(self, org_id: str, agent_slug: str, *, expected_entry: RegistryEntry) -> bool:
        """Delete the entry; RAISES when DynamoDB refuses.

        F-34: this used to swallow the exception and return ``False``, which the router served
        as HTTP 200 with ``success: false`` -- a delete the client read as done. The caller maps
        the failure to an honest status.
        """
        self._check_key(org_id, agent_slug, expected_entry)
        condition, names, values = catalog_mutation_fence(expected_entry)
        try:
            self._table.delete_item(
                Key={"org_id": org_id, "agent_slug": agent_slug},
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues=values,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise EntryOwnershipConflict("The registry entry changed. Reload it before deleting.") from exc
            raise
        logger.info("Deleted registry entry %s/%s", org_id, agent_slug)
        return True

    # -- reads -----------------------------------------------------------

    def get(self, org_id: str, agent_slug: str) -> RegistryEntry | None:
        resp = self._table.get_item(Key={"org_id": org_id, "agent_slug": agent_slug}, ConsistentRead=True)
        item = resp.get("Item")
        return _deserialize(item) if item else None

    def list_for_org(self, org_id: str) -> list[RegistryEntry]:
        """Every entry in the org (the router filters by visibility + caller)."""
        items: list[dict] = []
        kwargs: dict = {"KeyConditionExpression": Key("org_id").eq(org_id)}
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return _deserialize_query_items(items)

    def list_pending(self, org_id: str) -> list[RegistryEntry]:
        """Entries in the org awaiting review (status == 'pending').

        Reuses list_for_org then filters in memory — no new GSI is added.
        """
        return [e for e in self.list_for_org(org_id) if e.status == "pending"]

    def list_for_owner(self, owner_sub: str) -> list[RegistryEntry]:
        items: list[dict] = []
        kwargs: dict = {
            "IndexName": "owner_sub-agent_slug-index",
            "KeyConditionExpression": Key("owner_sub").eq(owner_sub),
        }
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return _deserialize_query_items(items)

    def list_public(self) -> list[RegistryEntry]:
        items: list[dict] = []
        kwargs: dict = {
            "IndexName": "visibility-agent_slug-index",
            "KeyConditionExpression": Key("visibility").eq("public"),
        }
        while True:
            resp = self._table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return _deserialize_query_items(items)


# ---------------------------------------------------------------------------
# Lazy singleton from env
# ---------------------------------------------------------------------------

_registry_store: RegistryStore | None = None


def get_registry_store() -> RegistryStore:
    global _registry_store
    if _registry_store is None:
        import os

        _registry_store = RegistryStore(
            table_name=os.environ.get("AGENT_REGISTRY_TABLE_NAME", "AgentRegistry"),
            region=os.environ.get("APP_AWS_REGION", os.environ.get("AWS_REGION", "us-east-1")),
        )
    return _registry_store
