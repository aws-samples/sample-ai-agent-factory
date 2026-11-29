# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Regression tests for the third review: the read scope (TR-1 to TR-5) and the actions (TR-6). Each has its twin."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from portal_api import service as service_module
from portal_api.actions import audit_writer
from portal_api.aws import agentcore
from portal_api.aws import audit as audit_reader
from portal_api.mappers import graph as graph_mapper
from portal_api.mappers.agents import GatewayLink
from portal_api.models.portal import AuditEvent
from tests import read_scope_world as w
from tests.fakes import client_error
from tests.read_scope_world import World
from tests.test_actions import ANN, ANN2, DEV, DEV2
from tests.test_actions import World as RecordWorld
from tests.test_lifecycle import retire, review


def registry(world: World) -> Any:
    return world.clients.clients[("platform", "agent-registry-control")]


def add_record(world: World, record_id: str, **document: Any) -> None:
    """A registration written into the registry, and an inventory that is read again."""
    fields = {"ownerGroup": "alpha-owners", "runtimeArn": None, "gatewayArn": None, "policyEngineArn": None}
    registry(world).records.append(w.record(record_id, status="DRAFT", **{**fields, **document}))
    forget(world)


def forget(world: World) -> None:
    world.service.cache = type(world.service.cache)()


# --- TR-1: what is filed under a record's name belongs to the record only for its own tenant ---------

NAME = "agent-ws1-alpha-agent-nonprod"  # tenant ws1 with agent alpha-agent, and tenant ws1-alpha with agent agent


def name_event(tenant: str, who: str, **changes: Any) -> AuditEvent:
    values: dict[str, Any] = {
        "event_id": f"event-{who}",
        "request_id": f"request-{who}",
        "at": "2025-03-02T10:00:00.000000Z",
        "phase": "result",
        "action": "create",
        "outcome": "denied",
        "reason": f"A record named {NAME} already exists",
        "actor_subject": f"sub-of-{who}",
        "actor_label": f"{who}@example.com",
        "actor_role": "developer",
        "tenant_id": tenant,
        "record_id": None,
        "record_name": NAME,
    }
    return AuditEvent(**{**values, **changes})


def own_event(world: World) -> None:
    """An event of ws1's record as the engine writes it: under the record's id, carrying its real name."""
    audit_writer.put_event(
        world.dynamo,
        w.TABLE,
        audit_reader.record_key(w.REC_ALPHA),
        name_event(
            "ws1",
            "devs1",
            event_id="own",
            request_id="own-r",
            action="submit",
            outcome="allowed",
            record_id=w.REC_ALPHA,
        ),
    )


def test_another_tenants_create_under_the_same_name_is_not_part_of_the_record(monkeypatch):
    """The defect: a refused create of tenant ws1-alpha was merged into the record of tenant ws1."""
    world = World(monkeypatch)
    own_event(world)
    status, before = world.get(f"/registrations/{w.REC_ALPHA}/history", w.DEV1)
    assert status == 200
    audit_writer.put_event(world.dynamo, w.TABLE, audit_reader.name_key(NAME), name_event("ws1-alpha", "wanda"))

    # The owning tenant keeps its history, and it is the same history.
    status, after = world.get(f"/registrations/{w.REC_ALPHA}/history", w.DEV1)
    assert status == 200 and after == before
    # The evidence document names nobody of the other tenant, to the tenant's reader or to a fleet reader.
    for caller in (w.DEV1, w.SECURITY):
        status, text, _ = world.call(f"/agents/{w.REC_ALPHA}/evidence", caller)
        assert status == 200
        assert "wanda" not in text and '"tenant_id": "ws1-alpha"' not in text.replace('":"', '": "')
    status, text, _ = world.call(f"/registrations/{w.REC_ALPHA}/history", w.SECURITY)
    assert status == 200 and "wanda" not in text


def test_the_records_own_create_under_its_name_is_still_part_of_it(monkeypatch):
    """The twin: an event filed under the name by the record's own tenant is merged as before."""
    world = World(monkeypatch)
    own_event(world)
    audit_writer.put_event(
        world.dynamo,
        w.TABLE,
        audit_reader.name_key(NAME),
        name_event("ws1", "dora", outcome="allowed", phase="intent", reason="registrar creates a record"),
    )
    for caller in (w.DEV1, w.SECURITY):
        status, history = world.get(f"/registrations/{w.REC_ALPHA}/history", caller)
        assert status == 200
        assert ("create", "sub-of-dora") in [(e["action"], e["actor_subject"]) for e in history["events"]]
        status, document = world.get(f"/agents/{w.REC_ALPHA}/evidence", caller)
        assert status == 200
        assert "sub-of-dora" in [d["actor_subject"] for d in document["decisions"]]


def test_a_name_that_holds_more_than_a_view_reads_says_that_older_events_were_left_out(monkeypatch):
    """The read of a name is bounded whoever wrote under it: older events there may be the record's own."""
    world = World(monkeypatch)
    own_event(world)
    monkeypatch.setattr(audit_reader, "MAX_VIEW_EVENTS", 2)
    for index in range(4):
        audit_writer.put_event(
            world.dynamo,
            w.TABLE,
            audit_reader.name_key(NAME),
            name_event("ws1-alpha", "wanda", event_id=f"other-{index}", at=f"2025-03-02T10:00:0{index}.000000Z"),
        )
    status, history = world.get(f"/registrations/{w.REC_ALPHA}/history", w.DEV1)
    assert status == 200 and history["events_truncated"] is True
    assert {e["tenant_id"] for e in history["events"]} == {"ws1"}


# --- TR-2: the read scope is the widest that the caller's groups give ---------------------------------


def me(world: World, groups: str) -> tuple[str, dict[str, Any], int]:
    claims = {"sub": "sub-x", "email": "x@example.com", "cognito:groups": groups}
    _, user = world.get("/users/me", claims)
    _, agents = world.get("/agents", claims)
    return user["portal_role"], user["read_scope"], len(agents)


@pytest.mark.parametrize(
    ("groups", "role"),
    [("[fin appr1]", "approver"), ("[fin devs1]", "finops"), ("[sres appr1]", "sre"), ("[auditors appr1]", "approver")],
)
def test_a_fleet_reading_group_is_not_undone_by_a_second_group(monkeypatch, groups, role):
    """The defect: finops with an approver group resolved to approver and read one tenant."""
    world = World(monkeypatch)
    _, _, fleet = me(world, "[fin]")
    found_role, scope, count = me(world, groups)
    assert found_role == role
    assert scope == {"mode": "fleet", "tenants": []}
    assert count == fleet


def test_a_caller_with_no_fleet_reading_group_still_reads_its_tenants(monkeypatch):
    """The twin: two groups, neither of which reads the fleet."""
    world = World(monkeypatch)
    _, _, fleet = me(world, "[fin]")
    role, scope, count = me(world, "[appr1 devs2]")
    assert role == "approver"
    assert scope == {"mode": "tenants", "tenants": ["ws1", "ws2"]}
    assert 0 < count < fleet
    # A group that maps to no role gives nothing, whatever it is called.
    assert me(world, "[appr1 finops]")[1] == {"mode": "tenants", "tenants": ["ws1"]}


# --- TR-3: a link names a gateway by its ARN, not by an id that another ARN can carry ----------------

SPOOF = f"arn:aws:bedrock-agentcore:{w.REGION}:{w.NO_CELL}:gateway/{w.G2_ID}"  # the id of ws2's gateway


def test_a_registration_that_spells_another_gateways_id_gets_no_reference(monkeypatch):
    """The defect: the id alone resolved the link, and ws1 read ws2's gateway as a reference."""
    world = World(monkeypatch, foreign_link=False, cross=False)
    _, before = world.get("/mcp-servers", w.DEV1)
    _, graph_before = world.get("/governance-graph", w.DEV1)
    add_record(world, "recSpoof0001", tenantId="ws1", agentId="spoof-agent", gatewayArn=SPOOF,
               subscribedToolIds=["tool-echo", "tool-hidden"])  # fmt: skip

    status, after = world.get("/mcp-servers", w.DEV1)
    assert status == 200 and after == before
    assert world.get(f"/mcp-servers/{w.G2_ID}", w.DEV1)[0] == 404
    status, text, _ = world.call("/governance-graph", w.DEV1)
    assert status == 200 and w.PLACE_TWO not in text and "ws2-tools" not in text.replace(SPOOF, "")
    _, graph = world.get("/governance-graph", w.DEV1)
    (edge,) = [e for e in graph["edges"] if e["source"] == "agent:recSpoof0001" and e["type"] == "can_call"]
    # The link stays on the agent as what was registered, resolves to nothing, and claims no policy.
    assert edge["target"] == f"mcp:{SPOOF}" and edge["has_policy"] is False
    assert {n["id"] for n in graph["nodes"]} - {n["id"] for n in graph_before["nodes"]} == {
        "agent:recSpoof0001",
        f"mcp:{SPOOF}",
    }
    _, agent = world.get("/agents/recSpoof0001", w.DEV1)
    assert agent["mcp_server_ids"] == [SPOOF] and agent["governance"]["gateway_arn"] == SPOOF
    # A fleet reader's graph does not tie the agent to ws2's gateway either.
    _, fleet = world.get("/governance-graph", w.SECURITY)
    assert f"can_call:recSpoof0001:{w.G2_ID}" not in {e["id"] for e in fleet["edges"]}
    _, grants = world.get(f"/mcp-servers/{w.G2_ID}/grants", w.SECURITY)
    assert "recSpoof0001" not in [g["principal_id"] for g in grants]


def test_a_registration_that_names_a_gateway_by_its_own_arn_still_gets_the_reference(monkeypatch):
    """The twin: the hub's gateway, named by the ARN it has."""
    world = World(monkeypatch, foreign_link=True, cross=False)
    status, server = world.get(f"/mcp-servers/{w.HUB_ID}", w.DEV1)
    assert status == 200 and server["reference"] is True
    assert [tool["tool_id"] for tool in server["available_tools"]] == ["tool-echo"]
    _, graph = world.get("/governance-graph", w.DEV1)
    assert f"can_call:{w.REC_OMEGA}:{w.HUB_ID}" in {e["id"] for e in graph["edges"]}


def test_only_a_link_under_another_arn_is_set_apart():
    hub = type("Gateway", (), {"arn": w.HUB_ARN})()
    listed = {w.HUB_ID: hub}
    same = GatewayLink(w.HUB_ID, w.HUB_ARN, "registry", ("tool-echo",))
    other = GatewayLink(w.HUB_ID, w.HUB_ARN.replace(w.PLACE_ONE, w.NO_CELL), "registry", ("tool-echo",))
    unlisted = GatewayLink("elsewhere-tools-zzzzzzzzzz", "arn:aws:bedrock-agentcore:x:1:gateway/elsewhere", "registry")
    assert graph_mapper.unmistakable(same, listed) is same
    assert graph_mapper.unmistakable(unlisted, listed) is unlisted
    apart = graph_mapper.unmistakable(other, listed)
    assert apart.gateway_id == other.gateway_arn and apart.tool_ids == ("tool-echo",) and apart.source == "registry"


# --- TR-4: a Runtime detected in an account with no cell is read by fleet readers only ----------------

FIELDS = ("inventory_state", "detection_sources", "inbound_authorizer", "auth_type", "runtime_status", "reader_status")


def shown(agent: dict[str, Any]) -> dict[str, Any]:
    return {name: agent.get(name) for name in FIELDS} | {"risk": agent["risk"], "flags": agent["flags"]}


def test_a_registration_does_not_bring_a_detected_runtime_into_a_tenants_view(monkeypatch):
    """The defect: the ws1 developer read the detection, and so learned that the Runtime exists."""
    world = World(monkeypatch, foreign_link=False, cross=False)
    assert world.get(f"/agents/{w.ROGUE_ID}", w.DEV1)[0] == 404
    add_record(world, "recRogue0001", tenantId="ws1", agentId="mine", runtimeArn=w.ROGUE_ARN)
    add_record(world, "recNone00001", tenantId="ws1", agentId="mine2",
               runtimeArn=w.ROGUE_ARN.replace("rogue", "nosuch"))  # fmt: skip

    status, claimed = world.get("/agents/recRogue0001", w.DEV1)
    assert status == 200
    assert claimed["inventory_state"] == "registered_only" and claimed["detection_sources"] == []
    assert claimed["inbound_authorizer"] is None and claimed["auth_type"] == "none"
    # The same answer as for an ARN that nothing detected: it does not say whether a Runtime is there.
    _, twin = world.get("/agents/recNone00001", w.DEV1)
    assert shown(claimed) == shown(twin)
    listed = {a["id"]: a for a in world.get("/agents", w.DEV1)[1]}
    assert shown(listed["recRogue0001"]) == shown(listed["recNone00001"])
    assert world.get(f"/agents/{w.ROGUE_ID}", w.DEV1)[0] == 404
    for path in ("/runtime", "/evidence"):
        _, text, _ = world.call(f"/agents/recRogue0001{path}", w.DEV1)
        assert "organization_registry" not in text and "AWS_IAM" not in text
    _, summary = world.get("/fleet/summary", w.DEV1)
    assert summary["by_inventory_state"]["registered_and_detected"] == 1  # its own Runtime in its cell, no more


def test_a_fleet_reader_reads_the_detected_runtime_under_both_ids(monkeypatch):
    """The twin, and the side effect: the Runtime id answered 404 once a registration named the Runtime."""
    world = World(monkeypatch, foreign_link=False, cross=False)
    status, detected = world.get(f"/agents/{w.ROGUE_ID}", w.SECURITY)
    assert status == 200 and detected["inventory_state"] == "detected_only"
    add_record(world, "recRogue0001", tenantId="ws1", agentId="mine", runtimeArn=w.ROGUE_ARN)
    for agent_id in ("recRogue0001", w.ROGUE_ID):
        status, agent = world.get(f"/agents/{agent_id}", w.SECURITY)
        assert status == 200 and agent["id"] == "recRogue0001"
        assert agent["inventory_state"] == "registered_and_detected"
        assert agent["detection_sources"] == ["organization_registry"]
        assert agent["inbound_authorizer"] == detected["inbound_authorizer"]
    assert world.get(f"/agents/{w.ROGUE_ID}/evidence", w.SECURITY)[0] == 200
    # The registration itself is read by the tenant it claims, as before.
    assert "recRogue0001" in [r["record_id"] for r in world.get("/registrations", w.DEV1)[1]]
    # With scoping switched off every caller reads the fleet, the detection included.
    world = World(monkeypatch, foreign_link=False, cross=False, read_scope="fleet")
    add_record(world, "recRogue0001", tenantId="ws1", agentId="mine", runtimeArn=w.ROGUE_ARN)
    assert world.get("/agents/recRogue0001", w.DEV1)[1]["inventory_state"] == "registered_and_detected"


def test_a_runtime_id_finds_only_an_agent_the_caller_reads(monkeypatch):
    world = World(monkeypatch)
    alpha_id = w.ALPHA_ARN.rsplit("/", 1)[-1]
    status, agent = world.get(f"/agents/{alpha_id}", w.DEV1)
    assert status == 200 and agent["id"] == w.REC_ALPHA
    assert world.get(f"/agents/{alpha_id}", w.DEV2) == (404, {"detail": "Agent not found"})
    assert world.get(f"/agents/{w.UNKNOWN_AGENT}", w.DEV1) == (404, {"detail": "Agent not found"})


# --- TR-5: an agent left out because its account could not be read is said to be left out ------------


def fail_place_one(monkeypatch, world: World) -> None:
    def list_runtimes(client: Any) -> Any:
        if client is world.one:
            raise client_error("ThrottlingException", "ListAgentRuntimes")
        return client.runtimes

    monkeypatch.setattr(agentcore, "list_runtimes", list_runtimes)
    forget(world)


def test_an_agent_withheld_for_an_unread_account_is_explained(monkeypatch):
    """The defect: the tenant's own agent answered "Agent not found" and the summary counted none, unexplained."""
    world = World(monkeypatch, foreign_link=False, cross=False)
    assert w.REC_ALPHA in [a["id"] for a in world.get("/agents", w.DEV1)[1]]
    fail_place_one(monkeypatch, world)

    # Still not shown: without the Runtime's tag it is not known whose Runtime it is.
    assert world.get("/agents", w.DEV1) == (200, [])
    for path in ("", "/evidence", "/runtime", "/containment"):
        assert world.get(f"/agents/{w.REC_ALPHA}{path}", w.DEV1) == (404, {"detail": service_module.AGENT_WITHHELD})
    _, summary = world.get("/fleet/summary", w.DEV1)
    assert summary["agents_total"] == 0
    assert summary["warnings"] == [
        "1 cell account(s) could not be read.",
        service_module.AGENTS_WITHHELD.format(count=1),
    ]
    assert world.get(f"/registrations/{w.REC_ALPHA}", w.DEV1)[0] == 200


def test_nothing_is_said_about_an_agent_the_caller_has_no_claim_to(monkeypatch):
    """The twins: who is told nothing, and who needs no telling."""
    world = World(monkeypatch, foreign_link=False, cross=False)
    fail_place_one(monkeypatch, world)
    # A caller of another tenant gets the answer of an id that does not exist, and no warning.
    assert world.get(f"/agents/{w.REC_ALPHA}", w.DEV2) == (404, {"detail": "Agent not found"})
    assert world.get(f"/agents/{w.UNKNOWN_RECORD}", w.DEV1) == (404, {"detail": "Agent not found"})
    assert world.get("/fleet/summary", w.DEV2)[1]["warnings"] == []
    # A holder of every tenant of that account, and a fleet reader, read the agent as unreachable.
    for caller in (w.DEV_ONE, w.SECURITY):
        status, agent = world.get(f"/agents/{w.REC_ALPHA}", caller)
        assert status == 200 and agent["reader_status"] == "unreachable"
        assert service_module.AGENTS_WITHHELD.format(count=1) not in world.get("/fleet/summary", caller)[1]["warnings"]


def test_an_agent_is_not_withheld_while_its_account_is_read(monkeypatch):
    """A registration of ws1 for the untagged Runtime of the shared account: left out for its tag, not for a failure."""
    world = World(monkeypatch, foreign_link=False, cross=False)
    add_record(world, "recUntag0001", tenantId="ws1", agentId="untagged", runtimeArn=w.UNTAGGED_ARN)
    assert world.get("/agents/recUntag0001", w.DEV1) == (404, {"detail": "Agent not found"})
    assert world.get("/fleet/summary", w.DEV1)[1]["warnings"] == []
    assert world.get("/agents/recUntag0001", w.DEV_ONE)[0] == 200


# --- TR-6: an action on a record of another tenant answers as for an id that does not exist ----------

UNKNOWN_ID = "rec999999999"
ACTIONS_BY_ANOTHER_TENANT = {
    "update": lambda world, record_id: world.update(record_id, DEV2),
    "submit": lambda world, record_id: world.submit(record_id, DEV2),
    "delete": lambda world, record_id: world.delete(record_id, DEV2),
    "approve": lambda world, record_id: world.decide("approve", record_id, ANN2),
    "reject": lambda world, record_id: world.decide("reject", record_id, ANN2),
    "retire": lambda world, record_id: retire(world, record_id, ANN2),
    "review": lambda world, record_id: review(world, record_id, ANN2),
}


@pytest.fixture
def records(monkeypatch: pytest.MonkeyPatch) -> RecordWorld:
    return RecordWorld(monkeypatch)


@pytest.mark.parametrize("action", ACTIONS_BY_ANOTHER_TENANT)
@pytest.mark.parametrize("status", ["DRAFT", "PENDING_APPROVAL", "APPROVED", "DEPRECATED"])
def test_a_record_of_another_tenant_answers_as_an_unknown_id(records, caplog, action, status):
    """The defect: 403 with the tenant rule for a record of ws1, 404 for an id that does not exist."""
    record_id = records.new_record()
    records.registry.records[record_id]["status"] = status
    stored = dict(records.dynamo.items)
    act = ACTIONS_BY_ANOTHER_TENANT[action]
    unknown = act(records, UNKNOWN_ID)
    assert unknown == (404, {"detail": "Registration not found"})
    with caplog.at_level("WARNING", logger="portal_api.actions.engine"):
        assert act(records, record_id) == unknown  # the same status and the same body, with nothing added
    # Nothing was done and nothing was written, and the record's history was not read.
    assert records.status(record_id) == status and records.dynamo.items == stored
    # The refusal is kept where it was kept before: in the function's log, with who, what and why.
    (logged,) = [m for m in caplog.messages if "not written to the audit trail" in m]
    subject = "dev-2" if action in ("update", "submit", "delete") else "ann-2"
    assert f"action={action}" in logged and f"subject={subject}" in logged and f"record={record_id}" in logged
    assert "tenant" in logged and "request_id=" in logged
    # The unknown id left no such line: there was no record to refuse the caller for.
    assert UNKNOWN_ID not in logged


def test_a_caller_with_a_part_in_the_record_is_still_refused_in_words_and_on_record(records):
    """The twin: the tenant's own registrar and approver get the rule, a request id, and an event in the history."""
    record_id = records.new_record("PENDING_APPROVAL")
    code, body = records.submit(record_id, DEV)
    assert code == 409 and "already submitted" in body["detail"] and body["request_id"] and body["action"] == "submit"
    last = [e for e in records.dynamo.events() if e["pk"] == f"RECORD#{record_id}"][-1]
    assert (last["outcome"], last["actor_subject"], last["request_id"]) == ("denied", "dev-1", body["request_id"])
    code, body = review(records, record_id, ANN)
    assert code == 409 and "REV-03-N" in body["detail"] and body["request_id"]
    last = [e for e in records.dynamo.events() if e["pk"] == f"RECORD#{record_id}"][-1]
    assert (last["action"], last["outcome"], last["actor_subject"]) == ("review", "denied", "ann-1")
    # And the tenant's own people still act on it.
    assert records.decide("approve", record_id, ANN)[0] == 200
    assert retire(records, record_id, ANN)[0] == 200


def test_a_caller_without_the_authority_is_refused_the_same_for_any_id(records):
    """Unchanged: 403 before the record is read, for an id that exists and for one that does not."""
    record_id = records.new_record("PENDING_APPROVAL")
    for act in (
        lambda rid: records.submit(rid, ANN2),  # an approver is no registrar
        lambda rid: records.decide("approve", rid, DEV2),  # a developer is no approver
        lambda rid: retire(records, rid, DEV2),
    ):
        (code, body), (unknown_code, unknown_body) = act(record_id), act(UNKNOWN_ID)
        assert code == unknown_code == 403 and body["detail"] == unknown_body["detail"]


# --- the downloads answer an error as every route does: JSON with ``detail`` --------------------------

DOWNLOADS = (f"/agents/{w.REC_ALPHA}/evidence", "/agents/export")


def test_a_download_that_cannot_verify_the_caller_answers_503_as_json_with_detail(monkeypatch, issuer_keys):
    """What the page relies on when it asks for a file: the error is not a file, it is ``{"detail": ...}``."""
    from portal_api.identity import deps as identity_deps

    world = World(monkeypatch)

    def unreachable(url: str) -> dict[str, Any]:
        raise OSError("no route to the issuer")

    issuer_keys.answer[0] = unreachable
    for path in DOWNLOADS:
        status, text, headers = world.call(path, w.DEV1)
        assert status == 503 and headers["content-type"] == "application/json"
        assert json.loads(text) == {"detail": identity_deps.KEYS_UNAVAILABLE}
        assert "content-disposition" not in headers


def test_a_download_of_an_agent_the_caller_does_not_read_answers_404_as_json_with_detail(monkeypatch):
    world = World(monkeypatch)
    for agent_id in (w.REC_BETA, w.UNKNOWN_RECORD):
        status, text, headers = world.call(f"/agents/{agent_id}/evidence", w.DEV1)
        assert status == 404 and headers["content-type"] == "application/json"
        assert json.loads(text) == {"detail": "Agent not found"} and "content-disposition" not in headers
    # ``/agents/export`` has no 404 of its own; a format it does not know is a 422 with a list in ``detail``.
    status, text, headers = world.call("/agents/export", w.DEV1, query="format=xml")
    assert status == 422 and headers["content-type"] == "application/json"
    assert isinstance(json.loads(text)["detail"], list)
    # The twins: the files themselves.
    for path, kind in zip(DOWNLOADS, ("application/json", "text/csv; charset=utf-8"), strict=True):
        status, _, headers = world.call(path, w.DEV1)
        assert status == 200 and headers["content-type"] == kind and "attachment" in headers["content-disposition"]


# --- CDK-SCOPE-1: the tenant map rules, as synthesis is told them ------------------------------------


def tenant_map_error(value: Any) -> str | None:
    from portal_api.config import ConfigError, load_action_settings, load_settings
    from tests.conftest import BASE_ENV

    found = []
    for load, env in (
        (load_settings, BASE_ENV),
        (load_action_settings, {**BASE_ENV, "PORTAL_ACTION_ROLE": "registrar"}),
    ):
        try:
            load({**env, "PORTAL_GROUP_TENANT_MAP": json.dumps(value)})
            found.append(None)
        except ConfigError as exc:
            found.append(str(exc))
    assert found[0] == found[1]  # one parser for the read API and the action functions
    return found[0]


@pytest.mark.parametrize(
    ("value", "said"),
    [
        (["devs"], "must be a JSON object"),
        ({"": ["ws1"]}, "maps a group to something that is not a list"),
        ({"devs": "ws1"}, "maps a group to something that is not a list"),
        ({"devs": {"ws1": True}}, "maps a group to something that is not a list"),
        ({"sec": ["*"]}, "allows '*' only for a group mapped to platform or readonly"),
        ({"devs": ["ws1", "*"]}, "allows '*' only for a group mapped to platform or readonly"),
        ({"not-in-the-role-map": ["*"]}, "allows '*' only for a group mapped to platform or readonly"),
        ({"devs": ["Payments"]}, "holds a malformed tenant id"),
        ({"devs": ["ws_1"]}, "holds a malformed tenant id"),
        ({"devs": ["-ws1"]}, "holds a malformed tenant id"),
        ({"devs": ["ws1\n"]}, "holds a malformed tenant id"),
        ({"devs": [""]}, "holds a malformed tenant id"),
        ({"devs": ["a" * 64]}, "holds a malformed tenant id"),
        ({"devs": [1]}, "holds a malformed tenant id"),
        ({"devs": [True]}, "holds a malformed tenant id"),
        ({"devs": [None]}, "holds a malformed tenant id"),
    ],
)
def test_a_tenant_map_that_breaks_a_rule_is_a_configuration_error(value, said):
    assert tenant_map_error(value) == f"PORTAL_GROUP_TENANT_MAP {said}"


@pytest.mark.parametrize(
    "value",
    [
        {},
        {"devs": []},
        {"devs": ["ws1"]},
        {"devs": ["a", "0", "a-b-", "a" * 63]},
        {"devs": ["ws1", "ws1"]},
        {"platform-admins": ["*"]},
        {"viewers": ["*", "ws1"]},
        {"not-in-the-role-map": ["ws1"]},
        {"Platform Admins": ["ws1"]},
    ],
)
def test_a_tenant_map_that_keeps_the_rules_is_accepted(value):
    assert tenant_map_error(value) is None


def test_the_tenant_map_rules_are_the_ones_the_readme_states():
    from pathlib import Path

    from portal_api import config

    assert config._TENANT.pattern == "[a-z0-9][a-z0-9-]{0,62}" and config._TENANT.flags & re.ASCII
    assert config.ALL_TENANTS_ROLES == ("platform", "readonly") and config.ALL_TENANTS == "*"
    readme = (Path(__file__).parents[1] / "README.md").read_text()
    for said in ("`[a-z0-9][a-z0-9-]{0,62}` in full, ASCII only", "### The tenant map", "`assertPortalTenantMap`"):
        assert said in readme, said
