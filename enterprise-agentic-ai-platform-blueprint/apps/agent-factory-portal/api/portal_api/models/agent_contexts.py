# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Scoped display and containment data shared by release, graph, connection and metrics views."""

import heapq
import json
from collections.abc import Iterable

from pydantic import BaseModel

from portal_api.models.dashboard import PROXY_BODY_BUDGET, escaped_body_size
from portal_api.models.portal import ReadScopeInfo
from portal_api.models.wire import Agent

PAGE_COUNT = 250


class ContextTooLarge(Exception):
    """A single complete projected record cannot be transported by the buffered proxy."""


class ContainmentFlag(BaseModel):
    contained: bool | None


class AgentContext(BaseModel):
    id: str
    name: str
    tenant_id: str | None
    account_id: str | None
    account_alias: str | None
    agent_arn: str | None
    flags: ContainmentFlag


class AgentContextsPage(BaseModel):
    items: list[AgentContext]
    next_after: str | None
    read_scope: ReadScopeInfo


def page_for(agents: Iterable[Agent], after: str, scope: ReadScopeInfo) -> AgentContextsPage:
    rows = heapq.nsmallest(PAGE_COUNT + 1, (a for a in agents if a.id > after), key=lambda a: a.id)
    page = AgentContextsPage(items=[], next_after=None, read_scope=scope)
    size = escaped_body_size(page.model_dump_json())
    if size > PROXY_BODY_BUDGET:
        raise ContextTooLarge
    for index, agent in enumerate(rows[:PAGE_COUNT]):
        row = AgentContext(
            id=agent.id,
            name=agent.name,
            tenant_id=agent.tenant_id,
            account_id=agent.account_id,
            account_alias=agent.account_alias,
            agent_arn=agent.agent_arn,
            flags=ContainmentFlag(contained=agent.flags.contained),
        )
        next_after = row.id if index + 1 < len(rows) else None
        # Measure the outer proxy JSON string as well as the page. An ID appears a second
        # time as the continuation, so reserve its escaped encoding before accepting its row.
        cursor_overhead = escaped_body_size(json.dumps(next_after, ensure_ascii=False)) - len("null")
        size += escaped_body_size(row.model_dump_json()) + int(bool(page.items))
        if size + cursor_overhead > PROXY_BODY_BUDGET:
            if not page.items:
                raise ContextTooLarge
            break
        page.items.append(row)
        page.next_after = next_after
    return page
