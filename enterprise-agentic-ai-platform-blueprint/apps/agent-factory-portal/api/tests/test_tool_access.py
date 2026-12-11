# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Effective access per tool (``GET /agents/{id}/tool-access``): one layer, and nothing guessed.

1. The grammar: ``parse_permit`` reads what the blueprint's compiler emits, and nothing else.
2. The policy engine as it was read: which policies decide, and when no verdict is given.
3. The decision table, each row beside its twin.
4. Through the application: the answer, what is read for it, and what a caller who does not
   hold the gateway's tenant gets.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from portal_api.aws import agentcore
from portal_api.config import load_settings
from portal_api.mappers import mcp as mcp_mapper
from portal_api.mappers import registry as registry_mapper
from portal_api.mappers import tool_access
from portal_api.mappers.agents import GatewayLink
from portal_api.mappers.mcp import REFERENCE_NOTE, GatewayEntry
from portal_api.mappers.tool_access import IAM_ROLE, OAUTH_USER, Permit, assumed_role_principal, parse_permit
from portal_api.models.wire import CedarPolicyRow, CedarPolicySet
from portal_api.read_scope import as_reference
from tests import read_scope_world as w
from tests.conftest import BASE_ENV, CELL_ACCOUNT, ENGINE_ARN, GATEWAY_ARN, GATEWAY_URL, T0, tool_record
from tests.fakes import client_error
from tests.read_scope_world import World

ROOT = Path(__file__).resolve().parent.parent
COMPILER = ROOT.parents[2] / "packages" / "platform-tool-catalogue" / "src" / "tool-catalogue.ts"
VECTORS_FILE = ROOT / "tests" / "fixtures" / "agentcore-permit-vectors.json"
GENERATOR = VECTORS_FILE.with_suffix(".mjs")
VECTORS = json.loads(VECTORS_FILE.read_text(encoding="utf-8"))["vectors"]

CELL = load_settings(BASE_ENV).cells[0]
ROLE = f"arn:aws:iam::{CELL_ACCOUNT}:role/AgenticAI-Runtime-ws1-travel"
BACKSLASH = "\\"
ECHO, PING = "target-tool-echo___tool-echo", "target-tool-ping___tool-ping"


# --- how the compiler writes a permit, for the tests below -------------------------------------------


def permit(principal: str, action: str, gateway_arn: str = GATEWAY_ARN, condition: str | None = None) -> str:
    """One permit, written as ``agentCorePermit`` writes it."""
    lines = [
        "permit(",
        f"  {principal},",
        f'  action == AgentCore::Action::"{action}",',
        f'  resource == AgentCore::Gateway::"{gateway_arn}"',
        ")",
    ]
    if condition:
        lines.append(f"when {{ {condition} }};")
    else:
        lines[-1] += ";"
    return "\n".join(lines)


def for_role(action: str, role_name: str = "AgenticAI-Runtime-ws1-travel", **options: Any) -> str:
    account = options.pop("account", CELL_ACCOUNT)
    principal = f'principal == AgentCore::IamEntity::"arn:aws:sts::{account}:assumed-role/{role_name}"'
    return permit(principal, action, **options)


def group_condition(*groups: str) -> str:
    return " || ".join(
        f'(principal.hasTag("cognito:groups") && '
        f'principal.getTag("cognito:groups") like "*{BACKSLASH}"{group}{BACKSLASH}"*")'
        for group in groups
    )


def for_users(action: str, *groups: str, **options: Any) -> str:
    return permit("principal is AgentCore::OAuthUser", action, condition=group_condition(*groups) or None, **options)


def expected(vector: dict[str, Any]) -> list[Permit]:
    return [
        Permit(
            kind=item["kind"],
            action=item["action"],
            gateway_arn=item["gatewayArn"],
            principal=item["principal"],
            groups=tuple(item["groups"]),
        )
        for item in vector["permits"]
    ]


# --- 1. the grammar ------------------------------------------------------------------------------------


@pytest.mark.parametrize("vector", VECTORS, ids=[v["name"] for v in VECTORS])
def test_a_statement_of_the_compiler_is_read_as_the_permits_it_was_compiled_from(vector):
    statement = vector["statement"]
    assert parse_permit(statement) == expected(vector)
    # White space between tokens is free, as it is in Cedar: on one line, with Windows line ends
    # and a last line break, and with no space where none is needed.
    assert parse_permit(" ".join(statement.split())) == expected(vector)
    assert parse_permit("\r\n" + statement.replace("\n", "\r\n") + "\r\n") == expected(vector)
    assert parse_permit(statement.replace("\n", "").replace("  ", "").replace(" == ", "==")) == expected(vector)


def test_the_vectors_hold_every_form_the_compiler_emits():
    kinds = {permit_["kind"] for vector in VECTORS for permit_ in vector["permits"]}
    assert kinds == {IAM_ROLE, OAUTH_USER}
    assert any(len(vector["permits"]) > 1 for vector in VECTORS)  # one statement, several permits
    grouped = [len(p["groups"]) for vector in VECTORS for p in vector["permits"] if p["kind"] == OAUTH_USER]
    assert {0, 1, 3} <= set(grouped)
    assert {vector["authorizerType"] for vector in VECTORS} == {"AWS_IAM", "CUSTOM_JWT"}
    # The helpers of this file write a permit exactly as the compiler does.
    assert for_role(ECHO) == VECTORS[0]["statement"]
    by_name = {vector["name"]: vector["statement"] for vector in VECTORS}
    assert for_users(ECHO) == by_name["JWT, every authenticated user: tool-echo"]
    assert for_users(ECHO, "retail-developers") == by_name["JWT, one group: tool-echo"]
    assert for_users(ECHO, "retail-developers", "finance.eu", "a+b=c,d@e_f") == by_name["JWT, three groups: tool-echo"]


def _node() -> str | None:
    """A Node.js that reads TypeScript by removing its types (22.6 or later), or ``None``."""
    node = shutil.which("node")
    if node is None:
        return None
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=False).stdout  # noqa: S603
    match = re.fullmatch(r"v([0-9]+)\.([0-9]+)\..*", version.strip())
    return node if match and (int(match[1]), int(match[2])) >= (22, 6) else None


def test_the_vectors_are_what_the_compiler_emits_today():
    """The compiler itself is run, where that is possible, and must write the file the tests above read."""
    node = _node()
    if node is None:
        pytest.skip("needs Node.js 22.6 or later to run the blueprint's compiler")
    command = [node, "--experimental-strip-types", "--no-warnings", str(GENERATOR), str(COMPILER)]
    result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=120)  # noqa: S603
    cannot_load = ("bad option", "ERR_UNKNOWN_FILE_EXTENSION", "ERR_UNSUPPORTED_TYPESCRIPT_SYNTAX")
    if result.returncode != 0 and any(marker in result.stderr for marker in cannot_load):
        pytest.skip("this Node.js cannot load the compiler's TypeScript source")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == json.loads(VECTORS_FILE.read_text(encoding="utf-8")), (
        "the compiler emits other statements than tests/fixtures/agentcore-permit-vectors.json holds: "
        "write the file again (see agentcore-permit-vectors.mjs) and check parse_permit against it"
    )


def test_the_compiler_still_writes_the_templates_the_grammar_was_ported_from():
    """A change to one of these lines of the compiler fails here, on purpose: the port must follow."""
    source = COMPILER.read_text(encoding="utf-8")
    templates = (
        '    "permit(",',
        "    `  ${principal},`,",
        '    `  action == AgentCore::Action::"${action}",`,',
        '    `  resource == AgentCore::Gateway::"${gatewayArn}"`,',
        "    statement.push(`when { ${condition} };`);",
        '    statement[statement.length - 1] += ";";',
        '  return statement.join("\\n");',
        '            `principal == AgentCore::IamEntity::"${principal}"`,',
        '            "principal is AgentCore::OAuthUser",',
        '          const quotedGroup = `${slash}"${group}${slash}"`;',
        '            `(principal.hasTag("cognito:groups") && ` +',
        '            `principal.getTag("cognito:groups") like "*${quotedGroup}*")`',
        '            groupConditions.join(" || "),',
        '        statement: statements.join("\\n\\n"),',
        "  return `arn:${partition}:sts::${accountId}:assumed-role/${roleName}`;",
        "  /^arn:(aws|aws-us-gov|aws-cn):iam::(\\d{12}):role\\/([A-Za-z0-9+=,.@_-]{1,64})$/;",
        "const COGNITO_GROUP_REGEX = /^[A-Za-z0-9_+=,.@-]{1,128}$/;",
        '    /["\\\\\\r\\n]/.test(value)',
        '  if (gatewayArn.includes("*")) {',
    )
    for template in templates:
        assert template in source, template
    # The definition and its three callers: a fourth caller would be a form the port does not know.
    assert source.count("agentCorePermit(") == 4
    # Twin: the check reads the real file and is not passing on an empty one.
    assert "export function composeAgentCorePolicyDefinitions(" in source and len(source) > 10_000


IAM = VECTORS[0]["statement"]
ANY_USER = for_users(ECHO)
ONE_GROUP = for_users(ECHO, "retail-developers")
ROLE_SESSION = f"arn:aws:sts::{CELL_ACCOUNT}:assumed-role/AgenticAI-Runtime-ws1-travel"
NOT_PERMITS = {
    "a forbid": IAM.replace("permit(", "forbid(", 1),
    "a forbid after the permit": IAM + "\n\nforbid(principal, action, resource);",
    "a forbid before the permit": "forbid(principal, action, resource);\n\n" + IAM,
    "a permit for everything": "permit(principal, action, resource);",
    "any principal": IAM.replace(f'principal == AgentCore::IamEntity::"{ROLE_SESSION}"', "principal"),
    "principal in a group": IAM.replace("principal ==", "principal in"),
    "every role": IAM.replace(
        f'principal == AgentCore::IamEntity::"{ROLE_SESSION}"', "principal is AgentCore::IamEntity"
    ),
    "a role's own ARN": IAM.replace(ROLE_SESSION, ROLE),
    "a role session with its session name": IAM.replace(ROLE_SESSION, ROLE_SESSION + "/session-1"),
    "a user": IAM.replace(ROLE_SESSION, f"arn:aws:iam::{CELL_ACCOUNT}:user/alice"),
    "a wildcard in the role": IAM.replace("AgenticAI-Runtime-ws1-travel", "AgenticAI-*"),
    "a partition the compiler does not know": IAM.replace("arn:aws:sts", "arn:aws-iso:sts"),
    "another principal type": IAM.replace("AgentCore::IamEntity", "AgentCore::Service"),
    "another action namespace": IAM.replace("AgentCore::Action::", "Action::"),
    "an action in a set": IAM.replace(
        f'action == AgentCore::Action::"{ECHO}"', f'action in [AgentCore::Action::"{ECHO}"]'
    ),
    "any action": IAM.replace(f'action == AgentCore::Action::"{ECHO}"', "action"),
    "an empty action": IAM.replace(ECHO, ""),
    "a wildcard resource": IAM.replace("gateway/ws1-tools-abcdefghij", "gateway/*"),
    "any resource": IAM.replace(f'resource == AgentCore::Gateway::"{GATEWAY_ARN}"', "resource"),
    "another resource type": IAM.replace("AgentCore::Gateway::", "AgentCore::Target::"),
    "a condition on a permit that names a role": IAM[:-1] + "\nwhen { " + group_condition("admins") + " };",
    "an unless clause": ANY_USER[:-1] + '\nunless { principal.hasTag("blocked") };',
    "another condition": ANY_USER[:-1] + "\nwhen { context.input.amount < 100 };",
    "a second condition": ONE_GROUP[:-1] + " when { context.input.amount < 100 };",
    "a group matched without its quotes": ONE_GROUP.replace(f'{BACKSLASH}"', ""),
    "a group with a wildcard": ONE_GROUP.replace("retail-developers", "retail-*"),
    "a group test on another claim": ONE_GROUP.replace("cognito:groups", "groups"),
    "a group that only has to be absent": ONE_GROUP.replace('principal.hasTag("cognito:groups") && ', "!"),
    "conditions that must all hold": for_users(ECHO, "a", "b").replace(" || ", " && "),
    "a guardrail condition": ANY_USER[:-1] + "\nwhen guardrails { true };",
    "a comment": "// reviewed\n" + IAM,
    "an annotation": '@id("p1")\n' + IAM,
    "text after the permit": IAM + "\nand more",
    "no semicolon": IAM[:-1],
    "a quote inside the action": IAM.replace(ECHO, f'x{BACKSLASH}"y'),
    "another spelling of the keyword": IAM.replace("permit(", "Permit(", 1),
    "a space that is not ASCII": IAM.replace("permit(\n", "permit(\u00a0\n", 1),
    "nothing": "",
    "white space": " \n\t ",
}


@pytest.mark.parametrize("name", sorted(NOT_PERMITS))
def test_anything_but_the_compilers_permits_is_not_read(name):
    assert parse_permit(NOT_PERMITS[name]) is None
    # Twin: each of them was made from a statement that is read.
    assert parse_permit(IAM) and parse_permit(ANY_USER) and parse_permit(ONE_GROUP)
    assert NOT_PERMITS[name] not in (IAM, ANY_USER, ONE_GROUP)


def test_only_text_of_a_bounded_length_is_read():
    for value in (None, 7, b"permit", ["permit"], {"statement": IAM}):
        assert parse_permit(value) is None
    many = "\n\n".join(for_role(f"target-t{i}___t{i}") for i in range(300))
    assert len(many) < tool_access.MAX_STATEMENT and len(parse_permit(many) or []) == 300
    assert parse_permit(many + " " * tool_access.MAX_STATEMENT) is None


def test_a_group_is_named_once_and_in_the_order_it_was_written():
    (found,) = parse_permit(for_users(ECHO, "b", "a", "b")) or []
    assert found == Permit(OAUTH_USER, ECHO, GATEWAY_ARN, None, ("b", "a"))


@pytest.mark.parametrize(
    ("role_arn", "principal"),
    [
        (ROLE, ROLE_SESSION),
        # A role session's ARN never holds the role's path: the name is the last segment.
        (f"arn:aws:iam::{CELL_ACCOUNT}:role/service-role/AgenticAI-Runtime-ws1-travel", ROLE_SESSION),
        (
            f"arn:aws:iam::{CELL_ACCOUNT}:role/a/b/c/Name.1+2=3,4@5_6-7",
            f"arn:aws:sts::{CELL_ACCOUNT}:assumed-role/Name.1+2=3,4@5_6-7",
        ),
        ("arn:aws-us-gov:iam::555555555555:role/Gov", "arn:aws-us-gov:sts::555555555555:assumed-role/Gov"),
        ("arn:aws-cn:iam::555555555555:role/Cn", "arn:aws-cn:sts::555555555555:assumed-role/Cn"),
        (None, None),
        ("", None),
        (7, None),
        (f"arn:aws:iam::{CELL_ACCOUNT}:user/alice", None),
        (f"arn:aws:iam::{CELL_ACCOUNT}:role/", None),
        (f"arn:aws:iam::{CELL_ACCOUNT}:role/has space", None),
        (f"arn:aws:iam::{CELL_ACCOUNT}:role/trailing/", None),
        ("arn:aws:iam::4444:role/short-account", None),
        (f"arn:aws-iso:iam::{CELL_ACCOUNT}:role/Other", None),
        (ROLE + "\n", None),
        (ROLE_SESSION, None),
        (f"arn:aws:iam::{CELL_ACCOUNT}:role/" + "x" * 65, None),
    ],
)
def test_how_a_gateway_names_a_caller_that_runs_as_a_role(role_arn, principal):
    assert assumed_role_principal(role_arn) == principal


# --- the gateway and its policies, for the two sections below ------------------------------------------

TOOL_INDEX = registry_mapper.tool_index(
    [tool_record("tool-echo"), tool_record("tool-ping", status="DEPRECATED"), tool_record("tool-draft", status="DRAFT")]
)


def target(tool: str, index: int = 0) -> dict[str, Any]:
    """A Lambda target as the blueprint creates one: ``target-<tool>`` with the tool in an inline schema."""
    return {
        "targetId": f"TARGET{index:04d}",
        "name": f"target-{tool}",
        "status": "READY",
        "targetConfiguration": {
            "mcp": {"lambda": {"toolSchema": {"inlinePayload": [{"name": tool, "inputSchema": {"type": "object"}}]}}}
        },
    }


def gateway(
    mode: str | None = "ENFORCE",
    authorizer: str | None = "AWS_IAM",
    tools: tuple[str, ...] = ("tool-echo", "tool-ping"),
    targets: tuple[dict[str, Any], ...] = (),
) -> GatewayEntry:
    body: dict[str, Any] = {
        "gatewayArn": GATEWAY_ARN,
        "gatewayId": GATEWAY_ARN.rsplit("/", 1)[-1],
        "gatewayUrl": GATEWAY_URL,
        "name": "ws1-tools",
        "status": "READY",
        "protocolType": "MCP",
        "createdAt": T0,
        "updatedAt": T0,
    }
    if authorizer:
        body["authorizerType"] = authorizer
    if mode:
        body["policyEngineConfiguration"] = {"arn": ENGINE_ARN, "mode": mode}
    bundle = {
        "gateway": body,
        "targets": [*(target(tool, index) for index, tool in enumerate(tools)), *targets],
        "tags": {"tenant-id": "ws1"},
    }
    return mcp_mapper.gateway_entry(bundle, CELL, TOOL_INDEX)


def policy(
    policy_id: str, statement: str, *, status: str = "ACTIVE", mode: str | None = "ACTIVE", form: str = "cedar"
) -> dict[str, Any]:
    """A policy as ``ListPolicies`` returns one."""
    raw: dict[str, Any] = {
        "policyId": policy_id,
        "name": f"name_of_{policy_id}",
        "status": status,
        "definition": {form: {"statement": statement}},
    }
    if mode is not None:
        raw["enforcementMode"] = mode
    return raw


def engine(*policies: dict[str, Any], of: GatewayEntry | None = None) -> tool_access.Engine:
    return tool_access.read_engine(mcp_mapper.policy_set(of or gateway(), list(policies)))


LINK = GatewayLink(GATEWAY_ARN.rsplit("/", 1)[-1], GATEWAY_ARN, "registry", ("tool-echo", "tool-gone"))


def access(
    entry: GatewayEntry | None,
    *policies: dict[str, Any],
    role: str | None = ROLE,
    registered: bool = True,
    link: GatewayLink = LINK,
    read: tool_access.Engine | None = None,
) -> dict[str, Any]:
    """The answer for one gateway, as JSON. The engine is read from ``policies`` unless ``read`` is given."""
    engine_ = read if read is not None else (engine(*policies, of=entry) if entry is not None else None)
    return tool_access.gateway_access(link, entry, engine_, role, registered).model_dump()


def tools_of(answer: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {tool["tool_name"]: tool for tool in answer["tools"]}


def verdict(tool: dict[str, Any]) -> tuple[str, str, str, str | None]:
    return tool["policy"], tool["principal_match"], tool["effective"], tool["would_be"]


def code(tool: dict[str, Any]) -> str:
    (reason,) = tool["reasons"]
    assert reason["text"].endswith(".") and "\u2014" not in reason["text"]
    return reason["code"]


# --- 2. the policy engine as it was read ---------------------------------------------------------------


def test_an_engine_of_permits_is_read_as_its_permits_by_policy():
    read = engine(policy("p1", for_role(ECHO)), policy("p2", for_role(PING) + "\n\n" + for_role(PING, "Other")))
    assert read.blocked is None and read.warnings == ()
    assert [(policy_id, found.action, found.principal) for policy_id, found in read.permits] == [
        ("p1", ECHO, ROLE_SESSION),
        ("p2", PING, ROLE_SESSION),
        ("p2", PING, f"arn:aws:sts::{CELL_ACCOUNT}:assumed-role/Other"),
    ]
    # An engine with no policy is read too: it has no permit, and denies everything.
    assert engine() == tool_access.Engine()


@pytest.mark.parametrize(
    ("name", "unread"),
    [
        ("a forbid", policy("p9", NOT_PERMITS["a forbid"])),
        ("a permit of another form", policy("p9", "permit(principal, action, resource);")),
        ("a policy that is being created", policy("p9", for_role(PING), status="CREATING")),
        ("a policy whose update failed", policy("p9", for_role(PING), status="UPDATE_FAILED")),
        ("a policy with no status", {**policy("p9", for_role(PING)), "status": None}),
        ("a policy in a mode this analysis does not know", policy("p9", for_role(PING), mode="SHADOW")),
        ("a policy that is not written in Cedar", policy("p9", for_role(PING), form="policy")),
        ("a forbid that is not written in Cedar", policy("p9", NOT_PERMITS["a forbid"], form="policy")),
        (
            "a policy whose definition is a generated one",
            {**policy("p9", ""), "definition": {"policyGeneration": {"policyGenerationId": "gen-abcdefghij"}}},
        ),
        ("a policy with no statement", {**policy("p9", ""), "definition": {}}),
    ],
)
def test_one_policy_that_is_not_read_as_a_permit_leaves_no_verdict_for_any_tool(name, unread):
    read = engine(policy("p1", for_role(ECHO)), unread)
    assert read.permits == () and read.blocked is not None
    assert (read.blocked.policy, read.blocked.decision, read.blocked.code) == (
        "not_analysed",
        "unknown",
        "POLICY_NOT_ANALYSED",
    )
    assert read.blocked.policy_ids == ("p9",)
    assert read.blocked.text == (
        "The policy engine holds 1 policy that this analysis does not read (name_of_p9): a policy that is not in "
        "status ACTIVE, or one that is not a permit of the form the blueprint compiles. A forbid overrides every "
        "permit, so nothing is concluded for the tools of this gateway."
    )
    # Twin: without it the engine is read.
    assert engine(policy("p1", for_role(ECHO))).blocked is None


def test_a_statement_in_the_services_own_policy_language_is_shown_and_still_not_analysed():
    """POLICY-1. Its statement is now in the row, and reads like a permit the blueprint compiles. It is not Cedar."""
    stored = policy("p9", for_role(PING), form="policy")
    (row,) = mcp_mapper.policy_set(gateway(), [stored]).policies
    assert (row.cedar_text, row.effect, row.definition_form) == (for_role(PING), "allow", "policy")
    assert tool_access.parse_permit(row.cedar_text) is not None  # as text it is one of the three forms
    read = engine(policy("p1", for_role(ECHO)), stored)
    assert read.permits == () and read.blocked is not None and read.blocked.code == "POLICY_NOT_ANALYSED"
    tools = tools_of(access(gateway(), policy("p1", for_role(ECHO)), stored))
    assert [verdict(tool) for tool in tools.values()] == [("not_analysed", "unknown", "unknown", None)] * 2
    # Twin: the same statement stored as Cedar is a permit, and the tool is decided.
    as_cedar = policy("p9", for_role(PING))
    assert engine(policy("p1", for_role(ECHO)), as_cedar).blocked is None
    decided = tools_of(access(gateway(), policy("p1", for_role(ECHO)), as_cedar))
    assert verdict(decided["tool-ping"]) == ("permit", "runtime_role", "allowed", None)
    # A row that does not say which form its statement has is not read as Cedar either.
    unsaid = CedarPolicySet(
        enforcement_mode="enforce",
        policies=[
            CedarPolicyRow(
                policy_id="p1", effect="allow", cedar_text=for_role(ECHO), status="ACTIVE", policy_mode="ACTIVE"
            )
        ],
    )
    assert tool_access.read_engine(unsaid).blocked is not None


def test_a_policy_that_is_only_logged_is_left_out_whatever_it_says():
    """The service evaluates a LOG_ONLY policy and never lets it change a decision."""
    logged_forbid = policy("p8", NOT_PERMITS["a forbid"], mode="LOG_ONLY")
    logged_permit = policy("p7", for_role(PING), mode="LOG_ONLY", status="CREATING")
    read = engine(policy("p1", for_role(ECHO)), logged_forbid, logged_permit)
    assert read.blocked is None
    assert [(policy_id, found.action) for policy_id, found in read.permits] == [("p1", ECHO)]
    assert read.warnings == (
        "2 policies of this gateway's policy engine are in LOG_ONLY mode. A policy in that mode is logged and "
        "never enforced, so it is left out here.",
    )
    assert engine(logged_forbid).warnings[0].startswith("1 policy of this gateway's policy engine is in LOG_ONLY")
    # Twins: the same forbid enforced leaves no verdict, and the same permit enforced is a permit.
    assert engine(policy("p8", NOT_PERMITS["a forbid"])).blocked is not None
    assert [found.action for _, found in engine(policy("p7", for_role(PING))).permits] == [PING]
    # A policy for which the service names no mode is enforced: ACTIVE is the default.
    assert [found.action for _, found in engine(policy("p7", for_role(PING), mode=None)).permits] == [PING]


def test_policies_that_were_not_read_leave_no_verdict_and_say_why():
    failed = tool_access.unread_engine("The policies of this gateway could not be read (AccessDeniedException).")
    assert failed.permits == () and failed.blocked is not None
    assert (failed.blocked.policy, failed.blocked.decision, failed.blocked.code) == (
        "not_evaluated",
        "unknown",
        "POLICIES_NOT_READ",
    )
    assert failed.blocked.text == "The policies of this gateway could not be read (AccessDeniedException)."
    assert failed.warnings == (failed.blocked.text,)
    assert tool_access.unread_engine().blocked.text == "The policies of this gateway were not read."
    # A gateway whose engine logs or enforces and whose policies nobody handed over is not decided.
    unhanded = tool_access.gateway_access(LINK, gateway(), None, ROLE, True)
    assert {(tool.policy, tool.effective) for tool in unhanded.tools} == {("not_evaluated", "unknown")}
    assert unhanded.warnings == ["The policies of this gateway were not read."]
    # A policy set that carries a warning was not read: its (empty) list is not taken for "no policy".
    outside = mcp_mapper.policy_set(gateway(), [], ["The policy engine is outside this gateway's cell."])
    unread = tool_access.read_engine(outside)
    assert (unread.blocked.text, unread.blocked.policy) == (
        "The policy engine is outside this gateway's cell.",
        "not_evaluated",
    )
    assert unread.warnings == ("The policy engine is outside this gateway's cell.",)
    assert tool_access.read_engine(mcp_mapper.policy_set(gateway(), [])).blocked is None  # twin


def test_many_unread_policies_are_named_in_part():
    unread = [policy(f"p{i}", "forbid(principal, action, resource);") for i in range(8)]
    blocked = engine(*unread).blocked
    assert "holds 8 policies that this analysis does not read (name_of_p0, name_of_p1, name_of_p2 and 5 more)" in (
        blocked.text
    )
    assert blocked.policy_ids == ("p0", "p1", "p2", "p3", "p4")


# --- 3. the decision table -----------------------------------------------------------------------------


def test_a_permit_for_the_runtimes_role_allows_and_the_same_permit_for_another_role_denies():
    mine = tools_of(access(gateway(), policy("p1", for_role(ECHO))))["tool-echo"]
    assert verdict(mine) == ("permit", "runtime_role", "allowed", None)
    assert (code(mine), mine["policy_ids"], mine["qualified_name"]) == ("PERMIT_RUNTIME_ROLE", ["p1"], ECHO)
    theirs = tools_of(access(gateway(), policy("p1", for_role(ECHO, "Another-Role"))))["tool-echo"]
    assert verdict(theirs) == ("no_permit", "none", "denied", None)
    assert (code(theirs), theirs["policy_ids"]) == ("PERMIT_OTHER_ROLE", [])
    # The same role name in another account is another role.
    elsewhere = tools_of(access(gateway(), policy("p1", for_role(ECHO, account="555555555555"))))["tool-echo"]
    assert verdict(elsewhere) == ("no_permit", "none", "denied", None)
    # One of several permits is enough, in one policy or in two.
    both = policy("p1", for_role(ECHO, "Another-Role") + "\n\n" + for_role(ECHO))
    assert verdict(tools_of(access(gateway(), both))["tool-echo"])[2] == "allowed"
    two = [policy("p1", for_role(ECHO, "Another-Role")), policy("p2", for_role(ECHO))]
    assert tools_of(access(gateway(), *two))["tool-echo"]["policy_ids"] == ["p2"]


def test_a_tool_that_no_permit_names_is_denied_and_a_permit_counts_only_for_its_own_action_and_gateway():
    tools = tools_of(access(gateway(), policy("p1", for_role(ECHO))))
    assert verdict(tools["tool-ping"]) == ("no_permit", "none", "denied", None)
    assert code(tools["tool-ping"]) == "NO_PERMIT"
    # An engine with no policy at all denies every tool.
    assert {verdict(tool)[2] for tool in tools_of(access(gateway())).values()} == {"denied"}
    # A permit for the same action on another gateway is not a permit here.
    other_gateway = GATEWAY_ARN.replace("ws1-tools-abcdefghij", "ws9-tools-zzzzzzzzzz")
    elsewhere = tools_of(access(gateway(), policy("p1", for_role(ECHO, gateway_arn=other_gateway))))
    assert verdict(elsewhere["tool-echo"]) == ("no_permit", "none", "denied", None)
    # Nor is one for the tool under another target.
    moved = tools_of(access(gateway(), policy("p1", for_role("another-target___tool-echo"))))
    assert verdict(moved["tool-echo"]) == ("no_permit", "none", "denied", None)
    # Twin: the permit for this action and this gateway.
    assert verdict(tools["tool-echo"])[2] == "allowed"


@pytest.mark.parametrize(
    "unread",
    [
        policy("p9", "forbid(principal, action, resource);"),
        policy("p9", "permit(principal, action, resource);"),
        policy("p9", for_role(PING), status="CREATING"),
    ],
    ids=["forbid", "another permit", "not active"],
)
def test_an_enforcing_engine_with_a_policy_that_is_not_read_gives_unknown_and_never_allowed(unread):
    tools = tools_of(access(gateway(), policy("p1", for_role(ECHO)), unread))
    for tool in tools.values():
        assert verdict(tool) == ("not_analysed", "unknown", "unknown", None)
        assert (code(tool), tool["policy_ids"]) == ("POLICY_NOT_ANALYSED", ["p9"])
        assert "name_of_p9" in tool["reasons"][0]["text"]
    # Twin: the engine without that policy.
    assert verdict(tools_of(access(gateway(), policy("p1", for_role(ECHO))))["tool-echo"])[2] == "allowed"


def test_an_engine_that_only_logs_blocks_nothing_and_says_what_it_would_decide():
    policies = [policy("p1", for_role(ECHO))]
    tools = tools_of(access(gateway("LOG_ONLY"), *policies))
    assert verdict(tools["tool-echo"]) == ("permit", "runtime_role", "allowed_unenforced", "allowed")
    assert verdict(tools["tool-ping"]) == ("no_permit", "none", "allowed_unenforced", "denied")
    unread = tools_of(access(gateway("LOG_ONLY"), *policies, policy("p9", "forbid(principal, action, resource);")))
    assert verdict(unread["tool-echo"]) == ("not_analysed", "unknown", "allowed_unenforced", "unknown")
    # Twin: the same engine enforcing. The decision is the effect, and nothing is said beside it.
    enforced = tools_of(access(gateway("ENFORCE"), *policies))
    assert verdict(enforced["tool-echo"]) == ("permit", "runtime_role", "allowed", None)
    assert verdict(enforced["tool-ping"]) == ("no_permit", "none", "denied", None)


def test_a_gateway_without_a_policy_engine_evaluates_nothing():
    answer = access(gateway(None), read=engine(policy("p1", "forbid(principal, action, resource);")))
    assert (answer["enforcement_mode"], answer["engine_id"], answer["warnings"]) == ("none", None, [])
    for tool in answer["tools"]:
        assert verdict(tool) == ("not_evaluated", "unknown", "allowed_unenforced", None)
        assert code(tool) == "NO_POLICY_ENGINE"
    # Twin: with an engine that enforces, the same tools are decided by its policies.
    assert verdict(tools_of(access(gateway()))["tool-echo"]) == ("no_permit", "none", "denied", None)


def test_a_policy_that_is_only_logged_is_not_a_permit():
    logged = tools_of(access(gateway(), policy("p1", for_role(ECHO), mode="LOG_ONLY")))["tool-echo"]
    assert verdict(logged) == ("no_permit", "none", "denied", None)
    answer = access(gateway(), policy("p1", for_role(ECHO), mode="LOG_ONLY"))
    assert answer["warnings"][0].startswith("1 policy of this gateway's policy engine is in LOG_ONLY mode.")
    # Twin: the same policy enforced.
    assert verdict(tools_of(access(gateway(), policy("p1", for_role(ECHO))))["tool-echo"])[2] == "allowed"


def test_a_permit_for_users_allows_every_user_or_the_groups_it_names():
    jwt = gateway(authorizer="CUSTOM_JWT")
    everyone = tools_of(access(jwt, policy("p1", for_users(ECHO))))["tool-echo"]
    assert verdict(everyone) == ("permit", "any_oauth_user", "allowed", None)
    assert (code(everyone), everyone["groups"], everyone["policy_ids"]) == ("PERMIT_ANY_USER", [], ["p1"])
    some = [policy("p1", for_users(ECHO, "retail", "finance")), policy("p2", for_users(ECHO, "audit", "finance"))]
    grouped = tools_of(access(jwt, *some))["tool-echo"]
    assert verdict(grouped) == ("conditional", "oauth_groups", "conditional", None)
    assert (code(grouped), grouped["groups"], grouped["policy_ids"]) == (
        "PERMIT_GROUPS",
        ["audit", "finance", "retail"],
        ["p1", "p2"],
    )
    assert grouped["reasons"][0]["text"] == (
        "A policy permits this tool only for users in one of these groups: audit, finance, retail."
    )
    # A permit for every user beside one for a group: every user is allowed.
    widest = tools_of(access(jwt, *some, policy("p3", for_users(ECHO))))["tool-echo"]
    assert verdict(widest) == ("permit", "any_oauth_user", "allowed", None) and widest["policy_ids"] == ["p3"]
    # While the engine only logs, the same is what it would decide.
    logged = tools_of(access(gateway("LOG_ONLY", "CUSTOM_JWT"), *some))["tool-echo"]
    assert verdict(logged) == ("conditional", "oauth_groups", "allowed_unenforced", "conditional")
    # It does not depend on the role the agent runs as, which a JWT gateway does not see.
    assert tools_of(access(jwt, *some, role=None))["tool-echo"] == grouped
    # Twin: no permit for the tool.
    assert verdict(tools_of(access(jwt, policy("p1", for_users(PING))))["tool-echo"])[2] == "denied"


def test_without_the_runtimes_role_a_permit_for_a_role_cannot_be_matched():
    policies = [policy("p1", for_role(ECHO))]
    for role in (None, "not-an-arn", f"arn:aws:iam::{CELL_ACCOUNT}:user/alice"):
        tools = tools_of(access(gateway(), *policies, role=role))
        assert verdict(tools["tool-echo"]) == ("permit", "unknown", "unknown", None)
        assert (code(tools["tool-echo"]), tools["tool-echo"]["policy_ids"]) == ("ROLE_NOT_KNOWN", ["p1"])
        # A tool that no permit names is denied to every caller, whoever the agent runs as.
        assert verdict(tools["tool-ping"]) == ("no_permit", "none", "denied", None)
    logged = tools_of(access(gateway("LOG_ONLY"), *policies, role=None))["tool-echo"]
    assert verdict(logged) == ("permit", "unknown", "allowed_unenforced", "unknown")
    # Twins: with the role known, the permit is matched; a role with a path is matched by its name.
    assert verdict(tools_of(access(gateway(), *policies))["tool-echo"])[2] == "allowed"
    with_path = f"arn:aws:iam::{CELL_ACCOUNT}:role/service-role/AgenticAI-Runtime-ws1-travel"
    assert verdict(tools_of(access(gateway(), *policies, role=with_path))["tool-echo"])[2] == "allowed"


def test_a_permit_for_a_kind_of_caller_the_gateway_does_not_produce_is_never_counted():
    """An IAM gateway presents roles to its policies, a JWT gateway users. The other kind allows nothing known."""
    for_jwt_users = policy("p1", for_users(ECHO))
    on_iam = tools_of(access(gateway(authorizer="AWS_IAM"), for_jwt_users))["tool-echo"]
    assert verdict(on_iam) == ("permit", "unknown", "unknown", None)
    assert (code(on_iam), on_iam["policy_ids"]) == ("PRINCIPAL_TYPE_NOT_COVERED", ["p1"])
    assert "this gateway authorizes callers with AWS IAM" in on_iam["reasons"][0]["text"]
    on_jwt = tools_of(access(gateway(authorizer="CUSTOM_JWT"), policy("p1", for_role(ECHO))))["tool-echo"]
    assert verdict(on_jwt) == ("permit", "unknown", "unknown", None)
    assert "this gateway authorizes callers with a JWT" in on_jwt["reasons"][0]["text"]
    # It is never counted against either: a permit of the gateway's own kind still allows.
    mixed = tools_of(access(gateway(), for_jwt_users, policy("p2", for_role(ECHO))))["tool-echo"]
    assert verdict(mixed) == ("permit", "runtime_role", "allowed", None) and mixed["policy_ids"] == ["p2"]
    # But it is not taken for a denial: with a permit for another role beside it, the answer is unknown.
    unsure = tools_of(access(gateway(), for_jwt_users, policy("p2", for_role(ECHO, "Another-Role"))))["tool-echo"]
    assert verdict(unsure) == ("permit", "unknown", "unknown", None)
    # Twins: each permit on the kind of gateway it was compiled for.
    assert verdict(tools_of(access(gateway(authorizer="CUSTOM_JWT"), for_jwt_users))["tool-echo"])[2] == "allowed"
    assert verdict(tools_of(access(gateway(), policy("p1", for_role(ECHO))))["tool-echo"])[2] == "allowed"


@pytest.mark.parametrize("authorizer", ["NONE", "AUTHENTICATE_ONLY", None])
def test_a_gateway_with_another_authorizer_is_decided_only_where_every_caller_is_denied(authorizer):
    tools = tools_of(access(gateway(authorizer=authorizer), policy("p1", for_role(ECHO))))
    assert verdict(tools["tool-echo"]) == ("permit", "unknown", "unknown", None)
    assert code(tools["tool-echo"]) == "PRINCIPAL_TYPE_NOT_COVERED"
    assert f"inbound authorizer ({authorizer or 'not known'})" in tools["tool-echo"]["reasons"][0]["text"]
    # No permit names the other tool, so the engine denies it to every caller.
    assert verdict(tools["tool-ping"]) == ("no_permit", "none", "denied", None)


def test_a_target_that_does_not_list_its_tools_is_not_evaluated():
    connector = {"targetId": "TARGET0009", "name": "inference-connector", "status": "READY", "targetType": "CONNECTOR"}
    entry = gateway(targets=(connector,))
    permits = [policy("p1", for_role(ECHO)), policy("p2", for_role("inference-connector___inference-connector"))]
    row = tools_of(access(entry, *permits))["inference-connector"]
    assert verdict(row) == ("not_evaluated", "unknown", "unknown", None)
    assert (code(row), row["qualified_name"], row["target_name"]) == ("TOOLS_NOT_LISTED", None, "inference-connector")
    assert verdict(tools_of(access(gateway("LOG_ONLY", targets=(connector,)), *permits))["inference-connector"]) == (
        "not_evaluated",
        "unknown",
        "allowed_unenforced",
        "unknown",
    )
    # Twin: the tool of a target that lists it.
    assert verdict(tools_of(access(entry, *permits))["tool-echo"])[2] == "allowed"
    assert entry.inline_tools == {("target-tool-echo", "tool-echo"), ("target-tool-ping", "tool-ping")}
    assert entry.listed_tool_names() == [ECHO, PING]


def test_a_row_says_what_the_catalog_and_the_registration_say_of_the_tool():
    entry = gateway(tools=("tool-echo", "tool-ping", "tool-draft", "tool-new"))
    answer = access(entry)
    rows = tools_of(answer)
    assert [(name, row["catalogue"], row["tool_id"], row["declared"]) for name, row in rows.items()] == [
        ("tool-echo", "approved", "tool-echo", True),
        ("tool-ping", "deprecated", "tool-ping", False),
        ("tool-draft", "draft", "tool-draft", False),
        ("tool-new", "not_registered", None, False),
    ]
    assert (rows["tool-echo"]["target_name"], rows["tool-echo"]["target_status"]) == ("target-tool-echo", "READY")
    # What the registration lists and the gateway does not serve.
    assert answer["declared_not_deployed"] == ["tool-gone"]
    assert (answer["mcp_id"], answer["mcp_name"], answer["link_source"]) == (LINK.gateway_id, "ws1-tools", "registry")
    assert (answer["enforcement_mode"], answer["engine_id"]) == ("enforce", "ws1_engine-klmnopqrst")
    # A tool the catalog does not know is declared by its name.
    by_name = GatewayLink(LINK.gateway_id, GATEWAY_ARN, "registry", ("tool-new",))
    named = access(entry, link=by_name)
    assert tools_of(named)["tool-new"]["declared"] is True and named["declared_not_deployed"] == []
    # An agent with no registration declares nothing: not known, and not "not declared".
    discovered = access(entry, registered=False, link=GatewayLink(LINK.gateway_id, GATEWAY_ARN, "runtime_env"))
    assert {row["declared"] for row in discovered["tools"]} == {None}
    assert (discovered["declared_not_deployed"], discovered["link_source"]) == ([], "runtime_env")


def test_a_gateway_that_was_not_found_or_not_read_is_unknown_and_never_denied():
    missing = access(None)
    assert missing == {
        "mcp_id": LINK.gateway_id,
        "mcp_name": LINK.gateway_id,
        "link_source": "registry",
        "enforcement_mode": "unknown",
        "engine_id": None,
        "tools": [],
        "declared_not_deployed": [],
        "warnings": [
            "This Tool Gateway was not found in a cell the portal can read, so its policy mode, "
            "its tools and its policies are not known."
        ],
    }
    # A registration can name a gateway by an ARN that is no listed gateway's. The ARN is the
    # link's id, beside the sentence and never in it.
    foreign = GATEWAY_ARN.replace(CELL_ACCOUNT, "999999999999")
    named = access(None, link=GatewayLink(foreign, foreign, "registry", ("tool-echo",)))
    assert (named["mcp_id"], named["warnings"]) == (foreign, missing["warnings"])

    class Detected:
        arn, authorizer_type, protocol, detected_at = GATEWAY_ARN, "AWS_IAM", "MCP", T0

    unread = mcp_mapper.gateway_from_detection(Detected(), mcp_mapper.READER_UNREACHABLE)
    answer = access(unread, read=engine(policy("p1", for_role(ECHO))))
    assert (answer["enforcement_mode"], answer["engine_id"], answer["tools"]) == ("unknown", None, [])
    assert answer["warnings"] == [mcp_mapper.NOT_READ[mcp_mapper.READER_UNREACHABLE]]
    assert answer["declared_not_deployed"] == []  # what it serves is not known
    # Twin: the same gateway read by a reader.
    assert access(gateway(), policy("p1", for_role(ECHO)))["tools"][0]["effective"] == "allowed"


@pytest.mark.parametrize(
    ("mode", "effective", "would_be", "reason"),
    [
        ("ENFORCE", "unknown", None, "REFERENCE"),
        ("LOG_ONLY", "allowed_unenforced", "unknown", "REFERENCE"),
        (None, "allowed_unenforced", None, "NO_POLICY_ENGINE"),
    ],
)
def test_the_policies_of_a_gateway_the_caller_does_not_hold_are_never_looked_at(mode, effective, would_be, reason):
    held = gateway(mode)
    reference = as_reference(held, ["tool-echo"])
    permits = engine(policy("p1", for_role(ECHO)), of=held)
    answer = access(reference, read=permits)
    (row,) = answer["tools"]
    assert verdict(row) == ("not_evaluated", "unknown", effective, would_be) and code(row) == reason
    # Nothing of its engine, its targets or what else it serves.
    assert (answer["engine_id"], row["qualified_name"], row["target_name"]) == (None, None, None)
    assert answer["declared_not_deployed"] == [] and reference.inline_tools == frozenset()
    assert answer["warnings"] == ([] if mode is None else [tool_access.REFERENCE])
    assert tool_access.REFERENCE == (
        "This Tool Gateway is not in a tenant you hold, so its policies are not read for you."
    )
    # Twin: the caller who holds it gets the decision of those same policies.
    if mode is not None:
        assert tools_of(access(held, read=permits))["tool-echo"]["policy"] == "permit"


def test_the_layers_that_are_not_evaluated_are_always_named():
    assert tool_access.NOT_EVALUATED == (
        "The identity policy of the role the agent's Runtime runs as.",
        "The resource policy of the Tool Gateway.",
        "Service control policies of the organization (SCP-10 in the blueprint).",
        "The resource policy of each tool's Lambda alias.",
        "The policy a tool's own function evaluates (the in-Lambda Cedar wrapper).",
    )


# --- 4. through the application ------------------------------------------------------------------------

ALPHA_ROLE = f"arn:aws:iam::{w.PLACE_ONE}:role/AgenticAI-Runtime-ws1-alpha"
E1_ID, HUB_ENGINE_ID = (arn.rsplit("/", 1)[-1] for arn in (w.E1_ARN, w.HUB_ENGINE_ARN))
WORLD_ECHO = "tool-echo___tool-echo"  # the fleet of the read scope tests names a target after its tool


def alpha_permit(
    action: str = WORLD_ECHO, role_name: str = "AgenticAI-Runtime-ws1-alpha", gateway_arn: str = w.G1_ARN
) -> str:
    return for_role(action, role_name, account=w.PLACE_ONE, gateway_arn=gateway_arn)


def fleet(
    monkeypatch: pytest.MonkeyPatch,
    *,
    mode: str | None = "ENFORCE",
    policies: list[dict[str, Any]] | None = None,
    role: str | None = ALPHA_ROLE,
    **options: Any,
) -> World:
    """The three tenants. The gateway of ws1 is in ``mode`` with these policies, and its agent runs as ``role``.

    No other Runtime's role was read, and with ``role`` ``None`` neither was this one's.
    """
    world = World(monkeypatch, roles=False, **options)
    alpha = next(b for b in world.one.runtimes if b["summary"]["agentRuntimeArn"] == w.ALPHA_ARN)
    if role is not None:
        alpha["detail"]["roleArn"] = role
    own = next(b for b in world.one.gateways if b["gateway"]["gatewayArn"] == w.G1_ARN)
    if mode is None:
        del own["gateway"]["policyEngineConfiguration"]
    else:
        own["gateway"]["policyEngineConfiguration"]["mode"] = mode
    if policies is not None:
        world.one.policies[E1_ID] = policies
    return world


def read(world: World, agent_id: str, claims: dict[str, str]) -> dict[str, Any]:
    status, body = world.get(f"/agents/{agent_id}/tool-access", claims)
    assert status == 200, body
    return body


def test_the_answer_for_an_agent_whose_role_a_policy_permits(monkeypatch):
    world = fleet(monkeypatch, policies=[policy("p-echo", alpha_permit())])
    body = read(world, w.REC_ALPHA, w.DEV1)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", body.pop("evaluated_at"))
    assert body == {
        "agent_id": w.REC_ALPHA,
        "runtime_role_known": True,
        "gateways": [
            {
                "mcp_id": w.G1_ID,
                "mcp_name": "ws1-tools",
                "link_source": "registry",
                "enforcement_mode": "enforce",
                "engine_id": E1_ID,
                "tools": [
                    {
                        "tool_name": "tool-echo",
                        "qualified_name": WORLD_ECHO,
                        "tool_id": "tool-echo",
                        "target_name": "tool-echo",
                        "target_status": "READY",
                        "catalogue": "approved",
                        "declared": True,
                        "policy": "permit",
                        "policy_ids": ["p-echo"],
                        "principal_match": "runtime_role",
                        "groups": [],
                        "effective": "allowed",
                        "would_be": None,
                        "reasons": [
                            {
                                "code": "PERMIT_RUNTIME_ROLE",
                                "text": "A policy permits this tool for the role this agent's Runtime runs as.",
                            }
                        ],
                    }
                ],
                "declared_not_deployed": [],
                "warnings": [],
            }
        ],
        "not_evaluated": list(tool_access.NOT_EVALUATED),
    }
    # The agent answers under its Runtime's id too, and a fleet reader reads the same.
    assert read(world, "alpha_agent-AAAAAAAAAA", w.DEV1)["agent_id"] == w.REC_ALPHA
    assert read(world, w.REC_ALPHA, w.SECURITY)["gateways"] == body["gateways"]


@pytest.mark.parametrize(
    ("mode", "policies", "role", "expected_verdict", "role_known"),
    [
        (
            "ENFORCE",
            [policy("p", alpha_permit(role_name="Another-Role"))],
            ALPHA_ROLE,
            ("no_permit", "none", "denied", None),
            True,
        ),
        (
            "LOG_ONLY",
            [policy("p", alpha_permit())],
            ALPHA_ROLE,
            ("permit", "runtime_role", "allowed_unenforced", "allowed"),
            True,
        ),
        ("LOG_ONLY", [], ALPHA_ROLE, ("no_permit", "none", "allowed_unenforced", "denied"), True),
        ("ENFORCE", [policy("p", alpha_permit())], None, ("permit", "unknown", "unknown", None), False),
        (
            None,
            [policy("p", alpha_permit())],
            ALPHA_ROLE,
            ("not_evaluated", "unknown", "allowed_unenforced", None),
            True,
        ),
        ("ENFORCE", None, ALPHA_ROLE, ("not_analysed", "unknown", "unknown", None), True),  # the fleet's own policy
    ],
    ids=["another role", "logs: would allow", "logs: would deny", "role not read", "no engine", "a policy not read"],
)
def test_the_answer_follows_the_gateways_mode_its_policies_and_the_runtimes_role(
    monkeypatch, mode, policies, role, expected_verdict, role_known
):
    body = read(fleet(monkeypatch, mode=mode, policies=policies, role=role), w.REC_ALPHA, w.DEV1)
    (served,) = body["gateways"]
    assert verdict(served["tools"][0]) == expected_verdict
    assert body["runtime_role_known"] is role_known
    assert body["not_evaluated"] == list(tool_access.NOT_EVALUATED)


def test_a_failure_to_read_the_policies_is_said_not_raised_and_the_policies_are_then_read_once(monkeypatch):
    world = fleet(monkeypatch)
    reads: list[str] = []

    def list_policies(client: Any, engine_id: str) -> list[dict[str, Any]]:
        reads.append(engine_id)
        found = world.one.policies.get(engine_id, [])
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(agentcore, "list_policies", list_policies)
    world.one.policies[E1_ID] = client_error("AccessDeniedException", "ListPolicies")
    (served,) = read(world, w.REC_ALPHA, w.DEV1)["gateways"]
    assert verdict(served["tools"][0]) == ("not_evaluated", "unknown", "unknown", None)
    assert code(served["tools"][0]) == "POLICIES_NOT_READ"
    assert served["warnings"] == ["The policies of this gateway could not be read (AccessDeniedException)."]
    assert served["tools"][0]["reasons"][0]["text"] == served["warnings"][0]
    # The failure is not kept: once the policies can be read, the next answer has them.
    world.one.policies[E1_ID] = [policy("p-echo", alpha_permit())]
    assert read(world, w.REC_ALPHA, w.DEV1)["gateways"][0]["tools"][0]["effective"] == "allowed"
    assert reads == [E1_ID, E1_ID]
    # And what was read is kept for the cache's lifetime, like the policies view, which shares it.
    read(world, w.REC_ALPHA, w.DEV1)
    assert world.get(f"/mcp-servers/{w.G1_ID}/policies", w.DEV1)[0] == 200
    assert reads == [E1_ID, E1_ID]


def test_no_policy_is_read_for_a_gateway_with_no_engine_or_that_no_agent_is_linked_to(monkeypatch):
    world = fleet(monkeypatch, mode=None)
    reads: list[str] = []
    monkeypatch.setattr(agentcore, "list_policies", lambda client, engine_id: reads.append(engine_id) or [])
    assert read(world, w.REC_ALPHA, w.DEV1)["gateways"][0]["enforcement_mode"] == "none"
    # A Runtime with no registration and no link: no gateway, and that is not an error.
    unlinked = read(world, w.GAMMA_ID, w.DEV2)
    assert (unlinked["gateways"], unlinked["runtime_role_known"]) == ([], False)
    assert unlinked["not_evaluated"] == list(tool_access.NOT_EVALUATED)
    assert reads == []


def test_an_agent_with_no_registration_is_matched_by_its_role_and_declares_nothing(monkeypatch):
    world = fleet(monkeypatch, policies=[policy("p-zeta", alpha_permit(role_name="Zeta-Role"))], role=None)
    zeta = w.ALPHA_ARN.replace("alpha_agent-AAAAAAAAAA", "zeta_agent-ZZZZZZZZZZ")
    url = f"https://{w.G1_ID}.gateway.bedrock-agentcore.{w.REGION}.amazonaws.com/mcp"
    bundle = w.runtime_bundle(zeta, tags={"tenant-id": "ws1", "agent-id": "zeta-agent"}, gateway_url=url)
    bundle["detail"]["roleArn"] = f"arn:aws:iam::{w.PLACE_ONE}:role/Zeta-Role"
    world.one.runtimes.append(bundle)
    (served,) = read(world, "zeta_agent-ZZZZZZZZZZ", w.DEV1)["gateways"]
    assert (served["link_source"], served["declared_not_deployed"]) == ("runtime_env", [])
    (row,) = served["tools"]
    assert verdict(row) == ("permit", "runtime_role", "allowed", None) and row["declared"] is None
    # Twin: the registered agent beside it runs as a role that was not read here.
    assert read(world, w.REC_ALPHA, w.DEV1)["gateways"][0]["tools"][0]["effective"] == "unknown"


def test_a_reference_is_answered_from_its_mode_and_its_cell_is_not_asked(monkeypatch):
    """ws1's agent links to the gateway of hub9, which ws1 does not hold."""
    world = World(monkeypatch)
    world.get("/agents", w.DEV1)  # the inventory is loaded
    reads: list[str] = []
    stored = world.one.policies
    monkeypatch.setattr(
        agentcore, "list_policies", lambda client, engine_id: reads.append(engine_id) or stored.get(engine_id, [])
    )
    body = read(world, w.REC_OMEGA, w.DEV1)
    (served,) = body["gateways"]
    assert (served["mcp_id"], served["mcp_name"], served["enforcement_mode"], served["engine_id"]) == (
        w.HUB_ID,
        "common-tools",
        "enforce",
        None,
    )
    (row,) = served["tools"]  # only the tool the agent subscribes to, and nothing of its target
    assert (row["tool_name"], row["qualified_name"], row["target_name"]) == ("tool-echo", None, None)
    assert verdict(row) == ("not_evaluated", "unknown", "unknown", None) and code(row) == "REFERENCE"
    assert served["warnings"] == [tool_access.REFERENCE] and served["declared_not_deployed"] == []
    assert body["runtime_role_known"] is False  # the agent names no Runtime
    assert reads == []
    assert REFERENCE_NOTE not in json.dumps(body)  # its own sentence: this is about policies
    # Twin: a fleet reader's answer is worked out from the gateway's policies, which are read.
    whole = read(world, w.REC_OMEGA, w.SECURITY)["gateways"][0]
    assert whole["engine_id"] == HUB_ENGINE_ID and reads == [HUB_ENGINE_ID]
    assert [verdict(tool) for tool in whole["tools"]] == [("not_analysed", "unknown", "unknown", None)] * 2
    assert whole["tools"][0]["policy_ids"] == ["p-hub"]  # the forbid of the gateway of hub9
    # And so is the answer of someone who holds the gateway's tenant.
    assert read(world, w.REC_OMEGA, w.DEV_ONE)["gateways"][0]["engine_id"] == HUB_ENGINE_ID


def test_an_agent_of_another_tenant_and_an_unknown_one_answer_alike(monkeypatch):
    world = fleet(monkeypatch, policies=[policy("p-echo", alpha_permit())])
    hidden = world.get(f"/agents/{w.REC_ALPHA}/tool-access", w.DEV2)
    assert hidden == (404, {"detail": "Agent not found"}) == world.get(f"/agents/{w.UNKNOWN_AGENT}/tool-access", w.DEV2)
    assert world.get(f"/agents/{w.REC_ALPHA}/tool-access", w.DEV1)[0] == 200  # twin
    assert world.get(f"/agents/{w.REC_ALPHA}/tool-access", None)[0] == 401
    assert world.get("/agents/not%20an%20id/tool-access", w.DEV1)[0] == 422


def test_no_sentence_of_an_answer_names_an_account(monkeypatch):
    """A reason may speak of a role. It never spells one out: a role's ARN names an account."""
    worlds = [
        fleet(monkeypatch, policies=[policy("p", alpha_permit())]),
        fleet(monkeypatch, policies=[policy("p", alpha_permit(role_name="Another-Role"))]),
        fleet(monkeypatch, policies=[policy("p", alpha_permit())], role=None),
        fleet(monkeypatch, policies=[policy("p", "forbid(principal, action, resource);")], mode="LOG_ONLY"),
    ]
    for world in worlds:
        for agent_id in (w.REC_ALPHA, w.REC_OMEGA):
            body = read(world, agent_id, w.SECURITY)
            sentences = [*body["not_evaluated"]]
            for served in body["gateways"]:
                sentences += served["warnings"] + [r["text"] for tool in served["tools"] for r in tool["reasons"]]
            assert sentences and not [s for s in sentences if re.search(r"[0-9]{12}|arn:", s)], sentences


def test_the_policies_view_carries_each_policys_own_mode(monkeypatch):
    world = fleet(
        monkeypatch,
        policies=[
            policy("p-a", alpha_permit(), mode="ACTIVE"),
            policy("p-l", alpha_permit(), mode="LOG_ONLY"),
            policy("p-n", alpha_permit(), mode=None),
        ],
    )
    status, body = world.get(f"/mcp-servers/{w.G1_ID}/policies", w.DEV1)
    assert status == 200
    assert [(row["policy_id"], row["policy_mode"]) for row in body["policies"]] == [
        ("p-a", "ACTIVE"),
        ("p-l", "LOG_ONLY"),
        ("p-n", None),  # the service did not say: nothing is put in its place
    ]


# --- the documents ---------------------------------------------------------------------------------------


def test_the_documents_say_what_the_analysis_does():
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    iam = " ".join((ROOT / "IAM_ACTIONS.md").read_text(encoding="utf-8").split())
    # Every reason the code can give is listed, and nothing is listed that it cannot give.
    source = Path(tool_access.__file__).read_text(encoding="utf-8")
    words = set(re.findall(r'"([A-Z][A-Z_]{4,})"', source)) - {"ACTIVE", "LOG_ONLY", "AWS_IAM", "CUSTOM_JWT"}
    assert words == {
        "PERMIT_RUNTIME_ROLE",
        "PERMIT_OTHER_ROLE",
        "ROLE_NOT_KNOWN",
        "PERMIT_ANY_USER",
        "PERMIT_GROUPS",
        "NO_PERMIT",
        "PRINCIPAL_TYPE_NOT_COVERED",
        "POLICY_NOT_ANALYSED",
        "POLICIES_NOT_READ",
        "NO_POLICY_ENGINE",
        "TOOLS_NOT_LISTED",
        "REFERENCE",
    }
    listed = readme.split("Reason codes:", 1)[1].split("### The pre-promotion check", 1)[0]
    assert set(re.findall(r"`([A-Z_]+)`", listed)) == words
    # The layers that are not evaluated, word for word.
    for layer in tool_access.NOT_EVALUATED:
        assert layer.rstrip(".").lower() in readme.lower(), layer
    for phrase in (
        "| `/agents/{id}/tool-access` |",
        "So `allowed` means that the policy engine permits the call, not that the call succeeds.",
        "A verdict is therefore given only when every policy that decides is a permit this code reads in full.",
        "`effective` is `allowed_unenforced`, and the verdict of the table is in `would_be`",
        "a statement longer than 100,000 characters",
        "Its policies are not read: each tool carries what the mode alone says",
        "`policy_mode`, its own enforcement mode as the service returns it",
    ):
        assert phrase in readme, phrase
    assert tool_access.MAX_STATEMENT == 100_000
    assert "`/agents/{id}/tool-access` needs no action of its own." in iam
    assert "the IAM role the Runtime runs as, which `/agents/{id}/tool-access` matches" in iam
