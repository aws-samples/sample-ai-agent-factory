# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Reading the cost snapshot (Amazon DynamoDB, platform account, the function's own role). Query only.

This is all the read API does for billed cost: it reads what the scheduled
collector stored (``portal_api/cost/snapshot.py``). It makes no call to AWS
Cost Explorer or AWS Budgets and assumes no role for cost, so no request to
the portal causes a billed call, however many are sent.

The table is the snapshot table (``PORTAL_COST_TABLE``), never the audit
table. The read API's role may query it under the ``COST#`` leading key and
cannot write it. One request reads one item by its whole key: the last run,
or one account's snapshot. Nothing here follows a partition: a partition of
this table holds one item.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from portal_api.aws.parallel import pmap
from portal_api.aws.session import error_code
from portal_api.cost import snapshot as snap

logger = logging.getLogger(__name__)

READ_WORKERS = 8


def _latest(client: Any, table: str, partition_key: str) -> dict[str, Any] | None:
    """The item of one partition, or ``None`` when there is none. One request, for one item by its whole key."""
    pages = client.get_paginator("query").paginate(
        TableName=table,
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={":pk": {"S": partition_key}, ":prefix": {"S": snap.LATEST}},
        ConsistentRead=True,
        ScanIndexForward=True,
        PaginationConfig={"PageSize": 2},
    )
    for page in pages:
        for item in page.get("Items") or []:
            if (item.get("sk") or {}).get("S") == snap.LATEST:
                return item
        break
    return None


def read_run(client: Any, table: str) -> snap.RunSnapshot | None:
    """The last run the collector stored, or ``None`` when it has stored none.

    Raises ``SnapshotError`` for an item that is not a run of the stored
    form, and what the service raises when the read fails.
    """
    item = _latest(client, table, snap.RUN_KEY)
    return None if item is None else snap.run_from_item(item)


def read_account(client: Any, table: str, account_id: str) -> snap.AccountSnapshot | None:
    """The snapshot stored for one account, or ``None`` when there is none. Raises as ``read_run`` does."""
    item = _latest(client, table, snap.account_key(account_id))
    return None if item is None else snap.account_from_item(item, account_id)


def read(client: Any, table: str, also: Iterable[str] = ()) -> snap.Stored:
    """The whole snapshot: the last run, and the item of each account it lists and of each account in ``also``.

    Raises when the run cannot be read: nothing can be said then. An
    account whose item cannot be read does not stop the others: it is
    listed under ``unreadable`` with the error code. With no run stored,
    no account is read: the collector has not finished a run.
    """
    run = read_run(client, table)
    if run is None:
        return snap.Stored()
    wanted = list(dict.fromkeys([*(account.account_id for account in run.accounts), *also]))

    def one(account_id: str) -> snap.AccountSnapshot | None:
        return read_account(client, table, account_id)

    accounts: dict[str, snap.AccountSnapshot] = {}
    unreadable: dict[str, str] = {}
    for account_id, found in zip(wanted, pmap(one, wanted, max_workers=READ_WORKERS), strict=True):
        if isinstance(found, snap.SnapshotError):
            logger.error("The cost snapshot of an account is not of the stored form: %s", found)
            unreadable[account_id] = snap.NOT_A_SNAPSHOT
        elif isinstance(found, BaseException):
            logger.warning("The cost snapshot of an account could not be read: %s", error_code(found))
            unreadable[account_id] = error_code(found)
        elif found is not None:
            accounts[account_id] = found
    return snap.Stored(run=run, accounts=accounts, unreadable=unreadable)
