# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS Agent Registry calls of the approver function: read one record, set its status."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from botocore.exceptions import ClientError

from portal_api.aws.session import error_code

logger = logging.getLogger(__name__)

# The registry limits statusReason to 255 characters. The full reason is kept in the audit trail.
STATUS_REASON_MAX = 255
TRANSITIONAL = frozenset({"CREATING", "UPDATING"})
# The one error code of a status change that is not yet the answer (``set_status``).
CONFLICT = "ConflictException"
# The pause before the second attempt and the pause before the third, in seconds. There is no fourth attempt.
CONFLICT_PAUSES = (0.4, 1.0)


def get_record(client: Any, registry_id: str, record_id: str) -> dict[str, Any]:
    record = client.get_registry_record(registryId=registry_id, recordId=record_id)
    record.pop("ResponseMetadata", None)
    return record


def wait_until_settled(
    client: Any,
    registry_id: str,
    record_id: str,
    *,
    timeout: float = 12.0,
    interval: float = 0.5,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Wait (bounded) for the record to leave CREATING or UPDATING and return it as last read."""
    sleep = sleep or time.sleep
    deadline = clock() + timeout
    while True:
        record = get_record(client, registry_id, record_id)
        if record.get("status") not in TRANSITIONAL or clock() >= deadline:
            return record
        sleep(interval)


def set_status(
    client: Any,
    registry_id: str,
    record_id: str,
    status: str,
    reason: str,
    *,
    as_decided: Callable[[dict[str, Any]], bool],
    sleep: Callable[[float], None] | None = None,
) -> None:
    """Set the record's status. A change the registry answers with a conflict is sent again, within bounds.

    What was measured, on 2026-12-05: an approval sent within a second of the record's submission
    was answered ``ConflictException`` with a message that asks to try again, while the record
    read PENDING_APPROVAL. The same steps on another record were taken eight minutes later. It
    was the one conflict among 259 status changes that the record's status allowed. A change the
    status does not allow was answered ``ValidationException`` each time. So a conflict says that
    the change met other work on the record, not that the record refuses it. The rule goes by the
    error code and by the record as it is read again. It does not go by the message, which is the
    registry's to word.

    After a conflict the record is read again twice: at once, and once more after the pause, just
    before the change is sent again. The change is sent again only while ``as_decided`` says of
    both reads that the record is still what the decision was taken on. The read after the pause
    is the one that counts when the other work was another person's: the registry takes APPROVED
    on a rejected record and REJECTED on an approved one, so a change sent on a record that was
    decided meanwhile would undo that decision.

    The conflict is raised as it came when the record has changed, when the record cannot be
    read again (that read's error is logged and not raised) and when the last attempt meets a
    conflict too. Every other error is raised at once. There are three attempts at most, with
    ``CONFLICT_PAUSES`` between them.
    """
    sleep = sleep or time.sleep
    attempts = len(CONFLICT_PAUSES) + 1
    attempt = 1
    while True:
        try:
            client.update_registry_record_status(
                registryId=registry_id, recordId=record_id, status=status, statusReason=reason[:STATUS_REASON_MAX]
            )
            return
        except ClientError as refusal:
            if error_code(refusal) != CONFLICT or attempt == attempts:
                raise
            if not _still_as_decided(client, registry_id, record_id, as_decided):
                raise
            sleep(CONFLICT_PAUSES[attempt - 1])
            if not _still_as_decided(client, registry_id, record_id, as_decided):
                raise
        attempt += 1
        logger.warning(
            "The registry answered the status change of record %s with a conflict: attempt %d of %d follows",
            record_id,
            attempt,
            attempts,
        )


def _still_as_decided(
    client: Any, registry_id: str, record_id: str, as_decided: Callable[[dict[str, Any]], bool]
) -> bool:
    """Whether the record, read again after a conflict, is still what the decision was taken on.

    A record that cannot be read is not known to be, so the answer is no.
    """
    try:
        record = get_record(client, registry_id, record_id)
    except Exception as exc:  # noqa: BLE001 - whatever stops the read, the conflict stays the answer
        logger.warning(
            "Record %s could not be read again after a conflict (%s): its status change is not sent again",
            record_id,
            error_code(exc),
        )
        return False
    if not as_decided(record):
        logger.warning(
            "Record %s is no longer what the decision was taken on: its status change is not sent again", record_id
        )
        return False
    return True
