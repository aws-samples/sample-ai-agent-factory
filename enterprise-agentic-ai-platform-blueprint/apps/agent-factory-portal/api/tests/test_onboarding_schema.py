# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The onboarding descriptor schema: what it accepts and refuses, and that it agrees with the contracts beside it.

The descriptor is built in the browser by the onboarding intake and reviewed
in a pull request. No API reads it. The schema is the contract for a check an
adopter runs on such a pull request, so the tests hold it to the identifier
rules of ``agenticai init``, to the kinds of the golden-path catalog and to
the classes and lengths of the agent governance document.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from portal_api import golden_paths
from tests import schema_check

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = schema_check.load("agent-onboarding-1.0.json")
GOVERNANCE = schema_check.load("agent-governance-1.0.json")
MISSING = object()

# As the intake builds one.
DESCRIPTOR = {
    "schema": "agenticai.agent-onboarding/1.0",
    "tenantId": "retail",
    "agentId": "returns-helper",
    "workstreamId": "retail",
    "goldenPath": {"name": "agenticai-task-agent", "version": "1.0.0"},
    "kind": "task",
    "ownerGroup": "retail-agents",
    "costCentre": "cc-4711",
    "businessPurpose": "Answers questions about returns.",
    "riskClass": "limited",
    "dataClassification": "internal",
    "requestedBy": "dev@example.com",
    "requestedAt": "2026-11-29T10:41:00.000Z",
}


def changed(keys: tuple[str, ...], value: Any) -> dict[str, Any]:
    descriptor = copy.deepcopy(DESCRIPTOR)
    node = descriptor
    for key in keys[:-1]:
        node = node[key]
    if value is MISSING:
        del node[keys[-1]]
    else:
        node[keys[-1]] = value
    return descriptor


def test_the_schema_names_itself_and_requires_every_field():
    assert schema_check.keywords(SCHEMA) <= schema_check.KEYWORDS  # nothing in it is ignored by the check below
    assert SCHEMA["$id"] == SCHEMA["properties"]["schema"]["const"] == "agenticai.agent-onboarding/1.0"
    assert SCHEMA["additionalProperties"] is False
    assert sorted(SCHEMA["required"]) == sorted(SCHEMA["properties"]) == sorted(DESCRIPTOR)
    golden = SCHEMA["properties"]["goldenPath"]
    assert golden["additionalProperties"] is False and sorted(golden["required"]) == ["name", "version"]


def test_a_descriptor_as_the_intake_builds_it_is_accepted():
    assert schema_check.accepts(SCHEMA, DESCRIPTOR)


REFUSED = [
    *[(f"no {name}", (name,), MISSING) for name in DESCRIPTOR],
    ("an unknown field", ("accountId",), "x"),
    ("another schema", ("schema",), "agenticai.agent-onboarding/2.0"),
    ("a tenant with a capital", ("tenantId",), "Retail"),
    ("a tenant that starts with a digit", ("tenantId",), "1retail"),
    ("a tenant of 32 characters", ("tenantId",), "a" * 32),
    ("a tenant that ends with a line feed", ("tenantId",), "retail\n"),
    ("an empty agent id", ("agentId",), ""),
    ("an agent id with an underscore", ("agentId",), "returns_helper"),
    ("an agent id that is a number", ("agentId",), 7),
    ("a workstream of 17 characters", ("workstreamId",), "a" * 17),
    ("a golden path that is text", ("goldenPath",), "agenticai-task-agent 1.0.0"),
    ("a golden path without a version", ("goldenPath", "version"), MISSING),
    ("a golden path with an empty name", ("goldenPath", "name"), ""),
    ("a golden path name of 129 characters", ("goldenPath", "name"), "n" * 129),
    ("a golden path version of 65 characters", ("goldenPath", "version"), "1" * 65),
    ("a golden path with another field", ("goldenPath", "url"), "https://example.com"),
    ("a kind the CLI does not scaffold", ("kind",), "agent"),
    ("an empty owner group", ("ownerGroup",), ""),
    ("an owner group of 257 characters", ("ownerGroup",), "o" * 257),
    ("a cost centre of 129 characters", ("costCentre",), "c" * 129),
    ("an empty business purpose", ("businessPurpose",), ""),
    ("a business purpose of 2001 characters", ("businessPurpose",), "p" * 2001),
    ("a risk class the registration does not know", ("riskClass",), "critical"),
    ("a data classification in another case", ("dataClassification",), "Internal"),
    ("nobody asked", ("requestedBy",), ""),
    ("a requester of 257 characters", ("requestedBy",), "r" * 257),
    ("a day and no time", ("requestedAt",), "2026-11-29"),
    ("a time that is not in UTC", ("requestedAt",), "2026-11-29T10:41:00+01:00"),
    ("a time without a zone", ("requestedAt",), "2026-11-29T10:41:00"),
    ("a time that is a number", ("requestedAt",), 1795948860),
]
ACCEPTED = [
    ("a tenant of 31 characters", ("tenantId",), "a" * 31),
    ("a tenant of one character", ("tenantId",), "a"),
    ("an agent id with digits and hyphens", ("agentId",), "a1-b2-c3"),
    ("a workstream of 16 characters", ("workstreamId",), "a" * 16),
    ("a golden path the catalog does not list", ("goldenPath",), {"name": "Home Grown", "version": "v2 (pilot)"}),
    ("a golden path name of 128 characters", ("goldenPath", "name"), "n" * 128),
    ("every kind", ("kind",), "multi-agent"),
    ("an owner group of 256 characters", ("ownerGroup",), "o" * 256),
    ("a business purpose of 2000 characters", ("businessPurpose",), "p" * 2000),
    ("a requester who is not known", ("requestedBy",), "not known"),
    ("a time without a fraction", ("requestedAt",), "2026-11-29T10:41:00Z"),
    ("a time to the microsecond", ("requestedAt",), "2026-11-29T10:41:00.123456Z"),
]


@pytest.mark.parametrize(("what", "keys", "value"), REFUSED, ids=[c[0] for c in REFUSED])
def test_a_descriptor_that_breaks_the_contract_is_refused(what, keys, value):
    assert schema_check.accepts(SCHEMA, changed(keys, value)) is False
    assert schema_check.accepts(SCHEMA, DESCRIPTOR) is True  # twin: without the defect it is accepted


@pytest.mark.parametrize(("what", "keys", "value"), ACCEPTED, ids=[c[0] for c in ACCEPTED])
def test_a_descriptor_within_the_contract_is_accepted(what, keys, value):
    assert schema_check.accepts(SCHEMA, changed(keys, value)) is True


def test_the_kinds_are_those_of_the_golden_path_catalog():
    assert tuple(SCHEMA["properties"]["kind"]["enum"]) == golden_paths.KINDS
    for kind in golden_paths.KINDS:
        assert schema_check.accepts(SCHEMA, changed(("kind",), kind))


def test_a_descriptor_can_become_a_registration():
    """The classes and lengths are the governance document's, and every identifier is one a registration takes."""
    mine, theirs = SCHEMA["properties"], GOVERNANCE["properties"]
    for name in ("riskClass", "dataClassification"):
        assert mine[name]["enum"] == theirs[name]["enum"], name
    for name in ("ownerGroup", "costCentre", "businessPurpose"):
        assert (mine[name]["minLength"], mine[name]["maxLength"]) == (
            theirs[name]["minLength"],
            theirs[name]["maxLength"],
        ), name
    for name in ("name", "version"):
        assert mine["goldenPath"]["properties"][name] == theirs["goldenPath"]["properties"][name], name
    for name in ("tenantId", "agentId"):
        for value in ("a", "retail", "a1-b2", "a" + "-" * 30, "z" * 31):
            assert schema_check.accepts(mine[name], value) and schema_check.accepts(theirs[name], value), (name, value)
        # Twin: the governance document takes identifiers the scaffolding command does not, and the descriptor
        # follows the command.
        assert schema_check.accepts(theirs[name], "1retail") and not schema_check.accepts(mine[name], "1retail")


def test_the_identifiers_are_those_of_the_scaffolding_command():
    init = (ROOT.parents[2] / "packages" / "developer-cli" / "src" / "init.ts").read_text(encoding="utf-8")
    fields = SCHEMA["properties"]
    assert f"const TENANT_REGEX = /{fields['tenantId']['pattern']}/;" in init
    assert f"const AGENT_REGEX = /{fields['agentId']['pattern']}/;" in init
    assert f"!/{fields['workstreamId']['pattern']}/.test(opts.workstreamId)" in init
