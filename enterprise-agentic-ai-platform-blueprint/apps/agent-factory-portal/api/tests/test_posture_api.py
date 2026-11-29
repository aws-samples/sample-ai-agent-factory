# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Security posture, data access and shared accounts through the application, on the three-tenant fleet.

Who is sent what, what an agent that cannot be read answers, what a cell
that granted nothing costs (no request at all), how long what was read is
kept, and the facts the reader's own calls give (the resource policy, the
artifact). The properties that hold on every route (nothing of another
tenant, a hidden agent answers as one that does not exist) run over these
four routes too, in ``tests/test_read_scope_routes.py``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from botocore.exceptions import ClientError

from portal_api import authorities, containment_policy, data_reach, posture, risk
from portal_api import evidence as evidence_builder
from portal_api import service as service_module
from portal_api.aws import agentcore
from portal_api.aws.cache import TTLCache
from portal_api.config import ConfigError, load_settings
from portal_api.mappers import agents as agent_mapper
from portal_api.read_scope import FLEET, ReadScope
from portal_api.service import PortalService
from tests import read_scope_world as w
from tests.conftest import BASE_ENV, CELLS, RUNTIME_ARN, T0, FakeClient
from tests.fakes import client_error
from tests.read_scope_world import World, role_of

DETAIL = (w.SECURITY, w.PLATFORM, w.SRE)
# Every other mapped role. Two of them read the fleet and are still not shown the detail.
NO_DETAIL = (w.DEV1, w.APPROVER1, w.READER1, w.FINOPS, w.AUDITOR)
ALPHA_POSTURE = f"/agents/{w.REC_ALPHA}/posture"
ALPHA_DATA = f"/agents/{w.REC_ALPHA}/data-access"
STATES = ("guardduty", "security_hub", "inspector", "access_analyzer", "config")


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def sources(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    assert [source["source"] for source in body["sources"]] == list(STATES)
    return {source["source"]: source for source in body["sources"]}


def reasons(world: World, agent_id: str, claims: dict[str, str] = w.SECURITY) -> list[str]:
    return [reason["code"] for reason in world.get(f"/agents/{agent_id}", claims)[1]["risk"]["reasons"]]


def denied(code: str = "AccessDenied") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}}, "AssumeRole")


# --- who is sent what -------------------------------------------------------------------------------


def test_the_roles_that_are_shown_detail():
    assert authorities.POSTURE_DETAIL_ROLES == {"security", "platform", "sre"}
    assert authorities.DATA_ACCESS_DETAIL_ROLES == authorities.POSTURE_DETAIL_ROLES | {"approver"}
    # The posture detail roles all read the fleet. Reading the fleet does not make a role one of them.
    assert authorities.POSTURE_DETAIL_ROLES < authorities.FLEET_READ_ROLES and "finops" in authorities.FLEET_READ_ROLES


@pytest.mark.parametrize("claims", DETAIL, ids=["security", "platform", "sre"])
def test_a_detail_role_is_sent_the_findings_and_the_role(world, claims):
    status, body = world.get(ALPHA_POSTURE, claims)
    assert status == 200 and (body["readable"], body["details_shown"], body["detail"]) == (True, True, None)
    assert body["agent_id"] == w.REC_ALPHA and body["assessed_at"]
    assert body["runtime"] == {
        "role_arn": role_of(w.ALPHA_ARN),
        "role_shared_with": 0,
        "artifact": "code",
        "container_image": None,
        "network_mode": "PUBLIC",
        "resource_policy_public": False,
        "inbound_authorizer": None,  # the Runtimes of this fleet say nothing of their authorizer
    }
    found = sources(body)
    assert {name: source["state"] for name, source in found.items()} == {
        "guardduty": "enabled",
        "security_hub": "enabled",
        "inspector": "not_applicable",
        "access_analyzer": "enabled",
        "config": "enabled",
    }
    (threat,) = found["guardduty"]["items"]
    assert threat == {
        "id": "finding-about-alpha",
        "type": "Impact:IAMUser/AnomalousBehavior",
        "title": "Unusual activity by alpha-runtime-role.",
        "severity": "high",
        "status": None,
        "updated_at": threat["updated_at"],
        "matched_on": "execution_role",
    }
    (control,) = found["security_hub"]["items"]
    assert (control["type"], control["severity"], control["status"], control["matched_on"]) == (
        "BedrockAgentCore.1",
        "high",
        "FAILED",
        "runtime",
    )
    assert [item["type"] for item in found["access_analyzer"]["items"]] == ["ExternalAccess"]
    assert found["guardduty"]["features"] == {"ai_protection": "not_enabled"}


@pytest.mark.parametrize("claims", NO_DETAIL, ids=["developer", "approver", "readonly", "finops", "auditor"])
def test_every_other_role_is_sent_the_states_and_the_counts_and_no_name(world, claims):
    whole = world.get(ALPHA_POSTURE, w.SECURITY)[1]
    status, body = world.get(ALPHA_POSTURE, claims)
    assert status == 200 and (body["readable"], body["details_shown"]) == (True, False)
    assert (body["runtime"]["role_arn"], body["runtime"]["container_image"]) == (None, None)
    # What is not a name is sent to everyone: a null there would read as "not known".
    for fact in ("artifact", "network_mode", "resource_policy_public", "role_shared_with"):
        assert body["runtime"][fact] == whole["runtime"][fact] and body["runtime"][fact] is not None
    assert "inbound_authorizer" in body["runtime"]
    mine, theirs = sources(body), sources(whole)
    for name in STATES:
        assert mine[name]["items"] == []
        for field in ("state", "detail", "counts", "evaluated", "truncated", "features"):
            assert mine[name][field] == theirs[name][field], (name, field)
    assert mine["guardduty"]["counts"] == {"critical": 0, "high": 1, "medium": 0, "low": 0}
    # No name of the role or of a finding is anywhere in the answer.
    text = json.dumps(body)
    assert "alpha-runtime-role" not in text and "finding-about-alpha" not in text and "arn:aws:iam" not in text


def test_the_container_image_is_a_name_like_the_role(monkeypatch):
    world = World(monkeypatch)
    image = f"{w.PLACE_ONE}.dkr.ecr.{w.REGION}.amazonaws.com/alpha:v7"
    world.one.runtimes[0]["detail"].update(artifactKind="container", containerUri=image)
    world.cell_one.coverage = [{"repository": "alpha", "tags": ["v7"], "digest": "sha256:" + "ab" * 32}]
    world.cell_one.vulnerabilities = [
        {"id": "CVE-2026-0001", "severity": "CRITICAL", "repository": "alpha", "tag": "v7"}
    ]
    body = world.get(ALPHA_POSTURE, w.SECURITY)[1]
    assert (body["runtime"]["artifact"], body["runtime"]["container_image"]) == ("container", image)
    inspector = sources(body)["inspector"]
    assert (inspector["state"], inspector["counts"]) == ("enabled", {"critical": 1, "high": 0})
    assert [(item["id"], item["matched_on"]) for item in inspector["items"]] == [("CVE-2026-0001", "container_image")]
    assert "IMAGE_VULNERABILITY_CRITICAL" in reasons(world, w.REC_ALPHA)
    # Twin: a developer of the agent's tenant is told that it runs from a container, and not which.
    mine = world.get(ALPHA_POSTURE, w.DEV1)[1]
    assert (mine["runtime"]["artifact"], mine["runtime"]["container_image"]) == ("container", None)
    assert sources(mine)["inspector"]["counts"] == {"critical": 1, "high": 0} and image not in json.dumps(mine)
    assert "IMAGE_VULNERABILITY_CRITICAL" in reasons(world, w.REC_ALPHA, w.DEV1)  # a reason is for everyone


def test_data_access_detail_is_also_for_the_approver(world):
    for claims in (*DETAIL, w.APPROVER1):
        status, body = world.get(ALPHA_DATA, claims)
        assert status == 200 and (body["readable"], body["details_shown"]) == (True, True)
        assert body["observed"]["role_arn"] == role_of(w.ALPHA_ARN)
        assert body["observed"]["stores"] == [
            {
                "kind": "s3_bucket",
                "resource": "arn:aws:s3:::alpha-data-bucket",
                "access": "read",
                "conditional": False,
                "label": None,
                "classification": "restricted",
                "declared": None,
            }
        ]
    # Twin: every other role gets what is declared, the findings, the limits and how many stores of each kind.
    whole = world.get(ALPHA_DATA, w.SECURITY)[1]
    for claims in (w.DEV1, w.READER1, w.FINOPS, w.AUDITOR):
        status, body = world.get(ALPHA_DATA, claims)
        assert status == 200 and (body["readable"], body["details_shown"]) == (True, False)
        assert (body["observed"]["role_arn"], body["observed"]["stores"]) == (None, [])
        assert body["observed"]["counts"] == {"s3_bucket": 1} == whole["observed"]["counts"]
        for field in ("declared", "findings", "limits"):
            assert body[field] == whole[field]
        assert "alpha-data-bucket" not in json.dumps(body) and "alpha-runtime-role" not in json.dumps(body)
    # The approver is not shown the posture detail.
    assert world.get(ALPHA_POSTURE, w.APPROVER1)[1]["details_shown"] is False


def test_what_the_data_access_of_an_agent_says(world):
    body = world.get(ALPHA_DATA, w.SECURITY)[1]
    assert body["declared"] == {"data_classification": "confidential", "memory_id": "mem-0001", "registered": True}
    assert body["observed"]["basis"] == data_reach.BASIS
    assert (body["observed"]["policies_read"], body["observed"]["policies_truncated"]) == (1, False)
    assert body["observed"]["unbounded"] == []
    assert body["observed"]["guardrail"] == {"state": "none", "count": 0, "detail": None, "sensitive_information": None}
    assert [(f["code"], f["severity"]) for f in body["findings"]] == [
        ("DATA_CLASSIFICATION_EXCEEDED", "high"),
        ("MEMORY_DECLARED_NOT_GRANTED", "low"),
    ]
    assert body["limits"][:3] == list(data_reach.ALWAYS_LIMITS)
    # The findings are not part of the risk level: no reason of the agent carries one of their codes.
    codes = set(reasons(world, w.REC_ALPHA))
    assert not codes & {"DATA_CLASSIFICATION_EXCEEDED", "MEMORY_DECLARED_NOT_GRANTED", "DATA_REACH_UNBOUNDED"}
    # Twin: the bucket classified as the registration declares, and the first finding is gone.
    world.cell_one.buckets["alpha-data-bucket"] = {"data-classification": "confidential"}
    world.service.cache.clear()
    assert [f["code"] for f in world.get(ALPHA_DATA, w.SECURITY)[1]["findings"]] == ["MEMORY_DECLARED_NOT_GRANTED"]


def test_an_agent_with_no_registration_declares_nothing(world):
    body = world.get(f"/agents/{w.GAMMA_ID}/data-access", w.SECURITY)[1]
    assert body["declared"] == {"data_classification": None, "memory_id": None, "registered": False}
    assert body["readable"] and body["findings"] == [] and body["observed"]["counts"] == {"s3_bucket": 1}
    assert "The agent has no registration, so nothing is declared to compare with." in body["limits"]
    # Its role can reach every bucket: that needs no declaration to be a finding.
    world.cell_two.inline["gamma-runtime-role"]["runtime"]["Statement"].append(
        {"Effect": "Allow", "Action": "s3:GetObject", "Resource": "*"}
    )
    world.service.cache.clear()
    body = world.get(f"/agents/{w.GAMMA_ID}/data-access", w.SECURITY)[1]
    assert [f["code"] for f in body["findings"]] == ["DATA_REACH_UNBOUNDED"]
    assert body["observed"]["unbounded"] == ["s3_bucket"]


# --- an agent about which nothing can be read answers 200, with the reason ----------------------------------


def test_an_agent_with_no_runtime_and_one_with_no_reader(world):
    no_runtime = world.get(f"/agents/{w.REC_OMEGA}/posture", w.SECURITY)
    assert no_runtime == (
        200,
        {
            "agent_id": w.REC_OMEGA,
            "assessed_at": no_runtime[1]["assessed_at"],
            "readable": False,
            "detail": "This agent has no Runtime.",
            "details_shown": True,
            "runtime": None,
            "sources": [],
        },
    )
    no_reader = world.get(f"/agents/{w.ROGUE_ID}/posture", w.SECURITY)[1]
    assert (no_reader["readable"], no_reader["runtime"], no_reader["sources"]) == (False, None, [])
    assert no_reader["detail"] == "There is no reader in this agent's account, so its security posture cannot be read."
    data = world.get(f"/agents/{w.ROGUE_ID}/data-access", w.SECURITY)[1]
    assert (data["readable"], data["observed"], data["findings"]) == (False, None, [])
    assert data["detail"] == "There is no reader in this agent's account, so what its role can reach cannot be read."
    assert data["limits"] == list(data_reach.ALWAYS_LIMITS)  # said on every answer, also on this one
    omega = world.get(f"/agents/{w.REC_OMEGA}/data-access", w.SECURITY)[1]
    assert (omega["readable"], omega["detail"]) == (False, "This agent has no Runtime.")
    assert omega["declared"]["registered"] is True
    # Neither agent has anything to read: no state of a source is said of it in the list.
    agents = {agent["id"]: agent for agent in world.get("/agents", w.SECURITY)[1]}
    assert agents[w.REC_OMEGA]["posture_sources"] is None and agents[w.ROGUE_ID]["posture_sources"] is None
    assert set(agents[w.REC_ALPHA]["posture_sources"]) == set(STATES)


def test_an_agent_whose_reader_could_not_be_used(world):
    world.clients.clients[(w.PLACE_TWO, "bedrock-agentcore-control")] = denied()
    posture_answer = world.get(f"/agents/{w.REC_BETA}/posture", w.SECURITY)[1]
    assert (posture_answer["readable"], posture_answer["sources"]) == (False, [])
    assert posture_answer["detail"] == (
        "The reader of this agent's account could not be used (AccessDenied), so its security posture was not read."
    )
    data = world.get(f"/agents/{w.REC_BETA}/data-access", w.SECURITY)[1]
    assert data["detail"] == (
        "The reader of this agent's account could not be used (AccessDenied), so what its role can reach was not read."
    )
    # The row of that account says so for every source, and still says that the cell granted the reads.
    row = next(a for a in world.get("/fleet/posture", w.SECURITY)[1]["accounts"] if a["account_id"] == w.PLACE_TWO)
    assert row["granted"] is True and set(row["sources"].values()) == {"not_readable"}
    assert (row["ai_protection"], row["findings_attributed"], row["findings_not_attributed"]) == (None, None, None)
    # Nothing of the account's security services was asked: its reader could not be used at all.
    assert world.cell_two.calls == []


def test_a_cell_that_granted_nothing_is_asked_nothing_and_says_not_granted(monkeypatch):
    world = World(monkeypatch, granted=("ws1", "hub9"))
    status, body = world.get(f"/agents/{w.REC_BETA}/posture", w.SECURITY)
    assert status == 200 and (body["readable"], body["detail"]) == (False, posture.NOT_GRANTED_DETAIL)
    assert {s["source"]: (s["state"], s["detail"]) for s in body["sources"]} == dict.fromkeys(
        STATES, ("not_granted", posture.NOT_GRANTED_DETAIL)
    )
    for source in body["sources"]:
        assert source["counts"] is None and source["items"] == [] and source["features"] is None
    # What the reader's own calls say of the Runtime is still said.
    assert body["runtime"]["artifact"] == "code" and body["runtime"]["resource_policy_public"] is False
    data = world.get(f"/agents/{w.REC_BETA}/data-access", w.SECURITY)[1]
    assert (data["readable"], data["detail"], data["observed"]) == (
        False,
        "The agent's cell has not granted the data-access reads.",
        None,
    )
    beta = world.get(f"/agents/{w.REC_BETA}", w.SECURITY)[1]
    assert beta["posture_sources"] == dict.fromkeys(STATES, "not_granted")
    assert not set(reasons(world, w.REC_BETA)) & risk.POSTURE_RULES
    row = next(a for a in world.get("/fleet/posture", w.SECURITY)[1]["accounts"] if a["account_id"] == w.PLACE_TWO)
    assert row["granted"] is False and set(row["sources"].values()) == {"not_granted"}
    world.get(f"/agents/{w.REC_BETA}/evidence", w.SECURITY)
    # Not one request reached a security service, IAM or a store of that account.
    assert world.cell_two.calls == []
    # Twin: the cell that granted the reads is asked, and its agent carries what was found.
    assert {"list_detectors", "securityhub.get_findings", "list_analyzers"} <= set(world.cell_one.operations())
    assert set(reasons(world, w.REC_ALPHA)) & risk.POSTURE_RULES == {
        "THREAT_FINDING_HIGH",
        "ROLE_EXTERNAL_ACCESS",
        "CONTROL_FAILED_HIGH",
    }


def test_the_same_agent_in_a_cell_that_grants_the_reads(world):
    """The twin of the test above for the agent of ws2."""
    body = world.get(f"/agents/{w.REC_BETA}/posture", w.SECURITY)[1]
    assert body["readable"] is True and sources(body)["guardduty"]["counts"]["critical"] == 1
    assert reasons(world, w.REC_BETA)[0] == "THREAT_FINDING_CRITICAL"
    assert world.get(f"/agents/{w.REC_BETA}", w.SECURITY)[1]["risk"]["level"] == "critical"
    assert world.get(f"/agents/{w.REC_BETA}/data-access", w.SECURITY)[1]["readable"] is True


def test_a_role_that_is_not_known_or_whose_policies_cannot_be_read(world):
    world.cell_one.fail["list_role_policies"] = client_error("AccessDenied", "ListRolePolicies", 403)
    refused = world.get(ALPHA_DATA, w.SECURITY)
    assert refused[0] == 200 and (refused[1]["readable"], refused[1]["observed"]) == (False, None)
    assert (
        refused[1]["detail"]
        == "The policies of the role this agent's Runtime runs as could not be read (AccessDenied)."
    )
    # A failure is not kept: the next request reads again.
    world.cell_one.fail.clear()
    assert world.get(ALPHA_DATA, w.SECURITY)[1]["readable"] is True


def test_a_runtime_whose_role_was_not_read_says_so_on_both_views(monkeypatch):
    world = World(monkeypatch)
    del world.one.runtimes[0]["detail"]["roleArn"]
    data = world.get(ALPHA_DATA, w.SECURITY)[1]
    assert (data["readable"], data["detail"]) == (False, service_module.ROLE_NOT_KNOWN)
    body = world.get(ALPHA_POSTURE, w.SECURITY)[1]
    found = sources(body)
    assert body["readable"] is True and body["runtime"]["role_shared_with"] is None
    for name in ("guardduty", "access_analyzer"):
        assert (found[name]["state"], found[name]["detail"], found[name]["counts"]) == (
            "not_readable",
            posture.ROLE_NOT_KNOWN,
            None,
        )
    assert found["security_hub"]["state"] == "enabled"  # a control names the Runtime, not its role
    assert set(reasons(world, w.REC_ALPHA)) & risk.POSTURE_RULES == {"CONTROL_FAILED_HIGH"}


# --- the risk of an agent, and what a source that says nothing does to it -----------------------------------


def test_findings_that_do_not_name_the_agents_role_do_not_touch_the_agent(world):
    before = world.get(f"/agents/{w.REC_ALPHA}", w.SECURITY)[1]
    assert "THREAT_FINDING_HIGH" in [r["code"] for r in before["risk"]["reasons"]]
    # The finding about the agent's role is archived in its service: the reason goes, the others stay.
    world.cell_one.threats = [f for f in world.cell_one.threats if f["Id"] != "finding-about-alpha"]
    world.service.cache.clear()
    after = world.get(f"/agents/{w.REC_ALPHA}", w.SECURITY)[1]
    codes = [r["code"] for r in after["risk"]["reasons"]]
    assert "THREAT_FINDING_HIGH" not in codes and "CONTROL_FAILED_HIGH" in codes
    guardduty = sources(world.get(ALPHA_POSTURE, w.SECURITY)[1])["guardduty"]
    # The account still holds three findings (one about another agent, two about an operator): none is this agent's.
    assert (guardduty["state"], guardduty["counts"]["high"], guardduty["items"]) == ("enabled", 0, [])
    assert guardduty["account_findings_not_attributed"] == 3


def test_a_source_that_cannot_be_read_never_fails_the_inventory_and_raises_nothing(world):
    world.cell_one.fail["list_detectors"] = client_error("AccessDeniedException")
    status, agents = world.get("/agents", w.SECURITY)
    assert status == 200 and len(agents) == 7
    alpha = next(agent for agent in agents if agent["id"] == w.REC_ALPHA)
    assert alpha["posture_sources"]["guardduty"] == "not_readable"
    codes = {reason["code"] for reason in alpha["risk"]["reasons"]}
    assert "THREAT_FINDING_HIGH" not in codes and {"CONTROL_FAILED_HIGH", "ROLE_EXTERNAL_ACCESS"} <= codes
    guardduty = sources(world.get(ALPHA_POSTURE, w.SECURITY)[1])["guardduty"]
    assert (guardduty["state"], guardduty["detail"], guardduty["counts"], guardduty["items"]) == (
        "not_readable",
        "AccessDeniedException",
        None,
        [],
    )
    assert guardduty["account_findings_not_attributed"] is None
    # A service whose client cannot be made at all is the same.
    world.clients.clients[(w.PLACE_ONE, "securityhub")] = denied()
    world.service.cache.clear()
    assert world.get("/agents", w.SECURITY)[0] == 200
    hub = sources(world.get(ALPHA_POSTURE, w.SECURITY)[1])["security_hub"]
    assert (hub["state"], hub["detail"]) == ("not_readable", "AccessDenied")
    assert not set(reasons(world, w.REC_ALPHA)) & {"THREAT_FINDING_HIGH", "CONTROL_FAILED_HIGH"}


def test_a_public_resource_policy_is_a_reason_in_every_cell_granted_or_not(monkeypatch):
    world = World(monkeypatch, granted=())
    detail = world.one.runtimes[0]["detail"]

    def facts(**changed: Any) -> tuple[bool, Any, Any]:
        """Whether the reason is raised, and what the posture view says of the policy and of the authorizer."""
        detail.update(changed)
        world.service.cache.clear()
        runtime = world.get(ALPHA_POSTURE, w.DEV1)[1]["runtime"]
        raised = "RESOURCE_POLICY_PUBLIC" in reasons(world, w.REC_ALPHA)
        return raised, runtime["resource_policy_public"], runtime["inbound_authorizer"]

    # The Runtime authorizes its callers with AWS IAM: the resource policy is what lets a caller in.
    assert facts(authorizerType="AWS_IAM") == (False, False, "AWS_IAM")
    assert facts(resourcePolicyPublic=True) == (True, True, "AWS_IAM")
    (reason,) = [r for r in world.get(f"/agents/{w.REC_ALPHA}", w.DEV1)[1]["risk"]["reasons"] if "POLICY" in r["code"]]
    assert reason == {
        "code": "RESOURCE_POLICY_PUBLIC",
        "severity": "high",
        "detail": "The Runtime authorizes its callers with AWS IAM, and its resource policy allows every "
        "principal without a condition.",
    }
    # Twin: its callers sign in with a JWT. The service requires "*" as the principal there and
    # checks the token first, so the same statement is said and is not a reason.
    assert facts(authorizerType="CUSTOM_JWT") == (False, True, "CUSTOM_JWT")
    # An authorizer that was not read is not known: the statement is said, and nothing is raised.
    del detail["authorizerType"]
    assert facts() == (False, True, None)
    # A policy that could not be read is not known, and raises nothing.
    assert facts(authorizerType="AWS_IAM", resourcePolicyPublic=None) == (False, None, "AWS_IAM")


def test_a_role_that_two_runtimes_share(monkeypatch):
    world = World(monkeypatch)
    # The Runtime with no tenant tag runs as the role of the agent of ws1.
    world.one.runtimes[1]["detail"]["roleArn"] = role_of(w.ALPHA_ARN)
    for agent_id in (w.REC_ALPHA, w.UNTAGGED_ID):
        body = world.get(f"/agents/{agent_id}/posture", w.SECURITY)[1]
        assert body["runtime"]["role_shared_with"] == 1
        assert [item["id"] for item in sources(body)["guardduty"]["items"]] == ["finding-about-alpha"]
        assert "THREAT_FINDING_HIGH" in reasons(world, agent_id)
    # A caller counts the Runtimes it reads: someone who holds both tenants of the account reads both.
    assert world.get(ALPHA_POSTURE, w.DEV_ONE)[1]["runtime"]["role_shared_with"] == 1
    # A caller who reads the agent and not the other Runtime is not told that it is there.
    assert world.get(ALPHA_POSTURE, w.DEV1)[1]["runtime"]["role_shared_with"] == 0


# --- how long what was read is kept -------------------------------------------------------------------------


def clocked(world: World) -> tuple[PortalService, list[float]]:
    clock = [1000.0]
    service = PortalService(world.settings, clients=world.clients, cache=TTLCache(clock=lambda: clock[0]), scope=FLEET)
    return service, clock


def test_the_snapshot_is_kept_for_five_minutes_and_a_decision_does_not_read_it_again(world):
    service, clock = clocked(world)
    service.inventory()
    asked = len(world.cell_one.calls)
    assert asked > 0 and service_module.POSTURE_TTL_SECONDS == 300
    # The inventory's own lifetime is over: it is loaded again, and the security services are not asked.
    clock[0] += world.settings.cache_ttl_seconds + 1
    service.inventory()
    assert len(world.cell_one.calls) == asked
    # A decision about an agent loads the inventory afresh. That reads nothing of them either.
    assert service._inventory_afresh() is not None
    assert len(world.cell_one.calls) == asked
    # Twin: after five minutes they are asked again.
    clock[0] += 300
    service.inventory()
    assert len(world.cell_one.calls) == 2 * asked


def test_a_runtime_that_appears_is_read_for_at_once(world):
    service, clock = clocked(world)
    service.inventory()
    asked = len(world.cell_one.calls)
    new = w.ALPHA_ARN.replace("alpha_agent-AAAAAAAAAA", "newer_agent-NNNNNNNNNN")
    world.one.runtimes.append(w._runtime(new, {"tenant-id": "ws1", "agent-id": "newer", "environment": "nonprod"}))
    world._hold(world.cell_one, new, severity=9.5)
    clock[0] += world.settings.cache_ttl_seconds + 1
    inventory = service.inventory()
    assert len(world.cell_one.calls) > asked  # never judged by a snapshot that did not ask about it
    newer = next(e for e in inventory.agents if e.runtime_arn == new)
    assert [r.code for r in newer.agent.risk.reasons][0] == "THREAT_FINDING_CRITICAL"


def test_a_snapshot_with_a_source_that_failed_is_kept_only_as_long_as_the_inventory(world):
    service, clock = clocked(world)
    world.cell_one.fail["list_detectors"] = client_error("ThrottlingException")
    alpha = service.agent(w.REC_ALPHA)
    assert alpha.agent.posture_sources["guardduty"] == "not_readable"
    world.cell_one.fail.clear()
    clock[0] += world.settings.cache_ttl_seconds + 1
    assert service.agent(w.REC_ALPHA).agent.posture_sources["guardduty"] == "enabled"


def test_what_was_read_for_a_role_is_kept_for_fifteen_minutes(world):
    service, clock = clocked(world)

    def reads_of_the_role() -> list[str]:
        """The requests of the data-access read: the role's policies and the tags of what they name."""
        return [op for op in world.cell_one.operations() if op in ("list_role_policies", "get_bucket_tagging")]

    service.agent_data_access(w.REC_ALPHA, "security")
    assert reads_of_the_role() == ["list_role_policies", "get_bucket_tagging"]
    # What the caller's role is shown is cut from one read: another role does not ask again.
    for role in ("developer", "approver", "security"):
        service.agent_data_access(w.REC_ALPHA, role)
    clock[0] += 899
    service.agent_data_access(w.REC_ALPHA, "security")
    assert len(reads_of_the_role()) == 2 and service_module.DATA_ACCESS_TTL_SECONDS == 900
    clock[0] += 2
    service.agent_data_access(w.REC_ALPHA, "security")
    assert len(reads_of_the_role()) == 4


# --- the posture sources of the fleet ---------------------------------------------------------------------


def test_the_posture_sources_of_each_account_the_caller_reads(world):
    status, body = world.get("/fleet/posture", w.SECURITY)
    assert status == 200 and body["read_scope"] == {"mode": "fleet", "tenants": []} and body["generated_at"]
    assert body["accounts"] == [
        {
            "account_alias": "place-one",
            "account_id": w.PLACE_ONE,
            "region": w.REGION,
            "granted": True,
            "sources": {
                "guardduty": "enabled",
                "security_hub": "enabled",
                "inspector": "not_applicable",
                "access_analyzer": "enabled",
                "config": "enabled",
            },
            "ai_protection": "not_enabled",
            "findings_attributed": 2,  # the agent of ws1 and the Runtime with no tenant tag
            "findings_not_attributed": 2,  # the two findings about an operator
        },
        {
            "account_alias": "place-two",
            "account_id": w.PLACE_TWO,
            "region": w.REGION,
            "granted": True,
            "sources": body["accounts"][0]["sources"],
            "ai_protection": "not_enabled",
            "findings_attributed": 3,
            "findings_not_attributed": 2,
        },
    ]
    # A caller who reads by tenant gets the accounts of its tenants' cells, counted as it reads.
    mine = world.get("/fleet/posture", w.DEV1)[1]
    assert mine["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    assert [(a["account_alias"], a["findings_attributed"], a["findings_not_attributed"]) for a in mine["accounts"]] == [
        ("place-one", 1, 2)
    ]
    theirs = world.get("/fleet/posture", w.DEV2)[1]
    assert [(a["account_alias"], a["findings_attributed"]) for a in theirs["accounts"]] == [("place-two", 2)]
    # A caller who is shown no account gets an empty answer, not a refusal.
    assert world.get("/fleet/posture", w.READER0) == (
        200,
        {"generated_at": world.get("/fleet/posture", w.READER0)[1]["generated_at"], "accounts": []}
        | {"read_scope": {"mode": "tenants", "tenants": []}},
    )


def test_guardduty_ai_protection_is_said_for_the_account(world):
    world.cell_two.ai_protection = True
    rows = {a["account_alias"]: a for a in world.get("/fleet/posture", w.SECURITY)[1]["accounts"]}
    assert (rows["place-one"]["ai_protection"], rows["place-two"]["ai_protection"]) == ("not_enabled", "enabled")
    assert sources(world.get(f"/agents/{w.REC_BETA}/posture", w.DEV2)[1])["guardduty"]["features"] == {
        "ai_protection": "enabled"
    }
    # A feature that is off raises no reason on any agent, and one that is on raises none either.
    for agent_id in (w.REC_ALPHA, w.REC_BETA):
        assert not [code for code in reasons(world, agent_id) if "PROTECTION" in code]


def test_services_that_are_off_are_said_as_off_and_raise_nothing(world):
    services = world.cell_one
    services.detector, services.security_hub, services.analyzers, services.recording = None, False, [], False
    body = world.get(ALPHA_POSTURE, w.SECURITY)[1]
    found = sources(body)
    assert body["readable"] is True
    assert {name: found[name]["state"] for name in STATES} == {
        "guardduty": "not_enabled",
        "security_hub": "not_enabled",
        "inspector": "not_applicable",
        "access_analyzer": "not_enabled",
        "config": "not_enabled",
    }
    for name in ("guardduty", "security_hub", "access_analyzer", "config"):
        assert found[name]["detail"].endswith(".") and found[name]["counts"] is None and found[name]["items"] == []
    assert not set(reasons(world, w.REC_ALPHA)) & risk.POSTURE_RULES
    row = world.get("/fleet/posture", w.DEV1)[1]["accounts"][0]
    assert (row["sources"]["guardduty"], row["ai_protection"], row["findings_attributed"]) == (
        "not_enabled",
        None,
        None,
    )


# --- accounts that several tenants share --------------------------------------------------------------------


@pytest.mark.parametrize("claims", [w.SECURITY, w.PLATFORM, w.SRE, w.FINOPS, w.AUDITOR, w.DEV_ONE])
def test_a_shared_account_and_the_state_of_its_guard(world, claims):
    status, body = world.get("/fleet/shared-accounts", claims)
    assert status == 200
    assert body == [
        {
            "account_id": w.PLACE_ONE,
            "account_alias": "place-one",
            "region": w.REGION,
            "tenants": ["hub9", "ws1"],
            "tenant_tag_guard": {
                "state": "verified",
                "checked_at": body[0]["tenant_tag_guard"]["checked_at"],
                "policy_name": "AgenticAI-SCP-14-TenantTagGuard",
                "attached_to": "account",
                "detail": None,
            },
        }
    ]


@pytest.mark.parametrize("claims", [w.DEV1, w.APPROVER1, w.READER1, w.DEV2, w.READER0])
def test_a_caller_who_holds_one_tenant_of_an_account_is_not_told_that_others_are_there(world, claims):
    assert world.get("/fleet/shared-accounts", claims) == (200, [])
    view = world.get(f"/agents/{w.REC_ALPHA}/containment", claims)
    if view[0] == 200:
        assert (view[1]["shared_account"], view[1]["tenant_tag_guard"]) == (False, None)
    # AWS Organizations was not asked for anything on this caller's behalf.
    assert world.organization.calls == []


def test_the_containment_view_says_that_the_tag_decides_and_how_the_guard_stands(world):
    for claims in (w.SECURITY, w.SRE, w.DEV_ONE):
        view = world.get(f"/agents/{w.REC_ALPHA}/containment", claims)[1]
        assert (view["shared_account"], view["tenant_tag_guard"]) == (True, "verified")
    # Twin: an agent in an account one tenant runs in.
    view = world.get(f"/agents/{w.REC_BETA}/containment", w.SECURITY)[1]
    assert (view["shared_account"], view["tenant_tag_guard"]) == (False, None)
    # It is reported only: what the view offers is the same with the guard gone.
    before = world.get(f"/agents/{w.REC_ALPHA}/containment", w.SECURITY)[1]
    world.organization.attached[w.PLACE_ONE] = [world.organization.full_access()]
    world.service.cache.clear()
    after = world.get(f"/agents/{w.REC_ALPHA}/containment", w.SECURITY)[1]
    assert after["tenant_tag_guard"] == "not_found"
    assert {k: v for k, v in after.items() if k != "tenant_tag_guard"} == {
        k: v for k, v in before.items() if k != "tenant_tag_guard"
    }


def test_the_evidence_document_says_the_same_of_a_shared_account_as_the_view(world):
    for claims, expected in (
        (w.SECURITY, (True, "verified")),
        (w.DEV_ONE, (True, "verified")),  # holds both tenants of the account
        (w.DEV1, (False, None)),  # holds one, and is not told that another is there
    ):
        section = world.get(f"/agents/{w.REC_ALPHA}/evidence", claims)[1]["containment"]
        assert (section["shared_account"], section["tenant_tag_guard"]) == expected
        view = world.get(f"/agents/{w.REC_ALPHA}/containment", claims)[1]
        assert (view["shared_account"], view["tenant_tag_guard"]) == expected
    # Twin: an agent in an account one tenant runs in, and a state that is not "verified".
    alone = world.get(f"/agents/{w.REC_BETA}/evidence", w.SECURITY)[1]["containment"]
    assert (alone["shared_account"], alone["tenant_tag_guard"]) == (False, None)
    world.organization.fail["list_parents"] = client_error("AccessDeniedException")
    world.organization.attached[w.PLACE_ONE] = [world.organization.full_access()]
    world.service.cache.clear()
    section = world.get(f"/agents/{w.REC_ALPHA}/evidence", w.SECURITY)[1]["containment"]
    assert (section["shared_account"], section["tenant_tag_guard"]) == (True, "unknown")


def test_a_guard_that_is_not_attached_and_one_that_cannot_be_checked(world):
    world.organization.attached[w.PLACE_ONE] = [world.organization.full_access()]
    (row,) = world.get("/fleet/shared-accounts", w.SECURITY)[1]
    guard = row["tenant_tag_guard"]
    assert (guard["state"], guard["policy_name"], guard["attached_to"]) == ("not_found", None, None)
    assert guard["detail"].startswith("0 of the guard's 7 statements were found in the 0 service control policies")
    # The portal's account may not read the organization: not checked, which is never "not found".
    world.service.cache.clear()
    world.organization.fail["list_policies_for_target"] = client_error("AccessDeniedException")
    (row,) = world.get("/fleet/shared-accounts", w.SECURITY)[1]
    assert row["tenant_tag_guard"]["state"] == "unknown"
    assert "a delegated administrator" in row["tenant_tag_guard"]["detail"]
    assert w.PLACE_ONE not in row["tenant_tag_guard"]["detail"]
    # No client for AWS Organizations at all: still an answer, and still "unknown".
    world.service.cache.clear()
    del world.clients.clients[("platform", "organizations")]
    (row,) = world.get("/fleet/shared-accounts", w.SECURITY)[1]
    assert (row["tenant_tag_guard"]["state"], row["tenant_tag_guard"]["detail"]) == (
        "unknown",
        "AWS Organizations could not be read (KeyError).",
    )


def test_the_state_of_the_guard_is_kept_for_fifteen_minutes_and_a_failure_for_one(world):
    service, clock = clocked(world)
    assert service.shared_accounts()[0].tenant_tag_guard.state == "verified"
    asked = len(world.organization.calls)
    assert asked > 0 and service_module.GUARD_TTL_SECONDS == 900
    clock[0] += 899
    service.shared_accounts()
    service.containment_view(w.REC_ALPHA, "someone", "security")
    assert len(world.organization.calls) == asked  # a second read inside the time asks nothing
    clock[0] += 2
    service.shared_accounts()
    assert len(world.organization.calls) == 2 * asked
    # An answer that it could not be checked is kept for a minute: long enough not to ask on every request.
    service, clock = clocked(world)
    world.organization.calls.clear()
    world.organization.fail["list_policies_for_target"] = client_error("TooManyRequestsException")
    assert service.shared_accounts()[0].tenant_tag_guard.state == "unknown"
    service.shared_accounts()
    assert len(world.organization.calls) == 1
    world.organization.fail.clear()
    clock[0] += service_module.GUARD_RETRY_SECONDS + 1
    assert service.shared_accounts()[0].tenant_tag_guard.state == "verified"


def test_no_account_is_shared_where_each_account_has_one_tenant(monkeypatch):
    world = World(monkeypatch, tenants=("ws1", "ws2"))
    assert world.get("/fleet/shared-accounts", w.SECURITY) == (200, [])
    view = world.get(f"/agents/{w.REC_ALPHA}/containment", w.SECURITY)[1]
    assert (view["shared_account"], view["tenant_tag_guard"]) == (False, None)
    assert world.organization.calls == []


# --- the evidence document ----------------------------------------------------------------------------------


def test_the_evidence_holds_both_sections_as_the_caller_is_shown_them(world):
    whole = world.get(f"/agents/{w.REC_ALPHA}/evidence", w.SECURITY)[1]
    section, data = whole["posture"], whole["data_access"]
    assert (section["readable"], section["details_shown"], section["detail"]) == (True, True, None)
    assert [item["id"] for item in sources(section)["guardduty"]["items"]] == ["finding-about-alpha"]
    assert [reason["code"] for reason in section["reasons"]] == [
        "THREAT_FINDING_HIGH",
        "ROLE_EXTERNAL_ACCESS",
        "CONTROL_FAILED_HIGH",
    ]
    # The document has no field for the role or for the image, whoever asks. A finding that a detail
    # role is shown can still name the role in its own title, as the service wrote it.
    assert set(section["runtime"]) == {"role_shared_with", "artifact", "network_mode", "resource_policy_public"}
    assert "role_arn" not in data["observed"] and role_of(w.ALPHA_ARN) not in json.dumps(whole)
    assert (data["readable"], data["details_shown"]) == (True, True)
    assert [store["resource"] for store in data["observed"]["stores"]] == ["arn:aws:s3:::alpha-data-bucket"]
    assert [f["code"] for f in data["findings"]] == ["DATA_CLASSIFICATION_EXCEEDED", "MEMORY_DECLARED_NOT_GRANTED"]
    assert data["limits"][:3] == list(data_reach.ALWAYS_LIMITS)
    assert not [note for note in whole["limitations"] if "posture" in note or "can reach" in note]
    # Twin: a developer's document has the states, counts, reasons, findings and limits, and no name.
    mine = world.get(f"/agents/{w.REC_ALPHA}/evidence", w.DEV1)[1]
    assert (mine["posture"]["details_shown"], mine["data_access"]["details_shown"]) == (False, False)
    assert all(source["items"] == [] for source in mine["posture"]["sources"])
    assert mine["posture"]["reasons"] == section["reasons"] and mine["data_access"]["findings"] == data["findings"]
    assert mine["data_access"]["observed"]["stores"] == [] and "alpha-data-bucket" not in json.dumps(mine)
    assert "alpha-runtime-role" not in json.dumps(mine)
    assert sources(mine["posture"])["guardduty"]["counts"] == sources(section)["guardduty"]["counts"]


def test_the_evidence_says_what_could_not_be_read(monkeypatch):
    world = World(monkeypatch, granted=())
    document = world.get(f"/agents/{w.REC_ALPHA}/evidence", w.SECURITY)[1]
    assert (document["posture"]["readable"], document["posture"]["detail"]) == (False, posture.NOT_GRANTED_DETAIL)
    assert (document["data_access"]["readable"], document["data_access"]["observed"]) == (False, None)
    assert document["limitations"][-2:] == [
        evidence_builder.POSTURE_NOT_READ.format(detail=posture.NOT_GRANTED_DETAIL),
        evidence_builder.DATA_ACCESS_NOT_READ.format(detail=service_module.DATA_ACCESS_NOT_GRANTED),
    ]
    assert document["data_access"]["limits"] == list(data_reach.ALWAYS_LIMITS)
    # One source that failed in a cell that granted the reads is named, with its error code.
    world = World(monkeypatch)
    world.cell_one.fail["list_analyzers"] = client_error("AccessDeniedException")
    world.cell_one.fail["list_role_policies"] = client_error("AccessDenied", "ListRolePolicies", 403)
    document = world.get(f"/agents/{w.REC_ALPHA}/evidence", w.SECURITY)[1]
    assert document["limitations"][-2:] == [
        "Security posture: IAM Access Analyzer says nothing about this agent (AccessDeniedException).",
        "What this agent's role can reach was not read: The policies of the role this agent's Runtime runs as "
        "could not be read (AccessDenied).",
    ]
    assert document["posture"]["readable"] is True and document["data_access"]["readable"] is False


# --- configuration ------------------------------------------------------------------------------------------


def settings_with(**cell: Any) -> Any:
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps([{**CELLS[0], **cell}, CELLS[1]])})


def test_a_cell_declares_the_two_grants_and_says_nothing_by_default():
    plain = load_settings(BASE_ENV).cells
    assert [(c.posture, c.data_access) for c in plain] == [(False, False), (False, False)]
    assert [(c.posture, c.data_access) for c in settings_with(posture=True).cells] == [(True, False), (False, False)]
    assert [(c.posture, c.data_access) for c in settings_with(dataAccess=True).cells][0] == (False, True)
    assert settings_with(posture=False, dataAccess=False).cells == plain
    for name in ("posture", "dataAccess"):
        for value in ("true", 1, "yes", [], {}):
            with pytest.raises(ConfigError, match=rf"PORTAL_CELLS\[0\]\.{name} must be true or false"):
                settings_with(**{name: value})
    # The action functions and the sweeper are given the same cells: the flags must not stop them.
    from portal_api.config import load_action_settings, load_sweeper_settings

    cells = json.dumps([{**CELLS[0], "posture": True, "dataAccess": True}, CELLS[1]])
    env = {**BASE_ENV, "PORTAL_CELLS": cells, "PORTAL_ACTION_ROLE": "containment"}
    assert load_action_settings(env).cells[0].posture is True
    assert load_sweeper_settings({**env, "PORTAL_ACTION_ROLE": "sweeper"}).cells[0].data_access is True


def test_the_classification_tag_is_configured_and_validated(monkeypatch):
    from portal_api import config

    assert load_settings(BASE_ENV).data_classification_tag == "data-classification"
    assert load_settings({**BASE_ENV, "PORTAL_DATA_CLASSIFICATION_TAG": "  "}).data_classification_tag == (
        "data-classification"
    )
    for accepted in ("sensitivity", "Data Classification", "org:data.class/v1"):
        assert (
            load_settings({**BASE_ENV, "PORTAL_DATA_CLASSIFICATION_TAG": accepted}).data_classification_tag == accepted
        )
    for refused in ("aws:classification", "AWS:Classification", "-leading", "tag;drop", "x" * 129, "bücket"):
        with pytest.raises(ConfigError, match="PORTAL_DATA_CLASSIFICATION_TAG must be a tag key"):
            load_settings({**BASE_ENV, "PORTAL_DATA_CLASSIFICATION_TAG": refused})
    assert "PORTAL_DATA_CLASSIFICATION_TAG" in config._CONFIG_KEYS
    monkeypatch.setenv("PORTAL_DATA_CLASSIFICATION_TAG", "sensitivity")
    assert config.get_settings().data_classification_tag == "sensitivity"


def test_the_configured_tag_is_the_one_that_is_read(monkeypatch):
    world = World(monkeypatch)
    world.settings = load_settings({**_env(world), "PORTAL_DATA_CLASSIFICATION_TAG": "owner"})
    service = PortalService(world.settings, clients=world.clients, cache=TTLCache(), scope=FLEET)
    answer = service.agent_data_access(w.REC_ALPHA, "security")
    # The bucket's "owner" tag holds a team's name, which is none of the four classifications.
    assert [store.classification for store in answer.observed.stores] == [None]
    assert [f.code for f in answer.findings] == ["DATA_STORE_UNCLASSIFIED", "MEMORY_DECLARED_NOT_GRANTED"]
    assert any("whose value is not one of public, internal, confidential, restricted" in s for s in answer.limits)


def _env(world: World) -> dict[str, str]:
    cells = [dict(w.CELLS[t]) for t in ("ws1", "hub9", "ws2")]
    return {
        **BASE_ENV,
        "PORTAL_CELLS": json.dumps(cells),
        "PORTAL_GROUP_ROLE_MAP": json.dumps(w.ROLE_MAP),
        "PORTAL_GROUP_TENANT_MAP": json.dumps(w.TENANT_MAP),
        "PORTAL_DISCOVERY_REGISTRY_ID": w.DISCOVERY,
    }


def test_the_grant_is_on_the_reader_role_so_one_cell_of_an_account_declares_it_for_all(monkeypatch):
    world = World(monkeypatch, granted=("hub9",))  # of the two cells of the shared account, one declares it
    assert world.get(ALPHA_POSTURE, w.SECURITY)[1]["readable"] is True
    assert world.get(ALPHA_DATA, w.SECURITY)[1]["readable"] is True
    # Twin: neither cell of the account declares it.
    world = World(monkeypatch, granted=("ws2",))
    assert world.get(ALPHA_POSTURE, w.SECURITY)[1]["detail"] == posture.NOT_GRANTED_DETAIL
    assert world.cell_one.calls == []


# --- what the reader's own calls say of a Runtime -----------------------------------------------------------


def runtime_client(response: dict[str, Any], policy: Any = None) -> FakeClient:
    def get_resource_policy(resourceArn: str) -> dict[str, Any]:  # noqa: N803
        if isinstance(policy, Exception):
            raise policy
        return {"policy": policy} if policy is not None else {}

    runtime_id = RUNTIME_ARN.rsplit("/", 1)[-1]
    return FakeClient(
        {
            "list_agent_runtimes": [
                {"agentRuntimes": [{"agentRuntimeArn": RUNTIME_ARN, "agentRuntimeId": runtime_id}]}
            ],
            "get_agent_runtime": {"createdAt": T0, "environmentVariables": {}, **response},
            "get_resource_policy": get_resource_policy,
            "list_tags_for_resource": {"tags": {}},
        }
    )


def detail_of(response: dict[str, Any], policy: Any = None) -> dict[str, Any]:
    (bundle,) = agentcore.list_runtimes(runtime_client(response, policy))
    return bundle["detail"]


def test_what_a_runtime_is_deployed_from_and_how_it_is_connected():
    image = "123456789012.dkr.ecr.eu-west-1.amazonaws.com/travel:v7"
    container = detail_of(
        {
            "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": image}},
            "networkConfiguration": {"networkMode": "VPC", "networkModeConfig": {"subnets": ["subnet-0123"]}},
        }
    )
    assert (container["artifactKind"], container["containerUri"], container["codeBucket"]) == ("container", image, None)
    assert container["networkMode"] == "VPC" and "subnet-0123" not in json.dumps(container, default=str)
    code = detail_of(
        {
            "agentRuntimeArtifact": {
                "codeConfiguration": {"code": {"s3": {"bucket": "assets-bucket", "prefix": "agent.zip"}}}
            },
            "networkConfiguration": {"networkMode": "PUBLIC"},
        }
    )
    assert (code["artifactKind"], code["containerUri"], code["codeBucket"], code["networkMode"]) == (
        "code",
        None,
        "assets-bucket",
        "PUBLIC",
    )
    neither = detail_of({})
    assert (neither["artifactKind"], neither["containerUri"], neither["codeBucket"], neither["networkMode"]) == (
        None,
        None,
        None,
        None,
    )
    cell = load_settings(BASE_ENV).cells[0]
    # Code whose location is not given: the kind is known and the bucket is not.
    unlocated = {"agentRuntimeArtifact": {"codeConfiguration": {"runtime": "PYTHON_3_13", "entryPoint": ["main.py"]}}}
    (bundle,) = agentcore.list_runtimes(runtime_client(unlocated))
    runtime = agent_mapper.runtime_from_bundle(bundle, cell)
    assert (runtime.artifact_kind, runtime.code_bucket, runtime.network_mode, runtime.inference_gateway) == (
        "code",
        None,
        None,
        False,
    )


def test_the_inference_gateway_is_a_fact_derived_from_a_name_and_no_value_leaves():
    with_gateway = detail_of(
        {"environmentVariables": {"AGENTCORE_INFERENCE_GATEWAY_URL": "https://inference.example.com"}}
    )
    assert with_gateway["inferenceGateway"] is True and "inference.example.com" not in json.dumps(
        with_gateway, default=str
    )
    assert detail_of({"environmentVariables": {"AGENTCORE_INFERENCE_GATEWAY_URL": " "}})["inferenceGateway"] is False
    assert detail_of({"environmentVariables": {"AGENTCORE_GUARDRAIL_ID": "abc"}})["inferenceGateway"] is False


ARN = RUNTIME_ARN


def statement(**fields: Any) -> dict[str, Any]:
    return {
        "Effect": "Allow",
        "Principal": "*",
        "Action": "bedrock-agentcore:InvokeAgentRuntime",
        "Resource": ARN,
    } | fields


def policy_of(*statements: dict[str, Any]) -> str:
    return json.dumps({"Version": "2012-10-17", "Statement": list(statements)})


@pytest.mark.parametrize(
    ("policy", "expected"),
    [
        (policy_of(statement()), True),
        (policy_of(statement(Principal={"AWS": "*"})), True),
        (policy_of(statement(Principal={"AWS": ["arn:aws:iam::123456789012:root", "*"]})), True),
        (policy_of(statement(Condition={})), True),  # an empty condition is no condition
        (policy_of(statement(Principal={"AWS": "arn:aws:iam::123456789012:root"}), statement()), True),
        # Twins: each differs from the first in one respect.
        (policy_of(statement(Effect="Deny")), False),
        (policy_of(statement(Condition={"StringEquals": {"aws:PrincipalOrgID": "o-example"}})), False),
        (policy_of(statement(Principal={"AWS": "arn:aws:iam::123456789012:root"})), False),
        (policy_of(statement(Principal={"AWS": ["arn:aws:iam::123456789012:role/a"]})), False),
        (policy_of(statement(Principal={"Service": "bedrock-agentcore.amazonaws.com"})), False),
        (containment_policy.with_containment(None, ARN), False),  # the portal's own statement is a Deny
        (policy_of(), False),
        (None, False),  # no resource policy: no statement allows anybody
        ("", False),
        ("{not json", None),
        ("[]", None),
    ],
)
def test_whether_a_resource_policy_allows_every_principal_without_a_condition(policy, expected):
    assert containment_policy.allows_any_principal(policy) is expected


def test_one_read_of_the_resource_policy_answers_both_questions():
    public = policy_of(statement())
    client = runtime_client({}, public)
    (bundle,) = agentcore.list_runtimes(client)
    assert (bundle["detail"]["contained"], bundle["detail"]["resourcePolicyPublic"]) == (False, True)
    assert [operation for operation, _ in client.calls].count("get_resource_policy") == 1
    contained = containment_policy.with_containment(public, ARN)
    assert agentcore.policy_facts(runtime_client({}, contained), ARN) == (True, True)
    assert agentcore.policy_facts(runtime_client({}, containment_policy.with_containment(None, ARN)), ARN) == (
        True,
        False,
    )
    assert agentcore.policy_facts(runtime_client({}, None), ARN) == (False, False)
    # A policy that cannot be read, or cannot be parsed, says nothing: neither fact is a guess.
    assert agentcore.policy_facts(runtime_client({}, denied("AccessDeniedException")), ARN) == (None, None)
    assert agentcore.policy_facts(runtime_client({}, "{not json"), ARN) == (None, None)
    missing = ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "x"}}, "GetResourcePolicy")
    assert agentcore.policy_facts(runtime_client({}, missing), ARN) == (False, False)


def test_the_scope_of_a_caller_decides_what_is_counted_beyond_the_agent(world):
    """Nothing here is a special case of the fleet: the same rule gives each caller its own count."""
    only_ws1, both = ReadScope(False, frozenset({"ws1"})), ReadScope(False, frozenset({"ws1", "hub9"}))
    counts = {}
    for name, scope in (("ws1", only_ws1), ("both", both), ("fleet", FLEET)):
        answer = world.service.for_scope(scope).agent_posture(w.REC_ALPHA, "developer")
        counts[name] = answer.sources[0].account_findings_not_attributed
    # The two findings about an operator, and for whoever reads it the finding about the other Runtime.
    assert counts == {"ws1": 2, "both": 3, "fleet": 3}
