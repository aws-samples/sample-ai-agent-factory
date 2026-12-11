# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of the two policy views of the Agent Factory Portal: tool access and the pre-promotion check. Read-only.

Tool access says, for each Tool Gateway an agent is linked to and each tool
of it, what the gateway's policy engine decides for a call by that agent.
The pre-promotion check says what an engine that only logs decided in the
last days, so that a person can judge what switching it to enforce would
block. Both are analysis of what the cell reader reads; neither changes a
policy. This module proves on a deployed portal that the two say what they
are (one layer of what decides a call, counts that name no caller), that
nothing is guessed (a policy that is not read as a permit gives `unknown`,
never `allowed`), and that an engine that only logs is never shown as
blocking.

Every refusal has its positive twin in the same run:

  no token                             -> 401               a signed-in persona -> 200
  a user in no persona group           -> refused           (403 by the API, or 401 by the gateway
                                                             behind the distribution)
  an agent or a gateway id that does
    not exist                          -> 404               one the caller reads -> 200
  an agent of a tenant the caller does
    not hold                           -> 404, as an        the same agent for security -> 200
                                          unknown id
  a window of 0 or of 15 days          -> 422               1 to 14 days -> 200
  a gateway whose engine enforces, or
    that has none                      -> `not_applicable`,  a gateway whose engine only logs ->
                                          nothing is read      counts, a verdict and their hash
  a tool no permit names               -> denied (or would   a tool a permit names for the agent's
                                          be, while the         role -> allowed (or would be)
                                          engine only logs)
  a gateway no reader read             -> no tool, mode      a gateway a reader read -> its tools,
                                          `unknown`, never      each with one reason
                                          "denied"

It reads, and changes nothing but its own users: four users whose names
carry a per-run marker are created and exactly those are deleted. They are
on record in a state file before they are created
(portal-live-recover-policy-access-<run>.json in the report directory); after
`kill -9`: python3 tests/integration/portal_live_recover.py <state file> --execute

What an engine decides is changed in the cell, by the cell's pipeline, and
never by this module. To prove the analysis against the service, deploy a
validation Tool Gateway there (a policy engine that only logs, permits for
the validation Runtime's role on one tool of two), call both tools, wait for
the engine's metrics, and name what is expected with the variables below.
After the engine is switched to enforce, run again with the same tools and
PORTAL_POLICY_ACCESS_EXPECT_MODE=enforce.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_POLICY_ACCESS=1                  opt in to this module
  PORTAL_POLICY_ACCESS_AGENT_ID           optional: the agent (its id in GET /agents) that is
                                          linked to the validation Tool Gateway
  PORTAL_POLICY_ACCESS_GATEWAY_ID         optional: that gateway's id in GET /mcp-servers
  PORTAL_POLICY_ACCESS_EXPECT_MODE        optional, with the gateway: none, log_only or enforce
  PORTAL_POLICY_ACCESS_EXPECT_TOOLS       optional, with the agent and the gateway: what the
                                          engine decides for the agent, tool by tool, as JSON, for
                                          example {"tool-one": "allowed", "tool-two": "denied"}.
                                          While the engine only logs this is what it would decide
  PORTAL_POLICY_ACCESS_EXPECT_VERDICT     optional, with the gateway: the verdict of its
                                          pre-promotion check (clean, would_deny, no_traffic,
                                          not_applicable or not_readable)
  PORTAL_POLICY_ACCESS_EXPECT_DENIED      optional, with the gateway: the tools (as the engine
                                          names them, <target>___<tool>) for which the check must
                                          count a denial, comma separated
  PORTAL_LIVE_REPORT_DIR                  optional: where the run's figures and its state file
                                          are written (default: the temporary directory)
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import sys
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_POLICY_ACCESS") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_POLICY_ACCESS=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
MODES = ("none", "log_only", "enforce", "unknown")
DECISIONS = ("allowed", "conditional", "denied", "unknown")
VERDICTS = ("clean", "would_deny", "no_traffic", "not_applicable", "not_readable")
AGENT_ID = os.environ.get("PORTAL_POLICY_ACCESS_AGENT_ID", "")
GATEWAY_ID = os.environ.get("PORTAL_POLICY_ACCESS_GATEWAY_ID", "")
EXPECT_MODE = os.environ.get("PORTAL_POLICY_ACCESS_EXPECT_MODE", "")
EXPECT_TOOLS = json.loads(os.environ.get("PORTAL_POLICY_ACCESS_EXPECT_TOOLS") or "{}")
EXPECT_VERDICT = os.environ.get("PORTAL_POLICY_ACCESS_EXPECT_VERDICT", "")
EXPECT_DENIED = [tool.strip() for tool in os.environ.get("PORTAL_POLICY_ACCESS_EXPECT_DENIED", "").split(",") if tool.strip()]
if EXPECT_MODE and (EXPECT_MODE not in MODES[:3] or not GATEWAY_ID):
    raise RuntimeError("live mode: PORTAL_POLICY_ACCESS_EXPECT_MODE must be none, log_only or enforce, with PORTAL_POLICY_ACCESS_GATEWAY_ID")
if not isinstance(EXPECT_TOOLS, dict) or set(EXPECT_TOOLS.values()) - set(DECISIONS) or (EXPECT_TOOLS and not (AGENT_ID and GATEWAY_ID)):
    raise RuntimeError(
        f"live mode: PORTAL_POLICY_ACCESS_EXPECT_TOOLS must map tool names to one of {', '.join(DECISIONS)}, "
        "with PORTAL_POLICY_ACCESS_AGENT_ID and PORTAL_POLICY_ACCESS_GATEWAY_ID"
    )
if (EXPECT_VERDICT or EXPECT_DENIED) and (EXPECT_VERDICT not in ("", *VERDICTS) or not GATEWAY_ID):
    raise RuntimeError(f"live mode: PORTAL_POLICY_ACCESS_EXPECT_VERDICT must be one of {', '.join(VERDICTS)}, with PORTAL_POLICY_ACCESS_GATEWAY_ID")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {"security": "security-and-risk", "developer": "product-teams", "readonly": "portal-readonly", "nogroup": None}
# What is said of one tool, by its reason: the two words of the answer, and what an enforcing engine decides.
BY_REASON = {
    "PERMIT_RUNTIME_ROLE": ("permit", "runtime_role", "allowed"),
    "PERMIT_OTHER_ROLE": ("no_permit", "none", "denied"),
    "ROLE_NOT_KNOWN": ("permit", "unknown", "unknown"),
    "PERMIT_ANY_USER": ("permit", "any_oauth_user", "allowed"),
    "PERMIT_GROUPS": ("conditional", "oauth_groups", "conditional"),
    "NO_PERMIT": ("no_permit", "none", "denied"),
    "PRINCIPAL_TYPE_NOT_COVERED": ("permit", "unknown", "unknown"),
    "POLICY_NOT_ANALYSED": ("not_analysed", "unknown", "unknown"),
    "POLICIES_NOT_READ": ("not_evaluated", "unknown", "unknown"),
    "NO_POLICY_ENGINE": ("not_evaluated", "unknown", "unknown"),
    "TOOLS_NOT_LISTED": ("not_evaluated", "unknown", "unknown"),
    "REFERENCE": ("not_evaluated", "unknown", "unknown"),
}
TOOL_KEYS = {
    "tool_name", "qualified_name", "tool_id", "target_name", "target_status", "catalogue", "declared",
    "policy", "policy_ids", "principal_match", "groups", "effective", "would_be", "reasons",
}  # fmt: skip
OPERATIONS = ("AuthorizeAction", "PartiallyAuthorizeActions")
# No sentence of either view names an account.
_ACCOUNT = re.compile(r"(?<![0-9A-Za-z])\d{12}(?![0-9A-Za-z])")
# How many agents and gateways are looked at.
LOOKED_AT = 25


def _get(path: str, token=None):
    """One read through the helper every live module uses: (status, body)."""
    return support.api_call(API, "GET", path, token, tries=3)


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Four signed-in people, the agents and the Tool Gateways as security reads them, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "checks": {}}
    with support.signed_in("policy-access", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        tokens = {persona: personas.token(persona) for persona in GROUPS}
        status, agents = _get("/agents", tokens["security"])
        assert status == 200 and agents, (status, agents)
        status, servers = _get("/mcp-servers", tokens["security"])
        assert status == 200, (status, servers)
        try:
            yield {"tokens": tokens, "agents": agents, "servers": {server["id"]: server for server in servers}, "report": report["checks"]}
        finally:
            support.write_report("policy-access", report)


def _tool_access(agent_id: str, token) -> dict:
    status, body = _get(f"/agents/{agent_id}/tool-access", token)
    assert status == 200, (agent_id, status, body)
    assert body["agent_id"] == agent_id and body["evaluated_at"] and isinstance(body["runtime_role_known"], bool), body
    return body


def _decision(tool: dict, mode: str) -> str | None:
    """What the engine decides for the tool: enforced, or what it would decide while it only logs. None without an engine."""
    return {"enforce": tool["effective"], "log_only": tool["would_be"]}.get(mode)


def _check_gateway(gateway: dict, agent: dict, servers: dict) -> None:
    """What the tool access of one linked gateway must hold, whatever its mode."""
    mode = gateway["enforcement_mode"]
    assert mode in MODES and gateway["link_source"] in ("registry", "runtime_env", "tags", None), gateway
    listed = servers.get(gateway["mcp_id"])
    if listed is not None:
        assert mode == listed["cedar_enforcement_mode"], f"{gateway['mcp_id']}: tool access says {mode}, the gateway says {listed['cedar_enforcement_mode']}"
    registered = agent["registration"] == "registered"
    subscribed = set((agent.get("governance") or {}).get("subscribed_tool_ids") or [])
    assert set(gateway["declared_not_deployed"]) <= subscribed, (gateway["declared_not_deployed"], sorted(subscribed))
    sentences = list(gateway["warnings"])
    if mode == "unknown":
        # No reader read the gateway, or the link names none: no tool is listed, and why is said.
        assert gateway["tools"] == [] and gateway["warnings"], gateway
    for tool in gateway["tools"]:
        assert set(tool) == TOOL_KEYS, sorted(set(tool) ^ TOOL_KEYS)
        # One reason for each tool, and it says the two words and the decision.
        assert len(tool["reasons"]) == 1 and tool["reasons"][0]["code"] in BY_REASON and tool["reasons"][0]["text"], tool["reasons"]
        policy, match, decision = BY_REASON[tool["reasons"][0]["code"]]
        assert (tool["policy"], tool["principal_match"]) == (policy, match), (tool["tool_name"], tool["policy"], tool["principal_match"])
        if mode == "none":
            assert (tool["effective"], tool["would_be"], tool["reasons"][0]["code"]) == ("allowed_unenforced", None, "NO_POLICY_ENGINE"), tool
        elif mode == "log_only":
            # Nothing is blocked while the engine only logs: what it would decide is said beside.
            assert (tool["effective"], tool["would_be"]) == ("allowed_unenforced", decision), (tool["tool_name"], tool["effective"], tool["would_be"])
        elif mode == "enforce":
            assert (tool["effective"], tool["would_be"]) == (decision, None), (tool["tool_name"], tool["effective"], tool["would_be"])
        assert (tool["groups"] != []) == (tool["policy"] == "conditional"), (tool["tool_name"], tool["groups"])
        if tool["policy"] in ("permit", "conditional", "not_analysed"):
            assert tool["policy_ids"], f"{tool['tool_name']}: {tool['policy']} and no policy is named"
        # Whether the registration lists the tool is not known for an agent with no registration.
        assert (tool["declared"] is None) == (not registered), (tool["tool_name"], tool["declared"], agent["registration"])
        if tool["reasons"][0]["code"] == "REFERENCE":
            # A gateway of a tenant the caller does not hold: nothing of its policies or targets is shown.
            assert tool["qualified_name"] is None and tool["policy_ids"] == [] and gateway["engine_id"] is None and gateway["declared_not_deployed"] == [], tool
        sentences.append(tool["reasons"][0]["text"])
    named = [sentence for sentence in sentences if _ACCOUNT.search(sentence)]
    assert not named, f"a sentence names an account: {named}"


def test_the_two_views_need_a_signed_in_persona_and_an_id_that_exists(live):
    tokens = live["tokens"]
    paths = [f"/agents/{live['agents'][0]['id']}/tool-access"]
    if live["servers"]:
        paths.append(f"/mcp-servers/{next(iter(live['servers']))}/promotion-check")
    for path in paths:
        assert _get(path)[0] == 401, path
        assert _get(path, "a.b.c")[0] == 401, path
        # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
        # distribution: a person the profile read refuses is never handed a caller key.
        assert _get(path, tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["security"]), path
        status, body = _get(path, tokens["security"])
        assert status == 200, (path, status, body)
    for path in (f"/agents/no-such-agent-{RUN}/tool-access", f"/mcp-servers/no-such-gateway-{RUN}/promotion-check"):
        status, body = _get(path, tokens["security"])
        assert status == 404, (path, status, body)
    if live["servers"]:
        check = f"/mcp-servers/{next(iter(live['servers']))}/promotion-check"
        # The engine's metrics hold two weeks: a window is 1 to 14 days.
        assert _get(f"{check}?days=0", tokens["security"])[0] == 422
        assert _get(f"{check}?days=15", tokens["security"])[0] == 422
        assert _get(f"{check}?days=14", tokens["security"])[0] == 200


def test_tool_access_is_one_layer_of_what_decides_a_call_and_guesses_nothing(live):
    token = live["tokens"]["security"]
    layers, figures = None, collections.Counter()
    first = [agent for agent in live["agents"] if agent["id"] == AGENT_ID]
    for agent in (first + [agent for agent in live["agents"] if agent["id"] != AGENT_ID])[:LOOKED_AT]:
        access = _tool_access(agent["id"], token)
        # The layers the policy engine is not: always named, and the same for every agent.
        assert len(access["not_evaluated"]) == 5 and all(isinstance(layer, str) and layer for layer in access["not_evaluated"]), access["not_evaluated"]
        layers = layers or access["not_evaluated"]
        assert access["not_evaluated"] == layers
        if agent.get("reader_status") == "none":
            # The role the Runtime runs as is read by the cell's reader: without one it is not known.
            assert access["runtime_role_known"] is False, agent["id"]
        for gateway in access["gateways"]:
            _check_gateway(gateway, agent, live["servers"])
            figures[f"gateways {gateway['enforcement_mode']}"] += 1
            for tool in gateway["tools"]:
                figures[f"tools {tool['effective']}" + (f", would be {tool['would_be']}" if tool["would_be"] else "")] += 1
                if not access["runtime_role_known"]:
                    # A role that is not known is never taken for the one a permit names.
                    assert tool["principal_match"] != "runtime_role", (agent["id"], tool["tool_name"])
    live["report"]["tool_access"] = {"agents": min(len(live["agents"]), LOOKED_AT), "layers_not_evaluated": layers, **dict(figures)}


def test_an_agent_of_a_tenant_the_caller_does_not_hold_answers_as_an_id_that_does_not_exist(live):
    tokens = live["tokens"]
    unknown = _get(f"/agents/no-such-agent-{RUN}/tool-access", tokens["security"])
    seen = 0
    for persona in ("developer", "readonly"):
        status, mine = _get("/agents", tokens[persona])
        assert status == 200, (persona, status, mine)
        held = {agent["id"] for agent in mine}
        others = [agent for agent in live["agents"] if agent["id"] not in held]
        if not others:
            continue
        seen += 1
        status, body = _get(f"/agents/{others[0]['id']}/tool-access", tokens[persona])
        assert (status, body) == unknown, (persona, status, body)
        # Twin: security reads the same agent's tool access.
        assert _get(f"/agents/{others[0]['id']}/tool-access", tokens["security"])[0] == 200
        for agent in [agent for agent in live["agents"] if agent["id"] in held][:5]:
            access = _tool_access(agent["id"], tokens[persona])
            for gateway in access["gateways"]:
                _check_gateway(gateway, agent, {})
    if not seen:
        pytest.skip("the product-teams and the portal-readonly group read every agent of this deployment")


def _check_promotion(check: dict, server: dict, days: int) -> None:
    """What a pre-promotion check must hold, whatever its verdict."""
    assert check["gateway_id"] == server["id"] and check["mode"] == server["cedar_enforcement_mode"] and check["verdict"] in VERDICTS, check
    assert isinstance(check["warnings"], list) and isinstance(check["tools"], list) and isinstance(check["tools_not_exercised"], list)
    assert not [warning for warning in check["warnings"] if _ACCOUNT.search(warning)], check["warnings"]
    if check["mode"] != "log_only":
        # The engine enforces, there is none, or no reader read the gateway: nothing is read, and nothing is claimed.
        assert check["verdict"] == "not_applicable", (check["mode"], check["verdict"])
    else:
        assert check["verdict"] != "not_applicable", "an engine that only logs was not checked"
    if check["verdict"] in ("not_applicable", "not_readable"):
        assert check["check_sha256"] is None and check["tools"] == [], check
        if check["verdict"] == "not_applicable":
            assert check["window"] is None and check["totals"] is None and check["sources"] is None, check
        else:
            # Why the decisions could not be read is said, and a count that was not read is never a zero.
            assert check["warnings"], "the decisions could not be read and no reason is given"
        return
    window, totals = check["window"], check["totals"]
    start = dt.datetime.fromisoformat(str(window["from"]).replace("Z", "+00:00"))
    end = dt.datetime.fromisoformat(str(window["to"]).replace("Z", "+00:00"))
    # Whole hours, in UTC, ending with the running hour.
    assert window["days"] == days and end - start == dt.timedelta(days=days) and (end.minute, end.second, start.minute, start.second) == (0, 0, 0, 0), window
    assert check["sources"] == {"metrics": "ok", "spans": "none"}, check["sources"]
    rows = check["tools"]
    for row in rows:
        assert row["operation"] in OPERATIONS and isinstance(row["listed"], bool), row
        assert all(isinstance(row[key], int) and row[key] >= 0 for key in ("allow", "deny", "no_determining_policy")), row
    assert len({(row["tool_name"], row["operation"]) for row in rows}) == len(rows), "a tool and operation is listed twice"
    # The totals are the rows, of both operations.
    for key in ("allow", "deny", "no_determining_policy"):
        assert totals[key] == sum(row[key] for row in rows), (key, totals[key])
    assert totals["mismatch_errors"] is None or totals["mismatch_errors"] >= 0
    single = sum(row["allow"] + row["deny"] + row["no_determining_policy"] for row in rows if row["operation"] == "AuthorizeAction")
    denials = totals["deny"] + totals["no_determining_policy"]
    expected = "no_traffic" if single == 0 else "would_deny" if denials else "clean"
    assert check["verdict"] == expected, f"the counts say {expected} and the verdict is {check['verdict']}: {totals}"
    if check["verdict"] == "no_traffic":
        assert check["warnings"], "no traffic, and it is not said that a new metric can take a while to be listed"
    # A tool that was exercised is not also listed as not exercised.
    assert not {row["tool_name"] for row in rows if row["allow"] + row["deny"] + row["no_determining_policy"]} & set(check["tools_not_exercised"])
    # Two people can tell whether they looked at the same check: the hash is of the answer without the hash.
    body = json.dumps({key: value for key, value in check.items() if key != "check_sha256"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert check["check_sha256"] == hashlib.sha256(body.encode()).hexdigest(), "the hash is not that of the check"


def test_the_promotion_check_counts_what_an_engine_that_only_logs_decided_and_reads_nothing_for_any_other(live):
    token = live["tokens"]["security"]
    figures = collections.Counter()
    first = [server for server in live["servers"].values() if server["id"] == GATEWAY_ID]
    for server in (first + [server for server in live["servers"].values() if server["id"] != GATEWAY_ID])[:LOOKED_AT]:
        status, check = _get(f"/mcp-servers/{server['id']}/promotion-check", token)
        assert status == 200, (server["id"], status, check)
        _check_promotion(check, server, days=7)
        figures[check["verdict"]] += 1
        if check["verdict"] in ("clean", "would_deny", "no_traffic"):
            # Asked again within the hour the check is the same check.
            again = _get(f"/mcp-servers/{server['id']}/promotion-check", token)[1]
            assert again["check_sha256"] == check["check_sha256"] or again["window"] != check["window"], server["id"]
            # A window of one day is counted on its own.
            status, day = _get(f"/mcp-servers/{server['id']}/promotion-check?days=1", token)
            assert status == 200, (status, day)
            _check_promotion(day, server, days=1)
            if day["verdict"] != "not_readable" and check["verdict"] != "not_readable":
                assert day["totals"]["allow"] <= check["totals"]["allow"] and day["totals"]["deny"] <= check["totals"]["deny"], (day["totals"], check["totals"])
    live["report"]["promotion_checks"] = dict(figures)
    if not live["servers"]:
        pytest.skip("this deployment has no Tool Gateway")


def test_the_validation_gateway_is_decided_as_the_fixture_says(live):
    if not (EXPECT_MODE or EXPECT_TOOLS or EXPECT_VERDICT or EXPECT_DENIED):
        pytest.skip("no expectation of a validation Tool Gateway is set (PORTAL_POLICY_ACCESS_EXPECT_*)")
    token = live["tokens"]["security"]
    server = live["servers"].get(GATEWAY_ID)
    assert server is not None, f"PORTAL_POLICY_ACCESS_GATEWAY_ID names {GATEWAY_ID}, which is not a Tool Gateway security reads"
    measured: dict = {"mode": server["cedar_enforcement_mode"]}
    live["report"]["validation_gateway"] = measured
    if EXPECT_MODE:
        assert server["cedar_enforcement_mode"] == EXPECT_MODE, server["cedar_enforcement_mode"]
    if EXPECT_TOOLS:
        access = _tool_access(AGENT_ID, token)
        linked = [gateway for gateway in access["gateways"] if gateway["mcp_id"] == GATEWAY_ID]
        assert len(linked) == 1, f"{AGENT_ID} is not linked to {GATEWAY_ID}: {[gateway['mcp_id'] for gateway in access['gateways']]}"
        mode = linked[0]["enforcement_mode"]
        assert mode in ("log_only", "enforce"), f"the gateway's policy mode is {mode}: its engine decides nothing"
        decided = {tool["tool_name"]: _decision(tool, mode) for tool in linked[0]["tools"]}
        measured["tools"] = {name: {"decision": decided.get(name), "mode": mode} for name in EXPECT_TOOLS}
        measured["runtime_role_known"] = access["runtime_role_known"]
        assert {name: decided.get(name) for name in EXPECT_TOOLS} == EXPECT_TOOLS, decided
        # Twin, in the same answer: a tool that is permitted for the agent's role stands beside one that no permit names.
        if "allowed" in EXPECT_TOOLS.values() and "denied" in EXPECT_TOOLS.values():
            reasons = {tool["tool_name"]: tool["reasons"][0]["code"] for tool in linked[0]["tools"]}
            assert {reasons[name] for name, decision in EXPECT_TOOLS.items() if decision == "denied"} <= {"NO_PERMIT", "PERMIT_OTHER_ROLE"}, reasons
    if EXPECT_VERDICT or EXPECT_DENIED:
        status, check = _get(f"/mcp-servers/{GATEWAY_ID}/promotion-check", token)
        assert status == 200, (status, check)
        measured["promotion_check"] = {key: check[key] for key in ("verdict", "totals", "tools", "tools_not_exercised", "warnings")}
        if EXPECT_VERDICT:
            assert check["verdict"] == EXPECT_VERDICT, (check["verdict"], check["warnings"])
        denied = {row["tool_name"] for row in check["tools"] if row["deny"] + row["no_determining_policy"]}
        assert set(EXPECT_DENIED) <= denied, f"a denial was counted for {sorted(denied)}, expected for {EXPECT_DENIED}"
