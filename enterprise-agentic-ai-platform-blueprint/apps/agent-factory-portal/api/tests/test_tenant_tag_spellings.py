# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A resource whose tags hold the tenant key in more than one spelling names no tenant. Nothing touches the network.

AWS IAM reads a tag key without regard to case. With the statements of the
tenant-tag guard as an identity policy it was measured that, where a
request or a resource holds ``tenant-id`` and another spelling of it, IAM
reads the tenant from the other spelling. The portal read the key as it is
spelled. So one Runtime or Tool Gateway named two tenants: one for IAM and
one for the portal, which then showed it to the wrong tenant and let that
tenant's responders contain it.

The rule (``authorities.tenant_tag``): such a resource names no tenant, and
is treated exactly as one that carries no tag. Every place that takes a
tenant from a resource's tags is tested here, with the shapes that were
measured, and each refusal beside what is still answered:

1. The rule itself, and that the tenant is read from tags in one place.
2. Containment: only the platform role acts, and the refusal says why.
3. The read scope: who reads the agent and the Tool Gateway, and what they
   are shown as.
4. What else is told by the tags: the cell, the links, the posture bound.
5. The Tool Gateways of a Workstream, for a change proposal.
6. Who is shown the billed cost under a Runtime's tags.
"""

from __future__ import annotations

import dataclasses
import itertools
import json
import re
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.stub import Stubber

from portal_api import authorities, containment_policy, tenant_guard
from portal_api import service as service_module
from portal_api.actions import containment, engine
from portal_api.actions import containment_rules as rules
from portal_api.cost import snapshot as snap
from portal_api.cost import view as cost_view
from portal_api.mappers import agents as agent_mapper
from portal_api.mappers import graph as graph_mapper
from portal_api.read_scope import FLEET, ReadScope, agent_tenants, cost_tenants, gateway_tenants
from tests import read_scope_world as w
from tests import test_proposal_checks as checks
from tests import test_read_scope as scope_cases
from tests import test_review_wave5_cost as cost_cases
from tests.conftest import CELL_ACCOUNT, RUNTIME_ARN
from tests.test_containment import PAT, PAT2, SEC, SRE, SRE2, World, refusals_logged
from tests.test_review_wave2 import shared_account

API = Path(__file__).resolve().parents[1]
KEY = "tenant-id"
# What a responder who is refused is told: the rule as it was, and before it the cause where the tags are the cause.
PLAIN_REFUSAL = "an agent whose tenant cannot be determined can be acted on only by the platform role (CON-05-N)"
SEVERAL = "the Runtime's tags hold the tenant-id key in more than one spelling, so they name no tenant"
REFUSAL = f"{SEVERAL}; {PLAIN_REFUSAL}"

# The shapes that were measured, with the tenants of this file's fleets in the place of the two of the
# measurement: the key names one tenant and another spelling names another (in both placements), both
# name the same tenant, and two other spellings beside the key.
MEASURED: dict[str, dict[str, str]] = {
    "the key names ws9 and Tenant-Id names ws1": {"tenant-id": "ws9", "Tenant-Id": "ws1"},
    "the key names ws1 and Tenant-Id names ws9": {"tenant-id": "ws1", "Tenant-Id": "ws9"},
    "both spellings name ws1": {"tenant-id": "ws1", "Tenant-Id": "ws1"},
    "the key names ws9 and tenant-iD names ws1": {"tenant-id": "ws9", "tenant-iD": "ws1"},
    "the key names ws1 and TENANT-ID names ws9": {"tenant-id": "ws1", "TENANT-ID": "ws9"},
}
# Another spelling alone: the portal never read a tenant from it.
ANOTHER_SPELLING_ALONE: dict[str, dict[str, str]] = {
    "Tenant-Id alone": {"Tenant-Id": "ws1"},
    "TENANT-ID alone": {"TENANT-ID": "ws1"},
}


def other_spellings(key: str = KEY) -> list[str]:
    """Every other spelling of a key: each of its letters in either case, the key itself left out."""
    choices = [(char.lower(), char.upper()) if char.isalpha() else (char,) for char in key]
    return [spelling for spelling in map("".join, itertools.product(*choices)) if spelling != key]


# --- 1. the rule ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_tags_that_hold_the_key_in_two_spellings_name_no_tenant(name):
    tags = MEASURED[name]
    assert authorities.tenant_tag(tags) is None
    assert authorities.has_several_tenant_tag_spellings(tags)
    assert authorities.tenant_tag_spellings(tags) == tuple(sorted(tags))
    # Whatever else the resource carries, and in whatever order the service lists its tags.
    more = {"agent-id": "travel-agent", **dict(reversed(tags.items())), "environment": "nonprod"}
    assert authorities.tenant_tag(more) is None
    # Twin: the same resource with the key alone names the tenant under the key.
    alone = {key: value for key, value in more.items() if key.casefold() != KEY or key == KEY}
    assert authorities.tenant_tag(alone) == tags[KEY]
    assert not authorities.has_several_tenant_tag_spellings(alone)


@pytest.mark.parametrize("name", sorted(ANOTHER_SPELLING_ALONE))
def test_another_spelling_alone_names_no_tenant_as_before(name):
    tags = ANOTHER_SPELLING_ALONE[name]
    assert authorities.tenant_tag(tags) is None
    # It is one spelling, not several: nothing is said about spellings for it.
    assert not authorities.has_several_tenant_tag_spellings(tags)
    assert authorities.tenant_tag_spellings(tags) == tuple(tags)


def test_every_other_spelling_of_the_key_is_a_spelling_of_it():
    """All 255, as the measurement sent them: each beside the key, and each alone."""
    others = other_spellings()
    assert len(others) == 255 and len(set(others)) == 255 and KEY not in others
    for spelling in others:
        assert authorities.tenant_tag({KEY: "ws1", spelling: "ws1"}) is None, spelling
        assert authorities.tenant_tag({spelling: "ws1"}) is None, spelling
        assert authorities.has_several_tenant_tag_spellings({KEY: "ws1", spelling: "ws9"}), spelling
    # Twin: the key itself, alone.
    assert authorities.tenant_tag({KEY: "ws1"}) == "ws1"
    # Three spellings, and two of which neither is the key.
    assert authorities.tenant_tag({KEY: "ws1", "Tenant-Id": "ws1", "TENANT-ID": "ws1"}) is None
    assert authorities.tenant_tag({"Tenant-Id": "ws1", "TENANT-ID": "ws1"}) is None
    assert authorities.has_several_tenant_tag_spellings({"Tenant-Id": "ws1", "TENANT-ID": "ws1"})


@pytest.mark.parametrize(
    ("tags", "tenant"),
    [
        ({"tenant-id": "ws1"}, "ws1"),
        ({"tenant-id": "ws1", "agent-id": "travel-agent", "environment": "nonprod"}, "ws1"),
        # A key that only looks like the tag is another key: it is no spelling of it.
        ({"tenant-id": "ws1", "tenant-id-2": "ws9", "Tenant": "ws9"}, "ws1"),
        ({"tenant-id": "ws1", "Target-Id": "ws9", "tenant_id": "ws9", " tenant-id": "ws9"}, "ws1"),
        ({"tenant-id-2": "ws9", "Tenant": "ws9"}, None),
        ({}, None),
        ({"tenant-id": ""}, None),
        ({"tenant-id": None}, None),
        ({"tenant-id": 7}, None),
        ({"agent-id": "travel-agent"}, None),
    ],
)
def test_the_tenant_a_resources_tags_name(tags, tenant):
    assert authorities.tenant_tag(tags) == tenant
    assert not authorities.has_several_tenant_tag_spellings(tags)


@pytest.mark.parametrize("tags", [None, "tenant-id", ["tenant-id"], [("tenant-id", "ws1")], 7])
def test_what_is_not_a_set_of_tags_names_no_tenant(tags):
    assert authorities.tenant_tag(tags) is None
    assert authorities.tenant_tag_spellings(tags) == ()
    assert not authorities.has_several_tenant_tag_spellings(tags)


def test_the_tag_is_one_key_under_every_name_it_has():
    assert (
        authorities.TENANT_TAG
        == containment.TENANT_TAG
        == agent_mapper.TAG_TENANT
        == snap.TAG_TENANT
        == tenant_guard.TAG_KEY
        == KEY
    )
    # The rule compares without regard to case, so the key it compares with is written in lower case.
    assert KEY == KEY.casefold()


def test_no_module_takes_a_tenant_from_tags_by_the_key_itself():
    """One place reads the tenant of a resource from its tags. A second reader would not know the rule."""
    # A set of tags that is asked for the key: ``tags.get(KEY)``, ``runtime.tags[KEY]``, ``(tags or {}).get(KEY)``.
    by_the_key = re.compile(
        r"""tags\b[^#\n]{0,40}?(?:\.get\(|\[)\s*(?:[A-Za-z_.]*\b(?:TAG_TENANT|TENANT_TAG|TAG_KEY)\b|["']tenant-id["'])"""
    )
    found = {}
    for file in sorted((API / "portal_api").rglob("*.py")):
        lines = [line.strip() for line in file.read_text(encoding="utf-8").splitlines() if by_the_key.search(line)]
        if lines:
            found[str(file.relative_to(API / "portal_api"))] = lines
    assert found == {
        # The rule itself.
        "authorities.py": ["value = tags[TENANT_TAG]"],
        # The value billed cost is looked up by, which is not a tenant: who is shown that cost is
        # decided by ``tenant=authorities.tenant_tag(...)`` on the line after it.
        "service.py": ["tenant_tag=runtime.tags.get(agent_mapper.TAG_TENANT) or None,"],
    }
    # Twin: the pattern does find a read by the key, in each form the portal once wrote one in.
    for line in (
        'value = tags.get("tenant-id")',
        "tenant_id=tags.get(TAG_TENANT),",
        "tag = entry.runtime.tags.get(TAG_TENANT) if entry.runtime is not None else None",
        "return _place_tenants(place, gateway.tags.get(TAG_TENANT))",
        "return authorities.tenant_for(hosted, runtime.tags.get(agent_mapper.TAG_TENANT))",
        "value = tags[containment.TENANT_TAG]",
        "(bundle.get('tags') or {}).get( 'tenant-id')",
    ):
        assert by_the_key.search(line), line
    # And not what only names the key: the status of a cost allocation tag, a list of keys.
    for line in ("if statuses[snap.TAG_TENANT].status == snap.ACTIVE:", "tag_keys=(snap.TAG_AGENT, snap.TAG_TENANT),"):
        assert not by_the_key.search(line), line
    facts = (API / "portal_api" / "service.py").read_text(encoding="utf-8")
    assert "tenant=authorities.tenant_tag(runtime.tags)," in facts


# --- 2. containment ------------------------------------------------------------------------------------------


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_in_a_shared_account_a_runtime_with_two_spellings_is_contained_by_the_platform_role_only(
    world, monkeypatch, caplog, name
):
    """Whichever tenant a spelling names: its responders do not hold the Runtime, and neither do the other's."""
    people = shared_account(monkeypatch)  # the account hosts ws1 and ws9
    world.cell.tags[RUNTIME_ARN] = MEASURED[name]
    with caplog.at_level("WARNING"):
        for claims in (people["ws1"], people["ws9"], people["ws9-too"], SRE, SEC, SRE2):
            for action in ("contain", "release"):
                if action == "release" and claims in (SRE, SRE2):
                    continue  # the sre role releases nothing: that is another rule
                code, body = world.post(action, claims=claims)
                assert (code, body["detail"]) == (403, REFUSAL), (claims["sub"], action)
    # Nothing was written: not the policy, and not one event into the Runtime's history.
    assert RUNTIME_ARN not in world.cell.policies and world.dynamo.events() == []
    # Each refusal is in the function's log with the reason, as every refusal for the tenant is.
    logged = refusals_logged(caplog)
    assert len(logged) == 10 and all(SEVERAL in line and "CON-05-N" in line for line in logged)
    # The platform role holds every tenant: it contains the Runtime, under no tenant.
    code, body = world.post("contain", claims=PAT)
    assert code == 200 and containment_policy.is_contained(world.cell.policies[RUNTIME_ARN], RUNTIME_ARN)
    assert {event.get("tenant_id") for event in world.dynamo.events()} == {None}
    assert world.post("release", claims=PAT2)[0] == 200


@pytest.mark.parametrize(("tenant", "holder", "other"), [("ws1", "ws1", "ws9"), ("ws9", "ws9", "ws1")])
def test_twin_in_a_shared_account_a_runtime_with_the_key_alone_is_its_tenants(
    world, monkeypatch, tenant, holder, other
):
    people = shared_account(monkeypatch)
    world.cell.tags[RUNTIME_ARN] = {"tenant-id": tenant, "agent-id": "travel-agent"}
    code, body = world.post("contain", claims=people[other])
    assert code == 403 and "CON-04-N" in body["detail"] and SEVERAL not in body["detail"]
    assert world.post("contain", claims=people[holder])[0] == 200
    assert [event["tenant_id"] for event in world.dynamo.events()] == [tenant, tenant]


@pytest.mark.parametrize("name", sorted(ANOTHER_SPELLING_ALONE))
def test_in_a_shared_account_another_spelling_alone_names_no_tenant_as_before(world, monkeypatch, name):
    people = shared_account(monkeypatch)
    world.cell.tags[RUNTIME_ARN] = ANOTHER_SPELLING_ALONE[name]
    for claims in (people["ws1"], people["ws9"], SRE, SEC):
        code, body = world.post("contain", claims=claims)
        # The portal reads no tag at all for it, so it says what it says of a Runtime without one.
        assert (code, body["detail"]) == (403, PLAIN_REFUSAL)
    assert RUNTIME_ARN not in world.cell.policies
    assert world.post("contain", claims=PAT)[0] == 200


def test_a_second_spelling_on_a_contained_runtime_leaves_its_release_to_the_platform_role(world, monkeypatch):
    """A Runtime contained under ws1 gets the key in a second spelling: its tenant is no longer told."""
    people = shared_account(monkeypatch)
    world.cell.tags[RUNTIME_ARN] = {"tenant-id": "ws1"}
    assert world.post("contain", claims=SRE)[0] == 200
    world.cell.tags[RUNTIME_ARN] = {"tenant-id": "ws1", "Tenant-Id": "ws9"}
    for who in ("ws1", "ws9"):
        code, body = world.post("release", claims=people[who])
        assert (code, body["detail"]) == (403, REFUSAL)
    assert containment_policy.is_contained(world.cell.policies[RUNTIME_ARN], RUNTIME_ARN)
    # Twin: with the second spelling removed, the tenant it was contained under releases it.
    world.cell.tags[RUNTIME_ARN] = {"tenant-id": "ws1"}
    assert world.post("release", claims=people["ws1"])[0] == 200
    assert RUNTIME_ARN not in world.cell.policies


def test_in_an_account_of_one_tenant_the_tags_are_not_read_whatever_they_hold(world):
    """The account says whose the Runtime is. Two spellings change nothing there."""
    world.cell.tags[RUNTIME_ARN] = {"tenant-id": "ws9", "Tenant-Id": "ws1"}
    assert world.post("contain", claims=SRE)[0] == 200
    assert "list_tags_for_resource" not in world.cell.calls
    assert [event["tenant_id"] for event in world.dynamo.events()] == ["ws1", "ws1"]


def test_the_refusal_names_the_cause_only_where_the_tags_are_the_cause():
    def refusal(**more: Any) -> rules.ContainmentDecision | None:
        caller = {"action": "contain", "role": "security", "principal_id": "p-1", "held_tenants": ("ws1", "ws9")}
        return rules.access_refusal(**{**caller, "holds_all_tenants": False, "agent_tenant": None, **more})

    assert rules.SEVERAL_SPELLINGS == SEVERAL
    said = refusal(no_tenant_because=SEVERAL)
    assert said is not None and not said.allowed and said.reason == REFUSAL
    # The rule it is filed under is the one of a tenant that cannot be determined.
    assert engine.rule_of(said.reason) == engine.rule_of(PLAIN_REFUSAL) == "CON-05-N"
    # Without a cause it is the sentence it was.
    assert refusal().reason == PLAIN_REFUSAL == refusal(no_tenant_because=None).reason
    # A cause changes no decision: the platform role is not refused, and a tenant that is known decides as before.
    platform = {"role": "platform", "holds_all_tenants": True, "held_tenants": ()}
    assert refusal(**platform, no_tenant_because=SEVERAL) is None
    known = refusal(agent_tenant="ws1", no_tenant_because=SEVERAL)
    assert known is None
    other = refusal(agent_tenant="ws2", no_tenant_because=SEVERAL)
    assert other is not None and "CON-04-N" in other.reason and SEVERAL not in other.reason
    # The role is still refused first, and says nothing of the tags.
    role = refusal(role="developer", no_tenant_because=SEVERAL)
    assert role is not None and "CON-01-N" in role.reason and SEVERAL not in role.reason
    # Whoever can be told the cause is shown the Runtime anyway: every role that may contain or release reads the fleet.
    assert rules.CONTAIN_ROLES | rules.RELEASE_ROLES <= authorities.FLEET_READ_ROLES


def test_the_tags_are_read_with_one_request_that_matches_the_service_model():
    client = boto3.client(
        "bedrock-agentcore-control", region_name="eu-west-1", aws_access_key_id="test", aws_secret_access_key="test"
    )
    listed = [
        ({"tenant-id": "ws9", "Tenant-Id": "ws1"}, None),
        ({"tenant-id": "ws1", "Tenant-Id": "ws1"}, None),
        ({"Tenant-Id": "ws1"}, None),
        ({"tenant-id": "ws1", "agent-id": "x"}, "ws1"),
    ]
    with Stubber(client) as stub:
        for tags, _ in listed:
            stub.add_response("list_tags_for_resource", {"tags": tags}, {"resourceArn": RUNTIME_ARN})
            stub.add_response("list_tags_for_resource", {"tags": tags}, {"resourceArn": RUNTIME_ARN})
        for tags, tenant in listed:
            assert containment.get_tenant_tag(client, RUNTIME_ARN) == tenant, tags
            assert containment.get_tags(client, RUNTIME_ARN) == tags
        stub.assert_no_pending_responses()


def test_the_documents_quote_the_sentences_as_they_are_sent():
    """The contract a client is written against, and the README, hold the two refusals and the cost sentence."""

    def document(name: str) -> str:
        return " ".join((API / name).read_text(encoding="utf-8").split())

    contract, readme = document("CONTAINMENT_CONTRACT.md"), document("README.md")
    assert f'`"{REFUSAL}"`' in contract and f'`"{PLAIN_REFUSAL}"`' in contract
    assert f'"{REFUSAL}"' in readme
    # The part of the cost sentence that tells it from the one of a Runtime without the tag.
    distinct = "The tags of the Runtime hold the tenant-id key in more than one spelling, so they name no tenant,"
    assert distinct in cost_view.SEVERAL_SPELLINGS_DETAIL and distinct not in cost_view.NOT_ATTRIBUTABLE_DETAIL
    assert distinct in readme
    # Each document says the rule where it says whose a resource is.
    for name in ("README.md", "CONTAINMENT_CONTRACT.md", "PROPOSALS_CONTRACT.md", "IAM_ACTIONS.md"):
        assert "in more than one spelling" in document(name), name


# --- 3. the read scope ---------------------------------------------------------------------------------------


def only(*tenants: str) -> ReadScope:
    return ReadScope(all_tenants=False, tenants=frozenset(tenants))


def with_tags(entry: Any, tags: dict[str, str]) -> Any:
    """The same inventory entry with other tags on its Runtime."""
    return dataclasses.replace(entry, runtime=dataclasses.replace(entry.runtime, tags=dict(tags)))


def hub(tags: dict[str, str]) -> dict[str, str]:
    """A measured shape with the tenants of the read scope fleet: its shared place hosts ws1 and hub9."""
    return {key: "hub9" if value == "ws9" else value for key, value in tags.items()}


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_in_a_shared_place_an_agent_with_two_spellings_belongs_to_every_tenant_there(name):
    tags = hub(MEASURED[name])
    untagged = scope_cases.agent(w.UNTAGGED_ARN)
    entry = with_tags(scope_cases.agent(w.ALPHA_ARN, tag="ws1"), tags)
    # Exactly as a Runtime without the tag: every tenant of the place, so no one of them alone reads it.
    assert agent_tenants(entry, scope_cases.CELLS) == frozenset({"ws1", "hub9"})
    assert agent_tenants(entry, scope_cases.CELLS) == agent_tenants(untagged, scope_cases.CELLS)
    for alone in (only("ws1"), only("hub9"), only("ws2"), only("ws1", "ws2")):
        assert not alone.holds_all(agent_tenants(entry, scope_cases.CELLS)), alone
    assert only("ws1", "hub9").holds_all(agent_tenants(entry, scope_cases.CELLS))
    assert FLEET.holds_all(agent_tenants(entry, scope_cases.CELLS))
    # A registration's claim is added to them, as for any Runtime: it takes nothing away.
    claimed = with_tags(scope_cases.agent(w.ALPHA_ARN, claimed="ws1", tag="ws1"), tags)
    assert agent_tenants(claimed, scope_cases.CELLS) == frozenset({"ws1", "hub9"})
    # Twin: with the key alone the Runtime is the tenant's it names.
    for tenant in ("ws1", "hub9"):
        single = scope_cases.agent(w.ALPHA_ARN, tag=tenant)
        assert agent_tenants(single, scope_cases.CELLS) == frozenset({tenant})


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_in_a_shared_place_a_gateway_with_two_spellings_belongs_to_every_tenant_there(name):
    tags = hub(MEASURED[name])
    entry = dataclasses.replace(scope_cases.gateway_entry(w.HUB_ARN, "hub9"), tags=tags)
    assert gateway_tenants(entry, scope_cases.CELLS) == frozenset({"ws1", "hub9"})
    assert gateway_tenants(entry, scope_cases.CELLS) == gateway_tenants(
        scope_cases.gateway_entry(w.HUB_ARN, None), scope_cases.CELLS
    )
    # Twin: the key alone.
    assert gateway_tenants(scope_cases.gateway_entry(w.HUB_ARN, "hub9"), scope_cases.CELLS) == frozenset({"hub9"})
    assert gateway_tenants(scope_cases.gateway_entry(w.G1_ARN, "ws1"), scope_cases.CELLS) == frozenset({"ws1"})


def test_in_a_place_of_one_tenant_two_spellings_change_nothing():
    tags = {"tenant-id": "ws1", "Tenant-Id": "hub9"}
    agent = with_tags(scope_cases.agent(w.BETA_ARN, tag="ws2"), tags)
    assert agent_tenants(agent, scope_cases.CELLS) == frozenset({"ws2"})
    gateway = dataclasses.replace(scope_cases.gateway_entry(w.G2_ARN, "ws2"), tags=tags)
    assert gateway_tenants(gateway, scope_cases.CELLS) == frozenset({"ws2"})


TWO_ARN = w._arn(w.PLACE_ONE, "runtime", "twospell_agent-TTTTTTTTTT")
TWO_ID = TWO_ARN.rsplit("/", 1)[-1]
TWO_GATEWAY_ARN = w._arn(w.PLACE_ONE, "gateway", "twospell-tools-tttttttttt")
TWO_GATEWAY_ID = TWO_GATEWAY_ARN.rsplit("/", 1)[-1]
TWO_ENGINE_ARN = w._arn(w.PLACE_ONE, "policy-engine", "twospell_engine-tttttttttt")
# A second Runtime of ws1's Workstream, as its pipeline tags one: every tag of the cell.
WORKSTREAM = {"agent-id": "alpha-agent", "environment": "nonprod", "cost-centre": "cc-ws1"}


def fleet(monkeypatch: pytest.MonkeyPatch, runtime_tags: dict[str, str], gateway_tags: dict[str, str]) -> w.World:
    """The fleet of three tenants with one more Runtime and one more Tool Gateway in the place ws1 and hub9 share.

    One more caller as well: a developer who holds hub9 alone, as ``DEV1`` holds ws1 alone.
    """
    monkeypatch.setitem(w.ROLE_MAP, "devs-hub", "developer")
    world = w.World(monkeypatch, billed=False, proposals=False, tenant_map={**w.TENANT_MAP, "devs-hub": ["hub9"]})
    world.one.runtimes.append(w._runtime(TWO_ARN, runtime_tags))
    bundle = w.gateway(TWO_GATEWAY_ARN, "ws1", TWO_ENGINE_ARN, "The gateway under test", ("tool-echo",))
    bundle["tags"] = gateway_tags
    world.one.gateways.append(bundle)
    world.one.policies[TWO_ENGINE_ARN.rsplit("/", 1)[-1]] = [w.policy("p-two", w.WS1_POLICY)]
    return world


def listed(world: w.World, path: str, claims: dict[str, str]) -> set[str]:
    status, body = world.get(path, claims)
    assert status == 200, body
    return {item["id"] for item in body}


# The callers of the fleet: who holds one tenant of the shared place, who holds both, who reads the fleet.
DEV_HUB = w.caller("devs-hub")
ONE_TENANT_OF_THE_PLACE = {"ws1": (w.DEV1, w.APPROVER1, w.READER1), "hub9": (DEV_HUB,)}
EVERY_TENANT_OF_THE_PLACE = (w.DEV_ONE,)
FLEET_READERS = (w.PLATFORM, w.SECURITY, w.SRE, w.FINOPS, w.AUDITOR)
NOT_EVERY_TENANT = (*ONE_TENANT_OF_THE_PLACE["ws1"], *ONE_TENANT_OF_THE_PLACE["hub9"], w.DEV2, w.READER0)
AGENT_READS = ("", "/runtime", "/containment", "/evidence", "/posture", "/data-access", "/mcp-grants", "/tool-access")
GATEWAY_READS = ("", "/policies", "/policy-enforcement", "/grants", "/promotion-check")


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_runtime_with_two_spellings_is_not_read_by_who_holds_one_tenant_of_its_place(monkeypatch, name):
    """Neither by the tenant the key names nor by the one the other spelling names: as an untagged Runtime."""
    world = fleet(monkeypatch, {**WORKSTREAM, **hub(MEASURED[name])}, {"tenant-id": "ws1"})
    for claims in NOT_EVERY_TENANT:
        assert not {TWO_ID, w.UNTAGGED_ID} & listed(world, "/agents", claims), claims["sub"]
        # Answered as an id that does not exist, exactly as the untagged Runtime is, on every read of it.
        for route in AGENT_READS:
            answer = world.get(f"/agents/{TWO_ID}{route}", claims)
            assert answer == (404, {"detail": "Agent not found"}), (claims["sub"], route)
            assert answer == world.get(f"/agents/{w.UNTAGGED_ID}{route}", claims), (claims["sub"], route)
            assert answer == world.get(f"/agents/{w.UNKNOWN_AGENT}{route}", claims), (claims["sub"], route)
        # It is not announced either: nothing in the summary says that an agent is left out.
        status, summary = world.get("/fleet/summary", claims)
        assert status == 200 and not [warning for warning in summary["warnings"] if "not listed" in warning]
        # Nor is it among the caller's own agents, or anywhere in the governance graph.
        assert TWO_ID not in {row["agent_id"] for row in world.get("/me/agents", claims)[1]["agents"]}
        assert TWO_ID not in world.call("/governance-graph", claims)[1]


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_runtime_with_two_spellings_is_shown_under_no_tenant_to_who_reads_every_tenant_of_its_place(
    monkeypatch, name
):
    world = fleet(monkeypatch, {**WORKSTREAM, **hub(MEASURED[name])}, {"tenant-id": "ws1"})
    for claims in (*EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        assert {TWO_ID, w.UNTAGGED_ID} <= listed(world, "/agents", claims), claims["sub"]
        status, agent = world.get(f"/agents/{TWO_ID}", claims)
        # Never attributed to one tenant: neither to the one the key names, nor to the one the other spelling names.
        assert (status, agent["tenant_id"]) == (200, None), claims["sub"]
        assert world.get(f"/agents/{w.UNTAGGED_ID}", claims)[1]["tenant_id"] is None
        # Nor in the governance graph, where the node of an agent carries its tenant.
        status, graph = world.get("/governance-graph", claims)
        node = next(node for node in graph["nodes"] if node["id"] == f"agent:{TWO_ID}")
        assert status == 200 and node["metadata"]["tenant_id"] is None
        # Its containment view says that the account is shared, as for every Runtime there.
        status, view = world.get(f"/agents/{TWO_ID}/containment", claims)
        assert status == 200 and view["shared_account"] is True


@pytest.mark.parametrize("tenant", ["ws1", "hub9"])
def test_twin_a_runtime_with_the_key_alone_is_read_by_the_tenant_it_names(monkeypatch, tenant):
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": tenant}, {"tenant-id": "ws1"})
    other = "hub9" if tenant == "ws1" else "ws1"
    for claims in (*ONE_TENANT_OF_THE_PLACE[tenant], *EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        status, agent = world.get(f"/agents/{TWO_ID}", claims)
        assert (status, agent["tenant_id"]) == (200, tenant), claims["sub"]
        assert TWO_ID in listed(world, "/agents", claims)
    for claims in (*ONE_TENANT_OF_THE_PLACE[other], w.DEV2, w.READER0):
        assert world.get(f"/agents/{TWO_ID}", claims) == (404, {"detail": "Agent not found"}), claims["sub"]
        assert TWO_ID not in listed(world, "/agents", claims)


@pytest.mark.parametrize("name", sorted(ANOTHER_SPELLING_ALONE))
def test_a_runtime_with_another_spelling_alone_is_read_as_an_untagged_one_as_before(monkeypatch, name):
    world = fleet(monkeypatch, {**WORKSTREAM, **ANOTHER_SPELLING_ALONE[name]}, {"tenant-id": "ws1"})
    for claims in (*EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        status, agent = world.get(f"/agents/{TWO_ID}", claims)
        assert (status, agent["tenant_id"]) == (200, None)
    for claims in NOT_EVERY_TENANT:
        assert world.get(f"/agents/{TWO_ID}", claims) == (404, {"detail": "Agent not found"})


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_registration_does_not_bring_a_runtime_with_two_spellings_into_its_tenants_view(monkeypatch, name):
    """The Runtime of the registered agent of ws1: the registration claims ws1, and its tags name no tenant."""
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, {"tenant-id": "ws1"})
    alpha = next(bundle for bundle in world.one.runtimes if bundle["summary"]["agentRuntimeArn"] == w.ALPHA_ARN)
    alpha["tags"] = {**alpha["tags"], **hub(MEASURED[name])}
    for claims in (*ONE_TENANT_OF_THE_PLACE["ws1"], *ONE_TENANT_OF_THE_PLACE["hub9"], w.DEV2):
        assert w.REC_ALPHA not in listed(world, "/agents", claims), claims["sub"]
        assert world.get(f"/agents/{w.REC_ALPHA}", claims) == (404, {"detail": "Agent not found"}), claims["sub"]
        assert world.get(f"/agents/{w.REC_ALPHA}/containment", claims) == (404, {"detail": "Agent not found"})
    # The record itself is still its tenant's: it holds only what its tenant wrote.
    assert world.get(f"/registrations/{w.REC_ALPHA}", w.DEV1)[0] == 200
    assert world.get(f"/registrations/{w.REC_ALPHA}", DEV_HUB)[0] == 404
    # Whoever holds every tenant of the place, and the fleet readers, read the agent with its registration.
    for claims in (*EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        status, agent = world.get(f"/agents/{w.REC_ALPHA}", claims)
        assert (status, agent["registration"], agent["inventory_state"]) == (
            200,
            "registered",
            "registered_and_detected",
        )
    # Twin: with the key alone on the Runtime, the tenant of the registration reads its agent.
    alpha["tags"] = {key: value for key, value in alpha["tags"].items() if key.casefold() != KEY} | {KEY: "ws1"}
    world.service.cache.clear()
    for claims in ONE_TENANT_OF_THE_PLACE["ws1"]:
        assert world.get(f"/agents/{w.REC_ALPHA}", claims)[0] == 200, claims["sub"]
    assert world.get(f"/agents/{w.REC_ALPHA}", DEV_HUB) == (404, {"detail": "Agent not found"})


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_gateway_with_two_spellings_is_not_read_by_who_holds_one_tenant_of_its_place(monkeypatch, name):
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, {"agent-id": "ws1-tools", **hub(MEASURED[name])})
    for claims in NOT_EVERY_TENANT:
        assert TWO_GATEWAY_ID not in listed(world, "/mcp-servers", claims), claims["sub"]
        for route in GATEWAY_READS:
            answer = world.get(f"/mcp-servers/{TWO_GATEWAY_ID}{route}", claims)
            assert answer[0] == 404, (claims["sub"], route)
            assert answer == world.get(f"/mcp-servers/{w.UNKNOWN_GATEWAY}{route}", claims), (claims["sub"], route)
        # Nothing of it is in what the governance graph gives such a caller.
        status, body, _ = world.call("/governance-graph", claims)
        assert status == 200 and TWO_GATEWAY_ID not in body and "The gateway under test" not in body


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_gateway_with_two_spellings_is_shown_under_no_tenant_to_who_reads_every_tenant_of_its_place(
    monkeypatch, name
):
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, {"agent-id": "ws1-tools", **hub(MEASURED[name])})
    for claims in (*EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        assert TWO_GATEWAY_ID in listed(world, "/mcp-servers", claims), claims["sub"]
        status, server = world.get(f"/mcp-servers/{TWO_GATEWAY_ID}", claims)
        assert (status, server["tenant_id"], server["reference"]) == (200, None, False), claims["sub"]
        assert server["description"] == "The gateway under test"
        # Its policies are read for those callers, as those of any gateway they hold.
        status, policies = world.get(f"/mcp-servers/{TWO_GATEWAY_ID}/policies", claims)
        assert status == 200 and [row["policy_id"] for row in policies["policies"]] == ["p-two"]
        status, graph = world.get("/governance-graph", claims)
        node = next(node for node in graph["nodes"] if node["id"] == f"mcp:{TWO_GATEWAY_ID}")
        assert status == 200 and node["metadata"]["tenant_id"] is None


@pytest.mark.parametrize("tenant", ["ws1", "hub9"])
def test_twin_a_gateway_with_the_key_alone_is_read_by_the_tenant_it_names(monkeypatch, tenant):
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, {"agent-id": "ws1-tools", "tenant-id": tenant})
    other = "hub9" if tenant == "ws1" else "ws1"
    for claims in (*ONE_TENANT_OF_THE_PLACE[tenant], *EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        status, server = world.get(f"/mcp-servers/{TWO_GATEWAY_ID}", claims)
        assert (status, server["tenant_id"], server["reference"]) == (200, tenant, False), claims["sub"]
    for claims in (*ONE_TENANT_OF_THE_PLACE[other], w.DEV2, w.READER0):
        assert world.get(f"/mcp-servers/{TWO_GATEWAY_ID}", claims)[0] == 404, claims["sub"]


@pytest.mark.parametrize("name", sorted(ANOTHER_SPELLING_ALONE))
def test_a_gateway_with_another_spelling_alone_is_read_as_an_untagged_one_as_before(monkeypatch, name):
    tags = {"agent-id": "ws1-tools", **ANOTHER_SPELLING_ALONE[name]}
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, tags)
    for claims in (*EVERY_TENANT_OF_THE_PLACE, *FLEET_READERS):
        status, server = world.get(f"/mcp-servers/{TWO_GATEWAY_ID}", claims)
        assert (status, server["tenant_id"], server["reference"]) == (200, None, False)
    for claims in NOT_EVERY_TENANT:
        assert world.get(f"/mcp-servers/{TWO_GATEWAY_ID}", claims)[0] == 404


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_gateway_with_two_spellings_that_an_agent_links_to_is_a_reference_for_one_tenant_of_its_place(
    monkeypatch, name
):
    """The gateway of hub9 that a registration of ws1 links to: whatever its tags hold, ws1 is shown a reference."""
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, {"tenant-id": "ws1"})
    hub_gateway = next(bundle for bundle in world.one.gateways if bundle["gateway"]["gatewayArn"] == w.HUB_ARN)
    hub_gateway["tags"] = {**hub_gateway["tags"], **hub(MEASURED[name])}
    for claims in ONE_TENANT_OF_THE_PLACE["ws1"]:
        status, server = world.get(f"/mcp-servers/{w.HUB_ID}", claims)
        assert (status, server["reference"], server["tenant_id"]) == (200, True, None), claims["sub"]
        # Nothing of the gateway beyond what a reference shows: not its description, its address or its policy engine.
        assert (server["description"], server["endpoint_url"], server["cedar_policy_engine_arn"]) == (None, None, None)
        assert [tool["name"] for tool in server["available_tools"]] == ["tool-echo"]
        # Its policies are not read for such a caller, as those of any reference.
        status, policies = world.get(f"/mcp-servers/{w.HUB_ID}/policies", claims)
        assert status == 200 and policies["policies"] == []
    # The tenant it was tagged for holds one tenant of the place as well: no link of its own, so it is not shown.
    assert world.get(f"/mcp-servers/{w.HUB_ID}", DEV_HUB)[0] == 404
    # Twin: whoever holds every tenant of the place reads it whole, under no tenant.
    status, server = world.get(f"/mcp-servers/{w.HUB_ID}", w.DEV_ONE)
    assert (status, server["reference"], server["tenant_id"]) == (200, False, None)
    assert server["description"] == "Hub gateway description"


# --- 4. what else the tags tell ------------------------------------------------------------------------------


def discovered(world: w.World, agent_id: str = TWO_ID) -> Any:
    return next(entry for entry in world.service.for_scope(FLEET).inventory().agents if entry.agent.id == agent_id)


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_tags_with_two_spellings_name_no_cell(monkeypatch, name):
    """The cell of a Runtime is told by its tenant, agent and environment tags: without a tenant there is none."""
    world = fleet(monkeypatch, {**WORKSTREAM, **hub(MEASURED[name])}, {"tenant-id": "ws1"})
    entry = discovered(world)
    assert entry.cell is None
    # The reader that read it is still known: what is read of it is read through that reader.
    assert entry.access_cell is not None and entry.access_cell.account_id == w.PLACE_ONE
    untagged = discovered(world, w.UNTAGGED_ID)
    assert (untagged.cell, untagged.access_cell) == (None, entry.access_cell)
    # So "my agents" shows no pipeline for it, as for any agent no cell names.
    status, mine = world.get("/me/agents", w.DEV_ONE)
    rows = {row["agent_id"]: row for row in mine["agents"]}
    assert status == 200 and rows[TWO_ID]["pipeline"]["state"] == "no_cell" and rows[TWO_ID]["tenant_id"] is None


def test_twin_tags_with_the_key_alone_name_the_cell_of_their_workstream(monkeypatch):
    world = fleet(monkeypatch, {**WORKSTREAM, "tenant-id": "ws1"}, {"tenant-id": "ws1"})
    cell = discovered(world).cell
    assert cell is not None and (cell.tenant_id, cell.agent_id, cell.environment) == ("ws1", "alpha-agent", "nonprod")
    # Another spelling alone named none before, and names none.
    other = fleet(monkeypatch, {**WORKSTREAM, "Tenant-Id": "ws1"}, {"tenant-id": "ws1"})
    assert discovered(other).cell is None


def linked_by_tags(runtime_tags: dict[str, str], gateway_tags: dict[str, str]) -> list[str]:
    cell = scope_cases.CELLS[0]
    runtime = dataclasses.replace(scope_cases.runtime(w.ALPHA_ARN, None), tags=runtime_tags, cell=cell)
    entry = agent_mapper.discovered_agent(runtime, cell)
    gateway = dataclasses.replace(scope_cases.gateway_entry(w.G1_ARN, None), tags=gateway_tags, url=None)
    return [link.gateway_id for link in graph_mapper.derive_links(entry, [gateway]) if link.source == "tags"]


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_a_runtime_and_a_gateway_are_not_linked_by_tags_that_name_no_tenant(name):
    identity = {"agent-id": "alpha-agent", "environment": "nonprod"}
    single = {**identity, "tenant-id": "ws1"}
    several = {**identity, **hub(MEASURED[name])}
    assert linked_by_tags(several, single) == []
    assert linked_by_tags(single, several) == []
    assert linked_by_tags(several, several) == []
    # Twin: the same two with the key alone are linked.
    assert linked_by_tags(single, single) == [w.G1_ID]
    # Another spelling alone linked nothing before, and links nothing.
    assert linked_by_tags({**identity, "Tenant-Id": "ws1"}, single) == []


@pytest.mark.parametrize("name", sorted(MEASURED))
def test_the_posture_reads_are_told_no_tenant_for_a_runtime_with_two_spellings(monkeypatch, name):
    """The bound on images is kept by tenant: such a Runtime is among those whose tenant nothing says."""
    told: list[Any] = []
    read = service_module.posture_reader.read

    def spy(clients: Any, account_id: str, runtimes: Any, now: Any, tenant_of: Any = None) -> Any:
        told.append({runtime.arn: tenant_of(runtime) for runtime in runtimes})
        return read(clients, account_id, runtimes, now, tenant_of)

    monkeypatch.setattr(service_module.posture_reader, "read", spy)
    world = fleet(monkeypatch, {**WORKSTREAM, **hub(MEASURED[name])}, {"tenant-id": "ws1"})
    world.service.for_scope(FLEET).inventory()
    shared = next(tenants for tenants in told if TWO_ARN in tenants)
    assert shared[TWO_ARN] is None and shared[w.UNTAGGED_ARN] is None
    # Twin: the Runtime of ws1 beside it, with the key alone.
    assert shared[w.ALPHA_ARN] == "ws1"


# --- 5. the Tool Gateways of a Workstream --------------------------------------------------------------------


TRAVEL, OTHER = ("ws1", "travel-agent"), ("ws9", "other-agent")  # two Workstreams with a cell in one account


@pytest.mark.parametrize(
    ("tags", "workstream", "counts"),
    [
        # The key names the Workstream's tenant, and another spelling names the tenant that shares the account.
        ({"tenant-id": "ws1", "Tenant-Id": "ws9", "agent-id": "travel-agent"}, TRAVEL, False),
        ({"tenant-id": "ws1", "Tenant-Id": "ws1", "agent-id": "travel-agent"}, TRAVEL, False),
        ({"tenant-id": "ws1", "tenant-iD": "ws9", "agent-id": "travel-agent", "environment": "nonprod"}, TRAVEL, False),
        # The same for the Workstream of the other tenant: the key names it, another spelling names ws1.
        ({"tenant-id": "ws9", "Tenant-Id": "ws1", "agent-id": "other-agent"}, OTHER, False),
        ({"tenant-id": "ws9", "TENANT-ID": "ws9", "agent-id": "other-agent"}, OTHER, False),
        # Another spelling alone named nobody before.
        ({"Tenant-Id": "ws1", "agent-id": "travel-agent"}, TRAVEL, False),
        # Twins: the key alone.
        ({"tenant-id": "ws1", "agent-id": "travel-agent"}, TRAVEL, True),
        ({"tenant-id": "ws9", "agent-id": "other-agent"}, OTHER, True),
    ],
)
def test_a_gateway_whose_tags_hold_two_spellings_is_no_workstreams_gateway(tags, workstream, counts):
    scene = checks.Scene()
    scene.nonprod.gateways = {}
    scene.prod.gateways = {}
    bundle = checks.gateway(CELL_ACCOUNT, "tagged-tools", tags)
    scene.nonprod.gateways[bundle["gateway"]["gatewayId"]] = bundle

    def gateways_of(tenant: str, agent: str) -> list[str]:
        named = checks.proposals.workstream_named(scene.settings.cells, tenant, agent)
        return [gateway.server.name for gateway in scene.reader.gateways(named)]

    assert gateways_of(*workstream) == (["tagged-tools"] if counts else [])
    # It is nobody's: not the gateway of the Workstream the other spelling could be taken to name either.
    assert gateways_of(*(OTHER if workstream == TRAVEL else TRAVEL)) == []


# --- 6. who is shown the billed cost under a Runtime's tags --------------------------------------------------


def billed_fleet(monkeypatch: pytest.MonkeyPatch, tags: dict[str, str]) -> cost_cases.TwoRegions:
    """One account that ws1 and ws2 hold in two Regions. A Runtime in the Region of ws1 carries ``tags``."""
    fleet = cost_cases.TwoRegions(monkeypatch)
    fleet.eu.runtimes.append(cost_cases.runtime_bundle(cost_cases.ALPHA, tags={"agent-id": "alpha-agent", **tags}))
    fleet.run(cost_cases.US, cost_cases.BETA, agent_id="beta-agent", tenant_id="ws2")
    fleet.bill("3141.59", agent_id="alpha-agent", tenant_id="ws1")
    fleet.bill("500.00", agent_id="alpha-agent", tenant_id="ws2")
    fleet.bill("7.00", agent_id="alpha-agent")
    fleet.collect()
    return fleet


@pytest.mark.parametrize("other", ["Tenant-Id", "tenant-iD", "TENANT-ID"])
@pytest.mark.parametrize("named", ["ws2", "ws1"])
def test_the_cost_under_a_runtime_with_two_spellings_is_shown_to_who_holds_every_tenant_of_the_account(
    monkeypatch, other, named
):
    fleet = billed_fleet(monkeypatch, {"tenant-id": "ws1", other: named})
    # The developer of ws1 reads the Runtime: it runs in a Region ws1 holds alone, where the account says whose it is.
    assert cost_cases._id(cost_cases.ALPHA) in {
        e.agent.id for e in fleet.service.for_scope(cost_cases.WS1).inventory().agents
    }
    # The cost is of the whole account, which ws2 holds too, and the tags do not say whose it is.
    answer = fleet.cost(cost_cases.WS1, cost_cases.ALPHA)
    assert (answer.state, cost_cases.figures(answer)) == ("not_attributable", (None, None, []))
    assert "3141" not in answer.model_dump_json()
    # The sentence says that the tags are why, and is not the one of a Runtime without the tag.
    assert answer.detail == cost_view.SEVERAL_SPELLINGS_DETAIL != cost_view.NOT_ATTRIBUTABLE_DETAIL
    assert "The tags of the Runtime hold the tenant-id key in more than one spelling" in answer.detail
    # Twins: whoever holds every tenant of the account, and a fleet reader, are shown the row the key names.
    for scope in (cost_cases.BOTH, FLEET):
        shown = fleet.cost(scope, cost_cases.ALPHA)
        assert (shown.state, shown.month_to_date_usd) == ("ok", 3141.59), scope
        assert (shown.tenant_tag.key, shown.tenant_tag.value) == ("tenant-id", "ws1")


def test_twin_the_cost_under_a_runtime_with_the_key_alone_is_shown_to_its_tenant(monkeypatch):
    fleet = billed_fleet(monkeypatch, {"tenant-id": "ws1"})
    for scope in (cost_cases.WS1, cost_cases.BOTH, FLEET):
        shown = fleet.cost(scope, cost_cases.ALPHA)
        assert (shown.state, shown.month_to_date_usd) == ("ok", 3141.59), scope
    # Another spelling alone: no tenant, as before, and the sentence is the one it was.
    alone = billed_fleet(monkeypatch, {"Tenant-Id": "ws1"})
    answer = alone.cost(cost_cases.WS1, cost_cases.ALPHA)
    assert (answer.state, answer.detail) == ("not_attributable", cost_view.NOT_ATTRIBUTABLE_DETAIL)
    assert alone.cost(FLEET, cost_cases.ALPHA).month_to_date_usd == 7.0


def test_through_the_application_the_cost_is_withheld_and_the_answer_says_why(monkeypatch):
    developer = {"sub": "dev-1", "cognito:groups": "[devs]"}  # developer, tenant ws1
    path = f"/cost/agents/{cost_cases._id(cost_cases.ALPHA)}"
    status, body = billed_fleet(monkeypatch, {"tenant-id": "ws1", "Tenant-Id": "ws2"}).get(path, developer)
    assert (status, body["state"], body["month_to_date_usd"], body["daily"]) == (200, "not_attributable", None, [])
    assert "3141" not in json.dumps(body)
    assert body["detail"] == (
        "The account of this agent's Runtime holds cells of more than one tenant, and a figure is of the whole "
        "account, in every Region. The tags of the Runtime hold the tenant-id key in more than one spelling, so "
        "they name no tenant, and the cost under its tags could be another tenant's. It is not shown to you."
    )
    # Twin: the same developer and the same Runtime with the key alone.
    status, body = billed_fleet(monkeypatch, {"tenant-id": "ws1"}).get(path, developer)
    assert (status, body["state"], body["month_to_date_usd"]) == (200, "ok", 3141.59)
    # The rule that decides it is given the tenant the tags name, not the value under the key.
    cells = scope_cases.CELLS
    several = {"tenant-id": "ws1", "Tenant-Id": "hub9"}
    assert cost_tenants(cells, w.PLACE_ONE, authorities.tenant_tag(several)) == {"ws1", "hub9"}
    assert cost_tenants(cells, w.PLACE_ONE, authorities.tenant_tag({"tenant-id": "ws1"})) == {"ws1"}
