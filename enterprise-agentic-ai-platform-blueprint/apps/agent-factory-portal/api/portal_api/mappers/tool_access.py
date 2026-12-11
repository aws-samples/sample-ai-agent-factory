# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What a Tool Gateway's policy engine decides for one agent, tool by tool. Pure rules, no AWS call.

This is one layer of what decides a call: the policies of the AgentCore
policy engine attached to the gateway. ``NOT_EVALUATED`` names the layers
that are not looked at, and every answer carries it.

Nothing is guessed. A verdict is given only for an engine whose policies
are all permits of the form the blueprint compiles
(``composeAgentCorePolicyDefinitions`` in
``packages/platform-tool-catalogue/src/tool-catalogue.ts``), which
``parse_permit`` reads. The policy engine denies by default and a forbid
overrides every permit, so one policy that is anything else (a forbid,
another shape of permit, a condition this module does not know) makes every
tool of that gateway ``unknown``, never ``allowed`` and never ``denied``.

Which permits can apply to an agent follows from how the gateway
authenticates its callers. A gateway that authorizes with AWS IAM presents
the caller to its policies as ``AgentCore::IamEntity``, whose id is the
caller's ARN without the session name; one that authorizes with a JWT
presents an ``AgentCore::OAuthUser``. So on an IAM gateway a permit applies
to an agent when it names the role the agent's Runtime runs as, and on a JWT
gateway a permit applies to users, not to the agent as such.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from portal_api.aws.agentcore import CEDAR_FORM
from portal_api.mappers.agents import GatewayLink
from portal_api.mappers.common import arn_resource_id
from portal_api.mappers.mcp import NOT_READ, READER_NONE, UNKNOWN_MODE, GatewayEntry, qualified_tool_name
from portal_api.models.portal import GatewayToolAccess, ToolAccess, ToolAccessReason
from portal_api.models.wire import CedarPolicyRow, CedarPolicySet, McpTool

# The two kinds of principal a permit of the blueprint's grammar names.
IAM_ROLE, OAUTH_USER = "iam_role", "oauth_user"
# The kind of principal a gateway presents to its policies, by its inbound authorizer.
CALLER_KIND = {"AWS_IAM": IAM_ROLE, "CUSTOM_JWT": OAUTH_USER}

POLICY_ACTIVE = "ACTIVE"  # a policy's status, and its own enforcement mode
POLICY_LOG_ONLY = "LOG_ONLY"  # a policy's own enforcement mode: logged, never enforced

# The layers that also decide whether a call succeeds, and that this analysis does not read.
NOT_EVALUATED = (
    "The identity policy of the role the agent's Runtime runs as.",
    "The resource policy of the Tool Gateway.",
    "Service control policies of the organization (SCP-10 in the blueprint).",
    "The resource policy of each tool's Lambda alias.",
    "The policy a tool's own function evaluates (the in-Lambda Cedar wrapper).",
)

# Said of a link that resolves to no gateway of the inventory. The gateway is named beside the
# sentence (``mcp_id``), not in it: a registration can name one by an ARN, which names an account.
NOT_FOUND = (
    "This Tool Gateway was not found in a cell the portal can read, so its policy mode, "
    "its tools and its policies are not known."
)
REFERENCE = "This Tool Gateway is not in a tenant you hold, so its policies are not read for you."
POLICIES_NOT_READ = "The policies of this gateway were not read."

# What the compiler's ``cedarString`` lets into a Cedar string: anything but a quote, a backslash
# and a line break. ASCII classes only, and matched in full: ``\d`` and ``$`` would accept more.
_STRING = r'[^"\\\r\n]+'
_ASSUMED_ROLE = r"arn:(?:aws|aws-us-gov|aws-cn):sts::[0-9]{12}:assumed-role/[A-Za-z0-9+=,.@_-]{1,64}"
_GROUP = r"[A-Za-z0-9_+=,.@-]{1,128}"
# One group of a JWT's ``cognito:groups`` claim, matched as a quoted element of its JSON text.
_GROUP_CONDITION = (
    r'\(\s*principal\.hasTag\("cognito:groups"\)\s*&&\s*'
    r'principal\.getTag\("cognito:groups"\)\s+like\s+"\*\\"(' + _GROUP + r')\\"\*"\s*\)'
)
_PERMIT = re.compile(
    r"permit\s*\(\s*"
    r'principal(?:\s*==\s*AgentCore::IamEntity::"(?P<role>' + _ASSUMED_ROLE + r')"|\s+is\s+AgentCore::OAuthUser)'
    r"\s*,\s*"
    r'action\s*==\s*AgentCore::Action::"(?P<action>' + _STRING + r')"\s*,\s*'
    r'resource\s*==\s*AgentCore::Gateway::"(?P<gateway>[^"\\\r\n*]+)"\s*'
    r"\)\s*"
    r"(?:when\s*\{\s*(?P<when>" + _GROUP_CONDITION + r"(?:\s*\|\|\s*" + _GROUP_CONDITION + r")*)\s*\}\s*)?"
    r";",
    re.ASCII,
)
_GROUP_OF = re.compile(_GROUP_CONDITION, re.ASCII)
_WHITE_SPACE = " \t\r\n\f\v"  # what ``\s`` matches under ``re.ASCII``
# Longer than any statement the compiler emits. A longer one is not read.
MAX_STATEMENT = 100_000
# An IAM role ARN, with or without a path. The role's name is its last segment.
_ROLE_ARN = re.compile(
    r"arn:(aws|aws-us-gov|aws-cn):iam::([0-9]{12}):role/(?:[\x21-\x2e\x30-\x7e]+/)*([A-Za-z0-9+=,.@_-]{1,64})",
    re.ASCII,
)


@dataclass(frozen=True)
class Permit:
    """One permit of the blueprint's grammar: who, for which action, on which gateway."""

    kind: str  # IAM_ROLE | OAUTH_USER
    action: str  # <target>___<tool>
    gateway_arn: str
    # IAM_ROLE: the assumed-role ARN the permit names, without a session name.
    principal: str | None = None
    # OAUTH_USER: the groups the permit is limited to. Empty: every user the gateway authenticates.
    groups: tuple[str, ...] = ()


def _after_space(text: str, position: int) -> int:
    while position < len(text) and text[position] in _WHITE_SPACE:
        position += 1
    return position


def parse_permit(statement: Any) -> list[Permit] | None:
    """The permits of one policy statement, or ``None`` when it is anything but such permits.

    A strict port of ``agentCorePermit`` and of the three principal clauses
    its caller passes. The statement is one or more of:

    - ``permit(principal == AgentCore::IamEntity::"<assumed-role ARN>", action ==
      AgentCore::Action::"<action>", resource == AgentCore::Gateway::"<gateway ARN>");``
    - the same with ``principal is AgentCore::OAuthUser``;
    - that one with ``when { ... }`` before the semicolon, whose condition is one or more
      ``(principal.hasTag("cognito:groups") && principal.getTag("cognito:groups") like "*\\"<group>\\"*")``
      joined by ``||``.

    White space between tokens is free, as it is in Cedar; everything else is
    exact. ``None`` for a forbid, a comment, an annotation, a principal, action
    or resource written any other way, a wildcard in the gateway ARN, any
    other condition, and anything before, between or after the permits.
    """
    if not isinstance(statement, str) or len(statement) > MAX_STATEMENT:
        return None
    permits: list[Permit] = []
    position = _after_space(statement, 0)
    while position < len(statement):
        match = _PERMIT.match(statement, position)
        if match is None:
            return None
        role, condition = match["role"], match["when"]
        if role is not None and condition is not None:
            return None  # the compiler never puts a condition on a permit that names a role
        permits.append(
            Permit(
                kind=IAM_ROLE if role is not None else OAUTH_USER,
                action=match["action"],
                gateway_arn=match["gateway"],
                principal=role,
                groups=tuple(dict.fromkeys(_GROUP_OF.findall(condition))) if condition is not None else (),
            )
        )
        position = _after_space(statement, match.end())
    return permits or None


def assumed_role_principal(role_arn: Any) -> str | None:
    """How a gateway that authorizes with AWS IAM names a caller that runs as this role, or ``None``.

    The id of such a caller is its ARN without the session name:
    ``arn:<partition>:sts::<account>:assumed-role/<role name>``. The ARN of a
    role session never holds the role's path, so the name is the last segment
    of the role's ARN. ``None`` for anything that is not an IAM role ARN of a
    partition the compiler knows.
    """
    match = _ROLE_ARN.fullmatch(role_arn) if isinstance(role_arn, str) else None
    if match is None:
        return None
    partition, account, name = match.groups()
    return f"arn:{partition}:sts::{account}:assumed-role/{name}"


@dataclass(frozen=True)
class _Finding:
    """What is said of one tool: the two wire words, the decision of an enforcing engine, and why."""

    policy: str  # permit | conditional | no_permit | not_analysed | not_evaluated
    principal_match: str  # runtime_role | any_oauth_user | oauth_groups | none | unknown
    decision: str  # allowed | conditional | denied | unknown
    code: str
    text: str
    policy_ids: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()


def _not_evaluated(code: str, text: str) -> _Finding:
    return _Finding("not_evaluated", "unknown", "unknown", code, text)


NO_POLICY_ENGINE = _not_evaluated(
    "NO_POLICY_ENGINE", "No policy engine is attached to this gateway, so no policy is evaluated for this tool."
)
TOOLS_NOT_LISTED = _not_evaluated(
    "TOOLS_NOT_LISTED",
    "This target does not list its tools in its configuration, so the action a policy would name is not known.",
)
NO_PERMIT = _Finding("no_permit", "none", "denied", "NO_PERMIT", "No policy permits this tool on this gateway.")


@dataclass(frozen=True)
class Engine:
    """A gateway's policy engine as it was read: its permits, or why no verdict can be given."""

    permits: tuple[tuple[str, Permit], ...] = ()  # (policy id, permit)
    # Set when nothing can be concluded for any tool: every tool then carries this finding.
    blocked: _Finding | None = None
    warnings: tuple[str, ...] = ()


def _label(row: CedarPolicyRow) -> str:
    return row.name or row.policy_id


def _listed(labels: list[str], limit: int = 3) -> str:
    more = len(labels) - limit
    shown = ", ".join(labels[:limit])
    return f"{shown} and {more} more" if more > 0 else shown


def unread_engine(problem: str = POLICIES_NOT_READ) -> Engine:
    """A policy engine whose policies could not be read. ``problem`` says why, as a sentence."""
    return Engine(blocked=_not_evaluated("POLICIES_NOT_READ", problem), warnings=(problem,))


def read_engine(policies: CedarPolicySet) -> Engine:
    """The permits of a policy engine, from its policies as ``PortalService._policies`` read them.

    A policy set that carries warnings was not read (its engine is outside
    the gateway's cell, for example): its empty list is not taken for an
    engine with no policy.

    A policy whose own enforcement mode is ``LOG_ONLY`` is left out whatever
    it says: the service evaluates and logs it and never lets it change a
    decision. Every other policy must be in status ``ACTIVE``, in
    enforcement mode ``ACTIVE`` (the default, also when the service does not
    say), and hold permits of the blueprint's grammar only. If one is not,
    no verdict is given for any tool: it may forbid, and a forbid overrides
    every permit.
    """
    if policies.warnings:
        notes = tuple(policies.warnings)
        return Engine(blocked=_not_evaluated("POLICIES_NOT_READ", notes[0]), warnings=notes)
    permits: list[tuple[str, Permit]] = []
    logged = 0
    unread: list[CedarPolicyRow] = []
    for row in policies.policies:
        if row.policy_mode == POLICY_LOG_ONLY:
            logged += 1
            continue
        enforced = row.status == POLICY_ACTIVE and row.policy_mode in (None, POLICY_ACTIVE)
        # Only a statement that is stored as Cedar is read as one. The service's own policy language
        # has clauses Cedar does not, and a statement in it is not analysed, whatever it looks like.
        parsed = parse_permit(row.cedar_text) if enforced and row.definition_form == CEDAR_FORM else None
        if parsed is None:
            unread.append(row)
        else:
            permits.extend((row.policy_id, permit) for permit in parsed)
    warnings: list[str] = []
    if logged:
        warnings.append(
            f"{logged} polic{'y' if logged == 1 else 'ies'} of this gateway's policy engine "
            f"{'is' if logged == 1 else 'are'} in LOG_ONLY mode. A policy in that mode is logged and never "
            "enforced, so it is left out here."
        )
    if unread:
        text = (
            f"The policy engine holds {len(unread)} polic{'y' if len(unread) == 1 else 'ies'} that this analysis "
            f"does not read ({_listed([_label(row) for row in unread])}): a policy that is not in status ACTIVE, "
            "or one that is not a permit of the form the blueprint compiles. A forbid overrides every permit, "
            "so nothing is concluded for the tools of this gateway."
        )
        offending = tuple(row.policy_id for row in unread[:5])
        blocked = _Finding("not_analysed", "unknown", "unknown", "POLICY_NOT_ANALYSED", text, offending)
        return Engine(blocked=blocked, warnings=tuple(warnings))
    return Engine(permits=tuple(permits), warnings=tuple(warnings))


def _decide(action: str, gateway: GatewayEntry, engine: Engine, role_principal: str | None) -> _Finding:
    """What an enforcing engine decides for a call of ``action`` on ``gateway`` by the agent.

    Only for an engine whose policies were all read as permits. The engine
    denies by default, so an action that no permit names is denied to every
    caller. A permit for a kind of caller that the gateway's authorizer does
    not produce is counted neither for nor against: unless another permit
    allows the call, the answer is then ``unknown``.
    """
    named = [
        (policy_id, permit)
        for policy_id, permit in engine.permits
        if permit.action == action and permit.gateway_arn == gateway.arn
    ]
    if not named:
        return NO_PERMIT
    authorizer = gateway.server.authorizer_type
    kind = CALLER_KIND.get(authorizer or "")
    applicable = [(policy_id, permit) for policy_id, permit in named if permit.kind == kind]
    others = len(applicable) != len(named)

    def ids(found: list[tuple[str, Permit]]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(policy_id for policy_id, _ in found))

    if kind == IAM_ROLE:
        mine = [(i, p) for i, p in applicable if role_principal is not None and p.principal == role_principal]
        if mine:
            text = "A policy permits this tool for the role this agent's Runtime runs as."
            return _Finding("permit", "runtime_role", "allowed", "PERMIT_RUNTIME_ROLE", text, ids(mine))
        if not others and role_principal is None:
            text = (
                "Policies permit this tool for named roles. The role this agent's Runtime runs as is not known, "
                "so it is not known whether one of them names it."
            )
            return _Finding("permit", "unknown", "unknown", "ROLE_NOT_KNOWN", text, ids(applicable))
        if not others:
            text = "Policies permit this tool for other roles. None names the role this agent's Runtime runs as."
            return _Finding("no_permit", "none", "denied", "PERMIT_OTHER_ROLE", text)
    elif kind == OAUTH_USER:
        anyone = [(i, p) for i, p in applicable if not p.groups]
        if anyone:
            text = "A policy permits this tool for every user the gateway authenticates."
            return _Finding("permit", "any_oauth_user", "allowed", "PERMIT_ANY_USER", text, ids(anyone))
        if not others:
            groups = tuple(sorted({group for _, permit in applicable for group in permit.groups}))
            text = f"A policy permits this tool only for users in one of these groups: {', '.join(groups)}."
            return _Finding(
                "conditional", "oauth_groups", "conditional", "PERMIT_GROUPS", text, ids(applicable), groups
            )
    if kind is None:
        text = (
            f"Policies permit this tool, and this gateway's inbound authorizer ({authorizer or 'not known'}) is "
            "not one this analysis covers. It covers gateways that authorize callers with AWS IAM or with a JWT."
        )
    elif kind == IAM_ROLE:
        text = (
            "A policy permits this tool for users who sign in with a JWT, and this gateway authorizes callers "
            "with AWS IAM. What such a permit allows here is not worked out."
        )
    else:
        text = (
            "A policy permits this tool for an IAM role, and this gateway authorizes callers with a JWT. "
            "What such a permit allows here is not worked out."
        )
    return _Finding("permit", "unknown", "unknown", "PRINCIPAL_TYPE_NOT_COVERED", text, ids(named))


def _catalogue(tool: McpTool) -> str:
    """The tool's standing in the tools catalog: its record's status in lower case, or ``not_registered``."""
    return (tool.status or "unknown").lower() if tool.registered else "not_registered"


def _row(tool: McpTool, mode: str, finding: _Finding, qualified: str | None, declared: set[str] | None) -> ToolAccess:
    if mode == "none":
        effective, would_be = "allowed_unenforced", None
    elif mode == "log_only":
        # Nothing is blocked while the engine only logs. What it would decide is said beside it.
        effective, would_be = "allowed_unenforced", finding.decision
    elif mode == "enforce":
        effective, would_be = finding.decision, None
    else:
        effective, would_be = "unknown", None
    return ToolAccess(
        tool_name=tool.name,
        qualified_name=qualified,
        tool_id=tool.tool_id,
        target_name=tool.target_name,
        target_status=tool.target_status,
        catalogue=_catalogue(tool),
        declared=None if declared is None else (tool.tool_id or tool.name) in declared,
        policy=finding.policy,
        policy_ids=list(finding.policy_ids),
        principal_match=finding.principal_match,
        groups=list(finding.groups),
        effective=effective,
        would_be=would_be,
        reasons=[ToolAccessReason(code=finding.code, text=finding.text)],
    )


def gateway_access(
    link: GatewayLink,
    gateway: GatewayEntry | None,
    engine: Engine | None,
    role_arn: str | None,
    registered: bool,
) -> GatewayToolAccess:
    """The tools of one gateway an agent is linked to, each with what the policy engine decides.

    ``gateway`` is the gateway as the caller reads it, or ``None`` when the
    link resolves to no gateway of the inventory. ``engine`` is its policy
    engine as ``read_engine`` or ``unread_engine`` returned it. It is looked
    at only for a gateway that a reader read, that the caller holds, and
    whose engine logs or enforces. ``role_arn`` is the IAM role the agent's
    Runtime runs as, when it is known. ``registered``: the agent has a
    registration, whose subscribed tools are ``link.tool_ids``.

    | Gateway | ``policy`` | ``effective`` |
    | --- | --- | --- |
    | not found, or no reader read it | no tool is listed | (the mode is ``unknown``) |
    | no policy engine | ``not_evaluated`` | ``allowed_unenforced`` |
    | a reference (a tenant the caller does not hold) | ``not_evaluated`` | by its mode, never from its policies |
    | policies not read, or a target that does not list its tools | ``not_evaluated`` | ``unknown`` |
    | a policy that is not read as a permit | ``not_analysed`` | ``unknown`` |
    | every policy a permit | from ``_decide`` | its decision |

    While the engine only logs, ``effective`` is ``allowed_unenforced`` and
    the decision is in ``would_be``.
    """
    if gateway is None:
        return GatewayToolAccess(
            mcp_id=link.gateway_id,
            mcp_name=link.gateway_id,
            link_source=link.source,
            enforcement_mode=UNKNOWN_MODE,
            warnings=[NOT_FOUND],
        )
    server, mode = gateway.server, gateway.enforcement_mode
    result = GatewayToolAccess(
        mcp_id=server.id,
        mcp_name=server.name,
        link_source=link.source,
        enforcement_mode=mode,
        # Never the engine of a gateway the caller does not hold.
        engine_id=None if gateway.reference else arn_resource_id(gateway.policy_engine_arn),
    )
    if not gateway.read:
        # Known from the organization registry only: no tool, no mode and no policy is claimed.
        result.warnings = [server.detail or NOT_READ[READER_NONE]]
        return result
    if mode == "none":
        engine = Engine(blocked=NO_POLICY_ENGINE)
    elif gateway.reference:
        engine = Engine(blocked=_not_evaluated("REFERENCE", REFERENCE), warnings=(REFERENCE,))
    elif engine is None:
        engine = unread_engine()
    declared = set(link.tool_ids) if registered else None
    role_principal = assumed_role_principal(role_arn)
    for tool in server.available_tools:
        listed = tool.target_name is not None and (tool.target_name, tool.name) in gateway.inline_tools
        qualified = qualified_tool_name(tool.target_name or "", tool.name) if listed else None
        if engine.blocked is not None:
            finding = engine.blocked
        elif qualified is None:
            finding = TOOLS_NOT_LISTED
        else:
            finding = _decide(qualified, gateway, engine, role_principal)
        result.tools.append(_row(tool, mode, finding, qualified, declared))
    result.warnings = list(engine.warnings)
    if declared is not None and not gateway.reference:
        # What a reference serves beyond the caller's own subscriptions is not shown, so nothing
        # is said there about what it does not serve.
        served = {tool.tool_id for tool in server.available_tools if tool.tool_id}
        served |= {tool.name for tool in server.available_tools}
        result.declared_not_deployed = [tool_id for tool_id in link.tool_ids if tool_id not in served]
    return result
