# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The two proposal functions behind their Lambda handlers, for the tests. Nothing here touches the network.

``Functions`` runs the proposer function and the change approver function
over one audit table fake and one stand-in for what they read to check a
change (``tests/proposal_world.FakeReader``). A request goes to the function
that serves its route in a deployment, unless a test names another.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import Depends
from mangum import Mangum

from portal_api.actions import app as actions_app
from portal_api.actions.proposal_flow import ProposalService
from portal_api.aws import proposal_store
from portal_api.config import ActionSettings, get_action_settings
from portal_api.identity.provider import Principal
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION
from tests.fakes import FakeDynamo
from tests.proposal_world import FakeReader
from tests.test_api import event

TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
PROD_ACCOUNT = "555555555555"
PROPOSER, CHANGE_APPROVER = "proposer", "change-approver"


def cell(tenant: str, agent: str, environment: str, account: str, checks: bool = True) -> dict[str, Any]:
    return {
        "tenantId": tenant,
        "agentId": agent,
        "environment": environment,
        "accountId": account,
        "region": REGION,
        "readerRoleArn": f"arn:aws:iam::{account}:role/agenticai-portal-reader",
        "externalId": "portal-ext-id",
        **({"proposalChecks": True} if checks else {}),
    }


# Two Workstreams of ws1 (one with a nonproduction and a production cell) and one of ws2.
CELLS = [
    cell("ws1", "travel-agent", "nonprod", CELL_ACCOUNT),
    cell("ws1", "travel-agent", "prod", PROD_ACCOUNT),
    cell("ws1", "quiet-agent", "nonprod", CELL_ACCOUNT),
    cell("ws2", "claims-agent", "prod", OTHER_ACCOUNT),
]

# developer, tenant ws1; recorded by the verified email
DEV = {"sub": "dev-1", "email": "dev@example.com", "email_verified": True, "cognito:groups": "[devs]"}
DEV_TOO = {"sub": "dev-9", "cognito:groups": "[devs]"}  # a second developer of ws1
DEV2 = {"sub": "dev-2", "cognito:groups": "[devs2]"}  # developer, tenant ws2
ANN = {"sub": "ann-1", "email": "ann@example.com", "email_verified": True, "cognito:groups": "[approvers]"}
ANN2 = {"sub": "ann-2", "cognito:groups": "[approvers2]"}  # approver, tenant ws2
SEC = {"sub": "sec-1", "cognito:groups": "[sec]"}  # security, tenants ws1 and ws2
SEC_TOO = {"sub": "sec-9", "cognito:groups": "[sec]"}
PAT = {"sub": "pat-1", "cognito:groups": "[platform-admins]"}  # platform, every tenant
PAT_TOO = {"sub": "pat-9", "cognito:groups": "[platform-admins]"}
SRE = {"sub": "sre-1", "cognito:groups": "[sre-team]"}
VIEW = {"sub": "view-1", "cognito:groups": "[viewers]"}

REASON = "The agents of the team need this change."
DECISION = "Reviewed with the owners of the Workstream."
TOOLS = {"add": ["tool-hidden"], "remove": []}
PROMOTE = {"from": "LOG_ONLY", "to": "ENFORCE"}
DEMOTE = {"from": "ENFORCE", "to": "LOG_ONLY"}
NOT_FOUND = (404, {"detail": "Proposal not found"})
NO_WORKSTREAM = (404, {"detail": "Workstream not found"})


class Functions:
    """The proposer function and the change approver function over one audit table and one reader."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, cells: list[dict[str, Any]] | None = None) -> None:
        self.monkeypatch = monkeypatch
        monkeypatch.setenv("PORTAL_CELLS", json.dumps(CELLS if cells is None else cells))
        self.dynamo: Any = FakeDynamo()
        # The table each function uses. A test gives one of them a table of its own to play its role's policy.
        self.tables: dict[str, Any] = {}
        self.reader = FakeReader()
        self.answers: list[str] = []  # every answer, as it was sent
        world = self

        def service(part: str) -> Any:
            def build(
                settings: ActionSettings = Depends(get_action_settings),
                principal: Principal = Depends(actions_app.action_principal),
            ) -> ProposalService:
                return ProposalService(settings, world.tables.get(part, world.dynamo), principal, world.reader)

            return build

        self.handlers = {}
        for part in (PROPOSER, CHANGE_APPROVER):
            application = actions_app.create_action_app(part)
            application.dependency_overrides[actions_app.proposal_service] = service(part)
            self.handlers[part] = Mangum(application, lifespan="off")

    # --- requests ---------------------------------------------------------------------------------------

    @staticmethod
    def serves(path: str) -> str:
        """The function that serves a route in a deployment."""
        return CHANGE_APPROVER if path.endswith(("/approve", "/reject")) else PROPOSER

    def post(
        self, path: str, claims: dict | None, body: Any, function: str | None = None, configured: str | None = None
    ) -> tuple[int, Any]:
        """One POST, to the function that serves the route unless ``function`` names another.

        ``configured`` is what ``PORTAL_ACTION_ROLE`` says in that function,
        when a test wires a function to another part than its handler's.
        """
        part = function or self.serves(path)
        self.monkeypatch.setenv("PORTAL_ACTION_ROLE", configured or part)
        request = event(path, "POST", claims)
        request["body"] = body if isinstance(body, str) else json.dumps(body)
        request["headers"]["content-type"] = "application/json"
        response = self.handlers[part](request, None)
        self.answers.append(response["body"])
        return response["statusCode"], json.loads(response["body"])

    def propose(
        self,
        claims: dict | None = DEV,
        kind: str = "tool_subscription",
        change: dict[str, Any] | None = None,
        agent: str = "travel-agent",
        tenant: str = "ws1",
        **more: Any,
    ) -> tuple[int, Any]:
        if change is None:
            change = TOOLS if kind == "tool_subscription" else PROMOTE
        body = {"tenant_id": tenant, "agent_id": agent, "kind": kind, "change": change, "reason": REASON, **more}
        return self.post("/proposals", claims, body)

    def made(self, claims: dict = DEV, kind: str = "tool_subscription", **more: Any) -> str:
        """A proposal that was accepted: its id."""
        code, body = self.propose(claims, kind, **more)
        assert code == 201, body
        return body["proposal_id"]

    def decide(self, action: str, claims: dict | None, proposal_id: str, reason: str = DECISION) -> tuple[int, Any]:
        return self.post(f"/proposals/{proposal_id}/{action}", claims, {"reason": reason})

    def withdraw(self, claims: dict | None, proposal_id: str, reason: str = "No longer needed by the team.") -> Any:
        return self.post(f"/proposals/{proposal_id}/withdraw", claims, {"reason": reason})

    # --- what the table holds -----------------------------------------------------------------------------

    def state(self, proposal_id: str) -> Any:
        tenant, agent, serial = proposal_id.split(".")
        return proposal_store.read_state(self.dynamo, TABLE, tenant, agent, serial)

    def status(self, proposal_id: str) -> str:
        return self.state(proposal_id).status

    def events(self, prefix: str = "") -> list[dict[str, str]]:
        """The events of the partitions that begin with ``prefix``, oldest first."""
        return [row for row in self.dynamo.events() if row["pk"].startswith(prefix)]

    def trail(self, prefix: str = "") -> list[tuple[str, str, str]]:
        return [(e["action"], e["phase"], e["outcome"]) for e in self.events(prefix)]

    def items(self, prefix: str) -> list[dict[str, str]]:
        """The items under one sort-key prefix (a proposal's four are no events), in order of their keys."""
        rows = sorted(self.dynamo.items.values(), key=lambda item: (item["pk"]["S"], item["sk"]["S"]))
        return [{k: v["S"] for k, v in row.items()} for row in rows if row["sk"]["S"].startswith(prefix)]

    def stored(self) -> str:
        """Everything the audit table holds, as one text."""
        return json.dumps(list(self.dynamo.items.values()))


def refusals_logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The refusals a function logged instead of writing them to the audit trail."""
    return [r.getMessage() for r in caplog.records if "not written to the audit trail" in r.getMessage()]
