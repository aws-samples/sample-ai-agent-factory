"""The rendered `workstream` document allows the calls a release found missing.

A release in December 2026 deployed the Workload stages through a hand-made
CloudFormation execution policy that was narrower than the rendered
`workstream` document. That policy had to be widened four times, each time
for calls CloudFormation makes for a resource this blueprint declares. The
four sets below are those calls, with the resources they are made on.

An account bootstrapped as the README describes holds the rendered document,
which allows every one of them without a condition. These tests pin that, so
that narrowing the document later cannot bring the same failures back
unnoticed. They say nothing about a hand-made policy: whoever writes one has
to carry the same calls (README 6.3).

The same hand-made policy carried two further additions. One is for the waiter
state machines of two custom resource providers; the rendered document allows
it, and it is pinned in the same way. The other allowed changing the
permissions boundary of a role that already exists. The rendered `workstream`
and `platform` documents allow that on no resource, on purpose, and a test pins
that they stay so. docs/LOCAL_SOURCE_DEPLOYMENT.md names the options that need
the call, and the last test holds that document against the source.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "pipelines" / "bootstrap" / "render-cfn-execution-policy.py"
REGION = "eu-west-1"
WORKSTREAM = "222222222222"
PLATFORM = "111111111111"
CONNECTION = "arn:aws:codeconnections:us-west-2:111111111111:connection/example"

RUNTIMES = f"arn:aws:bedrock-agentcore:{REGION}:{WORKSTREAM}:runtime/*"
IDENTITY_DIRECTORY = (
    f"arn:aws:bedrock-agentcore:{REGION}:{WORKSTREAM}:workload-identity-directory/default"
)
# apps/workload-account/lib/d03-workstream-runtime-memory-stack.ts names the
# role `AgenticAI-D03-<env>-<tenant>-<agent>-imgscan`.
IMAGE_SCAN_ROLE = f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-D03-prod-demo-primary-imgscan"
TAG_LIFECYCLE = [
    "bedrock-agentcore:TagResource",
    "bedrock-agentcore:UntagResource",
    "bedrock-agentcore:ListTagsForResource",
]

RELEASE_REPAIRS = {
    # The production image scan role is created with its own purpose boundary
    # and the AWS managed basic execution policy attached.
    "image scan role": {
        IMAGE_SCAN_ROLE: [
            "iam:CreateRole",
            "iam:DeleteRole",
            "iam:PutRolePolicy",
            "iam:DeleteRolePolicy",
            "iam:UpdateRole",
            "iam:UpdateRoleDescription",
            "iam:UpdateAssumeRolePolicy",
            "iam:AttachRolePolicy",
            "iam:DetachRolePolicy",
        ],
    },
    # Creating a Runtime calls CreateAgentRuntimeEndpoint on the family, and
    # deleting one (a rollback does) calls DeleteWorkloadIdentity on the default
    # directory as well as on the identity itself.
    "runtime endpoint lifecycle": {
        RUNTIMES: ["bedrock-agentcore:CreateAgentRuntimeEndpoint"],
        IDENTITY_DIRECTORY: ["bedrock-agentcore:DeleteWorkloadIdentity"],
    },
    # AgentCore authorizes the tags of a create as TagResource on the resource
    # family taken literally (`runtime/*`), so a statement that names the
    # blueprint's own Runtimes does not cover it.
    "runtime tagging lifecycle": {RUNTIMES: TAG_LIFECYCLE},
    "workload identity directory tagging": {IDENTITY_DIRECTORY: TAG_LIFECYCLE},
}

# A custom resource provider that has an isComplete handler gets a waiter state
# machine from the CDK provider framework. The framework gives it no name, so
# CloudFormation names it after its logical id, which begins with the
# provider's construct id. The two providers the hand-made policy named are
# `TargetDeleteBarrierProvider`
# (apps/platform-account/lib/d03-workstream-gateway-stack.ts) and
# `AgentImageScanGateProvider`
# (apps/workload-account/lib/d03-workstream-runtime-memory-stack.ts).
PROVIDER_WAITERS = [
    f"arn:aws:states:{REGION}:{WORKSTREAM}:stateMachine:{provider}waiterstatemachine*"
    for provider in ("TargetDeleteBarrierProvider", "AgentImageScanGateProvider")
]
STATE_MACHINE_LIFECYCLE = [
    "states:CreateStateMachine",
    "states:DescribeStateMachine",
    "states:UpdateStateMachine",
    "states:DeleteStateMachine",
    "states:TagResource",
    "states:UntagResource",
    "states:ListTagsForResource",
]

BOUNDARY_CHANGES = ["iam:PutRolePermissionsBoundary", "iam:DeleteRolePermissionsBoundary"]

# Every place where the source gives one role a permissions boundary of its
# own, in place of the one the role shares with others
# (`PermissionsBoundary.of(role).apply(...)`), and how often the file does so.
OWN_BOUNDARY_SOURCES = {
    "apps/workload-account/lib/d03-workstream-registry-roles-stack.ts": 1,
    "apps/workload-account/lib/d03-workstream-runtime-memory-stack.ts": 2,
    "packages/platform-inference-gateway/src/platform-inference-gateway-construct.ts": 1,
    "pipelines/workload-pipeline-stack.ts": 1,
}
# Three of the five are options that act on a role which exists without the
# option: the option, the file that reads it and the role name as that file
# writes it. The artifact cleanup role has no name in the source. The other two
# places, both in the runtime and memory stack, are not options of that kind:
# the identity provisioner role exists only with its option, and the production
# image scan role gets its boundary without an option whenever the bootstrap is
# isolated.
OPTIONS_THAT_REPLACE_A_BOUNDARY = {
    "agenticai/gatewayAdminBoundary": (
        "apps/workload-account/lib/d03-workstream-registry-roles-stack.ts",
        "AgenticAI-D03-${props.envName}-GatewayAdmin",
    ),
    "agenticai/inferenceGatewayRoleBoundary": (
        "packages/platform-inference-gateway/src/platform-inference-gateway-construct.ts",
        "AgenticAI-InferenceGateway-${props.envName}",
    ),
    "agenticai/artifactCleanupRoleBoundaryName": ("pipelines/workload-pipeline-stack.ts", None),
}
DEPLOYMENT_DOCUMENT = ROOT / "docs" / "LOCAL_SOURCE_DEPLOYMENT.md"


def render_workstream() -> dict:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "workstream", "--account-id", WORKSTREAM, "--region", REGION],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def render_platform() -> dict:
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "platform",
            "--account-id",
            PLATFORM,
            "--region",
            REGION,
            "--target-account-id",
            WORKSTREAM,
            "--connection-arn",
            CONNECTION,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def as_list(value: object) -> list:
    return value if isinstance(value, list) else [value]


def pattern_matches(pattern: str, text: str) -> bool:
    """IAM wildcard match; a `*` or `?` in `text` is an ordinary character."""
    expression = "".join(
        ".*" if char == "*" else "." if char == "?" else re.escape(char) for char in pattern
    )
    return re.fullmatch(expression, text, flags=re.DOTALL) is not None


def covers(granted: str, needed: str) -> bool:
    """Whether the granted resource pattern holds every ARN `needed` stands for."""
    if "*" not in needed and "?" not in needed:
        return pattern_matches(granted, needed)
    # A family such as `runtime/*` is covered only by a pattern that is as
    # wide: `*` itself, the same family, or a wildcard prefix of it.
    return granted == needed or (
        granted.endswith("*")
        and "*" not in granted[:-1]
        and "?" not in granted
        and needed.startswith(granted[:-1])
    )


def allowing_statements(policy: dict, action: str, resource: str) -> list[dict]:
    return [
        statement
        for statement in policy["Statement"]
        if statement["Effect"] == "Allow"
        and "Condition" not in statement
        and "NotAction" not in statement
        and "NotResource" not in statement
        and any(
            pattern_matches(pattern.lower(), action.lower())
            for pattern in as_list(statement["Action"])
        )
        and any(covers(pattern, resource) for pattern in as_list(statement["Resource"]))
    ]


def statements_granting(policy: dict, action: str) -> list[dict]:
    """Allow statements that grant `action` on any resource, with or without a condition."""
    wanted = action.lower()
    granting = []
    for statement in policy["Statement"]:
        if statement["Effect"] != "Allow":
            continue
        if "NotAction" in statement:
            # An Allow with NotAction grants every action it does not name.
            grants = not any(
                pattern_matches(pattern.lower(), wanted)
                for pattern in as_list(statement["NotAction"])
            )
        else:
            grants = any(
                pattern_matches(pattern.lower(), wanted) for pattern in as_list(statement["Action"])
            )
        if grants:
            granting.append(statement)
    return granting


def blueprint_sources() -> list[Path]:
    """The blueprint's TypeScript sources, without tests and installed packages."""
    sources = []
    for directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [
            name
            for name in subdirectories
            if name not in ("node_modules", "dist", "tests", "docs")
            and not name.startswith((".", "cdk.out"))
        ]
        sources += [
            Path(directory) / name
            for name in files
            if name.endswith(".ts") and not name.endswith((".test.ts", ".d.ts"))
        ]
    return sources


@pytest.mark.parametrize("repair", sorted(RELEASE_REPAIRS))
def test_workstream_document_allows_the_calls_of_each_release_repair(repair: str) -> None:
    policy = render_workstream()
    assert all(statement["Effect"] == "Allow" for statement in policy["Statement"])
    missing = [
        (action, resource)
        for resource, needed in RELEASE_REPAIRS[repair].items()
        for action in needed
        if not allowing_statements(policy, action, resource)
    ]
    assert missing == []


def test_the_coverage_check_refuses_a_grant_that_names_only_the_blueprint_runtimes() -> None:
    # The shape of the failure: a statement scoped to named Runtimes looks
    # sufficient and is not, because the service asks for the whole family.
    named = f"arn:aws:bedrock-agentcore:{REGION}:{WORKSTREAM}:runtime/AgenticAI_D03_*"
    narrow = {
        "Statement": [
            {"Effect": "Allow", "Action": "bedrock-agentcore:*", "Resource": named},
        ]
    }
    assert allowing_statements(narrow, "bedrock-agentcore:TagResource", RUNTIMES) == []
    assert covers("*", RUNTIMES)
    assert covers(RUNTIMES, RUNTIMES)
    assert covers(f"arn:aws:bedrock-agentcore:{REGION}:{WORKSTREAM}:*", RUNTIMES)
    assert not covers(named, RUNTIMES)
    assert covers(f"arn:aws:iam::{WORKSTREAM}:role/*AgenticAI*", IMAGE_SCAN_ROLE)
    assert not covers(f"arn:aws:iam::{WORKSTREAM}:role/cdk-*", IMAGE_SCAN_ROLE)


def test_workstream_document_allows_the_provider_waiter_state_machine_calls() -> None:
    """The fifth set: the waiter state machines of two custom resource providers.

    The narrower hand-made policy needed these calls too, and carried them in a
    statement of its own: the Step Functions lifecycle and tag calls on the two
    state machines. The rendered document allows them like the four sets above.
    """
    policy = render_workstream()
    missing = [
        (action, resource)
        for resource in PROVIDER_WAITERS
        for action in STATE_MACHINE_LIFECYCLE
        if not allowing_statements(policy, action, resource)
    ]
    assert missing == []


def test_workstream_and_platform_documents_allow_no_change_of_a_role_boundary() -> None:
    """Neither document lets its execution role change or remove a role's boundary.

    The hand-made policy came to allow `iam:PutRolePermissionsBoundary` on one
    role that already existed. The rendered `workstream` and `platform`
    documents leave that out on purpose: under them a role can be given a
    boundary only when it is created, and no statement allows putting a
    boundary on an existing role or removing one, on any resource, with or
    without a condition. docs/LOCAL_SOURCE_DEPLOYMENT.md names the options that
    need the call.
    """
    # The check first: it finds a grant however the statement writes it.
    put = "iam:PutRolePermissionsBoundary"
    role = f"arn:aws:iam::{WORKSTREAM}:role/AgenticAI-D03-nonprod-GatewayAdmin"
    boundary = f"arn:aws:iam::{WORKSTREAM}:policy/Example-RoleBoundary"
    granting = [
        {"Effect": "Allow", "Action": put, "Resource": role},
        {"Effect": "Allow", "Action": ["iam:GetRole", put.upper()], "Resource": role},
        {"Effect": "Allow", "Action": put.lower(), "Resource": role},
        {"Effect": "Allow", "Action": "iam:Put*", "Resource": "*"},
        {"Effect": "Allow", "Action": "iam:*", "Resource": "*"},
        {"Effect": "Allow", "Action": "*", "Resource": "*"},
        {
            "Effect": "Allow",
            "Action": put,
            "Resource": role,
            "Condition": {"ArnEquals": {"iam:PermissionsBoundary": boundary}},
        },
        {"Effect": "Allow", "NotAction": "iam:DeleteRole", "Resource": "*"},
    ]
    not_granting = [
        {"Effect": "Allow", "Action": ["iam:CreateRole", "iam:PutRolePolicy"], "Resource": "*"},
        {"Effect": "Allow", "NotAction": ["s3:*", "iam:*"], "Resource": "*"},
        {"Effect": "Deny", "Action": put, "Resource": "*"},
    ]
    for statement in granting:
        assert statements_granting({"Statement": [statement]}, put) == [statement]
    for statement in not_granting:
        assert statements_granting({"Statement": [statement]}, put) == []

    granted = [
        (name, action, statement.get("Sid"))
        for name, policy in (("workstream", render_workstream()), ("platform", render_platform()))
        for action in BOUNDARY_CHANGES
        for statement in statements_granting(policy, action)
    ]
    assert granted == []


def test_the_deployment_document_names_each_option_that_replaces_a_role_boundary() -> None:
    """docs/LOCAL_SOURCE_DEPLOYMENT.md and the source name the same options.

    The document tells whoever writes an execution policy by hand which options
    make CloudFormation change the boundary of a role that already exists. It
    is right only while the source has those options and no other, so both are
    read here. A place where the source newly gives one role a boundary of its
    own fails this test until someone has read whether that role exists without
    it and, if it does, has named the option in the document and above.
    """
    overrides = {}
    for path in blueprint_sources():
        count = len(re.findall(r"PermissionsBoundary\.of\(", path.read_text(encoding="utf-8")))
        if count:
            overrides[path.relative_to(ROOT).as_posix()] = count
    assert overrides == OWN_BOUNDARY_SOURCES

    document = " ".join(DEPLOYMENT_DOCUMENT.read_text(encoding="utf-8").split())
    for option, (path, role_name) in OPTIONS_THAT_REPLACE_A_BOUNDARY.items():
        source = (ROOT / path).read_text(encoding="utf-8")
        # The file reads the option, refuses the standard bootstrap qualifier and
        # only then puts the boundary on the role.
        read = source.find(f'"{option}"')
        if read == -1:
            read = source.find(f"'{option}'")
        refused = source.find("hnb659fds", read)
        applied = source.find("PermissionsBoundary.of(", refused)
        assert -1 < read < refused < applied, option
        assert f"`{option}" in document, option
        if role_name is not None:
            assert f"`{role_name}`" in source, option
            in_document = role_name.replace("${props.envName}", "<env>")
            assert f"`{in_document}`" in document, option
    # The `workload-inference` stage gives the inference gateway another
    # environment name, so its role has another name.
    entry_point = (ROOT / "bin" / "agentic-ai-platform.ts").read_text(encoding="utf-8")
    stage = entry_point.find('case "workload-inference":')
    assert -1 < stage < entry_point.find("envName: `workload-${envName}`,", stage)
    assert (
        "`AgenticAI-InferenceGateway-workload-<env>` in the `workload-inference` stage"
        in document
    )
    assert "`iam:PutRolePermissionsBoundary`" in document
    assert f"`tests/bootstrap/{Path(__file__).name}`" in document
