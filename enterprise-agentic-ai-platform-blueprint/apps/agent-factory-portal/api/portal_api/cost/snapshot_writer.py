# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Writing the cost snapshot. The cost collector's one write; the read API does not import this module.

The snapshot table is not the audit table, and nothing here is an audit
record: an item of it is the last reading, and the next run replaces it. So
this is the one write of the portal, beside the latest review attestation,
that replaces an item. It never updates a part of an item and never deletes
one.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

from portal_api.cost.snapshot import AT_ATTRIBUTE


def put(client: Any, table: str, item: dict[str, Any]) -> bool:
    """Store one snapshot item in place of the one under its key. False when the stored one is not older.

    The condition compares the time the stored item describes with this
    item's own. Both are the collector's clock in one fixed form, so they
    compare as text. A run that was overtaken (two invocations at the same
    moment, a write that is sent again) therefore never puts an older
    reading over a newer one. ``at`` is a reserved word of the service,
    hence the name. Any other failure of the write is raised.
    """
    try:
        client.put_item(
            TableName=table,
            Item=item,
            ConditionExpression="attribute_not_exists(#at) OR #at < :at",
            ExpressionAttributeNames={"#at": AT_ATTRIBUTE},
            ExpressionAttributeValues={":at": item[AT_ATTRIBUTE]},
        )
    except ClientError as exc:
        if (exc.response.get("Error") or {}).get("Code") != "ConditionalCheckFailedException":
            raise
        return False
    return True
