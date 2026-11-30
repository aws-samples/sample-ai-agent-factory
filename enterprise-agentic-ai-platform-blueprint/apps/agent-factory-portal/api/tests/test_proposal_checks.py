# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What the two proposal functions read to check a change (``portal_api/actions/proposal_checks.py``).

The real reader over stand-ins for the Platform Registry, the Tool Gateways
of two cell accounts and their decision metrics. Every refusal has its
positive twin.

1. Which gateways are a Workstream's, and which cells are asked.
2. A cell that does not let the functions in, and a read that fails.
3. The tool records of the Platform Registry.
4. The promotion check.
5. The role and the session name the reads are made with.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from portal_api import proposals
from portal_api.actions import app as actions_app
from portal_api.actions import proposal_checks
from portal_api.aws import agentcore
from portal_api.aws.cloudwatch import ALLOW_DECISIONS, DENY_DECISIONS
from portal_api.aws.session import SESSION_PROPOSALS, AwsClients
from portal_api.config import load_action_settings
from portal_api.mappers import promotion
from tests.conftest import BASE_ENV, CELL_ACCOUNT, OTHER_ACCOUNT, REGION, T0, FakeClient, FakeClients, tool_record
from tests.fakes import FakeDecisionMetrics, client_error
from tests.proposal_functions import PROD_ACCOUNT, cell

NOW = dt.datetime(2026, 3, 10, 9, 30, 15, tzinfo=dt.UTC)
START, END = dt.datetime(2026, 3, 3, 10, tzinfo=dt.UTC), dt.datetime(2026, 3, 10, 10, tzinfo=dt.UTC)
HOUR = dt.timedelta(hours=1)
CREDS = {"aws_access_key_id": "test-access-key-id", "aws_secret_access_key": "s" * 40}  # noqa: S106 - not a secret
WORKSTREAM_TAGS = {"tenant-id": "ws1", "agent-id": "travel-agent"}

# The Workstream ws1/travel-agent has a nonproduction cell in an account it shares with ws9, and a
# production cell in an account of its own. ws2 runs elsewhere.
CELLS = [
    cell("ws1", "travel-agent", "nonprod", CELL_ACCOUNT),
    cell("ws1", "travel-agent", "prod", PROD_ACCOUNT),
    cell("ws1", "quiet-agent", "nonprod", CELL_ACCOUNT),
    cell("ws9", "other-agent", "nonprod", CELL_ACCOUNT),
    cell("ws2", "claims-agent", "prod", OTHER_ACCOUNT),
]


def gateway(
    account: str,
    name: str,
    tags: dict[str, str],
    mode: str | None = "LOG_ONLY",
    tools: tuple[str, ...] = ("tool-echo",),
) -> dict:
    """A Tool Gateway as the service holds one: the gateway, its targets and its tags."""
    gateway_id = f"{name}-abcdefghij"
    arn = f"arn:aws:bedrock-agentcore:{REGION}:{account}:gateway/{gateway_id}"
    configuration = {
        "policyEngineConfiguration": {
            "arn": f"arn:aws:bedrock-agentcore:{REGION}:{account}:policy-engine/{engine_of(name)}",
            "mode": mode,
        }
    }
    targets = [
        {
            "targetId": f"TARGET{index}",
            "name": tool,
            "status": "READY",
            "targetConfiguration": {
                "mcp": {
                    "lambda": {"toolSchema": {"inlinePayload": [{"name": tool, "inputSchema": {"type": "object"}}]}}
                }
            },
        }
        for index, tool in enumerate(tools)
    ]
    return {
        "gateway": {
            "gatewayArn": arn,
            "gatewayId": gateway_id,
            "name": name,
            "status": "READY",
            "authorizerType": "AWS_IAM",
            "protocolType": "MCP",
            "createdAt": T0,
            "updatedAt": T0,
            **(configuration if mode else {}),
        },
        "targets": targets,
        "tags": tags,
    }


def engine_of(name: str) -> str:
    """The id of the policy engine of the gateway of that name."""
    return f"{name.replace('-', '_')}_engine-klmnopqrst"


class GatewayService:
    """A stand-in for the AgentCore control plane of one cell account, as the gateway reads use it."""

    def __init__(self, gateways: list[dict[str, Any]]) -> None:
        self.gateways = {bundle["gateway"]["gatewayId"]: bundle for bundle in gateways}
        self.fail: dict[tuple[str, str], Exception] = {}  # (operation, gateway id) to what it raises
        self.calls: list[tuple[str, str]] = []

    def _enter(self, operation: str, gateway_id: str) -> None:
        self.calls.append((operation, gateway_id))
        if (operation, gateway_id) in self.fail:
            raise self.fail[(operation, gateway_id)]

    def get_paginator(self, operation: str) -> Any:
        service = self

        class Pages:
            def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
                if operation == "list_gateways":
                    service._enter(operation, "")
                    return [{"items": [{"gatewayId": gateway_id} for gateway_id in service.gateways]}]
                assert operation == "list_gateway_targets", operation
                gateway_id = kwargs["gatewayIdentifier"]
                service._enter(operation, gateway_id)
                targets = service.gateways[gateway_id]["targets"]
                return [{"items": [{"targetId": t["targetId"], "name": t["name"]} for t in targets]}]

        return Pages()

    def get_gateway(self, gatewayIdentifier: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_gateway", gatewayIdentifier)
        return dict(self.gateways[gatewayIdentifier]["gateway"])

    def get_gateway_target(self, gatewayIdentifier: str, targetId: str) -> dict[str, Any]:  # noqa: N803
        self._enter("get_gateway_target", gatewayIdentifier)
        return next(dict(t) for t in self.gateways[gatewayIdentifier]["targets"] if t["targetId"] == targetId)

    def list_tags_for_resource(self, resourceArn: str) -> dict[str, Any]:  # noqa: N803
        gateway_id = resourceArn.rsplit("/", 1)[-1]
        self._enter("list_tags_for_resource", gateway_id)
        return {"tags": dict(self.gateways[gateway_id]["tags"])}


class Scene:
    """The reader over two cell accounts and a registry."""

    def __init__(self, cells: list[dict[str, Any]] | None = None) -> None:
        env = {**BASE_ENV, "PORTAL_ACTION_ROLE": "proposer", "PORTAL_CELLS": json.dumps(cells or CELLS)}
        self.settings = load_action_settings(env)
        self.nonprod = GatewayService(
            [
                gateway(
                    CELL_ACCOUNT,
                    "travel-tools",
                    {**WORKSTREAM_TAGS, "environment": "nonprod"},
                    tools=("tool-echo", "tool-old"),
                ),
                # Of another Workstream of the same tenant, of the tenant that shares the account, and of nobody.
                gateway(CELL_ACCOUNT, "quiet-tools", {"tenant-id": "ws1", "agent-id": "quiet-agent"}, "ENFORCE"),
                gateway(CELL_ACCOUNT, "other-tools", {"tenant-id": "ws9", "agent-id": "other-agent"}, "ENFORCE"),
                gateway(CELL_ACCOUNT, "stray-tools", {}, None),
            ]
        )
        self.prod = GatewayService(
            [gateway(PROD_ACCOUNT, "travel-tools-prod", {**WORKSTREAM_TAGS, "environment": "prod"})]
        )
        self.elsewhere = GatewayService(
            [gateway(OTHER_ACCOUNT, "claims-tools", {"tenant-id": "ws2", "agent-id": "claims-agent"})]
        )
        self.metrics = {CELL_ACCOUNT: FakeDecisionMetrics(), PROD_ACCOUNT: FakeDecisionMetrics()}
        self.records = [
            tool_record("tool-echo"),
            tool_record("tool-old", "DEPRECATED"),
            tool_record("tool-draft", "DRAFT"),
        ]
        self.registry_calls: list[str] = []
        self.registry = FakeClient(
            {
                "list_registry_records": [{"registryRecords": [self._summary(r) for r in self.records]}],
                "get_registry_record": self._record,
            }
        )
        self.clients = FakeClients(
            {
                (CELL_ACCOUNT, "bedrock-agentcore-control"): self.nonprod,
                (PROD_ACCOUNT, "bedrock-agentcore-control"): self.prod,
                (OTHER_ACCOUNT, "bedrock-agentcore-control"): self.elsewhere,
                (CELL_ACCOUNT, "cloudwatch"): self.metrics[CELL_ACCOUNT],
                (PROD_ACCOUNT, "cloudwatch"): self.metrics[PROD_ACCOUNT],
            }
        )
        self.reader = proposal_checks.Reader(self.settings, self.clients, self.registry)  # type: ignore[arg-type]
        self.workstream = proposals.workstream_named(self.settings.cells, "ws1", "travel-agent")

    @staticmethod
    def _summary(record: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in record.items() if key != "descriptors"}

    def _record(self, registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
        self.registry_calls.append(recordId)
        return dict(next(record for record in self.records if record["recordId"] == recordId))


@pytest.fixture
def scene() -> Scene:
    return Scene()


# --- 1. which gateways are a Workstream's --------------------------------------------------------------------


def test_the_gateways_of_a_workstream_are_those_in_its_cells_whose_tags_name_it(scene):
    found = scene.reader.gateways(scene.workstream)
    assert [(g.server.name, g.server.environment, g.enforcement_mode) for g in found] == [
        ("travel-tools", "nonprod", "log_only"),
        ("travel-tools-prod", "prod", "log_only"),
    ]
    # Each is read through the cell of its own environment, and only the Workstream's two accounts were asked.
    assert [(g.cell.environment, g.cell.account_id) for g in found] == [
        ("nonprod", CELL_ACCOUNT),
        ("prod", PROD_ACCOUNT),
    ]
    assert sorted(set(scene.clients.cell_calls)) == sorted(
        [(CELL_ACCOUNT, "bedrock-agentcore-control"), (PROD_ACCOUNT, "bedrock-agentcore-control")]
    )
    assert scene.elsewhere.calls == [] and scene.registry.calls == []
    assert scene.reader.modes(found) == [
        proposals.GatewayMode("travel-tools", "nonprod", "log_only"),
        proposals.GatewayMode("travel-tools-prod", "prod", "log_only"),
    ]
    # Another Workstream of the tenant has its own, in the account they share.
    quiet = proposals.workstream_named(scene.settings.cells, "ws1", "quiet-agent")
    assert [(g.server.name, g.enforcement_mode) for g in scene.reader.gateways(quiet)] == [("quiet-tools", "enforce")]


@pytest.mark.parametrize(
    ("tags", "counts"),
    [
        ({"tenant-id": "ws1", "agent-id": "travel-agent"}, True),
        ({"tenant-id": "ws1", "agent-id": "travel-agent", "environment": "nonprod"}, True),
        # In an account two tenants share, the place does not say whose a gateway is: its own tags must.
        ({"tenant-id": "ws9", "agent-id": "travel-agent"}, False),
        ({"tenant-id": "ws1", "agent-id": "other-agent"}, False),
        ({"agent-id": "travel-agent"}, False),
        ({"tenant-id": "ws1"}, False),
        ({}, False),
    ],
)
def test_a_gateway_counts_for_a_workstream_only_when_its_own_tags_name_the_tenant_and_the_agent(tags, counts):
    scene = Scene()
    scene.nonprod.gateways = {}
    scene.prod.gateways = {}
    bundle = gateway(CELL_ACCOUNT, "tagged-tools", tags)
    scene.nonprod.gateways[bundle["gateway"]["gatewayId"]] = bundle
    assert [g.server.name for g in scene.reader.gateways(scene.workstream)] == (["tagged-tools"] if counts else [])


# --- 2. a cell that does not let the functions in, and a read that fails --------------------------------------


def test_a_cell_that_does_not_let_the_functions_in_is_not_asked_and_neither_is_any_other(scene):
    closed = [
        cell("ws1", "travel-agent", "nonprod", CELL_ACCOUNT),
        cell("ws1", "travel-agent", "prod", PROD_ACCOUNT, checks=False),
    ]
    other = Scene(closed)
    with pytest.raises(proposal_checks.NotGranted) as refused:
        other.reader.gateways(other.workstream)
    assert refused.value.environments == ["prod"]
    assert other.clients.cell_calls == [] and other.nonprod.calls == [] and other.prod.calls == []
    neither = [cell("ws1", "travel-agent", "nonprod", CELL_ACCOUNT, checks=False), closed[1]]
    with pytest.raises(proposal_checks.NotGranted) as refused:
        Scene(neither).reader.gateways(proposals.workstream_named(Scene(neither).settings.cells, "ws1", "travel-agent"))
    assert refused.value.environments == ["nonprod", "prod"]
    # Twin: with both cells open, both are asked.
    assert len(scene.reader.gateways(scene.workstream)) == 2


@pytest.mark.parametrize(
    ("operation", "gateway_id"),
    [
        ("list_gateways", ""),
        ("get_gateway", "travel-tools-abcdefghij"),
        ("list_gateway_targets", "travel-tools-abcdefghij"),
        ("get_gateway_target", "travel-tools-abcdefghij"),
        ("list_tags_for_resource", "travel-tools-abcdefghij"),
        # A gateway of somebody else that cannot be read stops the check too: whose it is, is not known.
        ("list_tags_for_resource", "stray-tools-abcdefghij"),
        ("get_gateway", "other-tools-abcdefghij"),
    ],
)
def test_a_gateway_that_cannot_be_read_stops_the_check_and_is_never_left_out(scene, operation, gateway_id):
    scene.nonprod.fail[(operation, gateway_id)] = client_error("ThrottlingException", operation)
    with pytest.raises(proposal_checks.ReadFailed) as failed:
        scene.reader.gateways(scene.workstream)
    assert (failed.value.what, failed.value.code) == (
        "The Tool Gateways of the Workstream could not be read",
        "ThrottlingException",
    )
    # Twin: the inventory's read of the same account leaves out what it cannot read, and goes on.
    if operation != "list_gateways":
        lenient = agentcore.list_gateways(scene.nonprod)
        assert 3 <= len(lenient) <= 4
    scene.nonprod.fail.clear()
    assert len(scene.reader.gateways(scene.workstream)) == 2


def test_a_reader_role_that_cannot_be_assumed_stops_the_check(scene):
    scene.clients.clients[(PROD_ACCOUNT, "bedrock-agentcore-control")] = client_error("AccessDenied", "AssumeRole")
    with pytest.raises(proposal_checks.ReadFailed) as failed:
        scene.reader.gateways(scene.workstream)
    assert failed.value.code == "AccessDenied"


# --- 3. the tool records of the Platform Registry ---------------------------------------------------------------


def test_the_approved_tools_are_the_tool_records_whose_status_is_approved(scene):
    scene.records.append(
        {
            **tool_record("tool-agent"),
            "descriptors": {
                "custom": {
                    "data": json.dumps({"schemaVersion": "agenticai.agent-governance/1.0", "toolId": "tool-agent"})
                }
            },
        }
    )
    scene.registry.responses["list_registry_records"] = [
        {"registryRecords": [scene._summary(r) for r in scene.records]}
    ]
    assert scene.reader.approved_tool_ids() == frozenset({"tool-echo"})
    # The registry is read once for a request, whatever of it is asked.
    asked = len(scene.registry_calls)
    assert asked == 4 and scene.reader.approved_tool_ids() == frozenset({"tool-echo"})
    scene.reader.gateways(scene.workstream, with_tools=True)
    assert len(scene.registry_calls) == asked
    # It is the registry the function is told of: the Platform Registry.
    assert {call[1].get("registryId") for call in scene.registry.calls if call[0] == "get_registry_record"} == {
        BASE_ENV["PORTAL_REGISTRY_ID"]
    }


def test_the_tools_a_workstream_serves_are_read_from_its_gateways_targets_and_the_tool_records(scene):
    found = scene.reader.gateways(scene.workstream, with_tools=True)
    # A tool whose record is deprecated is still served, and can be asked to be removed.
    assert scene.reader.served_tool_ids(found) == frozenset({"tool-echo", "tool-old"})
    # Twin: without the tool records a target names no tool of the catalog.
    assert Scene().reader.served_tool_ids(Scene().reader.gateways(scene.workstream)) == frozenset()


def test_a_tool_record_that_could_not_be_read_stops_the_check(scene):
    def refuse(registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
        if recordId == "rectoolold":
            raise client_error("ThrottlingException", "GetRegistryRecord")
        return scene._record(registryId, recordId)

    scene.registry.responses["get_registry_record"] = refuse
    with pytest.raises(proposal_checks.ReadFailed) as failed:
        scene.reader.approved_tool_ids()
    assert (failed.value.what, failed.value.code) == (
        "A tool record of the Platform Registry could not be read",
        "RecordNotRead",
    )
    # The list itself cannot be read.
    other = Scene()
    other.registry.responses["list_registry_records"] = client_error("AccessDeniedException", "ListRegistryRecords")
    with pytest.raises(proposal_checks.ReadFailed) as failed:
        other.reader.gateways(other.workstream, with_tools=True)
    assert failed.value.code == "AccessDeniedException" and other.nonprod.calls == []


# --- 4. the promotion check ---------------------------------------------------------------------------------------


def series(metric: str, engine: str, gateway_id: str, tool: str, value: float) -> tuple[str, dict[str, str], dict]:
    dimensions = {
        "PolicyEngine": engine,
        "TargetResource": gateway_id,
        "ToolName": tool,
        "OperationName": "AuthorizeAction",
        "Mode": "LOG_ONLY",
    }
    return metric, dimensions, {END - HOUR: value}


def test_the_promotion_check_of_each_gateway_is_the_read_apis_check_of_it(scene):
    nonprod, prod = scene.reader.gateways(scene.workstream)
    scene.metrics[CELL_ACCOUNT].series = [
        series(
            ALLOW_DECISIONS, "travel_tools_engine-klmnopqrst", "travel-tools-abcdefghij", "tool-echo___tool-echo", 9.0
        ),
        series(DENY_DECISIONS, "travel_tools_engine-klmnopqrst", "travel-tools-abcdefghij", "tool-old___tool-old", 2.0),
    ]
    scene.metrics[PROD_ACCOUNT].series = [
        series(
            ALLOW_DECISIONS,
            "travel_tools_prod_engine-klmnopqrst",
            "travel-tools-prod-abcdefghij",
            "tool-echo___tool-echo",
            5.0,
        )
    ]
    checks = scene.reader.promotion_checks([nonprod, prod], NOW)
    assert [(c["gateway_name"], c["environment"], c["verdict"]) for c in checks] == [
        ("travel-tools", "nonprod", "would_deny"),
        ("travel-tools-prod", "prod", "clean"),
    ]
    assert checks[0]["totals"] == {"allow": 9, "deny": 2, "no_determining_policy": 0, "mismatch_errors": 0}
    assert checks[0]["gateway_id"] == "travel-tools-abcdefghij"
    # The window is the read API's default: seven days that end with the running hour.
    assert checks[0]["window"] == {"from": "2026-03-03T10:00:00Z", "to": "2026-03-10T10:00:00Z", "days": 7}
    assert promotion.window(NOW, promotion.DEFAULT_DAYS) == (START, END)
    # It is the same check, with the same hash, as the one the gateway's page shows for that window.
    from portal_api.aws import cloudwatch

    decisions = cloudwatch.policy_decision_metrics(
        scene.metrics[CELL_ACCOUNT],
        "travel_tools_engine-klmnopqrst",
        ("travel-tools-abcdefghij", nonprod.arn),
        START,
        END,
    )
    assert checks[0]["check_sha256"] == promotion.check(nonprod, START, END, 7, decisions).check_sha256
    summary = proposals.check_summary(checks, False)
    assert summary["verdict"] == "would_deny" and summary["totals"]["allow"] == 14
    # A window with no decision on a single action says nothing.
    scene.metrics[PROD_ACCOUNT].series = []
    assert scene.reader.promotion_checks([prod], NOW)[0]["verdict"] == "no_traffic"


def test_a_check_that_cannot_be_read_says_so_and_never_raises(scene):
    nonprod, prod = scene.reader.gateways(scene.workstream)
    scene.metrics[CELL_ACCOUNT].fail["list_metrics"] = client_error("AccessDenied", "ListMetrics")
    (check,) = scene.reader.promotion_checks([nonprod], NOW)
    assert check["verdict"] == "not_readable" and check["totals"] is None and check["check_sha256"] is None
    assert check["warnings"][0] == "The decision metrics could not be read (AccessDenied)."
    assert "cloudwatch:ListMetrics" in check["warnings"][1]
    # A reader role that cannot be assumed for the metrics is the same to the check.
    scene.clients.clients[(PROD_ACCOUNT, "cloudwatch")] = client_error("AccessDenied", "AssumeRole")
    assert scene.reader.promotion_checks([prod], NOW)[0]["verdict"] == "not_readable"
    # An engine outside the gateway's cell is not read.
    outside = gateway(CELL_ACCOUNT, "far-tools", WORKSTREAM_TAGS)
    outside["gateway"]["policyEngineConfiguration"]["arn"] = (
        f"arn:aws:bedrock-agentcore:{REGION}:{OTHER_ACCOUNT}:policy-engine/far_engine-klmnopqrst"
    )
    scene.nonprod.gateways = {outside["gateway"]["gatewayId"]: outside}
    scene.prod.gateways = {}
    (far,) = scene.reader.gateways(scene.workstream)
    assert scene.reader.promotion_checks([far], NOW)[0]["warnings"] == [promotion.ENGINE_OUTSIDE_CELL]
    # Whatever the rules are handed, a check that was not read never lets a promotion pass.
    refused = proposals.promotion_refusal(proposals.check_summary([check], True), True, proposals.CREATE)
    assert refused is not None and "PRO-05-N" in refused.reason


# --- 5. the role and the session name ---------------------------------------------------------------------------------


def test_the_functions_assume_the_cells_reader_role_under_a_session_name_of_their_own(monkeypatch):
    settings = load_action_settings(
        {**BASE_ENV, "PORTAL_ACTION_ROLE": "change-approver", "PORTAL_CELLS": json.dumps(CELLS)}
    )
    monkeypatch.setattr(actions_app, "_clients", {})
    monkeypatch.setattr(
        actions_app,
        "AwsClients",
        lambda **arguments: AwsClients(session=boto3.session.Session(region_name=REGION, **CREDS), **arguments),
    )
    clients = actions_app.proposal_clients(settings)
    assert clients is actions_app.proposal_clients(settings)  # one for the execution environment
    assert SESSION_PROPOSALS == "portal-proposals" and clients._session_name == SESSION_PROPOSALS
    sts = clients.platform("sts", REGION)
    answer = {
        "Credentials": {
            "AccessKeyId": "ASIAFIRSTFIRSTFIRST1",
            "SecretAccessKey": "s" * 40,
            "SessionToken": "t" * 40,
            "Expiration": dt.datetime.now(dt.UTC) + dt.timedelta(minutes=15),
        }
    }
    with Stubber(sts) as stub:
        stub.add_response(
            "assume_role",
            answer,
            {
                # The reader role of the cell, with the cell's external id: no role of the functions' own.
                "RoleArn": f"arn:aws:iam::{CELL_ACCOUNT}:role/agenticai-portal-reader",
                "RoleSessionName": "portal-proposals",
                "DurationSeconds": 900,
                "ExternalId": "portal-ext-id",
            },
        )
        clients.cell(settings.cells[0], "bedrock-agentcore-control")
        stub.assert_no_pending_responses()
