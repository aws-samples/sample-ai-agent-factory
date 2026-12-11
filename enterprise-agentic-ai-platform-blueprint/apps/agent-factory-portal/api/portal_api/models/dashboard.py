# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The initial Fleet page. Each successful section has its individual endpoint's wire shape."""

import json
from json.encoder import encode_basestring_ascii
from typing import Literal

from pydantic import BaseModel, Field

from portal_api.mappers.common import arn_parts
from portal_api.models.portal import FleetHealth, FleetSummary, ObservedServices, ReadScopeInfo
from portal_api.models.posture import FleetPosture
from portal_api.models.wire import Agent

DashboardSection = Literal["summary", "agents", "health", "posture", "observed"]

# Lambda's synchronous 6 MiB quota includes the proxy envelope. Leave room for headers
# (API Gateway admits at most 10 KiB), status and the runtime's outer JSON formatting.
PROXY_BODY_BUDGET = 6 * 1024 * 1024 - 64 * 1024
OVERSIZE = "This section exceeds the Fleet dashboard response size limit."


def escaped_body_size(text: str) -> int:
    # Mangum puts the entire JSON text in a *string* within the Lambda response. This
    # upper bound covers outer quotes/backslashes and either Unicode runtime encoding.
    return len(encode_basestring_ascii(text)) - 2


def agent_list_json(agents: list[Agent], budget: int) -> tuple[str, int]:
    parts = []
    size = 2
    for agent in agents:
        row = agent.model_dump_json()
        size += escaped_body_size(row) + int(bool(parts))
        if size > budget:
            return "", size
        parts.append(row)
    return "[" + ",".join(parts) + "]", size


class FleetDashboard(BaseModel):
    summary: FleetSummary | None = None
    agents: list[Agent] | None = None
    health: FleetHealth | None = None
    posture: FleetPosture | None = None
    observed: ObservedServices | None = None
    errors: dict[DashboardSection, str] = Field(default_factory=dict)
    oversized_sections: list[DashboardSection] = Field(default_factory=list)

    def response_json(self) -> str:
        """Fit complete sections in the actual escaped response. Never truncate a successful section."""
        sections: tuple[DashboardSection, ...] = ("summary", "agents", "health", "posture", "observed")
        errors = self.errors.copy()
        # Reserve space for every possible section omission, even when none will be needed.
        scaffold = {section: None for section in sections}
        reserve = json.dumps(
            {**scaffold, "errors": {s: errors.get(s, OVERSIZE) for s in sections}, "oversized_sections": sections}
        )
        available = PROXY_BODY_BUDGET - escaped_body_size(reserve)
        encoded: dict[DashboardSection, tuple[str, int]] = {}
        omitted: list[DashboardSection] = []
        for section in sections:
            value = getattr(self, section)
            if value is None:
                continue
            if isinstance(value, list):
                text, size = agent_list_json(value, available)
            else:
                text = value.model_dump_json()
                size = escaped_body_size(text)
            if size <= available:
                encoded[section] = (text, size)
            else:
                omitted.append(section)
        # Preserve the independently collected cell health and totals. Then fit as many
        # complete remaining panels as possible; one large panel cannot crowd out smaller ones.
        output = dict.fromkeys(sections, "null")
        for section in sorted(encoded, key=lambda s: (s != "health", s != "summary", encoded[s][1])):
            text, size = encoded[section]
            if size <= available:
                output[section] = text
                available -= size
            else:
                omitted.append(section)
        for section in omitted:
            errors[section] = OVERSIZE
        fields = [f'"{section}":{text}' for section, text in output.items()]
        fields.append('"errors":' + json.dumps(errors, separators=(",", ":")))
        if omitted:
            fields.append('"oversized_sections":' + json.dumps(sorted(omitted)))
        return "{" + ",".join(fields) + "}"


class FleetAgentLink(BaseModel):
    id: str
    name: str


class FleetAgentsPage(BaseModel):
    items: list[FleetAgentLink]
    next_after: str | None
    read_scope: ReadScopeInfo


class FleetAgentFilters(BaseModel):
    """The Agents page's existing URL filters, applied before the directory page boundary."""

    q: str = Field(default="", max_length=128)
    after: str = Field(default="", max_length=128)
    mine: bool = False
    flag: str = Field(default="", max_length=128)
    risk: str = Field(default="", max_length=128)
    state: str = Field(default="", max_length=128)
    lifecycle: str = Field(default="", max_length=128)
    account: str = Field(default="", max_length=128)

    def matches(self, agent: Agent) -> bool:
        if self.flag:
            flag, _, mode = self.flag.partition(":")
            if flag not in type(agent.flags).model_fields:
                return False
            value = getattr(agent.flags, flag)
            if mode == "unknown":
                if value is not None or agent.obligations_closed:
                    return False
            elif value is not True:
                return False
        if self.risk and (agent.obligations_closed or agent.risk.level != self.risk):
            return False
        if self.state and self.state != agent.inventory_state:
            return False
        if self.lifecycle == "awaiting":
            if agent.registration != "registered" or agent.lifecycle_state in {"approved", "deprecated"}:
                return False
        elif self.lifecycle and self.lifecycle != agent.lifecycle_state:
            return False
        if self.account:
            account_id = agent.account_id or (arn_parts(agent.agent_arn) or {}).get("account")
            label = (agent.account_alias or "").strip() or (f"••••{account_id[-4:]}" if account_id else "")
            if self.account != label:
                return False
        return True
