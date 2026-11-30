# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What the posture, data-access and shared-account reads answer, as files the front end can read.

``tests/fixtures/wire/*.json`` are answers of the application itself, on the
three-tenant fleet with one agent made to show every form a field takes.
They are checked in so that the front end writes its own fixtures from what
the API sends, and not from a description of it: a word the API sends
(``read_write``, ``external_access``, ``not_registered``) is in a file here,
and a word it never sends is in none.

This test holds each file equal to the answer. After a deliberate change of
an answer, write them again and review the difference::

    PORTAL_WRITE_WIRE_FIXTURES=1 .venv/bin/python -m pytest tests/test_wire_fixtures.py

Only the times are replaced (``TIME``): they are the one thing that differs
between two runs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests import read_scope_world as w
from tests.fakes import attack_sequence
from tests.read_scope_world import World, role_of
from tests.test_posture_api import declare

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wire"
TIME = "2026-01-01T00:00:00Z"
TIMES = ("assessed_at", "generated_at", "checked_at", "updated_at")
MEMORY_ID = "AgenticAI_D03_nonprod_ws1_alpha_memory-AbCdEfGhIj"
ALPHA_ROLE = "alpha-runtime-role"

# file name -> the route, and the caller. "detail": a role that is sent names and findings.
ANSWERS: dict[str, tuple[str, dict[str, str]]] = {
    "agent-posture.detail.json": (f"/agents/{w.REC_ALPHA}/posture", w.SECURITY),
    "agent-posture.no-detail.json": (f"/agents/{w.REC_ALPHA}/posture", w.DEV1),
    "agent-data-access.detail.json": (f"/agents/{w.REC_ALPHA}/data-access", w.SECURITY),
    "agent-data-access.no-detail.json": (f"/agents/{w.REC_ALPHA}/data-access", w.DEV1),
    "agent-data-access.not-registered.json": (f"/agents/{w.GAMMA_ID}/data-access", w.SECURITY),
    "agent-data-access.not-readable.json": (f"/agents/{w.ROGUE_ID}/data-access", w.SECURITY),
    "fleet-posture.fleet-reader.json": ("/fleet/posture", w.SECURITY),
    "fleet-posture.one-tenant.json": ("/fleet/posture", w.DEV1),
    "fleet-shared-accounts.fleet-reader.json": ("/fleet/shared-accounts", w.SECURITY),
}


def fleet(monkeypatch: pytest.MonkeyPatch) -> World:
    """The three-tenant fleet, with the agent of ws1 made to show each form a field takes."""
    world = World(monkeypatch)
    one, account = world.cell_one, w.PLACE_ONE
    arn = f"arn:aws:bedrock-agentcore:{w.REGION}:{account}"
    base = f"arn:aws:bedrock:{w.REGION}:{account}:knowledge-base/KB12345678"
    guardrail = f"arn:aws:bedrock:{w.REGION}:{account}:guardrail/gr1a2b3c4d"
    memory = f"{arn}:memory/{MEMORY_ID}"
    image = f"{account}.dkr.ecr.{w.REGION}.amazonaws.com/alpha:v7"
    # The Runtime: deployed from an image, its callers sign in with a token, and its resource
    # policy holds the statement for every principal that the service requires in that case.
    world.one.runtimes[0]["detail"].update(
        artifactKind="container", containerUri=image, authorizerType="CUSTOM_JWT", resourcePolicyPublic=True
    )
    # What its role can reach: a second bucket it also writes to, one knowledge base (with the
    # statement on "*" the user guide gives beside it), its Memory by the family, every table, a guardrail.
    one.inline[ALPHA_ROLE]["runtime"]["Statement"] += [
        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": "arn:aws:s3:::alpha-uploads/*"},
        {"Effect": "Allow", "Action": "bedrock:Retrieve", "Resource": base},
        {"Effect": "Allow", "Action": "bedrock:RetrieveAndGenerate", "Resource": "*"},
        {
            "Effect": "Allow",
            "Action": ["bedrock-agentcore:CreateEvent", "bedrock-agentcore:GetEvent"],
            "Resource": memory.removesuffix("AbCdEfGhIj") + "*",
        },
        {"Effect": "Allow", "Action": "dynamodb:*", "Resource": "*"},
        {"Effect": "Allow", "Action": "bedrock:ApplyGuardrail", "Resource": guardrail},
    ]
    one.buckets["alpha-uploads"] = None  # no tag at all
    one.knowledge_bases[base] = {"data-classification": "internal"}
    one.memories[MEMORY_ID] = {
        "arn": memory,
        "id": MEMORY_ID,
        "eventExpiryDuration": 90,
        "strategies": [{"strategyId": "s1"}],
        "tags": {"data-classification": "confidential"},
    }
    one.guardrails[guardrail] = {
        "guardrailArn": guardrail,
        "sensitiveInformationPolicy": {"piiEntities": [{"type": "EMAIL", "action": "ANONYMIZE"}], "regexes": []},
    }
    declare(world, w.REC_ALPHA, memoryId=MEMORY_ID)
    # What the security services hold: an attack sequence about its role, a finding of its image,
    # and the results of two AWS Config rules, one of them compliant.
    one.threats.append(attack_sequence("sequence-about-alpha", ALPHA_ROLE, account=account))
    one.coverage = [{"repository": "alpha", "tags": ["v7"], "digest": "sha256:" + "ab" * 32}]
    one.vulnerabilities = [{"id": "CVE-2026-0001", "severity": "HIGH", "repository": "alpha", "tag": "v7"}]
    runtime_id = w.ALPHA_ARN.rsplit("/", 1)[-1]
    one.rule_results[runtime_id] = [
        {
            "EvaluationResultIdentifier": {"EvaluationResultQualifier": {"ConfigRuleName": name}},
            "ComplianceType": result,
        }
        for name, result in (("runtime-private-network-required", "NON_COMPLIANT"), ("a-custom-rule", "COMPLIANT"))
    ]
    # The other account: its portal entry says that the cell granted the reads, and its reader
    # does not hold them. Every read is refused.
    for operation in ("list_detectors", "securityhub.get_findings", "list_analyzers"):
        world.cell_two.fail[operation] = _refused()
    world.cell_two.fail["describe_configuration_recorder_status"] = _refused()
    world.service.cache.clear()
    return world


def _refused() -> Exception:
    from tests.fakes import client_error

    return client_error("AccessDeniedException")


def without_times(value: Any) -> Any:
    """The answer with every time replaced by one value. Nothing else is touched, and a null stays a null."""
    if isinstance(value, dict):
        return {
            key: TIME if key in TIMES and isinstance(inner, str) else without_times(inner)
            for key, inner in value.items()
        }
    if isinstance(value, list):
        return [without_times(item) for item in value]
    return value


def rendered(answer: Any) -> str:
    return json.dumps(without_times(answer), indent=2) + "\n"


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    world = fleet(monkeypatch)
    found = {}
    for name, (path, claims) in ANSWERS.items():
        status, body = world.get(path, claims)
        assert status == 200, (name, status, body)
        found[name] = body
    return found


def test_each_file_is_what_the_application_answers(answers):
    if os.environ.get("PORTAL_WRITE_WIRE_FIXTURES") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, answer in answers.items():
            (FIXTURES / name).write_text(rendered(answer), encoding="utf-8")
    assert sorted(path.name for path in FIXTURES.glob("*.json")) == sorted(ANSWERS)
    for name, answer in answers.items():
        assert (FIXTURES / name).read_text(encoding="utf-8") == rendered(answer), (
            f"{name} is not what the API answers now. If the change is meant, write the files again "
            "(see the top of this file) and tell the front end."
        )


def test_the_files_show_every_form_the_front_end_has_to_read(answers):
    """What the review found described wrongly in the front end's contract is in a file, as the API sends it."""
    posture = answers["agent-posture.detail.json"]
    sources = {source["source"]: source for source in posture["sources"]}
    # Counts are per severity for three sources, and one count of another kind for the other two.
    assert set(sources["guardduty"]["counts"]) == {"critical", "high", "medium", "low"}
    assert set(sources["inspector"]["counts"]) == {"critical", "high"}
    assert sources["access_analyzer"]["counts"] == {"external_access": 1}
    assert sources["config"]["counts"] == {"non_compliant": 1}
    # `evaluated` is controls for Security Hub and rules for AWS Config, whose items hold every result.
    assert (sources["security_hub"]["evaluated"], sources["config"]["evaluated"]) == (1, 2)
    assert [item["status"] for item in sources["config"]["items"]] == ["NON_COMPLIANT", "COMPLIANT"]
    assert {item["type"] for item in sources["config"]["items"]} == {"AWS Config rule"}
    # The statement for every principal, beside the authorizer that decides what it means.
    assert (posture["runtime"]["resource_policy_public"], posture["runtime"]["inbound_authorizer"]) == (
        True,
        "CUSTOM_JWT",
    )
    assert sources["guardduty"]["items"][0]["type"] == "AttackSequence:IAM/CompromisedCredentials"
    assert sources["guardduty"]["detail"].startswith("The detector of the Runtime's Region was read.")
    # A role that is not sent detail gets the same answer without the names and the items.
    plain = answers["agent-posture.no-detail.json"]
    assert (plain["details_shown"], plain["runtime"]["role_arn"], plain["runtime"]["container_image"]) == (
        False,
        None,
        None,
    )
    assert all(source["items"] == [] for source in plain["sources"])
    assert [source["counts"] for source in plain["sources"]] == [source["counts"] for source in posture["sources"]]

    data = answers["agent-data-access.detail.json"]
    assert data["observed"]["unbounded"] == ["dynamodb_table"]  # the kind's own word, never "dynamodb" or "s3"
    assert {store["access"] for store in data["observed"]["stores"]} == {"read", "read_write"}
    assert {store["kind"] for store in data["observed"]["stores"]} == {"s3_bucket", "knowledge_base", "memory"}
    assert (data["comparison"], len(data["limits"]) > 4) == ("partial", True)
    (memory,) = data["observed"]["memory"]
    assert (memory["declared"], memory["granted"], memory["customer_managed_key"]) == (True, True, False)
    assert data["observed"]["guardrail"]["state"] == "named"
    # The three other meanings of an empty list of findings, and of none being readable.
    assert answers["agent-data-access.not-registered.json"]["comparison"] == "not_registered"
    assert answers["agent-data-access.not-registered.json"]["findings"] == []
    unread = answers["agent-data-access.not-readable.json"]
    assert (unread["readable"], unread["comparison"], unread["observed"]) == (False, None, None)

    granted, refused = answers["fleet-posture.fleet-reader.json"]["accounts"]
    # The row has no field `account_findings_not_attributed`: that name is on an agent's GuardDuty source.
    assert set(granted) == {
        "account_alias",
        "account_id",
        "region",
        "granted",
        "sources",
        "source_details",
        "ai_protection",
        "findings_attributed",
        "findings_not_attributed",
    }
    assert (refused["granted"], set(refused["sources"].values())) == (True, {"not_readable", "not_applicable"})
    assert set(refused["source_details"].values()) == {"AccessDeniedException", None}
    assert answers["fleet-posture.one-tenant.json"]["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    (shared,) = answers["fleet-shared-accounts.fleet-reader.json"]
    assert shared["tenant_tag_guard"]["state"] == "verified"


def test_only_the_times_are_replaced():
    answer = {"assessed_at": "2026-06-01T10:00:00Z", "items": [{"updated_at": None, "id": "x", "checked_at": 3}]}
    assert without_times(answer) == {"assessed_at": TIME, "items": [{"updated_at": None, "id": "x", "checked_at": 3}]}
    assert role_of(w.ALPHA_ARN).endswith(f"role/{ALPHA_ROLE}")
