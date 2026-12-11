"""Storage services for flow persistence.

This module provides both in-memory and DynamoDB-backed storage
for Flow entities. Follows the same patterns as storage.py
and dynamodb_storage.py for workflows.

Requirements: 1.1, 2.1, 6.2, 6.4, 7.1, 7.2
"""

import logging
import uuid
from datetime import datetime, timezone

from botocore.exceptions import ClientError

from app.models import Flow
from app.models.enums import DeploymentStatus
from app.services.credential_scrub import scrub_write_only_credentials, strip_invalid_identity_secret_references
from app.services.region_models import current_region

from .dynamodb_storage import (
    _conditional_put_item,
    _convert_decimals_to_floats,
    _convert_floats_to_decimals,
    _delete_item,
    _get_dynamodb_resource,
    _get_item,
    _get_table,
    _scan_table,
)

logger = logging.getLogger(__name__)


class FlowVersionConflict(Exception):
    """A save was built on a ``Flow.version`` the row no longer has (F-15).

    Nothing was written. ``current`` is the row as the server holds it now, so the caller can tell
    the client which version to reload or to adopt before saving again. ``current`` is ``None``
    only if the row vanished between the refused write and the re-read.
    """

    def __init__(self, flow_id: str, expected: int | None, current: Flow | None) -> None:
        self.flow_id = flow_id
        self.expected = expected
        self.current = current
        actual = "missing" if current is None else str(current.version)
        super().__init__(f"Flow '{flow_id}' is at version {actual}, save was built on version {expected}")


def _version_fence(expected: int) -> tuple[str, dict]:
    """The DynamoDB condition that says "the row is still at ``expected``".

    A row written before the ``version`` attribute existed reads as 0 (the model default), so a
    fence on 0 must also accept the attribute being absent; otherwise every legacy row would be
    unsaveable forever.
    """
    if expected == 0:
        return "attribute_not_exists(version) OR version = :expected", {":expected": 0}
    return "version = :expected", {":expected": expected}


# ============================================================================
# Serialization Helpers
# ============================================================================


def _persistable_workflow(workflow: dict) -> dict:
    """The workflow as either store may hold AND return it.

    ``model_copy(update=...)`` runs no validator, so a workflow handed straight to ``update`` would
    otherwise be returned -- and, in memory, kept -- with a raw credential in it even though the
    DynamoDB bytes are scrubbed by ``_serialize_flow``. Scrub once here, before the copy.
    """
    return strip_invalid_identity_secret_references(scrub_write_only_credentials(workflow))


def _serialize_flow(flow: Flow) -> dict:
    """Serialize a Flow to a DynamoDB-compatible dict.

    Uses Pydantic's model_dump with mode="json" to produce a
    JSON-serializable dict. The flow id is stored as the partition key.

    Args:
        flow: The Flow to serialize

    Returns:
        Dict suitable for DynamoDB put_item
    """
    # Belt and braces: the model validators already scrubbed; a future model path must not undo it.
    item = strip_invalid_identity_secret_references(scrub_write_only_credentials(flow.model_dump(mode="json")))
    item["flow_id"] = item.pop("id")
    item = _convert_floats_to_decimals(item)
    return item


def _deserialize_flow(item: dict) -> Flow:
    """Deserialize a DynamoDB item back to a Flow.

    Maps the DynamoDB partition key (flow_id) back to the
    Pydantic model's 'id' field and validates the full object.

    Args:
        item: DynamoDB item dict

    Returns:
        Validated Flow instance
    """
    data = dict(item)
    data["id"] = data.pop("flow_id")
    data = _convert_decimals_to_floats(data)
    return Flow.model_validate(data)


def _create_empty_workflow() -> dict:
    """Create an empty workflow dict with sensible defaults.

    Returns:
        A new workflow dict with empty nodes/edges and default metadata.
    """
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": str(uuid.uuid4()),
        "name": "Untitled Workflow",
        "version": "1.0.0",
        "description": "",
        "nodes": [],
        "edges": [],
        "viewport": {"x": 0, "y": 0, "zoom": 1.0},
        "metadata": {
            "author": "system",
            # This lands in stored user data and pre-fills the deploy modal's
            # region, so a literal would show a Frankfurt user "us-east-1" on
            # every new workflow.
            "aws_region": current_region(),
            "tags": [],
            "deployment_status": "not_deployed",
        },
        "created_at": now,
        "updated_at": now,
    }


# ============================================================================
# In-Memory Flow Storage
# ============================================================================


class FlowStorage:
    """In-memory storage for flows.

    This is a simple implementation for development/testing.
    In production, this would be replaced with DynamoDBFlowStorage.

    Requirements: 1.1, 2.1, 6.2, 6.4
    """

    def __init__(self) -> None:
        """Initialize empty storage."""
        self._flows: dict[str, Flow] = {}

    def create(self, name: str, owner_sub: str | None = None) -> Flow:
        """Create a new flow with an empty workflow.

        Args:
            name: The flow name
            owner_sub: Cognito sub of the creating user (tenant isolation)

        Returns:
            The created Flow with generated ID and timestamps

        Raises:
            ValueError: If a flow with the same ID already exists
        """
        flow_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        workflow = _create_empty_workflow()

        flow = Flow(
            id=flow_id,
            name=name,
            workflow=workflow,
            deployment_status=DeploymentStatus.NOT_DEPLOYED,
            created_at=now,
            updated_at=now,
            owner_sub=owner_sub,
        )

        self._flows[flow_id] = flow
        return flow

    def get(self, flow_id: str) -> Flow | None:
        """Get a flow by ID.

        Args:
            flow_id: The flow ID

        Returns:
            The flow if found, None otherwise
        """
        return self._flows.get(flow_id)

    def update(
        self,
        flow_id: str,
        name: str | None = None,
        workflow: dict | None = None,
        expected_version: int | None = None,
    ) -> Flow | None:
        """Update an existing flow with partial fields.

        Preserves unchanged fields, advances updated_at and ``version``.

        Args:
            flow_id: The ID of the flow to update
            name: New name (optional, preserves existing if None)
            workflow: New workflow (optional, preserves existing if None)
            expected_version: The ``Flow.version`` the caller built this save on; when given and
                different from the stored one, nothing is written and
                :class:`FlowVersionConflict` is raised.

        Returns:
            The updated flow if found, None otherwise
        """
        if flow_id not in self._flows:
            return None

        existing = self._flows[flow_id]
        if expected_version is not None and existing.version != expected_version:
            raise FlowVersionConflict(flow_id, expected_version, existing)
        updates: dict = {
            "updated_at": datetime.now(timezone.utc),
            "version": existing.version + 1,
        }

        if name is not None:
            updates["name"] = name
        if workflow is not None:
            updates["workflow"] = _persistable_workflow(workflow)

        updated = existing.model_copy(update=updates)
        self._flows[flow_id] = updated
        return updated

    def delete(self, flow_id: str) -> bool:
        """Delete a flow by ID.

        Args:
            flow_id: The flow ID

        Returns:
            True if deleted, False if not found
        """
        if flow_id in self._flows:
            del self._flows[flow_id]
            return True
        return False

    def list_all(self) -> list[Flow]:
        """List all flows sorted by updated_at descending.

        Returns:
            List of all flows, most recently updated first
        """
        return sorted(
            self._flows.values(),
            key=lambda c: c.updated_at,
            reverse=True,
        )

    def list_by_owner(self, owner_sub: str) -> list[Flow]:
        """List flows owned by ``owner_sub`` (strict equality).

        Tenant-isolation (Critic Finding 3): legacy / un-owned rows are
        excluded — they have no owner so cannot match any caller.
        """
        return sorted(
            (f for f in self._flows.values() if getattr(f, "owner_sub", None) == owner_sub),
            key=lambda c: c.updated_at,
            reverse=True,
        )

    def clear(self) -> None:
        """Clear all flows (for testing)."""
        self._flows.clear()


# Global storage instance
flow_storage = FlowStorage()

# Runtime-swappable storage reference
_active_storage = flow_storage


def get_flow_storage():
    """Get the active flow storage instance."""
    return _active_storage


def set_flow_storage(storage):
    """Set the active flow storage instance (called by main.py at startup)."""
    global _active_storage
    _active_storage = storage


# ============================================================================
# DynamoDB Flow Storage
# ============================================================================


class DynamoDBFlowStorage:
    """DynamoDB-backed storage for flows.

    Implements the same interface as the in-memory FlowStorage
    but persists flows to a DynamoDB table.

    Requirements: 1.1, 2.1, 6.2, 6.4, 7.1, 7.2
    """

    def __init__(self, table_name: str, region: str) -> None:
        """Initialize DynamoDB storage.

        Args:
            table_name: Name of the DynamoDB table
            region: AWS region where the table exists
        """
        self._table_name = table_name
        self._region = region
        self._dynamodb = _get_dynamodb_resource(region)
        self._table = _get_table(self._dynamodb, table_name)
        logger.info(
            "Initialized DynamoDB flow storage: table=%s, region=%s",
            table_name,
            region,
        )

    def create(self, name: str, owner_sub: str | None = None) -> Flow:
        """Create a new flow in DynamoDB.

        Generates a UUID, creates a Flow with an empty workflow,
        sets timestamps, and writes to DynamoDB.

        Args:
            name: The flow name
            owner_sub: Cognito sub of the creating user (tenant isolation)

        Returns:
            The created Flow with generated ID and timestamps
        """
        flow_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        workflow = _create_empty_workflow()

        flow = Flow(
            id=flow_id,
            name=name,
            workflow=workflow,
            deployment_status=DeploymentStatus.NOT_DEPLOYED,
            created_at=now,
            updated_at=now,
            owner_sub=owner_sub,
        )

        item = _serialize_flow(flow)
        # A create must never land on an existing row (uuid collision or a replayed request).
        _conditional_put_item(self._table, item, condition_expression="attribute_not_exists(flow_id)")
        logger.info("Created flow: %s", flow_id)
        return flow

    def get(self, flow_id: str) -> Flow | None:
        """Get a flow by ID from DynamoDB.

        Args:
            flow_id: The flow ID

        Returns:
            The flow if found, None otherwise
        """
        item = _get_item(self._table, {"flow_id": flow_id})
        if item is None:
            return None
        return _deserialize_flow(item)

    def update(
        self,
        flow_id: str,
        name: str | None = None,
        workflow: dict | None = None,
        expected_version: int | None = None,
    ) -> Flow | None:
        """Update an existing flow in DynamoDB as a compare-and-set.

        Accepts partial fields, preserves unchanged fields, and advances updated_at and
        ``version``. The write is conditioned on the row still being at the version this method
        read (F-15): the in-Python ``expected_version`` check catches a client whose copy is stale,
        and the DynamoDB ``ConditionExpression`` catches the write that lands between our read and
        our put. Either way nothing is written and :class:`FlowVersionConflict` carries the row as
        the server holds it now.

        Args:
            flow_id: The ID of the flow to update
            name: New name (optional, preserves existing if None)
            workflow: New workflow (optional, preserves existing if None)
            expected_version: The ``Flow.version`` the caller built this save on (None for a
                pre-fence client, which is then fenced only on the row as read here)

        Returns:
            The updated flow if found, None otherwise

        Raises:
            FlowVersionConflict: the row is not at ``expected_version`` / moved under the write
        """
        existing_item = _get_item(self._table, {"flow_id": flow_id})
        if existing_item is None:
            return None

        existing = _deserialize_flow(existing_item)
        if expected_version is not None and existing.version != expected_version:
            raise FlowVersionConflict(flow_id, expected_version, existing)
        updates: dict = {
            "updated_at": datetime.now(timezone.utc),
            "version": existing.version + 1,
        }

        if name is not None:
            updates["name"] = name
        if workflow is not None:
            updates["workflow"] = _persistable_workflow(workflow)

        updated = existing.model_copy(update=updates)
        item = _serialize_flow(updated)
        condition, values = _version_fence(existing.version)
        try:
            _conditional_put_item(
                self._table,
                item,
                condition_expression=condition,
                expression_attribute_values=values,
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            # Somebody landed between our read and our put. Report the row as it is now.
            current_item = _get_item(self._table, {"flow_id": flow_id})
            current = _deserialize_flow(current_item) if current_item is not None else None
            raise FlowVersionConflict(
                flow_id, expected_version if expected_version is not None else existing.version, current
            ) from exc
        logger.info("Updated flow: %s (version %s)", flow_id, updated.version)
        return updated

    def delete(self, flow_id: str) -> bool:
        """Delete a flow by ID from DynamoDB.

        Args:
            flow_id: The flow ID

        Returns:
            True if deleted, False if not found
        """
        existing = _get_item(self._table, {"flow_id": flow_id})
        if existing is None:
            return False

        _delete_item(self._table, {"flow_id": flow_id})
        logger.info("Deleted flow: %s", flow_id)
        return True

    def list_all(self) -> list[Flow]:
        """List all flows from DynamoDB sorted by updated_at descending.

        Scans the entire table, deserializes all items, and sorts.

        Returns:
            List of all flows, most recently updated first
        """
        items = _scan_table(self._table)
        flows = []
        for item in items:
            try:
                flows.append(_deserialize_flow(item))
            except Exception as e:
                logger.warning("Failed to deserialize flow item: %s", e)

        return sorted(
            flows,
            key=lambda c: c.updated_at,
            reverse=True,
        )

    def list_by_owner(self, owner_sub: str) -> list[Flow]:
        """List flows owned by ``owner_sub`` (strict equality).

        Tenant-isolation (Critic Finding 3): pushes the owner filter to
        DynamoDB via a FilterExpression so non-matching rows never leave
        the database — fewer bytes on the wire AND the in-Python loop
        never sees other tenants' rows even if a serialization bug landed.

        Note: this is still a Scan, not a Query. Adding a GSI on
        ``owner_sub`` is tracked under Critic Finding 9 / a separate
        infra-change PR; we explicitly do not introduce that change here
        to keep this fix minimal in scope.
        """
        from boto3.dynamodb.conditions import Attr

        items: list[dict] = []
        scan_kwargs = {"FilterExpression": Attr("owner_sub").eq(owner_sub)}
        response = self._table.scan(**scan_kwargs)
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = self._table.scan(ExclusiveStartKey=response["LastEvaluatedKey"], **scan_kwargs)
            items.extend(response.get("Items", []))

        flows = []
        for item in items:
            try:
                flow = _deserialize_flow(item)
            except Exception as e:
                logger.warning("Failed to deserialize flow item: %s", e)
                continue
            # Defence-in-depth: re-check after deserialization in case a
            # rogue row sneaks past the FilterExpression (legacy items
            # missing the attribute are correctly excluded by Attr.eq).
            if getattr(flow, "owner_sub", None) == owner_sub:
                flows.append(flow)

        return sorted(flows, key=lambda c: c.updated_at, reverse=True)

    def clear(self) -> None:
        """Clear all flows from DynamoDB (for testing).

        Scans the table and deletes each item individually.
        """
        items = _scan_table(self._table)
        for item in items:
            _delete_item(self._table, {"flow_id": item["flow_id"]})
        logger.info("Cleared all flows from table %s", self._table_name)
