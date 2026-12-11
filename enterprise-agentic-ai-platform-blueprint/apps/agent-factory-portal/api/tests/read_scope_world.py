# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A fleet of three tenants for the read scope tests. Nothing here touches the network.

The places:

- ``place-one`` is an account two tenants share: ``ws1`` and ``hub9``. It holds
  the Runtime of ``ws1`` (tagged), a Runtime with no ``tenant-id`` tag, the
  Tool Gateway of ``ws1`` and the Tool Gateway of ``hub9``.
- ``place-two`` is the account of ``ws2`` alone, and the portal's own account
  (so CloudWatch Omni is read there). It holds two Runtimes of ``ws2``, a
  third that a registration of ``ws1`` claims, and the Tool Gateway of ``ws2``.
- An account with no cell, where the organization registry detected a Runtime.

Every cell grants the posture and the data-access reads, and both places
have their security services on, so the properties run over real findings:
each Runtime has a role of its own, a finding about that role, a failed
control, and a policy that names a bucket. Each place also holds two
findings about an operator, which name no agent's role. ``place-one`` is in
the portal's organization, with the tenant-tag guard attached.

Both places have a cost reader, and billed cost was collected once
(``tests/cost_world.py``): every tagged Runtime and Tool Gateway has cost
under its own tags, each place has cost with no tag, and each tenant has a
budget. So the snapshot of the shared place holds rows and a budget of
each of its tenants.

With ``release=True`` the deployment has release approval switched on: every
cell names a Workload pipeline, the pipelines of ``ws1`` and ``ws2`` each hold
an execution whose production approval waits, and each of the two Workstreams
has one earlier release decision and one approved proposal on record
(``tests/release_fakes.py``). Without it no cell names a pipeline, as before.

The deployment takes change proposals, and the Workstreams of ``ws1`` and of
``ws2`` each hold four of them, one in each status, made and settled by the
functions' own code (``tests/proposal_world.py``). With ``proposals=False``
the deployment does not take proposals, and none exist.

``World`` builds the whole fleet, or a part of it, over fakes. A test gets a
caller's answer from it through the real application and the real dependency
that binds the service to the caller's scope: the service the world hands to
the application is bound to no scope.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest
from mangum import Mangum

from portal_api import config, deps, tenant_guard
from portal_api.actions import audit_writer
from portal_api.app import create_app
from portal_api.aws import agentcore, omni, registry
from portal_api.aws import audit as audit_reader
from portal_api.config import load_settings
from portal_api.models.portal import AuditEvent
from tests import cost_world, proposal_world
from tests.conftest import (
    BASE_ENV,
    T0,
    FakeClient,
    FakeClients,
    agent_document,
    make_service,
    runtime_bundle,
    tool_record,
)
from tests.fakes import (
    FakeCellServices,
    FakeDynamo,
    FakeOrganization,
    client_error,
    control_finding,
    threat,
)
from tests.release_fakes import FakeCodePipeline
from tests.test_api import event
from tests.test_inventory import full_record, summary
from tests.test_omni import agent_node

REGION = "eu-west-1"
PLACE_ONE = "222222222222"  # shared by ws1 and hub9
PLACE_TWO = "333333333333"  # ws2 alone, and the portal's own account
NO_CELL = "999999999999"
PLATFORM_ACCOUNT = "111111111111"  # where the registry and the guardrails live: no tenant's place
TABLE = BASE_ENV["PORTAL_AUDIT_TABLE"]
DISCOVERY = "DISCOVERYREG0001"
SECURITY_SERVICES = ("guardduty", "securityhub", "inspector2", "accessanalyzer", "config")
GUARD_POLICY = "AgenticAI-SCP-14-TenantTagGuard"
# The statements of the guard as this checkout holds them: whatever the infrastructure package renders.
# The API keeps no copy. In a copy of the API without the blueprint around it there is none: the fleet
# then attaches a guard of one statement, and its service is given that one to look for.
STAND_IN_GUARD = [
    {
        "Sid": "TheTenantTagStaysWithItsTenant",
        "Effect": "Deny",
        "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
        "Resource": "arn:aws:bedrock-agentcore:*:*:runtime/*",
        "Condition": {
            "ForAnyValue:StringEquals": {"aws:TagKeys": ["tenant-id"]},
            "StringNotEquals": {"aws:ResourceTag/tenant-id": "${aws:PrincipalTag/tenant-id}"},
        },
    }
]
GUARD = tenant_guard.load_guard() or tenant_guard.parse_guard(STAND_IN_GUARD)
GUARD_STATEMENTS = list(GUARD.statements)
OMNI_URL = "https://d-a1b2c3d4e5.cloudwatch-omni.global.app.aws"


# Release approval (``release=True``). The execution of each tenant's pipeline whose production
# approval waits, the one that was decided earlier, and when that decision and the approval of a
# proposal were recorded: a day ago, the same moment for every fleet built in one test run.
RELEASE_WAITING = {"ws1": "aaaaaaaa-1111-4111-8111-aaaaaaaaaaa1", "ws2": "bbbbbbbb-2222-4222-8222-bbbbbbbbbbb2"}
RELEASE_EARLIER = {"ws1": "aaaaaaaa-0000-4000-8000-aaaaaaaaaaa0", "ws2": "bbbbbbbb-0000-4000-8000-bbbbbbbbbbb0"}
RELEASE_SEEDED_AT = (
    (dt.datetime.now(dt.UTC) - dt.timedelta(days=1)).isoformat(timespec="microseconds").replace("+00:00", "Z")
)


def release_pipeline(tenant: str, agent: str) -> str:
    """The name of the Workload pipeline of a Workstream, as the blueprint names it."""
    return f"agenticai-workload-{tenant}-{agent}"


def _arn(account: str, kind: str, name: str) -> str:
    return f"arn:aws:bedrock-agentcore:{REGION}:{account}:{kind}/{name}"


ALPHA_ARN = _arn(PLACE_ONE, "runtime", "alpha_agent-AAAAAAAAAA")
UNTAGGED_ARN = _arn(PLACE_ONE, "runtime", "untagged_agent-UUUUUUUUUU")
BETA_ARN = _arn(PLACE_TWO, "runtime", "beta_agent-BBBBBBBBBB")
GAMMA_ARN = _arn(PLACE_TWO, "runtime", "gamma_agent-GGGGGGGGGG")
DELTA_ARN = _arn(PLACE_TWO, "runtime", "delta_agent-DDDDDDDDDD")
LONE_ARN = _arn(PLACE_TWO, "runtime", "lone_agent-LLLLLLLLLL")  # in telemetry only
ROGUE_ARN = _arn(NO_CELL, "runtime", "rogue_agent-RRRRRRRRRR")
G1_ARN = _arn(PLACE_ONE, "gateway", "ws1-tools-aaaaaaaaaa")
HUB_ARN = _arn(PLACE_ONE, "gateway", "common-tools-ssssssssss")
G2_ARN = _arn(PLACE_TWO, "gateway", "ws2-tools-bbbbbbbbbb")
E1_ARN = _arn(PLACE_ONE, "policy-engine", "ws1_engine-aaaaaaaaaa")
HUB_ENGINE_ARN = _arn(PLACE_ONE, "policy-engine", "common_engine-ssssssssss")
E2_ARN = _arn(PLACE_TWO, "policy-engine", "ws2_engine-bbbbbbbbbb")

GAMMA_ID, UNTAGGED_ID, ROGUE_ID = (arn.rsplit("/", 1)[-1] for arn in (GAMMA_ARN, UNTAGGED_ARN, ROGUE_ARN))
G1_ID, HUB_ID, G2_ID = (arn.rsplit("/", 1)[-1] for arn in (G1_ARN, HUB_ARN, G2_ARN))
REC_ALPHA, REC_OMEGA, REC_BETA, REC_CROSS = "recAlpha0001", "recOmega0001", "recBeta00001", "recCross0001"
GONE_WS1, GONE_WS2 = "recGoneWs1ab", "recGoneWs2ab"  # deleted records: only their histories remain
UNKNOWN_RECORD, UNKNOWN_AGENT, UNKNOWN_GATEWAY = "recNoSuch001", "nosuch_agent-XXXXXXXXXX", "nosuch-tools-xxxxxxxxxx"
# The Workstreams that hold proposals, and the proposals of each by what became of them. The last
# id has the form of a proposal of ws2 and names none.
PROPOSAL_WORKSTREAMS = {"ws1": "alpha-agent", "ws2": "beta-agent"}
PROPOSALS = {
    tenant: {which: proposal_world.seeded_id(tenant, agent, which) for which in proposal_world.SEEDED}
    for tenant, agent in PROPOSAL_WORKSTREAMS.items()
}
UNKNOWN_PROPOSAL = "ws2.beta-agent.20200101T000000Z-ffffffffffff"

CELL_WS1 = {
    "tenantId": "ws1",
    "agentId": "alpha-agent",
    "environment": "nonprod",
    "accountId": PLACE_ONE,
    "region": REGION,
    "readerRoleArn": f"arn:aws:iam::{PLACE_ONE}:role/agenticai-portal-reader",
    "accountAlias": "place-one",
    "posture": True,
    "dataAccess": True,
}
CELL_HUB = {**CELL_WS1, "tenantId": "hub9", "agentId": "hub-tools"}
CELL_WS2 = {
    "tenantId": "ws2",
    "agentId": "beta-agent",
    "environment": "prod",
    "accountId": PLACE_TWO,
    "region": REGION,
    "readerRoleArn": f"arn:aws:iam::{PLACE_TWO}:role/agenticai-portal-reader",
    "accountAlias": "place-two",
    "omniDomainUrl": OMNI_URL,
    "omniRegion": REGION,
    "posture": True,
    "dataAccess": True,
}
CELLS = {"ws1": CELL_WS1, "hub9": CELL_HUB, "ws2": CELL_WS2}

ROLE_MAP = {
    "admins": "platform",
    "sec": "security",
    "sres": "sre",
    "fin": "finops",
    "devs1": "developer",
    "devs2": "developer",
    "devs-one": "developer",  # holds every tenant of place-one
    "appr1": "approver",
    "read1": "readonly",
    "read0": "readonly",  # holds no tenant
    "auditors": "readonly",  # reads the fleet, holds no authority
}
TENANT_MAP = {
    "admins": ["*"],
    "sec": ["ws1"],
    "sres": ["ws1"],
    "devs1": ["ws1"],
    "devs2": ["ws2"],
    "devs-one": ["ws1", "hub9"],
    "appr1": ["ws1"],
    "read1": ["ws1"],
    "auditors": ["*"],
}


def caller(group: str) -> dict[str, str]:
    return {"sub": f"sub-{group}", "email": f"{group}@example.com", "cognito:groups": f"[{group}]"}


PLATFORM, SECURITY, SRE, FINOPS = caller("admins"), caller("sec"), caller("sres"), caller("fin")
DEV1, DEV2, DEV_ONE, APPROVER1 = caller("devs1"), caller("devs2"), caller("devs-one"), caller("appr1")
READER1, READER0, AUDITOR = caller("read1"), caller("read0"), caller("auditors")
FLEET_READERS = {"platform": PLATFORM, "security": SECURITY, "sre": SRE, "finops": FINOPS}

WS1_POLICY = 'permit(principal, action == Action::"Ws1OnlyPolicy", resource);'
WS2_POLICY = 'permit(principal, action == Action::"Ws2OnlyPolicy", resource);'
HUB_POLICY = 'forbid(principal, action == Action::"HubOnlyPolicy", resource);'


def record(record_id: str, status: str = "APPROVED", **document: Any) -> dict[str, Any]:
    body = agent_document(**document)
    name = f"agent-{body['tenantId']}-{body['agentId']}-{body['environment']}"
    return {
        "recordId": record_id,
        "name": name,
        "displayName": name,
        "description": f"{body['agentId']} record",
        "recordType": "CUSTOM",
        "descriptors": {"custom": {"data": json.dumps(body)}},
        "recordVersion": "1.0.0",
        "status": status,
        "createdAt": T0,
        "updatedAt": T0 + dt.timedelta(hours=2),
        "createdBy": PLATFORM_ACCOUNT,
    }


def gateway(arn: str, tenant: str, engine_arn: str, description: str, tools: tuple[str, ...]) -> dict[str, Any]:
    gateway_id = arn.rsplit("/", 1)[-1]
    targets = [
        {
            "targetId": f"TARGET{index}",
            "name": tool,
            "status": "READY",
            "description": f"{tool} target of {gateway_id}",
            "targetConfiguration": {
                "mcp": {
                    "lambda": {
                        "lambdaArn": f"arn:aws:lambda:{REGION}:{arn.split(':')[4]}:function:{tool}:PROD",
                        "toolSchema": {"inlinePayload": [{"name": tool, "inputSchema": {"type": "object"}}]},
                    }
                }
            },
        }
        for index, tool in enumerate(tools)
    ]
    return {
        "gateway": {
            "gatewayArn": arn,
            "gatewayId": gateway_id,
            "gatewayUrl": f"https://{gateway_id}.gateway.bedrock-agentcore.{REGION}.amazonaws.com/mcp",
            "name": gateway_id.rsplit("-", 1)[0],
            "description": description,
            "status": "READY",
            "authorizerType": "AWS_IAM",
            "protocolType": "MCP",
            "createdAt": T0,
            "updatedAt": T0,
            "policyEngineConfiguration": {"arn": engine_arn, "mode": "ENFORCE"},
        },
        "targets": targets,
        "tags": {"tenant-id": tenant, "agent-id": f"{tenant}-tools", "environment": "nonprod"},
    }


def policy(policy_id: str, statement: str) -> dict[str, Any]:
    return {
        "policyId": policy_id,
        "name": policy_id,
        "status": "ACTIVE",
        "definition": {"cedar": {"statement": statement}},
    }


def history_event(record_id: str, tenant: str, action: str = "create", who: str = "someone") -> AuditEvent:
    return AuditEvent(
        event_id=f"event-{record_id}-{action}",
        request_id=f"request-{record_id}-{action}",
        at="2025-03-01T10:00:00.000000Z",
        phase="result",
        action=action,
        outcome="allowed",
        reason=f"{action} by {who}",
        actor_subject=who,
        actor_label=who,
        actor_role="developer",
        tenant_id=tenant,
        record_id=record_id,
        record_name=f"agent-{tenant}-{record_id.lower()}-nonprod",
    )


def _tags(tenant: str, agent: str, environment: str) -> dict[str, str]:
    return {"tenant-id": tenant, "agent-id": agent, "environment": environment, "cost-centre": f"cc-{tenant}"}


def role_of(runtime_arn: str) -> str:
    """The role a Runtime of this fleet runs as: one for each Runtime, named after it."""
    account, name = runtime_arn.split(":")[4], runtime_arn.rsplit("/", 1)[-1].split("_", 1)[0]
    return f"arn:aws:iam::{account}:role/{name}-runtime-role"


def bucket_of(runtime_arn: str) -> str:
    return f"{runtime_arn.rsplit('/', 1)[-1].split('_', 1)[0]}-data-bucket"


def _runtime(arn: str, tags: dict[str, str], role: bool = True) -> dict[str, Any]:
    """A Runtime as the cell reader reads it, with what it is deployed from, and its role unless ``role`` is false."""
    bundle = runtime_bundle(arn, tags=tags)
    bundle["detail"].update(
        artifactKind="code",
        codeBucket="assets-of-the-pipeline",
        networkMode="PUBLIC",
        resourcePolicyPublic=False,
        inferenceGateway=False,
    )
    if role:
        bundle["detail"]["roleArn"] = role_of(arn)
    return bundle


def _log_client(runtime_arn: str, user: str) -> FakeClient:
    row = {
        "traceId": f"trace-of-{user}",
        "start_ns": "1768478400" + "000000500",
        "duration_ns": "2000000000",
        "total_tokens": "100",
        "http_status": "200",
        "error_spans": "0",
        "day": "2026-01-15 00:00:00.000",
        "tokens": "100",
        "traces": "1",
        "model": "model-a",
        "input_tokens": "60",
        "output_tokens": "40",
        "user_id": user,
        "resource_id": f"{runtime_arn}/runtime-endpoint/DEFAULT:DEFAULT",
    }
    results = {"status": "Complete", "results": [[{"field": k, "value": v} for k, v in row.items()]]}
    return FakeClient({"start_query": {"queryId": "q"}, "get_query_results": lambda queryId: results})  # noqa: N803


def patch_aws(monkeypatch: pytest.MonkeyPatch) -> None:
    """The AWS reads the inventory makes, answered from what each fake client holds."""
    monkeypatch.setattr(registry, "list_records", lambda client, registry_id: client.records)
    monkeypatch.setattr(registry, "list_summaries", lambda client, registry_id: client.summaries)
    monkeypatch.setattr(
        registry, "get_records", lambda client, registry_id, ids: {i: client.full[i] for i in ids if i in client.full}
    )
    monkeypatch.setattr(agentcore, "list_runtimes", lambda client: client.runtimes)
    monkeypatch.setattr(agentcore, "list_gateways", lambda client: client.gateways)
    monkeypatch.setattr(agentcore, "list_policies", lambda client, engine_id: client.policies.get(engine_id, []))
    monkeypatch.setattr(agentcore, "list_runtime_versions", lambda client, runtime_id: [])
    monkeypatch.setattr(agentcore, "containment_state", lambda client, runtime_arn: "absent")
    monkeypatch.setattr(omni, "agent_nodes", lambda client, account_id, start, end: (client.nodes, False))


class World:
    """The fleet, or a part of it, behind the real application.

    ``parts``: whose resources exist: ``ws1``, ``ws2`` and ``other`` (the
    untagged Runtime, the Runtime no cell covers, the Runtime a registration
    of ws1 claims in the place of ws2, and what telemetry alone shows).
    ``tenants``: the tenants whose cells are configured.
    ``hub``: the Tool Gateway of ``hub9``: ``full``, ``altered`` (the same
    gateway with everything a reference does not show changed) or ``None``.
    ``foreign_link``: whether a registration of ws1 links to that gateway.
    ``cross``: whether a registration of ws1 claims a Runtime in the place of ws2.
    ``read_scope``: ``PORTAL_READ_SCOPE``; ``None`` leaves it unset.
    ``omni_in_place_one``: whether the cells of the shared account name an Omni domain.
    ``granted``: the tenants whose cells declare the posture and the data-access reads.
    ``roles``: whether the reader read the role each Runtime runs as. Without it a test gives a
    Runtime its role itself, or leaves it not read.
    ``billed``: whether the deployment collects billed cost: a snapshot table, a cost reader in the
    account of every cell, and one collection stored. ``billing`` then holds that side of the fleet.
    ``release``: whether release approval is switched on: every cell names a pipeline, and
    ``pipelines`` is the pipeline service, with an approval that waits for each tenant in ``parts``.
    ``proposals``: whether the deployment takes change proposals. With it the Workstreams of ws1
    and ws2 hold their four proposals each, for the tenants in ``parts`` whose cells are configured.
    """

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        parts: tuple[str, ...] = ("ws1", "ws2", "other"),
        tenants: tuple[str, ...] = ("ws1", "hub9", "ws2"),
        hub: str | None = "full",
        foreign_link: bool = True,
        cross: bool = True,
        read_scope: str | None = None,
        tenant_map: dict[str, list[str]] | None = TENANT_MAP,
        omni_in_place_one: bool = False,
        granted: tuple[str, ...] = ("ws1", "hub9", "ws2"),
        roles: bool = True,
        billed: bool = True,
        release: bool = False,
        proposals: bool = True,
    ) -> None:
        patch_aws(monkeypatch)
        if tenant_guard.load_guard() is None:
            monkeypatch.setattr(tenant_guard, "load_guard", lambda: GUARD)
        cells = [dict(CELLS[t]) for t in tenants]
        for cell in cells:
            if cell["tenantId"] not in granted:
                del cell["posture"], cell["dataAccess"]
        if omni_in_place_one:
            for cell in cells:
                if cell["accountId"] == PLACE_ONE:
                    cell.update(omniDomainUrl=OMNI_URL, omniRegion=REGION)
        if billed:
            for cell in cells:
                cell["cost"] = True
        if release:
            for cell in cells:
                cell["pipelineName"] = release_pipeline(cell["tenantId"], cell["agentId"])
        env = {
            **BASE_ENV,
            "PORTAL_CELLS": json.dumps(cells),
            "PORTAL_GROUP_ROLE_MAP": json.dumps(ROLE_MAP),
            "PORTAL_DISCOVERY_REGISTRY_ID": DISCOVERY,
        }
        if billed:
            env["PORTAL_COST_TABLE"] = cost_world.TABLE
        if release:
            env["PORTAL_RELEASE_APPROVAL"] = "true"
        if proposals:
            env["PORTAL_CHANGE_PROPOSALS"] = "true"
        env.pop("PORTAL_GROUP_TENANT_MAP")
        if tenant_map is not None:
            env["PORTAL_GROUP_TENANT_MAP"] = json.dumps(tenant_map)
        if read_scope is not None:
            env["PORTAL_READ_SCOPE"] = read_scope
        # What the functions of this deployment are configured with: a test that also runs an
        # action function loads that function's settings from it.
        self.env = env
        self.settings = load_settings(env)

        one, two = FakeClient(), FakeClient()
        one.runtimes, one.gateways, one.policies = [], [], {}
        two.runtimes, two.gateways, two.policies = [], [], {}
        # The security services, IAM and the stores of the two places. ``one`` and ``two`` stay the
        # AgentCore control clients; the reads of a Memory, which that service serves too, are
        # answered and recorded by the place's services.
        self.cell_one = FakeCellServices(PLACE_ONE)
        self.cell_two = FakeCellServices(PLACE_TWO)
        for control, services in ((one, self.cell_one), (two, self.cell_two)):
            control.responses["get_memory"] = services.get_memory
            control.responses["list_tags_for_resource"] = services.list_tags_for_resource
        for services in (self.cell_one, self.cell_two):
            services.recording = True
            services.analyzers = [
                {
                    "arn": f"arn:aws:access-analyzer:{REGION}:{services.account_id}:analyzer/account",
                    "name": "account",
                    "type": "ACCOUNT",
                    "status": "ACTIVE",
                }
            ]
            # Two findings about an operator: they name no agent's role, in either fleet.
            services.threats = [
                threat(f"operator-finding-{n}", "ops-operator", 5.0, account=services.account_id, user_type="IAMUser")
                for n in (1, 2)
            ]
        records = [tool_record("tool-echo"), tool_record("tool-hidden")]
        self.dynamo = FakeDynamo()
        nodes: list[dict[str, Any]] = []
        summaries: list[dict[str, Any]] = []
        full: dict[str, dict[str, Any]] = {}

        if "ws1" in parts:
            one.runtimes.append(_runtime(ALPHA_ARN, _tags("ws1", "alpha-agent", "nonprod"), roles))
            self._hold(self.cell_one, ALPHA_ARN, severity=8.0)
            one.gateways.append(gateway(G1_ARN, "ws1", E1_ARN, "Gateway of ws1", ("tool-echo",)))
            one.policies[E1_ARN.rsplit("/", 1)[-1]] = [policy("p-ws1", WS1_POLICY)]
            records.append(
                record(
                    REC_ALPHA,
                    tenantId="ws1",
                    agentId="alpha-agent",
                    ownerGroup="alpha-owners",
                    sponsor="Sam Alpha",
                    contact="alpha-owners@example.com",
                    runtimeArn=ALPHA_ARN,
                    gatewayArn=G1_ARN,
                    policyEngineArn=E1_ARN,
                )
            )
            self._history(REC_ALPHA, "ws1")
            self._history(GONE_WS1, "ws1", "delete")
            if foreign_link:
                records.append(
                    record(
                        REC_OMEGA,
                        tenantId="ws1",
                        agentId="omega-agent",
                        ownerGroup="alpha-owners",
                        runtimeArn=None,
                        gatewayArn=HUB_ARN,
                        policyEngineArn=None,
                        subscribedToolIds=["tool-echo"],
                    )
                )
                self._history(REC_OMEGA, "ws1")
            if cross:
                # A registration of ws1 that names a Runtime in the place of ws2. The registrar
                # refuses one (REG-13-N); a record written into the registry by other means can.
                records.append(
                    record(
                        REC_CROSS,
                        tenantId="ws1",
                        agentId="cross-agent",
                        ownerGroup="alpha-owners",
                        runtimeArn=DELTA_ARN,
                        gatewayArn=None,
                        policyEngineArn=None,
                    )
                )
                self._history(REC_CROSS, "ws1")
        if hub is not None:
            altered = hub == "altered"
            bundle = gateway(
                HUB_ARN,
                "hub9",
                _arn(PLACE_ONE, "policy-engine", "other_engine-zzzzzzzzzz") if altered else HUB_ENGINE_ARN,
                "Another description" if altered else "Hub gateway description",
                ("tool-echo",) if altered else ("tool-echo", "tool-hidden"),
            )
            if altered:
                bundle["gateway"]["gatewayUrl"] = "https://elsewhere.example.com/mcp"
                bundle["tags"] = {"tenant-id": "hub9", "agent-id": "renamed", "environment": "prod"}
            one.gateways.append(bundle)
            one.policies["other_engine-zzzzzzzzzz" if altered else HUB_ENGINE_ARN.rsplit("/", 1)[-1]] = [
                policy("p-hub", "permit(principal, action, resource);" if altered else HUB_POLICY)
            ]
        if "ws2" in parts:
            two.runtimes.append(_runtime(BETA_ARN, _tags("ws2", "beta-agent", "prod"), roles))
            two.runtimes.append(_runtime(GAMMA_ARN, _tags("ws2", "gamma-agent", "prod"), roles))
            self._hold(self.cell_two, BETA_ARN, severity=9.5)
            self._hold(self.cell_two, GAMMA_ARN, severity=5.0)
            two.gateways.append(gateway(G2_ARN, "ws2", E2_ARN, "Gateway of ws2", ("tool-echo",)))
            two.policies[E2_ARN.rsplit("/", 1)[-1]] = [policy("p-ws2", WS2_POLICY)]
            records.append(
                record(
                    REC_BETA,
                    tenantId="ws2",
                    agentId="beta-agent",
                    environment="prod",
                    ownerGroup="beta-owners",
                    sponsor="Wanda Sponsor",
                    contact="beta-owners@example.com",
                    runtimeArn=BETA_ARN,
                    gatewayArn=G2_ARN,
                    policyEngineArn=E2_ARN,
                )
            )
            self._history(REC_BETA, "ws2")
            self._history(GONE_WS2, "ws2", "delete")
            nodes.append(agent_node("beta_agent", BETA_ARN))
            nodes.append(agent_node("lone_agent", LONE_ARN))
        if "other" in parts:
            one.runtimes.append(_runtime(UNTAGGED_ARN, {}, roles))
            self._hold(self.cell_one, UNTAGGED_ARN, severity=8.0)
            if cross:
                # The Runtime that the registration of ws1 claims. It runs in the place of ws2.
                two.runtimes.append(_runtime(DELTA_ARN, _tags("ws2", "delta-agent", "prod"), roles))
                self._hold(self.cell_two, DELTA_ARN, severity=8.0)
                nodes.append(agent_node("delta_agent", DELTA_ARN))
            summaries.append(summary(ROGUE_ARN, "recDetect0001"))
            full["recDetect0001"] = full_record(ROGUE_ARN, "recDetect0001")
            nodes.append(agent_node("stray-node", None))

        by_id = {r["recordId"]: r for r in records}

        def get_registry_record(registryId: str, recordId: str) -> dict[str, Any]:  # noqa: N803
            if recordId not in by_id:
                raise client_error("ResourceNotFoundException", "GetRegistryRecord")
            return by_id[recordId]

        registry_client = FakeClient({"get_registry_record": get_registry_record})
        registry_client.records, registry_client.summaries, registry_client.full = records, summaries, full
        graph = FakeClient()
        graph.nodes = nodes
        day = dt.datetime.now(dt.UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        metric = {"MetricDataResults": [{"Id": "m_invocations", "Timestamps": [day], "Values": [5.0]}]}
        bedrock = FakeClient(
            {
                "list_guardrails": [
                    {
                        "guardrails": [
                            {
                                "id": "aaa111",
                                "arn": f"arn:aws:bedrock:{REGION}:{PLATFORM_ACCOUNT}:guardrail/aaa111",
                                "name": "baseline",
                                "status": "READY",
                                "version": "DRAFT",
                                "createdAt": T0,
                                "updatedAt": T0,
                            }
                        ]
                    }
                ],
                "list_tags_for_resource": {"tags": [{"key": "agenticai:blueprint", "value": "true"}]},
                "get_guardrail": {
                    "guardrailId": "aaa111",
                    "name": "baseline",
                    "status": "READY",
                    "version": "DRAFT",
                    "createdAt": T0,
                    "updatedAt": T0,
                },
            }
        )
        self.one, self.two = one, two
        # The portal's organization holds the shared account, with the tenant-tag guard attached.
        self.organization = FakeOrganization(PLACE_ONE)
        self.organization.attach(PLACE_ONE, "p-guard0001", GUARD_POLICY, json.dumps({"Statement": GUARD_STATEMENTS}))
        cell_services = {
            (services.account_id, name): services
            for services in (self.cell_one, self.cell_two)
            for name in (*SECURITY_SERVICES, "iam", "s3", "bedrock", "bedrock-agent")
        }
        self.clients = FakeClients(
            {
                **cell_services,
                ("platform", "agent-registry-control"): registry_client,
                ("platform", "dynamodb"): self.dynamo,
                ("platform", "bedrock"): bedrock,
                ("platform", "cloudwatchomni"): graph,
                ("platform", "organizations"): self.organization,
                (PLACE_ONE, "bedrock-agentcore-control"): one,
                (PLACE_ONE, "logs"): _log_client(ALPHA_ARN, "al-ws1-user"),
                (PLACE_ONE, "cloudwatch"): FakeClient(
                    {"get_metric_data": [metric], "describe_alarms": [{"MetricAlarms": [{"StateValue": "OK"}]}]}
                ),
                (PLACE_TWO, "bedrock-agentcore-control"): two,
                (PLACE_TWO, "logs"): _log_client(BETA_ARN, "beth-ws2-user"),
                (PLACE_TWO, "cloudwatch"): FakeClient(
                    {"get_metric_data": [metric], "describe_alarms": [{"MetricAlarms": [{"StateValue": "ALARM"}]}]}
                ),
            }
        )
        # The Workload pipelines, with release approval: one for each configured cell, and an
        # approval that waits in the pipeline of each tenant whose part of the fleet exists.
        self.pipelines = FakeCodePipeline() if release else None
        if self.pipelines is not None:
            for cell in cells:
                self.pipelines.add(cell["pipelineName"])
            for tenant, agent in (("ws1", "alpha-agent"), ("ws2", "beta-agent")):
                if tenant in parts and tenant in tenants:
                    self._release(tenant, agent)
            self.clients.clients[("platform", "codepipeline")] = self.pipelines
        # The proposals of each Workstream whose tenant's part of the fleet exists, as the two
        # proposal functions record them. The functions need a tenant map, whatever the read API has.
        if proposals:
            functions_env = {**env, "PORTAL_GROUP_TENANT_MAP": json.dumps(tenant_map or TENANT_MAP)}
            table = self.dynamo
            before = (len(table.calls), len(table.queried), len(table.prefixes))
            counters = (table.pages_read, table.items_read, table._puts)
            for tenant, agent in PROPOSAL_WORKSTREAMS.items():
                if tenant in parts and tenant in tenants:
                    proposal_world.seed(monkeypatch, functions_env, table, tenant, agent)
            # What the functions asked of the table while they made the proposals is not what a
            # test asks about: the table's record of requests is as it was before.
            del table.calls[before[0] :], table.queried[before[1] :], table.prefixes[before[2] :]
            table.pages_read, table.items_read, table._puts = counters
        # Bound to no scope, as the process-wide service is: only the routes' dependency binds it.
        self.service = make_service(self.settings, self.clients, scope=None)
        self.app = create_app()
        self.app.dependency_overrides[deps.get_service] = lambda: self.service
        self.app.dependency_overrides[config.get_settings] = lambda: self.settings
        self.handler = Mangum(self.app, lifespan="off")
        # What was billed for what runs here, collected once into the fleet's table.
        self.billing = cost_world.Billing(self, cells) if billed else None
        if self.billing is not None:
            self.billing.collect()

    @staticmethod
    def _hold(services: FakeCellServices, runtime_arn: str, severity: float) -> None:
        """What the place's security services and stores hold about one Runtime, named after it."""
        role, bucket = role_of(runtime_arn).rsplit("/", 1)[-1], bucket_of(runtime_arn)
        name = role.removesuffix("-runtime-role")
        services.threats.append(threat(f"finding-about-{name}", role, severity, account=services.account_id))
        services.controls.append(control_finding("BedrockAgentCore.1", runtime_arn, "FAILED"))
        services.access_findings.append(
            {"id": f"access-{name}", "resource": role_of(runtime_arn), "resourceType": "AWS::IAM::Role"}
            | {"status": "ACTIVE", "findingType": "ExternalAccess"}
        )
        services.inline[role] = {
            "runtime": {
                "Version": "2012-10-17",
                "Statement": [
                    {"Effect": "Allow", "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{bucket}/*"},
                    {"Effect": "Allow", "Action": "bedrock:InvokeModel", "Resource": "*"},
                ],
            }
        }
        services.buckets[bucket] = {"data-classification": "restricted", "owner": f"{name}-team"}

    def _release(self, tenant: str, agent: str) -> None:
        """One Workstream's releases: an approval that waits, an earlier decision, and an approved proposal."""
        pipeline = release_pipeline(tenant, agent)
        self.pipelines.start(pipeline, RELEASE_EARLIER[tenant], summary=f"Earlier change of {agent}")
        self.pipelines.finish(pipeline, RELEASE_EARLIER[tenant])
        self.pipelines.start(pipeline, RELEASE_WAITING[tenant], summary=f"Change of {agent}")
        common = {
            "at": RELEASE_SEEDED_AT,
            "phase": "result",
            "outcome": "allowed",
            "actor_role": "approver",
            "tenant_id": tenant,
            "agent_id": agent,
        }
        decided = AuditEvent(
            event_id=f"release-of-{tenant}",
            request_id=f"request-release-of-{tenant}",
            action="release_approve",
            reason=f"Released after the review of {agent}.",
            actor_subject=f"releaser-of-{tenant}",
            actor_label=f"releaser-of-{tenant}@example.com",
            pipeline_name=pipeline,
            execution_id=RELEASE_EARLIER[tenant],
            approval_action="Prod/ProdApproval",
            status_before="InProgress",
            status_after="Approved",
            evidence_sha256="ab" * 32,
            **common,
        )
        audit_writer.put_event(self.dynamo, TABLE, audit_reader.release_key(tenant, agent), decided)
        approved = AuditEvent(
            event_id=f"proposal-of-{tenant}",
            request_id=f"request-proposal-of-{tenant}",
            action=audit_reader.PROPOSAL_APPROVE,
            reason=f"A second person approved the change of {agent}.",
            actor_subject=f"decider-of-{tenant}",
            actor_label=f"decider-of-{tenant}@example.com",
            proposal_id=f"proposal-{tenant}-0001",
            proposed_by=f"proposer-of-{tenant}",
            **common,
        )
        audit_writer.put_event(self.dynamo, TABLE, audit_reader.proposals_key(tenant, agent), approved)

    def _history(self, record_id: str, tenant: str, action: str = "create") -> None:
        audit_writer.put_event(
            self.dynamo, TABLE, audit_reader.record_key(record_id), history_event(record_id, tenant, action)
        )

    def call(self, path: str, claims: dict[str, str] | None, query: str = "") -> tuple[int, str, dict[str, str]]:
        """Status, the body as text, and the headers (lower case) of one GET."""
        request = event(path, "GET", claims, query=query)
        request["requestContext"]["accountId"] = PLACE_TWO
        response = self.handler(request, None)
        headers = {k.lower(): v for k, v in (response.get("headers") or {}).items()}
        return response["statusCode"], response.get("body") or "", headers

    def get(self, path: str, claims: dict[str, str] | None, query: str = "") -> tuple[int, Any]:
        status, body, _ = self.call(path, claims, query)
        try:
            return status, json.loads(body)
        except ValueError:
            return status, body


# How each GET route answers. ``tenant``: what it returns depends on the tenants the caller reads.
# ``global``: the governance catalog, the same for every signed-in caller. ``self``: about the
# caller alone. ``public``: no caller at all.
ROUTE_SCOPE = {
    "/health": "public",
    "/users/me": "self",
    # The caller's own agents among those the caller reads: a filter over the scoped inventory.
    "/me/agents": "tenant",
    "/agents": "tenant",
    "/agents/export": "tenant",
    "/agents/{agent_id}": "tenant",
    "/agents/{agent_id}/runtime": "tenant",
    "/agents/{agent_id}/deployments": "tenant",
    "/agents/{agent_id}/traces": "tenant",
    "/agents/{agent_id}/metrics": "tenant",
    "/agents/{agent_id}/evals/runs": "tenant",
    "/agents/{agent_id}/containment": "tenant",
    "/agents/{agent_id}/evidence": "tenant",
    "/agents/{agent_id}/mcp-grants": "tenant",
    # What the policy engine of each gateway the agent is linked to decides for it. The policies
    # of a gateway of another tenant (a reference) are never read for the caller.
    "/agents/{agent_id}/tool-access": "tenant",
    # What the security services of the agent's account hold about it. A count that reaches beyond
    # the agent is counted as the caller reads: nothing of an agent the caller does not read.
    "/agents/{agent_id}/posture": "tenant",
    # What the role the agent's Runtime runs as can reach, beside what its registration declares.
    "/agents/{agent_id}/data-access": "tenant",
    "/mcp-servers": "tenant",
    "/mcp-servers/{server_id}": "tenant",
    "/mcp-servers/{server_id}/policies": "tenant",
    "/mcp-servers/{server_id}/policy-enforcement": "tenant",
    "/mcp-servers/{server_id}/grants": "tenant",
    # The decision counts of a gateway's policy engine. They cover every caller of the gateway,
    # so they are read only for a gateway the caller holds.
    "/mcp-servers/{server_id}/promotion-check": "tenant",
    "/governance-graph": "tenant",
    "/principals/{principal_id}": "tenant",
    "/governance-graph/principals/{principal_id}": "tenant",
    "/observability/settings": "global",
    "/observability/metrics": "tenant",
    "/guardrails": "global",
    "/guardrails/{guardrail_id}": "global",
    "/fleet/dashboard": "tenant",
    "/fleet/agent-contexts": "tenant",
    "/fleet/agents-page": "tenant",
    "/fleet/health": "tenant",
    "/fleet/summary": "tenant",
    # A row for each account and Region that hosts a tenant the caller holds.
    "/fleet/posture": "tenant",
    # An account is shared, for a caller, when more than one tenant the caller reads runs there.
    "/fleet/shared-accounts": "tenant",
    "/catalog/models": "global",
    "/catalog/tools": "global",
    # The paths and versions are the same for everyone. The adoption counts are the caller's.
    "/catalog/golden-paths": "tenant",
    "/registrations": "tenant",
    "/registrations/{record_id}": "tenant",
    "/registrations/{record_id}/history": "tenant",
    "/omni/observed-services": "tenant",
    # The cost of the fleet: answered to the finops and the platform role, which read the fleet,
    # and refused to every other. Its tag coverage and its links to agents are of the caller's inventory.
    "/cost/summary": "tenant",
    # The billed cost of one agent the caller reads: the rows that carry the tags of its Runtime,
    # and the budget of its own tenant. Nothing of the account beyond them.
    "/cost/agents/{agent_id}": "tenant",
    # The change proposals of the Workstreams whose tenant the caller reads, and one of them with
    # its history. A proposal's id names its Workstream: one of another tenant is not read at all.
    "/proposals": "tenant",
    "/proposals/{proposal_id}": "tenant",
    # The change descriptor of an approved proposal, as a download: for whoever reads the proposal.
    "/proposals/{proposal_id}/descriptor": "tenant",
}

# The values a path parameter is tried with: ids of ws1, of ws2, of neither, and one that does not exist.
PARAMETERS = {
    "agent_id": (
        REC_ALPHA,
        REC_OMEGA,
        REC_BETA,
        REC_CROSS,
        GAMMA_ID,
        UNTAGGED_ID,
        ROGUE_ID,
        UNKNOWN_RECORD,
        UNKNOWN_AGENT,
    ),
    "server_id": (G1_ID, HUB_ID, G2_ID, UNKNOWN_GATEWAY),
    "principal_id": ("alpha-owners", "beta-owners", "nobody-owners"),
    "guardrail_id": ("aaa111",),
    "record_id": (REC_ALPHA, REC_OMEGA, REC_BETA, REC_CROSS, GONE_WS1, GONE_WS2, UNKNOWN_RECORD),
    "proposal_id": (
        *PROPOSALS["ws1"].values(),
        *PROPOSALS["ws2"].values(),
        UNKNOWN_PROPOSAL,
        "no-such-proposal",
    ),
}
QUERIES = {
    "/agents/export": ("format=csv", "format=json"),
    "/observability/metrics": ("scope=tenant",),
    "/omni/observed-services": ("", "cell=ws1/alpha-agent", "cell=ws2/beta-agent", "cell=hub9/hub-tools"),
    "/registrations": ("", "tenant_id=ws1", "tenant_id=ws2", "status=APPROVED"),
    "/agents": ("", "tenant_id=ws2"),
    "/mcp-servers": ("", "tenant_id=ws2"),
    "/mcp-servers/{server_id}/promotion-check": ("", "days=14"),
    "/proposals": ("", "tenant_id=ws1", "tenant_id=ws2", "agent_id=beta-agent", "status=approved"),
}


def sample_urls(template: str) -> list[tuple[str, str]]:
    """Every (path, query) a route template is called with."""
    paths = [template]
    for name, values in PARAMETERS.items():
        marker = "{" + name + "}"
        paths = [p.replace(marker, value) for p in paths for value in (values if marker in p else ("",))]
    return [(path, query) for path in paths for query in QUERIES.get(template, ("",))]


def all_urls(scope_class: str | None = None) -> list[tuple[str, str, str]]:
    """(template, path, query) for every sample of every route, or of the routes of one class."""
    return [
        (template, path, query)
        for template, kind in ROUTE_SCOPE.items()
        if scope_class is None or kind == scope_class
        for path, query in sample_urls(template)
    ]
