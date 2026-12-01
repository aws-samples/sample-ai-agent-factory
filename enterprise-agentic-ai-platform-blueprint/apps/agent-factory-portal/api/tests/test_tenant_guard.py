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
can take, and against a second one (``FORMS``) in the forms the guard took
when its statements were measured live: a policy variable on the
resource's own tag in a condition value, and a list of patterns. The
blueprint's file is tested for what the portal needs of it, whatever
statements it holds: no test here names one of its statements or counts
them, so a change of the policy changes no test.

The tests that read the blueprint's file (``REAL``) say what the reader
does with the statements this checkout holds. They are the ones to run
again after that file changes: every test marked ``needs_the_blueprint``,
and the cases named "the blueprint's guard" of the tests over ``GUARDS``.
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
@needs_the_blueprint
def test_the_build_packages_the_blueprints_own_file_byte_for_byte_and_the_packaged_reader_verifies_it(tmp_path):
    """What is shipped is the file the infrastructure package wrote, not a rendering of it."""
    source = tenant_guard.guard_file()
    assert source is not None and REAL is not None
    build = build_in(tmp_path)
    build.guard.unlink()
    exported = build.blueprint.joinpath(*tenant_guard.SOURCE_FILES[0])
    exported.parent.mkdir(parents=True)
    shutil.copy(source, exported)
    result = build.run()
    assert result.returncode == 0, result.stderr
    assert f"Tenant-tag guard: {len(REAL.statements)} statement(s)" in result.stdout
    packaged = build.dist / "guard" / "tenant-tag-guard.json"
    assert packaged.read_bytes() == source.read_bytes()
    # The packaged reader, on its own, finds a policy that holds those statements, and misses one that lacks the last.
    program = (
        "import json\n"
        "from portal_api import tenant_guard as g\n"
        "guard = g.load_guard()\n"
        "def state(statements):\n"
        "    text = json.dumps({'Version': '2012-10-17', 'Statement': list(statements)})\n"
        "    return g.evaluate([g.AttachedPolicy('P', 'ou', text)], 't').state\n"
        "print(json.dumps([list(guard.sids), state(guard.statements), state(guard.statements[:-1])]))\n"
    )
    found = subprocess.run(  # noqa: S603 - the packaged module, in a temporary copy
        [sys.executable, "-B", "-c", program], cwd=build.dist, capture_output=True, text=True, timeout=60, check=False
    )
    assert found.returncode == 0, found.stderr
    assert json.loads(found.stdout) == [list(REAL.sids), VERIFIED, NOT_FOUND]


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


# --- the forms that were measured: a variable on the resource's own tag, and a list of patterns -------------

RESOURCE_TENANT = "${aws:ResourceTag/tenant-id}"
EXISTING_RUNTIMES = "arn:aws:bedrock-agentcore:*:*:runtime/??*"
EXISTING_GATEWAYS = "arn:aws:bedrock-agentcore:*:*:gateway/??*"
# One pattern for each letter of the key: the key up to that letter, the letter in upper case, ``?`` after it.
PATTERNS = ["T?????-??", "tE????-??", "teN???-??", "tenA??-??", "tenaN?-??", "tenanT-??", "tenant-I?", "tenant-iD"]
# A second guard of this file's own, in the forms the guard took when its statements were measured as an
# identity policy: a policy variable on the resource's own tag in a condition value, beside one on the
# principal's tag and under a key of its own; a list of patterns under one set operator beside another set
# operator on the same key; and resources that name only what exists. The reader does not know what a
# variable or a pattern stands for. It has to find exactly these texts, whatever the blueprint's file holds.
FORM_STATEMENTS: list[dict[str, Any]] = [
    {
        "Sid": "TheTagIsNotChangedByAnother",
        "Effect": "Deny",
        "Action": ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"],
        "Resource": [RUNTIMES, GATEWAYS],
        "Condition": {
            "ForAnyValue:StringEquals": {"aws:TagKeys": ["tenant-id"]},
            "Null": {"aws:ResourceTag/tenant-id": "false"},
            "StringNotEquals": {
                "aws:ResourceTag/tenant-id": OWN_TENANT,
                "aws:RequestTag/tenant-id": RESOURCE_TENANT,
            },
        },
    },
    {
        "Sid": "TheTagIsNamedInOneSpelling",
        "Effect": "Deny",
        "Action": [
            "bedrock-agentcore:TagResource",
            "bedrock-agentcore:CreateAgentRuntime",
            "bedrock-agentcore:CreateHarness",
            "bedrock-agentcore:CreateGateway",
        ],
        "Resource": "*",
        "Condition": {
            "ForAnyValue:StringEqualsIgnoreCase": {"aws:TagKeys": ["tenant-id"]},
            "ForAnyValue:StringLike": {"aws:TagKeys": PATTERNS},
        },
    },
    {
        "Sid": "WhatNamesNoTenantIsNotClaimed",
        "Effect": "Deny",
        "Action": "bedrock-agentcore:TagResource",
        "Resource": [EXISTING_RUNTIMES, EXISTING_GATEWAYS],
        "Condition": {
            "ForAnyValue:StringEquals": {"aws:TagKeys": ["tenant-id"]},
            "Null": {"aws:PrincipalTag/tenant-id": "false", "aws:ResourceTag/tenant-id": "true"},
        },
    },
]
FORMS = tenant_guard.parse_guard(FORM_STATEMENTS)
FORM_SIDS = [statement["Sid"] for statement in FORM_STATEMENTS]

# The guards the comparison is tested over: this file's two, and the one this checkout holds.
GUARDS = {"this file's sample": SAMPLE, "the measured forms": FORMS}
if REAL is not None:
    GUARDS["the blueprint's guard"] = REAL


def form(index: int, **fields: Any) -> list[dict[str, Any]]:
    """The statements of ``FORMS`` with one of them changed."""
    statements = copy.deepcopy(FORM_STATEMENTS)
    statements[index] = {k: v for k, v in {**statements[index], **fields}.items() if v is not ...}
    return statements


def condition_of(index: int, operator: str, **keys: Any) -> dict[str, Any]:
    """The condition of one statement of ``FORMS`` with the keys of one of its operators changed."""
    condition = copy.deepcopy(FORM_STATEMENTS[index]["Condition"])
    condition[operator] = {k: v for k, v in {**condition.get(operator, {}), **keys}.items() if v is not ...}
    return condition


def differs(statements: list[dict[str, Any]], sid: str) -> None:
    """A policy that holds these statements is not ``FORMS``, and the answer names the statement that differs."""
    status = evaluate([on("account", guard(*statements))], guard=FORMS)
    assert (status.state, status.policy_name, status.attached_to) == (NOT_FOUND, None, None)
    assert status.detail == (
        f"{len(FORM_STATEMENTS) - 1} of the guard's {len(FORM_STATEMENTS)} statements were found in the 1 service "
        f"control policy that was read. Found under the guard's name but not equal to the guard's statement: {sid}. "
        "A statement that was changed is not counted."
    )


def test_a_guard_in_the_measured_forms_is_read_and_found_like_any_other():
    assert FORMS.sids == tuple(FORM_SIDS) and tenant_guard.parse_guard(vector(statements=FORM_STATEMENTS)) == (
        tenant_guard.Guard(tuple(FORM_STATEMENTS), tuple(FORM_SIDS), "tenant-id", POLICY_NAME)
    )
    status = evaluate([on("account", guard(*FORM_STATEMENTS))], guard=FORMS)
    assert status == tenant_guard.Status(VERIFIED, AT, POLICY_NAME, "account", None)
    # One statement fewer is not the guard, whichever it is, and the answer names the one that is missing.
    for index, sid in enumerate(FORM_SIDS):
        rest = [statement for position, statement in enumerate(FORM_STATEMENTS) if position != index]
        missing = evaluate([on("account", guard(*rest))], guard=FORMS)
        assert (missing.state, missing.detail) == (
            NOT_FOUND,
            "2 of the guard's 3 statements were found in the 1 service control policy that was read. "
            f"Not found: {sid}.",
        )


@pytest.mark.parametrize(
    ("what", "condition"),
    [
        # The variable itself.
        ("the principal's tag", {"aws:RequestTag/tenant-id": OWN_TENANT}),
        ("the tag in another case", {"aws:RequestTag/tenant-id": "${aws:ResourceTag/Tenant-Id}"}),
        ("the key in another case", {"aws:RequestTag/tenant-id": "${aws:resourcetag/tenant-id}"}),
        ("another tag", {"aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant}"}),
        ("the text without the variable's braces", {"aws:RequestTag/tenant-id": "aws:ResourceTag/tenant-id"}),
        ("no dollar sign", {"aws:RequestTag/tenant-id": "{aws:ResourceTag/tenant-id}"}),
        ("a space inside", {"aws:RequestTag/tenant-id": "${ aws:ResourceTag/tenant-id }"}),
        ("a space after", {"aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant-id} "}),
        ("a default value", {"aws:RequestTag/tenant-id": "${aws:ResourceTag/tenant-id, 'none'}"}),
        ("a literal tenant", {"aws:RequestTag/tenant-id": "ws1"}),
        ("any value", {"aws:RequestTag/tenant-id": "*"}),
        ("a second value beside it", {"aws:RequestTag/tenant-id": [RESOURCE_TENANT, "ws1"]}),
        ("both variables under the key", {"aws:RequestTag/tenant-id": [RESOURCE_TENANT, OWN_TENANT]}),
        # Where it stands.
        ("the key left out", {"aws:RequestTag/tenant-id": ...}),
        (
            "under the key in another case",
            {"aws:RequestTag/tenant-id": ..., "aws:requesttag/tenant-id": RESOURCE_TENANT},
        ),
        ("under another tag's key", {"aws:RequestTag/tenant-id": ..., "aws:RequestTag/Tenant-Id": RESOURCE_TENANT}),
        (
            "the two variables under each other's key",
            {"aws:ResourceTag/tenant-id": RESOURCE_TENANT, "aws:RequestTag/tenant-id": OWN_TENANT},
        ),
    ],
)
def test_a_policy_variable_in_a_condition_value_is_the_guards_only_as_it_is_written(what, condition):
    changed_condition = condition_of(0, "StringNotEquals", **condition)
    assert changed_condition != FORM_STATEMENTS[0]["Condition"]
    other = form(0, Condition=changed_condition)
    assert tenant_guard.normalise(other[0]) not in (None, tenant_guard.normalise(FORM_STATEMENTS[0])), what
    differs(other, FORM_SIDS[0])


def test_a_policy_variable_is_the_guards_under_another_operator_only_when_the_guard_has_it_there():
    variable = {"aws:RequestTag/tenant-id": RESOURCE_TENANT}
    condition = FORM_STATEMENTS[0]["Condition"]
    for operator in ("StringEquals", "StringNotEqualsIgnoreCase", "StringNotEqualsIfExists", "StringNotLike"):
        moved = {
            **condition,
            "StringNotEquals": {"aws:ResourceTag/tenant-id": OWN_TENANT},
            operator: variable,
        }
        differs(form(0, Condition=moved), FORM_SIDS[0])
    # Twin: the same two keys under the operator the guard has them under, written in the other order.
    same = {**condition, "StringNotEquals": {**variable, "aws:ResourceTag/tenant-id": [OWN_TENANT]}}
    assert evaluate([on("account", guard(*form(0, Condition=same)))], guard=FORMS).state == VERIFIED


@pytest.mark.parametrize(
    ("what", "patterns"),
    [
        *[(f"without {pattern}", [other for other in PATTERNS if other != pattern]) for pattern in PATTERNS],
        ("with the key itself", [*PATTERNS, "tenant-id"]),
        ("with one that matches everything", [*PATTERNS, "*"]),
        ("the first in lower case", ["t?????-??", *PATTERNS[1:]]),
        ("the last in lower case", [*PATTERNS[:-1], "tenant-id"]),
        ("all in upper case", [pattern.upper() for pattern in PATTERNS]),
        ("a star for a question mark", ["T*-??", *PATTERNS[1:]]),
        ("one question mark fewer", ["T????-??", *PATTERNS[1:]]),
        ("an underscore for the hyphen", ["T?????_??", *PATTERNS[1:]]),
        ("a space after one", [f"{PATTERNS[0]} ", *PATTERNS[1:]]),
        ("all in one text", [",".join(PATTERNS)]),
        ("the first alone", PATTERNS[:1]),
        ("none", []),
    ],
)
def test_a_list_of_patterns_is_the_guards_only_with_exactly_its_patterns(what, patterns):
    other = form(1, Condition=condition_of(1, "ForAnyValue:StringLike", **{"aws:TagKeys": patterns}))
    assert tenant_guard.normalise(other[1]) != tenant_guard.normalise(FORM_STATEMENTS[1]), what
    differs(other, FORM_SIDS[1])


def test_a_list_of_patterns_is_the_guards_in_any_order_and_under_its_own_operator_only():
    condition = FORM_STATEMENTS[1]["Condition"]
    names_the_tag = condition["ForAnyValue:StringEqualsIgnoreCase"]
    for patterns in (list(reversed(PATTERNS)), sorted(PATTERNS, key=str.lower), [*PATTERNS, *PATTERNS[:3]]):
        written = {
            "ForAnyValue:StringLike": {"aws:TagKeys": patterns},
            "ForAnyValue:StringEqualsIgnoreCase": names_the_tag,
        }
        assert evaluate([on("root", guard(*form(1, Condition=written)))], guard=FORMS).state == VERIFIED, patterns
    held = {"aws:TagKeys": PATTERNS}
    for other in (
        # Another operator, another set operator, no set operator, and the key in another case.
        {"ForAnyValue:StringEqualsIgnoreCase": names_the_tag, "ForAnyValue:StringEquals": held},
        {"ForAnyValue:StringEqualsIgnoreCase": names_the_tag, "ForAllValues:StringLike": held},
        {"ForAnyValue:StringEqualsIgnoreCase": names_the_tag, "StringLike": held},
        {"ForAnyValue:StringEqualsIgnoreCase": names_the_tag, "ForAnyValue:StringNotLike": held},
        {"ForAnyValue:StringEqualsIgnoreCase": names_the_tag, "ForAnyValue:StringLike": {"aws:tagkeys": PATTERNS}},
        # The two lists under each other's operator, and the patterns without the condition beside them.
        {"ForAnyValue:StringEqualsIgnoreCase": held, "ForAnyValue:StringLike": names_the_tag},
        {"ForAnyValue:StringLike": held},
        {"ForAnyValue:StringEqualsIgnoreCase": names_the_tag},
        {"ForAnyValue:StringLike": {"aws:TagKeys": [*PATTERNS, "tenant-id"]}},
    ):
        differs(form(1, Condition=other), FORM_SIDS[1])


def test_a_resource_that_names_what_exists_is_not_the_whole_family_and_the_reverse():
    whole = form(2, Resource=[RUNTIMES, GATEWAYS])
    differs(whole, FORM_SIDS[2])
    differs(form(0, Resource=[EXISTING_RUNTIMES, EXISTING_GATEWAYS]), FORM_SIDS[0])
    differs(form(2, Resource=[EXISTING_RUNTIMES, "arn:aws:bedrock-agentcore:*:*:gateway/?*"]), FORM_SIDS[2])
    # A portal that looks for one form reports an account that carries the other as not found, both ways.
    earlier = tenant_guard.parse_guard(whole)
    assert evaluate([on("account", guard(*FORM_STATEMENTS))], guard=earlier).state == NOT_FOUND
    assert evaluate([on("account", guard(*whole))], guard=earlier).state == VERIFIED


def as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else [value]


def written_another_way(statement: dict[str, Any]) -> dict[str, Any]:
    """The same statement as another author writes it.

    Its elements, the operators and keys of its condition and the values of
    every list in the reverse order, a single value as a list of one and a
    list of one as a single value, its actions in upper case, and another
    name.
    """

    def flipped(value: Any) -> Any:
        values = as_list(value)
        return values[0] if isinstance(value, list) and len(values) == 1 else list(reversed(values))

    other: dict[str, Any] = {}
    for element in reversed(list(statement)):
        value = statement[element]
        if element == "Sid":
            value = f"Renamed{value}"
        elif element in ("Action", "NotAction"):
            value = flipped([action.upper() for action in as_list(value)] if isinstance(value, list) else value.upper())
        elif element in ("Resource", "NotResource"):
            value = flipped(value)
        elif element == "Condition":
            value = {
                operator: {key: flipped(held) for key, held in reversed(list(keys.items()))}
                for operator, keys in reversed(list(value.items()))
            }
        other[element] = value
    return other


@pytest.mark.parametrize("name", sorted(GUARDS))
def test_the_same_content_written_another_way_is_the_guard(name):
    looked_for = GUARDS[name]
    rewritten = [written_another_way(statement) for statement in looked_for.statements]
    assert rewritten != list(looked_for.statements)
    for statement, other in zip(looked_for.statements, rewritten, strict=True):
        assert tenant_guard.normalise(other) == tenant_guard.normalise(statement)
    document = {"Statement": list(reversed(rewritten)), "Version": "2012-10-17"}
    # As a text: on one line, on many, and with the characters of a variable and of a pattern escaped.
    compact = json.dumps(document, separators=(",", ":"))
    spread = json.dumps(document, indent=7)
    escaped = spread.replace("$", "\\u0024").replace("?", "\\u003f").replace("*", "\\u002a").replace("{a", "\\u007ba")
    assert len({compact, spread, escaped}) == 3 and json.loads(escaped) == document
    for text in (compact, spread, escaped):
        for level in ("account", "ou", "root"):
            status = tenant_guard.evaluate([on(level, text)], AT, guard=looked_for)
            assert status == tenant_guard.Status(VERIFIED, AT, POLICY_NAME, level, None)


def single_changes(statement: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Every change of one thing a statement says: what was changed, and the statement with that change."""
    found: list[tuple[str, dict[str, Any]]] = []

    def put(what: str, **fields: Any) -> None:
        other = {key: value for key, value in {**copy.deepcopy(statement), **fields}.items() if value is not ...}
        found.append((what, other))

    put("the effect", Effect="Allow")
    for plain, more in (("Action", "sts:GetCallerIdentity"), ("Resource", "arn:aws:bedrock-agentcore:*:*:memory/*")):
        element = plain if plain in statement else f"Not{plain}"
        values = as_list(statement[element])
        # The element as its negation: a statement that refuses everything but these is another statement.
        put(f"{element} as its negation", **{element: ..., (f"Not{plain}" if element == plain else plain): values})
        put(f"one more {element}", **{element: [*values, more]})
        for index, value in enumerate(values):
            rest = values[:index] + values[index + 1 :]
            put(f"{element} {value} with one character more", **{element: [*rest, f"{value}x"]})
            if rest:
                put(f"{element} {value} left out", **{element: rest})
            if plain == "Resource" and value.swapcase() != value:
                # Only an action is the same in any case. A resource in another case names something else.
                put(f"{element} {value} in another case", **{element: [*rest, value.swapcase()]})
    condition: dict[str, dict[str, Any]] = statement.get("Condition") or {}
    put("an exemption", Condition={**condition, "StringNotEqualsIfExists": {"aws:PrincipalTag/exempt": "true"}})
    if condition:
        put("no condition", Condition=...)
    for operator, keys in condition.items():
        others = {name: block for name, block in condition.items() if name != operator}
        if others:
            put(f"{operator} left out", Condition=others)
        if operator.startswith("ForAnyValue:"):
            renamed = operator.replace("ForAnyValue:", "ForAllValues:")
        elif operator.startswith("ForAllValues:"):
            renamed = operator.replace("ForAllValues:", "ForAnyValue:")
        else:
            renamed = f"{operator}IfExists"
        if renamed not in condition:
            put(f"{operator} as {renamed}", Condition={**others, renamed: keys})
        put(f"{operator} in another case", Condition={**others, operator.swapcase(): keys})
        for key, value in keys.items():
            values = as_list(value)
            beside = {name: held for name, held in keys.items() if name != key}

            def held_as(changed_keys: dict[str, Any], others: dict[str, Any] = others, operator: str = operator) -> Any:
                return {**others, operator: changed_keys}

            if beside:
                put(f"{operator} {key} left out", Condition=held_as(beside))
            put(f"{operator} {key} in another case", Condition=held_as({**beside, key.swapcase(): value}))
            put(f"{operator} {key} with one more value", Condition=held_as({**beside, key: [*values, "another"]}))
            for index, item in enumerate(values):
                rest = values[:index] + values[index + 1 :]
                put(f"{operator} {key} {item} with a space", Condition=held_as({**beside, key: [*rest, f"{item} "]}))
                if item.swapcase() != item:
                    put(
                        f"{operator} {key} {item} in another case",
                        Condition=held_as({**beside, key: [*rest, item.swapcase()]}),
                    )
                if rest:
                    put(f"{operator} {key} {item} left out", Condition=held_as({**beside, key: rest}))
    return found


@pytest.mark.parametrize("name", sorted(GUARDS))
def test_every_change_of_one_thing_a_statement_says_makes_it_another_statement(name):
    """Nothing is compared loosely: not a value, a key, an operator, a resource, an action or the effect."""
    looked_for = GUARDS[name]
    total, tried = len(looked_for.statements), 0
    for index, (sid, statement) in enumerate(zip(looked_for.sids, looked_for.statements, strict=True)):
        was = tenant_guard.normalise(statement)
        for what, other in single_changes(statement):
            assert tenant_guard.normalise(other) not in (None, was), (sid, what)
            statements = [*looked_for.statements[:index], other, *looked_for.statements[index + 1 :]]
            status = tenant_guard.evaluate([on("account", guard(*statements))], AT, guard=looked_for)
            assert (status.state, status.policy_name, status.attached_to) == (NOT_FOUND, None, None), (sid, what)
            assert status.detail == (
                f"{total - 1} of the guard's {total} statements were found in the 1 service control policy that was "
                f"read. Found under the guard's name but not equal to the guard's statement: {sid}. "
                "A statement that was changed is not counted."
            ), (sid, what)
            tried += 1
    # Not an empty loop: each statement was changed in several ways, each condition value among them.
    values = sum(
        len(as_list(held))
        for statement in looked_for.statements
        for keys in (statement.get("Condition") or {}).values()
        for held in keys.values()
    )
    assert tried >= 5 * total + 2 * values
    # Twin: the statements as they are.
    whole = tenant_guard.evaluate([on("account", guard(*looked_for.statements))], AT, guard=looked_for)
    assert whole.state == VERIFIED


@pytest.mark.parametrize("name", sorted(GUARDS))
def test_verified_is_every_statement_on_the_account_or_above_it_and_one_fewer_is_not(name, monkeypatch):
    """Through the reads of AWS Organizations: on the account, on its unit, on the root, and spread over them."""
    looked_for = GUARDS[name]
    monkeypatch.setattr(tenant_guard, "load_guard", lambda: looked_for)
    statements, total = list(looked_for.statements), len(looked_for.statements)
    for target, level in ((CELL_ACCOUNT, "account"), ("ou-ab12-workloads", "ou"), ("r-ab12", "root")):
        organization = FakeOrganization(CELL_ACCOUNT)
        organization.attach(target, "p-guard0001", POLICY_NAME, guard(*statements))
        status = organizations.guard_status(organization, CELL_ACCOUNT, AT)
        assert status == tenant_guard.Status(VERIFIED, AT, POLICY_NAME, level, None)
        # One statement fewer, whichever it is: not found, and the one that is missing is named.
        for index, sid in enumerate(looked_for.sids):
            fewer = FakeOrganization(CELL_ACCOUNT)
            fewer.attach(target, "p-guard0001", POLICY_NAME, guard(*statements[:index], *statements[index + 1 :]))
            status = organizations.guard_status(fewer, CELL_ACCOUNT, AT)
            assert (status.state, status.policy_name, status.attached_to) == (NOT_FOUND, None, None)
            assert status.detail == (
                f"{total - 1} of the guard's {total} statements were found in the 1 service control policy that "
                f"was read. Not found: {sid}."
            )
    # Spread over the account and the root, the last statement alone above: every statement is still there.
    spread = FakeOrganization(CELL_ACCOUNT)
    spread.attach(CELL_ACCOUNT, "p-most000001", "Most", guard(*statements[:-1]))
    spread.attach("r-ab12", "p-last000001", "Last", guard(statements[-1]))
    status = organizations.guard_status(spread, CELL_ACCOUNT, AT)
    assert (status.state, status.policy_name, status.attached_to) == (VERIFIED, "Most", "account")
    assert status.detail == "The guard's statements are spread over 2 policies."
    # The statement that is missing on the account is not made up for by one that only carries its name.
    renamed = {**statements[0], "Sid": looked_for.sids[-1]}
    spread.attached["r-ab12"] = []
    spread.attach("r-ab12", "p-last000001", "Last", guard(renamed))
    assert organizations.guard_status(spread, CELL_ACCOUNT, AT).state == NOT_FOUND


def test_an_action_written_in_letters_outside_ascii_is_not_the_guards_action():
    """``str.lower`` folds the Kelvin sign onto ``k``. AWS IAM does not: such a name is no action of the service."""
    kelvin = "\u212a"  # the Kelvin sign, which looks like the letter K
    assert kelvin != "K" and kelvin.lower() == "k"
    for looked_for in GUARDS.values():
        for index, (sid, statement) in enumerate(zip(looked_for.sids, looked_for.statements, strict=True)):
            actions = as_list(statement.get("Action") or statement.get("NotAction"))
            if not any("k" in action for action in actions):
                continue
            element = "Action" if "Action" in statement else "NotAction"
            other = {**statement, element: [action.replace("k", kelvin) for action in actions]}
            assert tenant_guard.normalise(other) not in (None, tenant_guard.normalise(statement)), sid
            statements = [*looked_for.statements[:index], other, *looked_for.statements[index + 1 :]]
            status = tenant_guard.evaluate([on("account", guard(*statements))], AT, guard=looked_for)
            assert status.state == NOT_FOUND and f"not equal to the guard's statement: {sid}." in status.detail
            # Twin: the same actions in upper and in mixed case are the guard's, as IAM reads them.
            for cased in (str.upper, str.lower, str.swapcase):
                same = {**statement, element: [cased(action) for action in actions]}
                assert tenant_guard.normalise(same) == tenant_guard.normalise(statement), sid
    assert any("k" in json.dumps(statement.get("Action")) for statement in FORM_STATEMENTS)
    # A name that is not ASCII is left as it is written, and is still equal to itself.
    odd = {**FORM_STATEMENTS[2], "Action": f"bedroc{kelvin}-agentcore:TagResource"}
    assert tenant_guard.normalise(odd) == tenant_guard.normalise(copy.deepcopy(odd))


def twice(text: str, member: str, first: str) -> str:
    """A policy's text with one more member in front of one it holds: the same name twice in one object."""
    assert text.count(member) >= 1
    return text.replace(member, f"{first}, {member}", 1)


@pytest.mark.parametrize(
    ("member", "first"),
    [
        # What comes first is what a reader that keeps the first member would evaluate.
        ('"Effect": "Deny"', '"Effect": "Allow"'),
        ('"Resource": "*"', '"Resource": "arn:aws:bedrock-agentcore:*:*:memory/none"'),
        ('"Condition": {', '"Condition": {"StringEquals": {"aws:PrincipalTag/exempt": "true"}}'),
        ('"ForAnyValue:StringLike": {', '"ForAnyValue:StringLike": {"aws:TagKeys": ["nothing"]}'),
        ('"aws:TagKeys": [', '"aws:TagKeys": ["nothing"]'),
        ('"Statement": [', '"Statement": []'),
        ('"Version": "2012-10-17"', '"Version": "2008-10-17"'),
    ],
)
def test_a_policy_text_that_holds_a_name_twice_is_never_read_as_the_guard(member, first):
    """``json.loads`` keeps the last of two members with one name. What evaluates the policy may keep the first."""
    text = guard(*FORM_STATEMENTS)
    doubled = twice(text, member, first)
    assert json.loads(doubled) == json.loads(text)  # read without the check, the two are one policy
    status = evaluate([on("account", doubled)], guard=FORMS)
    assert (status.state, status.policy_name, status.attached_to) == (NOT_FOUND, None, None)
    assert status.detail == (
        "0 of the guard's 3 statements were found in the 1 service control policy that was read. Not found: "
        + ", ".join(FORM_SIDS)
        + ". 1 of the policies could not be parsed."
    )
    # A policy beside it that holds the guard is still found: the other one is counted as not parsed.
    beside = evaluate([on("account", doubled, "Doubled"), on("ou", text)], guard=FORMS)
    assert (beside.state, beside.policy_name, beside.attached_to) == (VERIFIED, POLICY_NAME, "ou")
    # Twin: the same text with each name once.
    assert evaluate([on("account", text)], guard=FORMS).state == VERIFIED
    # And through the reads of AWS Organizations.
    organization = FakeOrganization(CELL_ACCOUNT)
    organization.attach(CELL_ACCOUNT, "p-guard0001", POLICY_NAME, doubled)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tenant_guard, "load_guard", lambda: FORMS)
        assert organizations.guard_status(organization, CELL_ACCOUNT, AT).state == NOT_FOUND


def test_a_file_that_holds_a_name_twice_is_refused(tmp_path):
    text = json.dumps(vector(statements=FORM_STATEMENTS))
    for member, first in (
        ('"statements": [', '"statements": []'),
        ('"Effect": "Deny"', '"Effect": "Allow"'),
        ('"tagKey": "tenant-id"', '"tagKey": "tenant"'),
        ('"aws:TagKeys": [', '"aws:TagKeys": ["nothing"]'),
    ):
        file = tmp_path / "doubled.json"
        file.write_text(twice(text, member, first), encoding="utf-8")
        assert json.loads(file.read_text(encoding="utf-8")) == json.loads(text)
        with pytest.raises(GuardFileError, match="it holds a name twice in one object"):
            tenant_guard.load_file(file)
    # Twin: the same file with each name once is the guard.
    file = tmp_path / "once.json"
    file.write_text(text, encoding="utf-8")
    assert tenant_guard.load_file(file).statements == FORMS.statements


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
