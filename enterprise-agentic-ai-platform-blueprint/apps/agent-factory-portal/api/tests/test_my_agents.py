# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""``GET /me/agents``: the caller's own agents among those the caller reads, with their pipeline's newest execution.

1. Who an agent is matched to: the owner group, or the tenants the caller's
   groups hold by name, judged by the rule that decides what a tenant reads.
   It is a filter over what the caller reads and never widens it.
2. The pipeline of a row: each state, what a failure shows, and that a
   pipeline is read in two requests and kept.
3. The bounds: at most fifty rows, and only their pipelines are read.

The fleet is the three tenants of ``tests/read_scope_world.py``. Every answer
goes through the real application, with the caller's own read scope.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest
from botocore.exceptions import ClientError

from portal_api.aws import pipelines as pipeline_reads
from portal_api.identity.provider import Principal
from portal_api.mappers import release as release_mapper
from portal_api.read_scope import FLEET, ReadScope
from portal_api.service import MAX_MY_AGENTS, MY_AGENTS_NOTE
from tests import read_scope_world as w
from tests.fakes import FakePipelines, client_error, execution
from tests.read_scope_world import World

PIPELINE_ONE = "agenticai-workload-ws1-alpha-agent"
PIPELINE_TWO = "agenticai-workload-ws2-beta-agent"
T0 = dt.datetime(2026, 1, 15, 12, 0, tzinfo=dt.UTC)
NOTHING = {
    "error_code": None,
    "pipeline_name": None,
    "execution_id": None,
    "status": None,
    "evaluation_gate_status": None,
    "started_at": None,
    "source_revision": None,
    "source_summary": None,
}


def member(*groups: str) -> dict[str, str]:
    """A caller in these groups, in this order."""
    return {"sub": "sub-" + "-".join(groups), "email": "someone@example.com", "cognito:groups": f"[{' '.join(groups)}]"}


def world_with(
    monkeypatch: pytest.MonkeyPatch,
    pipelines: dict[str, str] | None = None,
    executions: dict[str, Any] | None = None,
    gates: dict[str, str] | None = None,
    action_failures: dict[str, Exception] | None = None,
    **options: Any,
) -> World:
    """The fleet, with a Workload pipeline named for the cells of these tenants and a fake pipeline service."""
    for tenant, name in (pipelines or {}).items():
        monkeypatch.setitem(w.CELLS, tenant, {**w.CELLS[tenant], "pipelineName": name})
    world = World(monkeypatch, **options)
    world.pipelines = FakePipelines(executions, gates, action_failures)
    world.clients.clients[("platform", "codepipeline")] = world.pipelines
    return world


def mine(world: World, claims: dict[str, str]) -> dict[str, Any]:
    status, body = world.get("/me/agents", claims)
    assert status == 200, body
    return body


def ids(world: World, claims: dict[str, str]) -> list[str]:
    return [row["agent_id"] for row in mine(world, claims)["agents"]]


def read(world: World, claims: dict[str, str]) -> list[str]:
    """The ids of the agents the caller reads, in the order of the list of agents."""
    status, body = world.get("/agents", claims)
    assert status == 200
    return [agent["id"] for agent in body]


def add_registration(world: World, record_id: str, **fields: Any) -> None:
    registry_client = world.clients.clients[("platform", "agent-registry-control")]
    registry_client.records.append(
        w.record(record_id, **{"gatewayArn": None, "policyEngineArn": None, "runtimeArn": None, **fields})
    )


# --- 1. who an agent is matched to ---------------------------------------------------------------------


def test_a_developer_gets_the_agents_of_its_tenants_and_is_told_what_was_matched(monkeypatch):
    world = World(monkeypatch)
    body = mine(world, w.DEV1)
    assert sorted(body) == ["agents", "matched_by", "note", "read_scope", "truncated"]
    assert [row["agent_id"] for row in body["agents"]] == [w.REC_ALPHA, w.REC_OMEGA]  # by name
    assert body["matched_by"] == {"groups": ["devs1"], "tenants": ["ws1"]}
    assert body["truncated"] is False
    assert body["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    assert (
        body["note"]
        == MY_AGENTS_NOTE
        == (
            "This list is a filter over the agents you are shown, not an access rule. It holds the agents whose "
            "owner group is one of your groups, and the agents of the tenants your groups hold by name."
        )
    )
    # Twin: a developer of another tenant gets its own agents, and none of these.
    other = mine(world, w.DEV2)
    assert [row["agent_id"] for row in other["agents"]] == [w.REC_BETA, w.GAMMA_ID]
    assert other["matched_by"] == {"groups": ["devs2"], "tenants": ["ws2"]}
    # And a caller who holds no tenant gets an empty list that names what was looked for.
    nobody = mine(world, w.READER0)
    assert (nobody["agents"], nobody["truncated"]) == ([], False)
    assert nobody["matched_by"] == {"groups": ["read0"], "tenants": []}
    assert nobody["read_scope"] == {"mode": "tenants", "tenants": []}


def test_a_developer_of_a_tenant_with_no_agent_gets_an_empty_list_that_names_what_was_matched(monkeypatch):
    # hub9 runs a Tool Gateway and no agent of its own.
    world = World(monkeypatch, tenant_map={**w.TENANT_MAP, "devs2": ["hub9"]})
    assert mine(world, w.DEV2) == {
        "matched_by": {"groups": ["devs2"], "tenants": ["hub9"]},
        "agents": [],
        "truncated": False,
        "note": MY_AGENTS_NOTE,
        "read_scope": {"mode": "tenants", "tenants": ["hub9"]},
    }
    assert read(world, w.DEV2) == []  # it reads no agent either
    # Twin: the developer of the tenant beside it, on the same fleet, gets its agents.
    assert ids(world, w.DEV1) == [w.REC_ALPHA, w.REC_OMEGA]


def test_a_row_says_what_the_list_of_agents_says(monkeypatch):
    world = World(monkeypatch)
    rows = {row["agent_id"]: row for claims in (w.DEV1, w.DEV2) for row in mine(world, claims)["agents"]}
    assert sorted(rows) == sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA, w.GAMMA_ID])
    for agent_id, row in rows.items():
        agent = world.get(f"/agents/{agent_id}", w.SECURITY)[1]
        assert sorted(row) == [
            "agent_id",
            "contained",
            "environment",
            "golden_path",
            "golden_path_support",
            "inventory_state",
            "lifecycle_state",
            "name",
            "pipeline",
            "risk_level",
            "tenant_id",
        ]
        assert (row["name"], row["tenant_id"], row["environment"]) == (
            agent["name"],
            agent["tenant_id"],
            agent["environment"],
        )
        assert (row["lifecycle_state"], row["inventory_state"]) == (agent["lifecycle_state"], agent["inventory_state"])
        assert (row["risk_level"], row["contained"]) == (agent["risk"]["level"], agent["flags"]["contained"])
        assert row["golden_path_support"] == agent["golden_path_support"]
    registered, detected = rows[w.REC_ALPHA], rows[w.GAMMA_ID]
    assert (registered["name"], registered["tenant_id"], registered["environment"]) == ("alpha-agent", "ws1", "nonprod")
    assert (registered["lifecycle_state"], registered["inventory_state"]) == ("approved", "registered_and_detected")
    assert registered["golden_path"] == {"name": "strands-runtime", "version": "1.2.0"}
    assert registered["golden_path_support"] == "not_in_catalog"
    # Twin: a Runtime with no registration declares nothing.
    assert (detected["lifecycle_state"], detected["inventory_state"]) == ("discovered", "detected_only")
    assert (detected["golden_path"], detected["golden_path_support"]) == (None, "not_declared")


@pytest.mark.parametrize(
    ("by_tenant", "groups"),
    [(w.DEV1, ("fin", "devs1")), (w.DEV2, ("fin", "devs2")), (w.DEV_ONE, ("fin", "devs-one"))],
    ids=["ws1", "ws2", "ws1-and-hub9"],
)
def test_a_fleet_reader_gets_what_it_would_read_by_tenant(monkeypatch, by_tenant, groups):
    """One rule says whose an agent is. So "mine" for a fleet reader is what the same tenants read."""
    world = World(monkeypatch)
    fleet_reader = member(*groups)
    assert world.get("/users/me", fleet_reader)[1]["read_scope"] == {"mode": "fleet", "tenants": []}
    assert len(read(world, fleet_reader)) == 7  # it reads the fleet
    assert ids(world, fleet_reader) == read(world, by_tenant) == ids(world, by_tenant)
    assert len(ids(world, fleet_reader)) in (2, 3)


def test_a_registration_that_claims_another_tenants_runtime_is_mine_only_for_someone_who_holds_both(monkeypatch):
    world = World(monkeypatch)
    # The record of ws1 names a Runtime in the place of ws2: someone who holds ws1 alone does not get it,
    assert w.REC_CROSS not in ids(world, w.SECURITY) and w.REC_CROSS in read(world, w.SECURITY)
    assert ids(world, w.SECURITY) == [w.REC_ALPHA, w.REC_OMEGA]
    # nor someone who holds ws2 alone,
    assert w.REC_CROSS not in ids(world, member("fin", "devs2"))
    # and someone who holds both does.
    both = ids(world, member("sec", "devs2"))
    assert sorted(both) == sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA, w.GAMMA_ID, w.REC_CROSS])
    # The Runtime with no tag, in the account two tenants share, is nobody's who holds only one of them.
    assert w.UNTAGGED_ID not in both and w.UNTAGGED_ID in ids(world, w.DEV_ONE)


@pytest.mark.parametrize("claims", [w.PLATFORM, w.AUDITOR], ids=["platform", "auditors"])
def test_holding_every_tenant_matches_nothing(monkeypatch, claims):
    """The ``"*"`` of a platform or an auditors' group names no tenant. Otherwise the list would be the fleet."""
    world = World(monkeypatch)
    body = mine(world, claims)
    assert body["agents"] == [] and body["truncated"] is False
    assert body["matched_by"]["tenants"] == []  # never "*"
    assert body["read_scope"] == {"mode": "fleet", "tenants": []}
    assert len(read(world, claims)) == 7  # twin: the same caller reads the whole fleet
    # Twin: the same group beside one that holds a tenant by name gets that tenant's agents.
    group = claims["cognito:groups"].strip("[]")
    assert ids(world, member(group, "devs1")) == [w.REC_ALPHA, w.REC_OMEGA]
    assert mine(world, member(group, "devs1"))["matched_by"] == {"groups": [group, "devs1"], "tenants": ["ws1"]}


def test_an_owner_group_matches_an_agent_the_caller_reads_whatever_its_tenant(monkeypatch):
    world = World(monkeypatch)
    owner = member("fin", "beta-owners")  # reads the fleet, holds no tenant by name
    body = mine(world, owner)
    assert [row["agent_id"] for row in body["agents"]] == [w.REC_BETA]
    assert body["matched_by"] == {"groups": ["fin", "beta-owners"], "tenants": []}
    # Twin: without that group nothing matches.
    assert ids(world, w.FINOPS) == []
    # The group and the tenants add up.
    assert sorted(ids(world, member("fin", "beta-owners", "devs1"))) == sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA])


def test_an_owner_group_never_widens_what_the_caller_reads(monkeypatch):
    world = World(monkeypatch)
    claims = member("devs1", "beta-owners")  # reads ws1, and carries the owner group of an agent of ws2
    assert world.get("/users/me", claims)[1]["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    assert ids(world, claims) == [w.REC_ALPHA, w.REC_OMEGA] == read(world, claims)
    assert world.get(f"/agents/{w.REC_BETA}", claims)[0] == 404
    text = world.call("/me/agents", claims)[1]
    assert w.REC_BETA not in text and "ws2" not in text
    # Twin: the owner group does match for a caller who reads that agent.
    assert w.REC_BETA in ids(world, member("fin", "beta-owners"))


def test_a_runtime_detected_in_an_account_with_no_cell_is_judged_by_its_registration(monkeypatch):
    """Fleet readers read such a Runtime; the tenant its registration claims reads the registration alone."""
    world = World(monkeypatch)
    add_registration(
        world, "recRogue0001", tenantId="ws1", agentId="rogue-reg", ownerGroup="some-owners", runtimeArn=w.ROGUE_ARN
    )

    def row(claims: dict[str, str]) -> dict[str, Any] | None:
        return next((r for r in mine(world, claims)["agents"] if r["agent_id"] == "recRogue0001"), None)

    # The developer of ws1 gets the registration as it stands, with nothing of the Runtime.
    assert row(w.DEV1)["inventory_state"] == "registered_only"
    # A fleet reader who holds ws1 by name gets the same agent, as it reads it: with the Runtime.
    assert row(member("fin", "devs1"))["inventory_state"] == "registered_and_detected"
    # Twins: it is not an agent of ws2, and holding every tenant by "*" still matches nothing.
    assert row(member("fin", "devs2")) is None and row(w.DEV2) is None and row(w.PLATFORM) is None


def test_with_reads_not_scoped_the_list_is_still_the_callers_own(monkeypatch):
    world = World(monkeypatch, read_scope="fleet")
    assert len(read(world, w.DEV1)) == 7
    body = mine(world, w.DEV1)
    assert [row["agent_id"] for row in body["agents"]] == [w.REC_ALPHA, w.REC_OMEGA]
    assert body["read_scope"] == {"mode": "fleet", "tenants": []}
    assert body["matched_by"] == {"groups": ["devs1"], "tenants": ["ws1"]}


def test_without_a_tenant_map_only_an_owner_group_can_match(monkeypatch):
    world = World(monkeypatch, tenant_map=None)
    assert mine(world, w.DEV1) == {
        "matched_by": {"groups": ["devs1"], "tenants": []},
        "agents": [],
        "truncated": False,
        "note": MY_AGENTS_NOTE,
        "read_scope": {"mode": "tenants", "tenants": []},
    }
    # Twin: a fleet reader's owner group still matches.
    assert ids(world, member("fin", "alpha-owners")) == [w.REC_ALPHA, w.REC_CROSS, w.REC_OMEGA]  # by name


def test_the_service_answers_for_the_principal_it_is_given(monkeypatch):
    world = World(monkeypatch)
    developer = Principal("sub-1", None, None, ("devs1", "devs1", "devs2"), "developer")
    answer = world.service.for_scope(FLEET).my_agents(developer)
    assert answer.matched_by.groups == ["devs1", "devs2"] and answer.matched_by.tenants == ["ws1", "ws2"]
    # Holding both tenants by name, also the registration of ws1 that names a Runtime of ws2.
    assert sorted(a.agent_id for a in answer.agents) == sorted(
        [w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA, w.GAMMA_ID, w.REC_CROSS]
    )
    # Twin: the same principal on a narrower scope gets no more than that scope holds.
    narrow = world.service.for_scope(ReadScope(False, frozenset({"ws2"}))).my_agents(developer)
    assert sorted(a.agent_id for a in narrow.agents) == sorted([w.REC_BETA, w.GAMMA_ID])
    assert narrow.read_scope.tenants == ["ws2"]


# --- 2. the pipeline of a row ----------------------------------------------------------------------------

REVISION = "0123456789abcdef0123456789abcdef01234567"


def test_the_newest_execution_of_the_cells_pipeline_is_shown_whatever_order_they_come_in(monkeypatch):
    world = world_with(
        monkeypatch,
        pipelines={"ws1": PIPELINE_ONE},
        executions={
            PIPELINE_ONE: [
                execution("exec-old", "Succeeded", T0),
                execution("exec-new", "Failed", T0 + dt.timedelta(hours=2), summary="Tighten the returns policy"),
                execution("exec-mid", "Superseded", T0 + dt.timedelta(hours=1)),
            ]
        },
        gates={"exec-new": "Failed", "exec-old": "Succeeded"},
    )
    alpha, omega = mine(world, w.DEV1)["agents"]
    assert alpha["pipeline"] == {
        "state": "ok",
        "error_code": None,
        "pipeline_name": PIPELINE_ONE,
        "execution_id": "exec-new",
        "status": "Failed",
        "evaluation_gate_status": "Failed",
        "started_at": "2026-01-15T14:00:00Z",
        "source_revision": REVISION,
        "source_summary": "Tighten the returns policy",
    }
    # The agent of ws1 that belongs to no configured cell has no pipeline the portal knows.
    assert omega["pipeline"] == {"state": "no_cell", **NOTHING}
    # Two requests for the pipeline: its executions, and the actions of the newest one alone.
    assert world.pipelines.listed == [PIPELINE_ONE] and world.pipelines.limits == [10]
    assert world.pipelines.action_reads == [(PIPELINE_ONE, "exec-new")]
    # It is the execution the agent's release evidence puts first.
    runs = world.get(f"/agents/{w.REC_ALPHA}/evals/runs", w.DEV1)[1]
    assert runs["current_run"]["run_id"] == "exec-new"


def test_each_reason_for_no_execution_is_said(monkeypatch):
    world = world_with(monkeypatch, pipelines={"ws2": PIPELINE_TWO}, executions={PIPELINE_TWO: []})
    # ws1: the cell names no pipeline.
    assert mine(world, w.DEV1)["agents"][0]["pipeline"] == {"state": "no_pipeline_configured", **NOTHING}
    # ws2: the pipeline has not run yet, and the Runtime with no registration matches no cell.
    beta, gamma = mine(world, w.DEV2)["agents"]
    assert beta["pipeline"] == {"state": "no_executions", **NOTHING, "pipeline_name": PIPELINE_TWO}
    assert gamma["pipeline"] == {"state": "no_cell", **NOTHING}
    # Twin: once it has run, the execution is shown.
    world.pipelines.executions[PIPELINE_TWO] = [execution("exec-1", "InProgress", T0)]
    world.service.cache.clear()
    shown = mine(world, w.DEV2)["agents"][0]["pipeline"]
    assert (shown["state"], shown["execution_id"], shown["status"]) == ("ok", "exec-1", "InProgress")
    assert shown["evaluation_gate_status"] is None  # the gate has not run in it


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (client_error("AccessDeniedException", "ListPipelineExecutions"), "AccessDeniedException"),
        (client_error("ThrottlingException", "ListPipelineExecutions"), "ThrottlingException"),
        (None, "PipelineNotFoundException"),  # the cell names a pipeline that does not exist
        (RuntimeError("a detail that must not be shown"), "RuntimeError"),
    ],
    ids=["denied", "throttled", "not-found", "not-an-aws-error"],
)
def test_a_pipeline_that_cannot_be_read_shows_the_error_code_and_nothing_else(monkeypatch, caplog, failure, code):
    executions: dict[str, Any] = {PIPELINE_ONE: [execution("exec-1", "Succeeded", T0)]}
    if failure is not None:
        executions[PIPELINE_TWO] = failure
    world = world_with(monkeypatch, pipelines={"ws1": PIPELINE_ONE, "ws2": PIPELINE_TWO}, executions=executions)
    status, text, _ = world.call("/me/agents", member("sec", "devs2"))  # holds both tenants
    assert status == 200
    rows = {row["agent_id"]: row["pipeline"] for row in json.loads(text)["agents"]}
    assert rows[w.REC_BETA] == {"state": "unreadable", **NOTHING, "error_code": code, "pipeline_name": PIPELINE_TWO}
    assert "simulated" not in text and "must not be shown" not in text and "arn:aws:codepipeline" not in text
    assert "must not be shown" not in caplog.text and code in caplog.text
    # Twin: the other pipeline in the same answer is read. One failure does not fail the list.
    assert (rows[w.REC_ALPHA]["state"], rows[w.REC_ALPHA]["execution_id"]) == ("ok", "exec-1")
    # A failure is not kept: the next request reads the pipeline again.
    world.pipelines.executions[PIPELINE_TWO] = [execution("exec-2", "Succeeded", T0)]
    again = {row["agent_id"]: row["pipeline"] for row in mine(world, member("sec", "devs2"))["agents"]}
    assert (again[w.REC_BETA]["state"], again[w.REC_BETA]["execution_id"]) == ("ok", "exec-2")


def test_an_execution_whose_actions_cannot_be_read_is_not_shown_as_one_whose_gate_did_not_run(monkeypatch):
    world = world_with(
        monkeypatch,
        pipelines={"ws1": PIPELINE_ONE},
        executions={PIPELINE_ONE: [execution("exec-1", "Succeeded", T0)]},
        gates={"exec-1": "Succeeded"},
        action_failures={"exec-1": client_error("ThrottlingException", "ListActionExecutions")},
    )
    assert mine(world, w.DEV1)["agents"][0]["pipeline"] == {
        "state": "unreadable",
        **NOTHING,
        "error_code": "ThrottlingException",
        "pipeline_name": PIPELINE_ONE,
    }
    # Twin: once they can be read the execution is shown, with its gate. The failure was not kept.
    world.pipelines.action_failures.clear()
    shown = mine(world, w.DEV1)["agents"][0]["pipeline"]
    assert (shown["state"], shown["status"], shown["evaluation_gate_status"]) == ("ok", "Succeeded", "Succeeded")
    # And a gate that did not run is null on an execution that was read.
    world.pipelines.gates.clear()
    world.service.cache.clear()
    shown = mine(world, w.DEV1)["agents"][0]["pipeline"]
    assert (shown["state"], shown["status"], shown["evaluation_gate_status"]) == ("ok", "Succeeded", None)


def test_a_long_revision_summary_is_cut_and_a_missing_source_is_null(monkeypatch):
    world = world_with(
        monkeypatch,
        pipelines={"ws1": PIPELINE_ONE, "ws2": PIPELINE_TWO},
        executions={
            PIPELINE_ONE: [execution("exec-1", summary="s" * 2048)],
            PIPELINE_TWO: [execution("exec-2", revision=None)],
        },
    )
    rows = {row["agent_id"]: row["pipeline"] for row in mine(world, member("sec", "devs2"))["agents"]}
    assert rows[w.REC_ALPHA]["source_summary"] == "s" * 200 and release_mapper.MAX_SOURCE_SUMMARY == 200
    assert rows[w.REC_ALPHA]["source_revision"] == REVISION  # an id is never cut
    assert (rows[w.REC_BETA]["source_revision"], rows[w.REC_BETA]["source_summary"]) == (None, None)
    assert rows[w.REC_BETA]["state"] == "ok"


def test_a_pipeline_is_read_in_two_requests_and_kept_for_every_caller(monkeypatch):
    world = world_with(
        monkeypatch,
        pipelines={"ws1": PIPELINE_ONE},
        executions={
            PIPELINE_ONE: [execution("exec-0", started=T0), execution("exec-1", started=T0 + dt.timedelta(hours=1))]
        },
        gates={"exec-1": "Succeeded"},
    )
    assert mine(world, w.DEV1)["agents"][0]["pipeline"]["evaluation_gate_status"] == "Succeeded"
    # The list of executions once, and the actions of the newest one. Not those of the older one.
    assert world.pipelines.listed == [PIPELINE_ONE]
    assert world.pipelines.action_reads == [(PIPELINE_ONE, "exec-1")]
    # A second request and another caller are served from what was read.
    mine(world, w.DEV1)
    mine(world, member("fin", "devs1"))
    assert world.pipelines.listed == [PIPELINE_ONE] and len(world.pipelines.action_reads) == 1
    # The agent's release evidence makes its own read, of every recent execution, and leaves this one alone.
    assert world.get(f"/agents/{w.REC_ALPHA}/evals/runs", w.DEV1)[0] == 200
    assert world.pipelines.listed == [PIPELINE_ONE, PIPELINE_ONE]
    assert sorted(world.pipelines.action_reads) == [
        (PIPELINE_ONE, "exec-0"),
        (PIPELINE_ONE, "exec-1"),
        (PIPELINE_ONE, "exec-1"),
    ]
    mine(world, w.DEV1)
    assert len(world.pipelines.listed) == 2
    # Twin: once what was kept is gone, the pipeline is read again.
    world.service.cache.clear()
    mine(world, w.DEV1)
    assert len(world.pipelines.listed) == 3 and world.pipelines.action_reads[-1] == (PIPELINE_ONE, "exec-1")


def test_only_the_pipelines_of_the_callers_own_rows_are_read(monkeypatch):
    world = world_with(
        monkeypatch,
        pipelines={"ws1": PIPELINE_ONE, "ws2": PIPELINE_TWO},
        executions={PIPELINE_ONE: [execution("exec-1")], PIPELINE_TWO: [execution("exec-2")]},
    )
    for claims in (w.READER0, w.PLATFORM, w.FINOPS):  # nothing matches: nothing is read
        assert ids(world, claims) == []
    assert world.pipelines.listed == []
    text = world.call("/me/agents", w.DEV1)[1]
    assert world.pipelines.listed == [PIPELINE_ONE]  # never the pipeline of another tenant's cell
    assert PIPELINE_TWO not in text and "exec-2" not in text
    # Twin: a caller who holds both tenants gets both.
    world.service.cache.clear()
    world.pipelines.listed.clear()
    rows = {row["agent_id"]: row["pipeline"] for row in mine(world, member("sec", "devs2"))["agents"]}
    assert sorted(world.pipelines.listed) == [PIPELINE_ONE, PIPELINE_TWO]
    assert (rows[w.REC_ALPHA]["execution_id"], rows[w.REC_BETA]["execution_id"]) == ("exec-1", "exec-2")


# --- the read and the mapper --------------------------------------------------------------------------------


def item(execution_id: str, started: Any, gate: str | None = None, **fields: Any) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "pipelineExecutionId": execution_id,
        "status": "Succeeded",
        "startTime": started,
        **fields,
    }
    return {"execution": summary, "gate": {"actionName": "EvaluationGate", "status": gate} if gate else None}


def test_a_row_is_made_from_the_newest_execution_or_says_that_there_is_none():
    assert release_mapper.latest_execution("p", None).model_dump() == {
        "state": "no_executions",
        **NOTHING,
        "pipeline_name": "p",
    }
    shown = release_mapper.latest_execution("p", item("c", T0, "Succeeded"))
    assert (shown.state, shown.pipeline_name, shown.execution_id) == ("ok", "p", "c")
    assert (shown.status, shown.evaluation_gate_status, shown.started_at) == (
        "Succeeded",
        "Succeeded",
        "2026-01-15T12:00:00Z",
    )
    assert (shown.source_revision, shown.source_summary, shown.error_code) == (None, None, None)
    # Twin: an execution with nothing but its id is still an execution.
    bare = release_mapper.latest_execution("p", item("d", None, status=None))
    assert (bare.state, bare.execution_id, bare.started_at, bare.status, bare.evaluation_gate_status) == (
        "ok",
        "d",
        None,
        None,
        None,
    )


def test_the_newest_execution_is_chosen_by_its_start_and_only_its_actions_are_read():
    hour = dt.timedelta(hours=1)
    fake = FakePipelines(
        {
            "p": [execution("a", started=T0), execution("c", started=T0 + 2 * hour), execution("b", started=T0 + hour)],
            "empty": [],
        },
        gates={"c": "Failed", "a": "Succeeded"},
    )
    found = pipeline_reads.latest_execution(fake, "p")
    assert found["execution"]["pipelineExecutionId"] == "c"
    assert found["gate"]["status"] == "Failed"  # found on the second page of its actions
    assert (fake.listed, fake.limits, fake.action_reads) == (["p"], [10], [("p", "c")])
    # A pipeline with no execution: one request, and nothing to read the actions of.
    assert pipeline_reads.latest_execution(fake, "empty") is None and len(fake.action_reads) == 1
    # An execution whose gate did not run has none.
    fake.executions["no-gate"] = [execution("z", started=T0)]
    assert pipeline_reads.latest_execution(fake, "no-gate") == {
        "execution": fake.executions["no-gate"][0],
        "gate": None,
    }
    # Two that started at the same moment: the one the service lists first.
    fake.executions["tie"] = [execution("first", started=T0), execution("second", started=T0)]
    assert pipeline_reads.latest_execution(fake, "tie")["execution"]["pipelineExecutionId"] == "first"
    # What carries no execution id is not an execution, and a start that is not known sorts last.
    fake.executions["odd"] = [
        {"status": "Succeeded", "startTime": T0 + 5 * hour},
        {"pipelineExecutionId": "unknown"},
        execution("known", started=T0),
    ]
    assert pipeline_reads.latest_execution(fake, "odd")["execution"]["pipelineExecutionId"] == "known"
    fake.executions["only"] = [{"pipelineExecutionId": "unknown"}]
    assert pipeline_reads.latest_execution(fake, "only") == {
        "execution": {"pipelineExecutionId": "unknown"},
        "gate": None,
    }


def test_a_failed_read_of_the_newest_execution_raises_and_the_release_evidence_keeps_its_own_rule():
    hour = dt.timedelta(hours=1)
    fake = FakePipelines(
        {"p": [execution("a", started=T0), execution("c", started=T0 + 2 * hour)]},
        gates={"c": "Failed", "a": "Succeeded"},
        action_failures={"c": client_error("ThrottlingException", "ListActionExecutions")},
    )
    with pytest.raises(ClientError) as failure:
        pipeline_reads.latest_execution(fake, "p")
    assert failure.value.response["Error"]["Code"] == "ThrottlingException"
    with pytest.raises(ClientError) as failure:
        pipeline_reads.latest_execution(fake, "no-such-pipeline")
    assert failure.value.response["Error"]["Code"] == "PipelineNotFoundException"
    # Twin: without the failure it is read.
    fake.action_failures.clear()
    assert pipeline_reads.latest_execution(fake, "p")["gate"]["status"] == "Failed"
    # The release evidence still lists the execution, explicitly marking its gate history unreadable.
    fake.action_failures["c"] = client_error("ThrottlingException", "ListActionExecutions")
    listed = pipeline_reads.recent_executions(fake, "p")
    assert [item["gate_read"] for item in listed] == [True, False]
    assert [(i["execution"]["pipelineExecutionId"], (i["gate"] or {}).get("status")) for i in listed] == [
        ("a", "Succeeded"),
        ("c", None),
    ]


def test_recent_evaluation_history_binds_the_newest_retry_and_requires_complete_pages():
    class Pages(list):
        resume_token = None

    class History:
        def list_pipeline_executions(self, **kwargs):
            return {"pipelineExecutionSummaries": [execution("this", status="Failed"), execution("empty")]}

        def get_paginator(self, name):
            return self

        def paginate(self, pipelineName, filter, PaginationConfig):  # noqa: A002, N803
            if filter["pipelineExecutionId"] == "empty":
                return Pages([{"actionExecutionDetails": []}])
            gate = {
                "actionName": "EvaluationGate",
                "pipelineExecutionId": "this",
                "status": "InProgress",
                "startTime": T0,
            }
            return Pages(
                [
                    {"actionExecutionDetails": [gate]},
                    {
                        "actionExecutionDetails": [
                            dict(gate, status="Failed", startTime=T0 + dt.timedelta(minutes=3)),
                            dict(
                                gate,
                                pipelineExecutionId="other",
                                status="Succeeded",
                                startTime=T0 + dt.timedelta(minutes=4),
                            ),
                        ]
                    },
                ]
            )

    def statuses():
        items = pipeline_reads.recent_executions(History(), "workload")
        from portal_api.mappers.release import eval_run

        return [(eval_run("a", "prod", "workload", i).status, i["gate_read"]) for i in items]

    assert statuses() == [("failed", True), ("not_observed", True)]
    Pages.resume_token = "unread-continuation"
    assert statuses() == [("unknown", False), ("unknown", False)]


# --- 3. the bounds ----------------------------------------------------------------------------------------


def many_cells(monkeypatch: pytest.MonkeyPatch, count: int) -> tuple[str, ...]:
    """Cells of ws1 for this many more agents, each with a Workload pipeline of its own."""
    keys = []
    for index in range(count):
        key = f"ws1-many-{index:03d}"
        cell = {**w.CELL_WS1, "agentId": f"many-{index:03d}", "pipelineName": f"pipeline-many-{index:03d}"}
        monkeypatch.setitem(w.CELLS, key, cell)
        keys.append(key)
    return tuple(keys)


@pytest.mark.parametrize(("extra", "truncated"), [(48, False), (49, True), (60, True)])
def test_at_most_fifty_agents_are_listed_and_only_their_pipelines_are_read(monkeypatch, extra, truncated):
    keys = many_cells(monkeypatch, extra)
    world = world_with(
        monkeypatch,
        executions={f"pipeline-many-{index:03d}": [execution(f"exec-{index:03d}")] for index in range(extra)},
        tenants=("ws1", "hub9", "ws2", *keys),
    )
    for index in range(extra):
        add_registration(
            world, f"recMany{index:05d}", tenantId="ws1", agentId=f"many-{index:03d}", ownerGroup="alpha-owners"
        )
    everything = read(world, w.DEV1)
    assert len(everything) == extra + 2  # with the two agents of ws1 the fleet always has
    body = mine(world, w.DEV1)
    shown = [row["agent_id"] for row in body["agents"]]
    assert len(shown) == min(extra + 2, 50) == min(extra + 2, MAX_MY_AGENTS)
    assert shown == everything[:50]  # the first fifty, in the order of the list of agents
    assert body["truncated"] is truncated
    # One read for each pipeline of a listed row, and none for a row that is not listed.
    wanted = sorted(row["pipeline"]["pipeline_name"] for row in body["agents"] if row["pipeline"]["pipeline_name"])
    assert sorted(world.pipelines.listed) == wanted and len(wanted) == len(set(wanted)) == min(extra, 49)
    assert len(world.pipelines.action_reads) == len(wanted)  # two requests for a pipeline, and no more
    assert all(row["pipeline"]["state"] == "ok" for row in body["agents"] if row["name"].startswith("many-"))
    assert [row["pipeline"]["execution_id"] for row in body["agents"] if row["name"] == "many-007"] == ["exec-007"]
