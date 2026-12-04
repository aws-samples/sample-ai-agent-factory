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
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "pipelines" / "bootstrap" / "render-cfn-execution-policy.py"
REGION = "eu-west-1"
WORKSTREAM = "222222222222"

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


def render_workstream() -> dict:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "workstream", "--account-id", WORKSTREAM, "--region", REGION],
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
