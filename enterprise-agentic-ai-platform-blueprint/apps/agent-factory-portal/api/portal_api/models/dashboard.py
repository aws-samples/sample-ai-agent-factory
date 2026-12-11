# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The initial Fleet page. Each successful section has its individual endpoint's wire shape."""

from typing import Literal

from pydantic import BaseModel, Field

from portal_api.models.portal import FleetHealth, FleetSummary, ObservedServices
from portal_api.models.posture import FleetPosture
from portal_api.models.wire import Agent

DashboardSection = Literal["summary", "agents", "health", "posture", "observed"]


class FleetDashboard(BaseModel):
    summary: FleetSummary | None = None
    agents: list[Agent] | None = None
    health: FleetHealth | None = None
    posture: FleetPosture | None = None
    observed: ObservedServices | None = None
    errors: dict[DashboardSection, str] = Field(default_factory=dict)
