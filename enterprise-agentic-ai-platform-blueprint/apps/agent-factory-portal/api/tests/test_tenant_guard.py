# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""The tenant-tag guard of an account that several tenants share: which accounts, and whether the guard is there.

The pure rules (``portal_api/tenant_guard.py``) and the three AWS
Organizations reads behind them (``portal_api/aws/organizations.py``).

The statements the portal looks for are not in the API: they are one file
that the infrastructure package writes from the TypeScript that renders the
policy, and that its conformance suite holds equal to that TypeScript. So
there are two kinds of test here. The rules are tested against a guard of
this file's own (``SAMPLE``), whose statements have every form a statement
can take. The blueprint's file is tested for what the portal needs of it,
whatever statements it holds: no test here names one of its statements or
counts them, so a change of the policy changes no test.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from portal_api import authorities, tenant_guard
from portal_api.aws import organizations
from portal_api.config import load_settings
from portal_api.tenant_guard import NOT_FOUND, UNKNOWN, VERIFIED, AttachedPolicy, GuardFileError
from tests.conftest import BASE_ENV, CELL_ACCOUNT, CELLS, GOLDEN_PATHS_FIXTURE, OTHER_ACCOUNT, REGION
from tests.fakes import FakeOrganization, client_error
from tests.test_golden_paths import Build, needs_bash, write
from tests.test_posture import accepted_by_the_sdk

API = Path(__file__).resolve().parents[1]
BLUEPRINT = Path(__file__).resolve().parents[4]
AT = "2026-06-01T10:00:00Z"
POLICY_NAME = "AgenticAI-SCP-14-TenantTagGuard"
OPERATIONS = {
    "list_policies_for_target": ("organizations", "ListPoliciesForTarget"),
    "list_parents": ("organizations", "ListParents"),
    "describe_policy": ("organizations", "DescribePolicy"),
}
RUNTIMES = "arn:aws:bedrock-agentcore:*:*:runtime/*"
GATEWAYS = "arn:aws:bedrock-agentcore:*:*:gateway/*"
OWN_TENANT = "${aws:PrincipalTag/tenant-id}"

# A guard of this file's own. Each statement has a form of its own: one resource, two resources,
# every resource, and (not a form the blueprint uses today) NotAction with no condition at all.
SAMPLE_STATEMENTS: list[dict[str, Any]] = [
    {
        "Sid": "TheTagStaysWithItsTenant",
        "Effect": "Deny",
        "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
        "Resource": RUNTIMES,
        "Condition": {
            "ForAnyValue:StringEquals": {"aws:TagKeys": ["tenant-id"]},
            "StringNotEquals": {"aws:ResourceTag/tenant-id": OWN_TENANT},
        },
    },
    {
        "Sid": "TheTagIsSetToItsOwnTenant",
        "Effect": "Deny",
        "Action": "bedrock-agentcore:TagResource",
        "Resource": [RUNTIMES, GATEWAYS],
        "Condition": {
            "Null": {"aws:RequestTag/tenant-id": "false"},
            "StringNotEquals": {"aws:RequestTag/tenant-id": OWN_TENANT},
        },
    },
    {
        "Sid": "WhatIsCreatedIsItsCreatorsTenants",
        "Effect": "Deny",
        "Action": ["bedrock-agentcore:CreateAgentRuntime", "bedrock-agentcore:CreateGateway"],
        "Resource": "*",
        "Condition": {
            "Null": {"aws:RequestTag/tenant-id": "false"},
            "StringNotEquals": {"aws:RequestTag/tenant-id": OWN_TENANT},
        },
    },
    {
        "Sid": "NothingElseIsDoneToTheMarker",
        "Effect": "Deny",
        "NotAction": "bedrock-agentcore:Get*",
        "Resource": "arn:aws:bedrock-agentcore:*:*:memory/tenant-id-marker-*",
    },
]
SAMPLE = tenant_guard.parse_guard(SAMPLE_STATEMENTS)
SIDS = [statement["Sid"] for statement in SAMPLE_STATEMENTS]

# The blueprint's own guard, as this checkout holds it. None in a copy of the API without the blueprint.
REAL = tenant_guard.load_guard()
needs_the_blueprint = pytest.mark.skipif(REAL is None, reason="the blueprint's guard file is not in this tree")


def guard(*statements: dict[str, Any]) -> str:
    return json.dumps({"Version": "2012-10-17", "Statement": list(statements or SAMPLE_STATEMENTS)})


def on(level: str, content: str, name: str = POLICY_NAME) -> AttachedPolicy:
    return AttachedPolicy(name=name, attached_to=level, content=content)


def evaluate(policies: list[AttachedPolicy], **more: Any) -> tenant_guard.Status:
    return tenant_guard.evaluate(policies, AT, **{"guard": SAMPLE, **more})


# --- where the statements come from --------------------------------------------------------------------


def test_the_api_holds_no_copy_of_the_statements():
    """They were three copies once (the TypeScript, a file, a Python literal). Now the portal reads the file."""
    assert not hasattr(tenant_guard, "STATEMENTS") and not hasattr(tenant_guard, "REQUIRED")
    source = (API / "portal_api" / "tenant_guard.py").read_text()
    for part_of_a_statement in ("aws:TagKeys", "aws:RequestTag", "aws:ResourceTag", "bedrock-agentcore:TagResource"):
        assert part_of_a_statement not in source, part_of_a_statement
    # Nor do the tests keep one: a copy here would go stale the day the policy changes.
    assert not (API / "tests" / "fixtures" / "tenant-tag-guard.json").exists()


@needs_the_blueprint
def test_in_a_checkout_the_file_is_the_one_the_infrastructure_package_writes():
    found = tenant_guard.guard_file()
    candidates = [BLUEPRINT.joinpath(*parts) for parts in tenant_guard.SOURCE_FILES]
    assert found in candidates and found == next(path for path in candidates if path.is_file())
    assert tenant_guard.load_file(found) == REAL
    # When the blueprint holds both, they state the same statements: there is one guard.
    stated = [tenant_guard.load_file(path).statements for path in candidates if path.is_file()]
    assert all(statements == stated[0] for statements in stated)


def test_a_package_reads_its_own_file_and_one_without_it_says_so(tmp_path, monkeypatch):
    """The layout ``build.sh`` makes: ``portal_api/`` beside ``guard/tenant-tag-guard.json``."""
    package = tmp_path / "task"
    (package / "portal_api").mkdir(parents=True)
    monkeypatch.setattr(tenant_guard, "__file__", str(package / "portal_api" / "tenant_guard.py"))
    tenant_guard.load_guard.cache_clear()
    try:
        # A package that was built without the file: nothing to look for, which is said and is not a guess.
        assert tenant_guard.guard_file() is None and tenant_guard.load_guard() is None
        status = tenant_guard.evaluate([on("account", guard())], AT)
        assert (status.state, status.detail) == (UNKNOWN, tenant_guard.NO_STATEMENTS)
        organization = FakeOrganization(CELL_ACCOUNT)
        organization.attach(CELL_ACCOUNT, "p-guard0001", POLICY_NAME, guard())
        assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == UNKNOWN
        assert organization.calls == []  # nothing is asked when there is nothing to look for
        # Twin: the same package with the file.
        (package / "guard").mkdir()
        (package / "guard" / "tenant-tag-guard.json").write_text(json.dumps(SAMPLE_STATEMENTS))
        tenant_guard.load_guard.cache_clear()
        assert tenant_guard.guard_file() == package.resolve() / "guard" / "tenant-tag-guard.json"
        assert tenant_guard.load_guard() == SAMPLE
        assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == VERIFIED
        # A file that cannot be used is the same as none: never "verified", never "not found".
        (package / "guard" / "tenant-tag-guard.json").write_text("{not json")
        tenant_guard.load_guard.cache_clear()
        assert tenant_guard.load_guard() is None
        assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == UNKNOWN
    finally:
        monkeypatch.undo()
        tenant_guard.load_guard.cache_clear()
    assert tenant_guard.load_guard() == REAL


def test_the_reader_runs_on_its_own_with_the_standard_library_alone():
    """``build.sh`` and the blueprint's conformance suite run it this way, with whatever interpreter they have."""
    program = (
        "import json, sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from portal_api import tenant_guard as g\n"
        "guard = g.parse_guard(json.loads(sys.argv[2]))\n"
        "policy = g.AttachedPolicy('P', 'account', json.dumps({'Statement': list(guard.statements)}))\n"
        "print(len(guard.sids), g.evaluate([policy], 't', guard=guard).state)\n"
    )
    result = subprocess.run(  # noqa: S603 - this interpreter, without site packages, on this module
        [sys.executable, "-S", "-I", "-B", "-c", program, str(API), json.dumps(SAMPLE_STATEMENTS)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (result.returncode, result.stdout.strip()) == (0, "4 verified"), result.stderr
    source = (API / "portal_api" / "tenant_guard.py").read_text()
    imported = set(re.findall(r"^(?:from|import) ([A-Za-z_.]+)", source, re.MULTILINE))
    assert imported == {
        "__future__",
        "collections.abc",
        "dataclasses",
        "functools",
        "json",
        "logging",
        "pathlib",
        "re",
        "typing",
    }
    # Nothing in it needs an interpreter newer than the oldest one a build machine is likely to have:
    # its syntax is that of Python 3.9, and it passes no argument an older built-in does not take.
    tree = ast.parse(source, feature_version=(3, 9))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert not [call for call in calls if any(keyword.arg == "strict" for keyword in call.keywords)]


def test_the_build_puts_that_file_in_the_package():
    build = (API / "build.sh").read_text()
    assert tenant_guard.PACKAGED_FILE == ("guard", "tenant-tag-guard.json")
    assert 'cp "$GUARD_STATEMENTS_FILE" dist/guard/tenant-tag-guard.json' in build
    # The same files, in the same order, as a source checkout reads them in.
    positions = [build.index("../../../" + "/".join(parts)) for parts in tenant_guard.SOURCE_FILES]
    assert positions == sorted(positions)
    assert "tenant_guard.load_file(sys.argv[1])" in build  # checked with the API's own reader


def build_in(root: Path) -> Build:
    """``build.sh`` in a copy of the package inside a temporary blueprint that holds a golden-path catalog."""
    build = Build(root)
    shutil.copy(GOLDEN_PATHS_FIXTURE, write(build.manifest, "{}"))
    return build


def packaged_guard(build: Build) -> Any:
    return json.loads((build.dist / "guard" / "tenant-tag-guard.json").read_text(encoding="utf-8"))


@needs_bash
def test_the_build_packages_the_statements_the_blueprint_holds_and_the_packaged_reader_finds_them(tmp_path):
    build = build_in(tmp_path)
    write(build.guard, vector())
    result = build.run()
    assert result.returncode == 0, result.stderr
    assert "Tenant-tag guard: 4 statement(s)" in result.stdout
    assert packaged_guard(build) == vector()
    found = subprocess.run(  # noqa: S603 - the packaged module, in a temporary copy
        [sys.executable, "-B", "-c", "from portal_api import tenant_guard as g; print(g.load_guard().sids)"],
        cwd=build.dist,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (found.returncode, found.stdout.strip()) == (0, str(tuple(SIDS))), found.stderr
    # What the infrastructure package exports comes before the conformance suite's vector when both are there.
    exported = build.blueprint.joinpath(*tenant_guard.SOURCE_FILES[0])
    write(exported, SAMPLE_STATEMENTS[:2])
    result = build.run()
    assert result.returncode == 0 and "Tenant-tag guard: 2 statement(s)" in result.stdout
    assert packaged_guard(build) == SAMPLE_STATEMENTS[:2]
    # A file that is named is the one that is taken, also by a path relative to where the build was started.
    own = write(tmp_path / "elsewhere" / "ours.json", SAMPLE_STATEMENTS[:1])
    assert build.run(cwd=own.parent, GUARD_STATEMENTS_FILE="ours.json").returncode == 0
    assert packaged_guard(build) == SAMPLE_STATEMENTS[:1]
    assert build.run(GUARD_STATEMENTS_FILE=str(own)).returncode == 0 and packaged_guard(build) == SAMPLE_STATEMENTS[:1]


@needs_bash
def test_the_build_stops_without_the_statements_and_refuses_a_file_the_reader_does_not_understand(tmp_path):
    build = build_in(tmp_path)
    build.guard.unlink()
    kept = write(build.dist / "kept.txt", "the package that was built before")
    result = build.run()
    assert result.returncode == 1 and "the statements of the tenant-tag guard were not found" in result.stderr
    assert kept.is_file()
    missing = tmp_path / "nowhere.json"
    result = build.run(GUARD_STATEMENTS_FILE=str(missing))
    assert result.returncode == 1 and f"were not found at {missing}" in result.stderr and kept.is_file()
    # A file that holds more than this build understands would read "unknown" in every deployment.
    write(build.guard, vector(resourceControlStatements=[{"Effect": "Deny"}]))
    result = build.run()
    assert result.returncode == 1
    assert "cannot be used: it holds a part this build does not know (resourceControlStatements)" in result.stderr
    assert "cannot be shipped" in result.stderr and not build.dist.exists()
    # Twin: the same file without that part is built.
    write(build.guard, vector())
    assert build.run().returncode == 0 and packaged_guard(build) == vector()


def vector(**changed: Any) -> dict[str, Any]:
    """The form the conformance suite writes, around the statements of ``SAMPLE``."""
    document = {
        "schema": "agenticai.tenant-tag-guard/1.0",
        "description": "The statements of the tenant-tag guard.",
        "policyName": POLICY_NAME,
        "tagKey": "tenant-id",
        "statements": copy.deepcopy(SAMPLE_STATEMENTS),
    }
    return {key: value for key, value in {**document, **changed}.items() if value is not ...}


def test_both_forms_of_the_file_state_the_same_guard():
    stated = tenant_guard.parse_guard(vector())
    assert (stated.statements, stated.sids) == (SAMPLE.statements, SAMPLE.sids) and list(stated.sids) == SIDS
    assert (stated.tag_key, stated.policy_name) == ("tenant-id", POLICY_NAME)
    assert (SAMPLE.tag_key, SAMPLE.policy_name) == (None, None)  # the statements alone say neither
    # A later minor version of the schema, and scalars or lists of scalars this build does not know, change nothing.
    more = {"characters": 2048, "note": "x", "sids": SIDS, "attachedTo": None, "accounts": []}
    later = tenant_guard.parse_guard(vector(schema="agenticai.tenant-tag-guard/1.4", **more))
    assert later.statements == SAMPLE.statements
    # A statement without a name is named by its place.
    unnamed = [{k: v for k, v in statement.items() if k != "Sid"} for statement in SAMPLE_STATEMENTS[:2]]
    assert tenant_guard.parse_guard(unnamed).sids == ("statement 1", "statement 2")


def changed(index: int, **fields: Any) -> list[dict[str, Any]]:
    statements = copy.deepcopy(SAMPLE_STATEMENTS)
    statements[index] = {k: v for k, v in {**statements[index], **fields}.items() if v is not ...}
    return statements


@pytest.mark.parametrize(
    ("document", "why"),
    [
        (vector(schema="agenticai.tenant-tag-guard/2.0"), "its schema is not"),
        (vector(schema=...), "its schema is not"),
        # A part that could hold more of the guard is not skipped: that would report on half a guard.
        (vector(resourceControlStatements=[{"Effect": "Deny"}]), "a part this build does not know"),
        (vector(policies={"scp": [], "rcp": []}), "a part this build does not know (policies)"),
        (vector(more=[["nested"]], other=[{}]), "a part this build does not know (more, other)"),
        (vector(statements=[]), "no list of statements"),
        (vector(statements=...), "no list of statements"),
        (vector(tagKey="tenant"), "another tag key"),
        ({"Statement": SAMPLE_STATEMENTS}, "its schema is not"),
        ([], "no list of statements"),
        ("statements", "no list of statements"),
        (changed(1, Effect="Allow"), "statement 2 is not a Deny"),
        (changed(0, Principal="*", NotPrincipal="*"), "statement 1 is not a policy statement"),
        (changed(2, Action=..., Resource=...), "statement 3 is not a policy statement"),
        (changed(2, Unless={"x": "y"}), "statement 3 is not a policy statement"),
        (
            [*SAMPLE_STATEMENTS, {**SAMPLE_STATEMENTS[0], "Sid": "TheSameAgain"}],
            "statement 5 is equal to an earlier one",
        ),
        ([*SAMPLE_STATEMENTS, {**SAMPLE_STATEMENTS[0], "Resource": GATEWAYS}], "two statements carry the same name"),
        ([SAMPLE_STATEMENTS[0]] * 51, "more than 50 statements"),
    ],
)
def test_a_file_that_is_not_wholly_understood_is_refused_and_never_half_read(document, why):
    with pytest.raises(GuardFileError, match=why.replace("(", r"\(").replace(")", r"\)")):
        tenant_guard.parse_guard(document)


def test_a_file_that_cannot_be_read_is_refused_with_the_reason(tmp_path):
    with pytest.raises(GuardFileError, match="could not be read"):
        tenant_guard.load_file(tmp_path / "absent.json")
    large = tmp_path / "large.json"
    large.write_text(json.dumps(SAMPLE_STATEMENTS) + " " * tenant_guard.MAX_FILE_BYTES)
    with pytest.raises(GuardFileError, match="larger than"):
        tenant_guard.load_file(large)
    # Twin: the same statements in a file of the size they have.
    small = tmp_path / "small.json"
    small.write_text(json.dumps(vector()))
    assert tenant_guard.load_file(small).statements == SAMPLE.statements


# --- what the portal needs of the blueprint's guard, whatever statements it holds ---------------------------


@needs_the_blueprint
def test_the_blueprints_guard_is_one_this_build_wholly_understands():
    assert REAL is not None and len(REAL.statements) == len(REAL.sids) == len(set(REAL.sids)) > 0
    assert all(statement["Effect"] == "Deny" for statement in REAL.statements)
    assert len({tenant_guard.normalise(statement) for statement in REAL.statements}) == len(REAL.statements)
    # It is written for the tag the portal reads a Runtime's tenant from, and every statement is about it.
    assert REAL.tag_key in (None, tenant_guard.TAG_KEY) and tenant_guard.TAG_KEY == "tenant-id"
    for sid, statement in zip(REAL.sids, REAL.statements, strict=True):
        assert "tenant-id" in json.dumps(statement), f"{sid} does not name the tenant tag"
    # What makes the tag an authority the portal can read: a statement refuses the tagging of a Runtime.
    runtime = "arn:aws:bedrock-agentcore:eu-west-1:123456789012:runtime/agent-ABCDEFGHIJ"

    def refuses_tagging_a_runtime(statement: dict[str, Any]) -> bool:
        actions = statement.get("Action")
        resources = statement.get("Resource")
        return any(
            action.lower() == "bedrock-agentcore:tagresource"
            for action in ([actions] if isinstance(actions, str) else actions or [])
        ) and any(
            tenant_guard._covers(resource, runtime)
            for resource in ([resources] if isinstance(resources, str) else resources or [])
        )

    assert any(refuses_tagging_a_runtime(statement) for statement in REAL.statements)


@needs_the_blueprint
def test_a_policy_that_holds_the_blueprints_statements_is_verified_and_one_statement_fewer_is_not():
    assert REAL is not None
    whole = guard(*REAL.statements)
    status = tenant_guard.evaluate([on("account", whole)], AT)
    assert status == tenant_guard.Status(VERIFIED, AT, POLICY_NAME, "account", None)
    total = len(REAL.statements)
    for index, sid in enumerate(REAL.sids):
        rest = [statement for position, statement in enumerate(REAL.statements) if position != index]
        missing = tenant_guard.evaluate([on("account", guard(*rest) if rest else "{}")], AT)
        assert (missing.state, missing.policy_name, missing.attached_to) == (NOT_FOUND, None, None)
        assert missing.detail == (
            f"{total - 1} of the guard's {total} statements were found in the 1 service control policy that was "
            f"read. Not found: {sid}."
        )
    # Through AWS Organizations, as the service reports it.
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", POLICY_NAME, whole)
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == VERIFIED


# --- how a statement is compared -------------------------------------------------------------------------


def test_a_statement_is_compared_without_its_name_and_in_one_spelling():
    first = SAMPLE_STATEMENTS[0]
    same = {
        "Sid": "AnotherName",
        "Effect": "Deny",
        "Action": ["BEDROCK-AGENTCORE:untagresource", "bedrock-agentcore:TagResource"],  # any case, any order
        "Resource": [first["Resource"]],  # a list of one
        "Condition": {
            "StringNotEquals": {"aws:ResourceTag/tenant-id": [OWN_TENANT]},
            "ForAnyValue:StringEquals": {"aws:TagKeys": "tenant-id"},  # one value, not a list
        },
    }
    assert tenant_guard.normalise(same) == tenant_guard.normalise(first)
    for change in (
        {"Effect": "Allow"},
        {"Action": "bedrock-agentcore:TagResource"},
        {"Resource": "arn:aws:bedrock-agentcore:*:*:runtime/one"},
        {"Resource": [RUNTIMES, GATEWAYS]},
        {"Condition": {**first["Condition"], "StringEquals": {"aws:PrincipalTag/exempt": "true"}}},
        {"Condition": {"ForAnyValue:StringEquals": first["Condition"]["ForAnyValue:StringEquals"]}},
        {"Condition": ...},  # the same statement with no condition at all refuses far more
        {"Principal": "*"},
        {"NotAction": first["Action"], "Action": ...},
        {"NotResource": first["Resource"], "Resource": ...},
    ):
        other = {key: value for key, value in {**first, **change}.items() if value is not ...}
        assert tenant_guard.normalise(other) not in (None, tenant_guard.normalise(first)), change
    for nothing in (
        None,
        "x",
        [],
        {"Effect": "Deny"},
        {**first, "Action": []},
        {**first, "Condition": "x"},
        {**first, "NotAction": "s3:*"},  # both an element and its negation
        {**first, "Sid": "x", "Extra": 1},
    ):
        assert tenant_guard.normalise(nothing) is None


def test_two_resources_are_one_statement_in_any_order_and_one_of_them_is_another_statement():
    """The form a statement has once it names Tool Gateways beside Runtimes."""
    both = SAMPLE_STATEMENTS[1]
    reordered = {**both, "Resource": [GATEWAYS, RUNTIMES, RUNTIMES]}
    assert tenant_guard.normalise(reordered) == tenant_guard.normalise(both)
    assert evaluate([on("account", guard(*changed(1, Resource=[GATEWAYS, RUNTIMES])))]).state == VERIFIED
    # Twin: the statement on Runtimes alone is not the guard's, and the detail says which one differs.
    runtimes_only = evaluate([on("account", guard(*changed(1, Resource=RUNTIMES)))])
    assert runtimes_only.state == NOT_FOUND
    assert "not equal to the guard's statement: TheTagIsSetToItsOwnTenant." in (runtimes_only.detail or "")


def test_a_statement_with_no_condition_or_with_notaction_is_looked_for_like_any_other():
    """Once such a statement could not be compared, so it was left out of what was looked for."""
    assert tenant_guard.normalise(SAMPLE_STATEMENTS[3]) is not None
    without = evaluate([on("account", guard(*SAMPLE_STATEMENTS[:3]))])
    assert without.state == NOT_FOUND and without.detail.endswith("Not found: NothingElseIsDoneToTheMarker.")
    # An empty condition is no condition; a condition that was added makes another statement.
    assert evaluate([on("account", guard(*changed(3, Condition={})))]).state == VERIFIED
    narrowed = changed(3, Condition={"StringEquals": {"aws:PrincipalTag/exempt": "true"}})
    assert evaluate([on("account", guard(*narrowed))]).state == NOT_FOUND
    # Twin: the whole guard.
    assert evaluate([on("account", guard())]).state == VERIFIED


# --- which accounts are shared ------------------------------------------------------------------------


def cells(*entries: dict[str, Any]) -> Any:
    return load_settings({**BASE_ENV, "PORTAL_CELLS": json.dumps(list(entries))}).cells


def cell(tenant: str, agent: str = "agent", account: str = CELL_ACCOUNT, region: str = REGION, **more: Any) -> dict:
    reader = f"arn:aws:iam::{account}:role/agenticai-portal-reader"
    return {**CELLS[1], "tenantId": tenant, "agentId": agent, "accountId": account, "region": region} | {
        "readerRoleArn": reader,
        **more,
    }


def test_an_account_and_region_with_cells_of_more_than_one_tenant_is_shared():
    shared = tenant_guard.shared_accounts(
        cells(
            cell("ws3"),
            cell("ws1", accountAlias="shared-nonprod"),
            cell("ws2"),
            cell("ws1", "second"),
            cell("ws1", "third", account=OTHER_ACCOUNT),
            cell("ws9", "x", account=OTHER_ACCOUNT, region="us-west-2"),
        )
    )
    assert [(p.account_id, p.region, p.tenants, p.account_alias, p.partition) for p in shared] == [
        (CELL_ACCOUNT, REGION, ("ws1", "ws2", "ws3"), "shared-nonprod", "aws")
    ]
    # Twins: one tenant with two agents, two tenants in two Regions, two tenants in two accounts.
    assert tenant_guard.shared_accounts(cells(cell("ws1"), cell("ws1", "second"))) == []
    assert tenant_guard.shared_accounts(cells(cell("ws1"), cell("ws2", region="us-west-2"))) == []
    assert tenant_guard.shared_accounts(cells(cell("ws1"), cell("ws2", account=OTHER_ACCOUNT))) == []
    # Several shared places come by account and then Region.
    several = tenant_guard.shared_accounts(
        cells(
            cell("ws1", "a", account=OTHER_ACCOUNT, region="us-west-2"),
            cell("ws2", "b", account=OTHER_ACCOUNT, region="us-west-2"),
            cell("ws1", "c", account=OTHER_ACCOUNT),
            cell("ws9", "d", account=OTHER_ACCOUNT),
            cell("ws1", "e"),
            cell("ws2", "f"),
        )
    )
    assert [(p.account_id, p.region, p.tenants) for p in several] == [
        (CELL_ACCOUNT, REGION, ("ws1", "ws2")),
        (OTHER_ACCOUNT, REGION, ("ws1", "ws9")),
        (OTHER_ACCOUNT, "us-west-2", ("ws1", "ws2")),
    ]
    assert tenant_guard.shared_accounts([]) == []
    # The same rule as the one that decides whose a Runtime is: shared is where the account does not say.
    for entries in ([cell("ws1"), cell("ws2")], [cell("ws1"), cell("ws1", "b")]):
        tenants = [c.tenant_id for c in cells(*entries)]
        assert bool(tenant_guard.shared_accounts(cells(*entries))) == (authorities.tenant_for(tenants) is None)


# --- whether the guard is there ---------------------------------------------------------------------------


def test_every_statement_in_one_policy_on_the_account_is_verified():
    status = evaluate([on("account", guard())])
    assert status == tenant_guard.Status(VERIFIED, AT, POLICY_NAME, "account", None)
    # Other statements in the same policy, and other policies beside it, change nothing.
    extra = {"Sid": "Other", "Effect": "Deny", "Action": "s3:DeleteBucket", "Resource": "*"}
    busy = guard(extra, *SAMPLE_STATEMENTS)
    assert evaluate([on("ou", "{}", "Unrelated"), on("ou", busy, "Mixed")]).policy_name == "Mixed"


@pytest.mark.parametrize("level", ["account", "ou", "root"])
def test_a_deny_on_any_parent_applies_so_the_guard_may_be_attached_above_the_account(level):
    status = evaluate([on("account", "{}", "Unrelated"), on(level, guard())])
    assert (status.state, status.attached_to) == (VERIFIED, level)


def test_the_statements_may_be_spread_over_the_account_and_a_parent():
    status = evaluate(
        [on("account", guard(*SAMPLE_STATEMENTS[:3]), "RuntimeTags"), on("ou", guard(*SAMPLE_STATEMENTS[3:]), "Rest")]
    )
    assert (status.state, status.policy_name, status.attached_to) == (VERIFIED, "RuntimeTags", "account")
    assert status.detail == "The guard's statements are spread over 2 policies."


def test_one_statement_missing_is_not_found_and_the_detail_names_it():
    status = evaluate([on("account", guard(*SAMPLE_STATEMENTS[:3]))])
    assert (status.state, status.policy_name, status.attached_to) == (NOT_FOUND, None, None)
    assert status.detail == (
        "3 of the guard's 4 statements were found in the 1 service control policy that was read. "
        "Not found: NothingElseIsDoneToTheMarker."
    )
    partial = evaluate([on("account", guard(*SAMPLE_STATEMENTS[:1])), on("root", "{}", "Unrelated")])
    assert partial.state == NOT_FOUND and partial.detail.startswith(
        "1 of the guard's 4 statements were found in the 2 service control policies that were read. Not found: "
    )


@pytest.mark.parametrize(
    "change",
    [
        {"Effect": "Allow"},
        {"Condition": {"Null": {"aws:PrincipalTag/tenant-id": "false"}}},  # a condition that differs
        {"Resource": "arn:aws:bedrock-agentcore:*:*:runtime/exempt-*"},
    ],
    ids=["an Allow", "another condition", "another resource"],
)
def test_a_statement_that_carries_the_guards_name_and_differs_is_not_the_guards(change):
    status = evaluate([on("account", guard(*changed(0, **change)))])
    assert status.state == NOT_FOUND
    assert "Found under the guard's name but not equal to the guard's statement: TheTagStaysWithItsTenant." in (
        status.detail or ""
    )
    assert "Not found:" not in (status.detail or "")
    # Twin: the statement as the guard has it, under another name, is the guard's.
    assert evaluate([on("account", guard(*changed(0, Sid="RenamedByTheOperator")))]).state == VERIFIED


def test_no_policy_and_a_policy_that_cannot_be_parsed():
    nothing = evaluate([])
    assert (nothing.state, nothing.detail) == (
        NOT_FOUND,
        "0 of the guard's 4 statements were found in the 0 service control policies that were read. "
        "Not found: " + ", ".join(SIDS) + ".",
    )
    broken = evaluate([on("account", "{not json")])
    assert broken.state == NOT_FOUND and broken.detail.endswith("1 of the policies could not be parsed.")


# --- an account of another partition -----------------------------------------------------------------------


def test_in_another_partition_statements_that_name_this_ones_resources_match_nothing_and_are_not_the_guard():
    """``arn:aws:...:runtime/*`` names no Runtime whose ARN begins ``arn:aws-us-gov:``."""
    as_rendered = [on("account", guard())]
    assert evaluate(as_rendered, partition="aws").state == VERIFIED
    status = evaluate(as_rendered, partition="aws-us-gov")
    assert (status.state, status.policy_name) == (NOT_FOUND, None)
    # The one statement on "*" binds in every partition. The three that name ARNs do not.
    assert status.detail == (
        "1 of the guard's 4 statements were found in the 1 service control policy that was read. "
        "Attached, and naming resources of another partition than this account's (aws-us-gov), where they match "
        "nothing: TheTagStaysWithItsTenant, TheTagIsSetToItsOwnTenant, NothingElseIsDoneToTheMarker."
    )
    # Twin: the same statements with the account's own partition in their resources are the guard there,
    # and are not the guard of an account of the other partition.
    local = [tenant_guard.in_partition(statement, "aws-us-gov") for statement in SAMPLE_STATEMENTS]
    assert local[0]["Resource"] == "arn:aws-us-gov:bedrock-agentcore:*:*:runtime/*"
    assert local[1]["Resource"] == [
        "arn:aws-us-gov:bedrock-agentcore:*:*:runtime/*",
        "arn:aws-us-gov:bedrock-agentcore:*:*:gateway/*",
    ]
    assert local[2] == SAMPLE_STATEMENTS[2]  # nothing to change on "*"
    attached = [on("account", guard(*local))]
    assert evaluate(attached, partition="aws-us-gov") == tenant_guard.Status(VERIFIED, AT, POLICY_NAME, "account", None)
    assert evaluate(attached, partition="aws").state == NOT_FOUND
    assert [tenant_guard.in_partition(statement, "aws") for statement in SAMPLE_STATEMENTS] == SAMPLE_STATEMENTS


def test_a_resource_whose_partition_is_a_pattern_is_read_as_iam_reads_it():
    every = {**SAMPLE_STATEMENTS[0], "Resource": "arn:*:bedrock-agentcore:*:*:runtime/*"}
    family = {**SAMPLE_STATEMENTS[0], "Resource": "arn:aws*:bedrock-agentcore:*:*:runtime/*"}
    for statement in (every, family):
        for partition in ("aws", "aws-us-gov", "aws-cn"):
            assert tenant_guard.in_partition(statement, partition) == statement
            written = tenant_guard.parse_guard([statement])
            assert (
                tenant_guard.evaluate([on("account", guard(statement))], AT, guard=written, partition=partition).state
                == VERIFIED
            )
    # What is not an ARN, and an ARN with no partition to read, are left as they are.
    for resource in ("*", "arn:aws", "not-an-arn:aws:x", "arn:a b:x:y"):
        assert tenant_guard.in_partition({"Resource": resource}, "aws-cn") == {"Resource": resource}
    assert tenant_guard.in_partition({"NotResource": [RUNTIMES, "*"]}, "aws-cn") == {
        "NotResource": ["arn:aws-cn:bedrock-agentcore:*:*:runtime/*", "*"]
    }


def test_the_partition_of_the_account_reaches_the_comparison_through_the_reads(monkeypatch):
    monkeypatch.setattr(tenant_guard, "load_guard", lambda: SAMPLE)
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", POLICY_NAME, guard())
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == VERIFIED
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT, "aws").state == VERIFIED
    elsewhere = organizations.guard_status(organization, CELL_ACCOUNT, AT, "aws-us-gov")
    assert elsewhere.state == NOT_FOUND and "another partition than this account's (aws-us-gov)" in elsewhere.detail


# --- the reads of AWS Organizations ----------------------------------------------------------------------


@pytest.fixture
def sample(monkeypatch: pytest.MonkeyPatch) -> None:
    """The reads look for ``SAMPLE``: what they do is the same whatever the blueprint's statements are."""
    monkeypatch.setattr(tenant_guard, "load_guard", lambda: SAMPLE)


def test_the_guard_on_the_account_is_found_and_an_aws_managed_policy_is_never_asked_for(sample):
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", POLICY_NAME, guard())
    status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert (status.state, status.policy_name, status.attached_to, status.checked_at) == (
        VERIFIED,
        POLICY_NAME,
        "account",
        AT,
    )
    # The account, its organizational unit and the root, each asked for what is attached to it.
    assert [(label, list(arguments.values())[0]) for label, arguments in organization.calls] == [
        ("list_policies_for_target", CELL_ACCOUNT),
        ("describe_policy", "p-guard0001"),
        ("list_parents", CELL_ACCOUNT),
        ("list_policies_for_target", "ou-ab12-workloads"),
        ("list_parents", "ou-ab12-workloads"),
        ("list_policies_for_target", "r-ab12"),
    ]
    assert accepted_by_the_sdk(organization.calls, OPERATIONS) == 6
    assert "p-FullAWSAccess" not in json.dumps(organization.calls)


def test_the_guard_on_a_parent_is_found_where_it_is_attached(sample):
    for target, level in (("ou-ab12-workloads", "ou"), ("r-ab12", "root")):
        organization = FakeOrganization(CELL_ACCOUNT)
        organization.attach(target, "p-guard0001", "Guard", guard())
        status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
        assert (status.state, status.policy_name, status.attached_to) == (VERIFIED, "Guard", level)
    # A policy attached to two levels is read once.
    organization = FakeOrganization(CELL_ACCOUNT)
    for target in (CELL_ACCOUNT, "ou-ab12-workloads"):
        organization.attach(target, "p-guard0001", "Guard", guard())
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT).attached_to == "account"
    assert [label for label, _ in organization.calls].count("describe_policy") == 1


def test_an_account_with_no_guard_is_not_found(sample):
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach("ou-ab12-workloads", "p-other00001", "DenyRegions", '{"Statement": []}')
    status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert status.state == NOT_FOUND and status.detail.startswith("0 of the guard's 4 statements were found in the 1 ")


@pytest.mark.parametrize("attached_to", ["r-ab12", "the account itself"])
def test_the_management_account_is_never_verified_because_no_service_control_policy_binds_it(sample, attached_to):
    """The guard on the root, or attached by hand to the management account, would look attached and bind nobody."""
    management = "666666666666"
    organization = FakeOrganization(CELL_ACCOUNT, management=management)
    organization.attach(
        management if attached_to == "the account itself" else attached_to, "p-guard0001", "Guard", guard()
    )
    status = organizations.guard_status(organization, management, AT)
    assert status == tenant_guard.Status(NOT_FOUND, AT, None, None, tenant_guard.MANAGEMENT_ACCOUNT)
    assert management not in status.detail and "does not bind the management account" in status.detail
    # Told from the ARN of a policy the organization owns: the three reads, and no other.
    assert {label for label, _ in organization.calls} <= set(OPERATIONS)
    assert accepted_by_the_sdk(organization.calls, OPERATIONS) == len(organization.calls)
    # Twin: a member account of the same organization, under the same root, is bound by it.
    if attached_to == "r-ab12":
        member = organizations.guard_status(organization, CELL_ACCOUNT, AT)
        assert (member.state, member.attached_to) == (VERIFIED, "root")


def test_which_account_is_the_management_account_is_read_from_the_policies_arns(sample):
    organization = FakeOrganization(CELL_ACCOUNT, management=OTHER_ACCOUNT)
    organization.attach("r-ab12", "p-guard0001", "Guard", guard())
    read = organizations.read_policies(organization, CELL_ACCOUNT)
    assert read.management_accounts == frozenset({OTHER_ACCOUNT}) and [p.name for p in read.policies] == ["Guard"]
    assert organizations.attached_policies(organization, CELL_ACCOUNT) == read.policies
    # An AWS managed policy names no organization, and with nothing else attached nothing is known.
    bare = FakeOrganization(CELL_ACCOUNT, management=CELL_ACCOUNT)
    assert organizations.read_policies(bare, CELL_ACCOUNT) == organizations.PoliciesRead()
    # The management account with nothing of the organization's on its way to the root: not found, as any account.
    status = organizations.guard_status(bare, CELL_ACCOUNT, AT)
    assert status.state == NOT_FOUND and status.detail.startswith("0 of the guard's 4 statements were found in the 0 ")
    # An ARN that is not a policy's, or names no account, names no management account.
    odd = FakeOrganization(CELL_ACCOUNT)
    odd.attach(CELL_ACCOUNT, "p-guard0001", "Guard", guard())
    for arn in (
        None,
        "",
        "arn:aws:organizations::aws:policy/service_control_policy/p-x",
        f"arn:aws:iam::{CELL_ACCOUNT}:role/x",
    ):
        odd.attached[CELL_ACCOUNT][-1]["Arn"] = arn
        assert organizations.read_policies(odd, CELL_ACCOUNT).management_accounts == frozenset()
        assert organizations.guard_status(odd, CELL_ACCOUNT, AT).state == VERIFIED


@pytest.mark.parametrize(
    ("operation", "code", "said"),
    [
        ("list_policies_for_target", "AccessDeniedException", "AWS Organizations refused the read"),
        ("list_parents", "AccessDeniedException", "a delegated administrator"),
        ("list_policies_for_target", "AWSOrganizationsNotInUseException", organizations.NOT_IN_AN_ORGANIZATION),
        ("list_policies_for_target", "TargetNotFoundException", organizations.NOT_IN_THIS_ORGANIZATION),
        ("list_parents", "ChildNotFoundException", organizations.NOT_IN_THIS_ORGANIZATION),
        ("describe_policy", "TooManyRequestsException", "could not be read (TooManyRequestsException)"),
    ],
)
def test_policies_that_cannot_be_read_are_unknown_with_the_reason(sample, operation, code, said):
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", "Guard", guard())
    organization.fail[operation] = client_error(code, operation)
    status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert (status.state, status.policy_name, status.attached_to) == (UNKNOWN, None, None)
    assert said in (status.detail or "") and CELL_ACCOUNT not in (status.detail or "")
    # Twin: the same organization with the read allowed.
    organization.fail = {}
    assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == VERIFIED


def test_an_account_outside_the_organization_is_unknown_and_never_not_found(sample):
    status = organizations.guard_status(FakeOrganization(CELL_ACCOUNT), OTHER_ACCOUNT, AT)
    assert (status.state, status.detail) == (UNKNOWN, organizations.NOT_IN_THIS_ORGANIZATION)


def test_the_walk_stops_at_the_root_and_after_seven_levels(sample):
    organization = FakeOrganization(CELL_ACCOUNT)
    # A chain that never reaches a root: each unit's parent is another unit.
    organization.parents = {CELL_ACCOUNT: ("ou-ab12-level000", "ORGANIZATIONAL_UNIT")}
    for n in range(12):
        organization.parents[f"ou-ab12-level{n:03}"] = (f"ou-ab12-level{n + 1:03}", "ORGANIZATIONAL_UNIT")
        organization.attached[f"ou-ab12-level{n:03}"] = []
    organizations.guard_status(organization, CELL_ACCOUNT, AT)
    assert [label for label, _ in organization.calls].count("list_policies_for_target") == organizations.MAX_LEVELS


def test_the_region_the_organizations_endpoint_is_signed_for():
    assert organizations.endpoint_region("aws", "eu-west-1") == "us-east-1"
    assert organizations.endpoint_region("aws-us-gov", "us-gov-east-1") == "us-gov-west-1"
    assert organizations.endpoint_region("aws-cn", "cn-north-1") == "cn-northwest-1"
    assert organizations.endpoint_region("aws-iso", "us-iso-east-1") == "us-iso-east-1"
