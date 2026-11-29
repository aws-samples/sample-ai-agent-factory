# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks for tenant-scoped reads of the Agent Factory Portal.

The `platform`, `security`, `sre` and `finops` roles read the fleet. The
`developer`, `approver` and `readonly` roles read only the tenants their
groups hold in `agenticai/portalGroupTenantMap`. This module proves it on a
deployed portal with four people: a developer, a read-only user whose group
holds another set of tenants, a security user and a platform user.

Every refusal has a positive twin in the same run:

  no token                              -> 401, no scope header   a persona -> 200 with the header
  an agent of a tenant the caller does
    not hold, on the agent route and
    every route under it                -> 404, the body of an    the tenant's own reader, and
                                           unknown id              security -> 200
  a Tool Gateway of such a tenant, and
    every route under it                -> 404, the body of an    security -> 200
                                           unknown id
  a Tool Gateway of such a tenant that
    the caller's agent links to         -> a reference: name,     security -> the gateway whole
                                           policy mode, the tools
                                           subscribed, no address,
                                           no policy text
  a registration of another tenant,
    and its history                     -> 404                    its tenant, and security -> 200
  a principal only another tenant's
    agents name                         -> 404                    security -> 200

It also proves that the fleet summary adds up to the agents the same caller
lists, that fleet health lists only the cells of held tenants, that the
governance graph and the Omni read name nothing outside the caller's
inventory, that the export holds exactly the caller's inventory and says so
in its file name, and that every answer says how it was scoped
(`X-Portal-Read-Scope`, and `read_scope` in the aggregate documents).

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_READ_SCOPE_LIVE=1             opt in to this module
  PORTAL_READ_SCOPE_DEVELOPER_TENANTS  the tenants the developer's group holds
                                       in the deployed tenant map, comma
                                       separated (for example `ws1`)
  PORTAL_READ_SCOPE_READONLY_TENANTS   the same for the read-only group. The
                                       two lists must differ: each twin needs
                                       something one of them reads and the
                                       other does not
  PORTAL_READ_SCOPE_DEVELOPER_GROUP    optional: the developer's group
                                       (default `product-teams`)
  PORTAL_READ_SCOPE_READONLY_GROUP     optional: the read-only group (default
                                       `portal-readonly`). It must be mapped
                                       to the `readonly` role and be in the
                                       tenant map
  PORTAL_READ_SCOPE_EXPECT             `tenant` (default): the checks above.
                                       `fleet`: the portal is deployed with
                                       `agenticai/portalReadScope=fleet`; only
                                       the opt-out check runs, and the two
                                       tenant lists are not needed
  PORTAL_URL                           optional: the address of the web
                                       application. Enables the check that a
                                       browser at that origin may read the
                                       scope header (CORS exposure)
  PORTAL_ENVIRONMENT                   optional (default `nonprod`): the
                                       environment of the marker registrations

The registration checks need a portal deployed with governed actions. Without
them they are skipped, and so is the marker registration that proves a
reference gateway when no agent of the developer links to a gateway of
another tenant.

The run creates users and registrations whose names carry a per-run marker
and removes exactly those. It changes nothing else: every other request is a
read.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import string
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_READ_SCOPE_LIVE") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_READ_SCOPE_LIVE=1 are not set", allow_module_level=True)


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"live mode: {name} is required")
    return value


def _tenant_list(name: str) -> list[str]:
    return sorted({part.strip() for part in _required(name).split(",") if part.strip()})


REGION = _required("PORTAL_REGION")
POOL = _required("PORTAL_USER_POOL_ID")
CLIENT = _required("PORTAL_CLIENT_ID")
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
EXPECT = os.environ.get("PORTAL_READ_SCOPE_EXPECT", "tenant")
if EXPECT not in ("tenant", "fleet"):
    raise RuntimeError("live mode: PORTAL_READ_SCOPE_EXPECT must be tenant or fleet")
FLEET_MODE = EXPECT == "fleet"
DEVELOPER_TENANTS = [] if FLEET_MODE else _tenant_list("PORTAL_READ_SCOPE_DEVELOPER_TENANTS")
READONLY_TENANTS = [] if FLEET_MODE else _tenant_list("PORTAL_READ_SCOPE_READONLY_TENANTS")
if not FLEET_MODE and DEVELOPER_TENANTS == READONLY_TENANTS:
    raise RuntimeError(
        "live mode: PORTAL_READ_SCOPE_DEVELOPER_TENANTS and PORTAL_READ_SCOPE_READONLY_TENANTS must differ; "
        "map the read-only group to another tenant"
    )
ORIGIN = os.environ.get("PORTAL_URL", "").rstrip("/")

import boto3  # noqa: E402
import pyotp  # noqa: E402
from pycognito.aws_srp import AWSSRP  # noqa: E402

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {
    "developer": os.environ.get("PORTAL_READ_SCOPE_DEVELOPER_GROUP", "product-teams"),
    "readonly": os.environ.get("PORTAL_READ_SCOPE_READONLY_GROUP", "portal-readonly"),
    "security": "security-and-risk",
    "platform": "platform-engineering",
}
SCOPED = ("developer", "readonly")
FLEET_READERS = ("security", "platform")
EVERYONE = SCOPED + FLEET_READERS
HEADER = "x-portal-read-scope"
# The routes of one agent. Each answers 200 to a caller who reads the agent and 404 to one who does not.
AGENT_ROUTES = ("", "/runtime", "/deployments", "/traces", "/metrics", "/evals/runs", "/containment", "/evidence", "/mcp-grants")
GATEWAY_ROUTES = ("", "/policies", "/policy-enforcement", "/grants")
UNKNOWN_AGENT = f"no-such-agent-{RUN}"
UNKNOWN_GATEWAY = f"no-such-gateway-{RUN}"
UNKNOWN_RECORD = "A" * 12
REFERENCE_NOTE = (
    "This Tool Gateway is not in a tenant you hold. Its policy mode and the tools your agents "
    "subscribe to are shown; its targets, policies and callers are not."
)
# What a reference never carries.
REFERENCE_CLEARED = (
    "description",
    "endpoint_url",
    "gateway_url",
    "tenant_id",
    "environment",
    "agent_id",
    "account_id",
    "account_alias",
    "cedar_policy_engine_id",
    "cedar_policy_engine_arn",
)
STATES = {"registered_and_detected", "registered_only", "detected_only"}
SEVERITIES = ("low", "medium", "high", "critical")
FLAGS = ("unmanaged", "ownerless", "review_overdue", "inactive", "contained")
# The inventory is cached for a short time, so a new registration shows as an agent a little later.
LISTED_TIMEOUT_SECONDS = 150

tenant_scope = pytest.mark.skipif(FLEET_MODE, reason="PORTAL_READ_SCOPE_EXPECT=fleet: reads are not scoped in this deployment")
fleet_opt_out = pytest.mark.skipif(not FLEET_MODE, reason="PORTAL_READ_SCOPE_EXPECT=fleet is not set")


def _password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Aa1!" + "".join(secrets.choice(alphabet) for _ in range(28))


def _raw(method: str, path: str, token: str | None = None, body: dict | None = None, origin: str | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(f"{API}{path}", method=method, data=data)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if origin:
        request.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()


def _call(method: str, path: str, token: str | None = None, body: dict | None = None):
    status, _, raw = _raw(method, path, token, body)
    try:
        return status, json.loads(raw) if raw else None
    except ValueError:
        return status, raw.decode("utf-8", "replace")


def _get(path: str, token: str | None = None):
    return _call("GET", path, token)


def _sign_in(idp, username: str, password: str) -> str:
    srp = AWSSRP(username=username, password=password, pool_id=POOL, client_id=CLIENT, client=idp)
    start = idp.initiate_auth(AuthFlow="USER_SRP_AUTH", AuthParameters=srp.get_auth_params(), ClientId=CLIENT)
    step = idp.respond_to_auth_challenge(
        ClientId=CLIENT,
        ChallengeName="PASSWORD_VERIFIER",
        ChallengeResponses=srp.process_challenge(start["ChallengeParameters"], srp.get_auth_params()),
    )
    association = idp.associate_software_token(Session=step["Session"])
    verified = idp.verify_software_token(
        Session=association["Session"], UserCode=pyotp.TOTP(association["SecretCode"]).now()
    )
    done = idp.respond_to_auth_challenge(
        ClientId=CLIENT,
        ChallengeName="MFA_SETUP",
        Session=verified["Session"],
        ChallengeResponses={"USERNAME": username},
    )
    return done["AuthenticationResult"]["IdToken"]


def _remove(record_id: str, tokens: dict) -> int:
    """Owned cleanup of one marker registration. A draft is deleted; anything else is retired first."""
    status = _call("DELETE", f"/registrations/{record_id}", tokens["platform"])[0]
    if status == 409:
        _call("POST", f"/registrations/{record_id}/retire", tokens["platform"], {"reason": "Removing a live validation record."})
        status = _call("DELETE", f"/registrations/{record_id}", tokens["platform"])[0]
    return status


@pytest.fixture(scope="module")
def live():
    """Four signed-in people, and the marker registrations this run creates."""
    idp = boto3.client("cognito-idp", region_name=REGION)
    created: list[str] = []
    state: dict = {"tokens": {}, "records": []}
    try:
        for persona, group in GROUPS.items():
            email = f"{MARKER}-{persona}@example.com"
            password = _password()
            idp.admin_create_user(
                UserPoolId=POOL,
                Username=email,
                MessageAction="SUPPRESS",
                UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}],
            )
            created.append(email)
            idp.admin_set_user_password(UserPoolId=POOL, Username=email, Password=password, Permanent=True)
            idp.admin_add_user_to_group(UserPoolId=POOL, Username=email, GroupName=group)
            state["tokens"][persona] = _sign_in(idp, email, password)
        yield state
    finally:
        # Owned cleanup only: this run's registrations, then its users.
        if state["tokens"].get("platform"):
            for record_id in list(state["records"]):
                _remove(record_id, state["tokens"])
        for email in created:
            idp.admin_delete_user(UserPoolId=POOL, Username=email)


@pytest.fixture(scope="module")
def tokens(live) -> dict:
    return live["tokens"]


def _agents(token: str) -> list[dict]:
    status, agents = _get("/agents", token)
    assert status == 200, agents
    return agents


def _servers(token: str) -> list[dict]:
    status, servers = _get("/mcp-servers", token)
    assert status == 200, servers
    return servers


@pytest.fixture(scope="module")
def views(tokens) -> dict:
    """What each person lists: agents and Tool Gateways, by id. Read once, before any marker registration."""
    return {
        persona: {
            "agents": {a["id"]: a for a in _agents(tokens[persona])},
            "servers": {s["id"]: s for s in _servers(tokens[persona])},
        }
        for persona in EVERYONE
    }


def _expected_scope(persona: str) -> dict:
    if persona in FLEET_READERS:
        return {"mode": "fleet", "tenants": []}
    return {"mode": "tenants", "tenants": DEVELOPER_TENANTS if persona == "developer" else READONLY_TENANTS}


def _eventually(check, timeout: int = 45, pause: int = 5):
    """Two reads of a cached inventory can straddle a reload: ask again before calling it a difference."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            return check()
        except AssertionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(pause)


def _registration(tenant: str, suffix: str, **more) -> dict:
    return {
        "tenant_id": tenant,
        "agent_id": f"live-{RUN}-{suffix}",
        "environment": ENVIRONMENT,
        "owner_group": "live-validation",
        "business_purpose": f"Live validation {MARKER}: a registration for the read scope checks.",
        "risk_class": "limited",
        "data_classification": "internal",
        "cost_centre": "validation",
        **more,
    }


def _create(live, token: str, document: dict) -> str | None:
    """Create a marker registration, remembered for removal. None when governed actions are not deployed."""
    status, created = _call("POST", "/registrations", token, document)
    if status in (404, 405):
        return None
    assert status == 201, created
    record_id = created["registration"]["record_id"]
    live["records"].append(record_id)
    return record_id


# --- Who reads what -------------------------------------------------------------------------------


@tenant_scope
def test_users_me_says_what_each_person_reads(tokens):
    assert _raw("GET", "/users/me")[0] == 401
    for persona in EVERYONE:
        status, me = _get("/users/me", tokens[persona])
        assert status == 200, (persona, me)
        assert me["read_scope"] == _expected_scope(persona), (persona, me["read_scope"])
    developer = _get("/users/me", tokens["developer"])[1]
    readonly = _get("/users/me", tokens["readonly"])[1]
    assert developer["portal_role"] == "developer" and readonly["portal_role"] == "readonly"
    # The name list holds the tenants read, and no other.
    assert sorted(t["id"] for t in developer["tenants"]) == [t for t in DEVELOPER_TENANTS if t in _cell_tenants(tokens)]
    assert sorted(t["id"] for t in readonly["tenants"]) == [t for t in READONLY_TENANTS if t in _cell_tenants(tokens)]
    # Reading is not acting: the read-only user holds no authority, whatever it reads.
    assert not (readonly["can_register"] or readonly["can_approve"] or readonly["can_contain"] or readonly["can_release"])
    # Positive twin: the fleet readers are told about every tenant that has a cell.
    security = _get("/users/me", tokens["security"])[1]
    assert {t["id"] for t in security["tenants"]} >= set(DEVELOPER_TENANTS + READONLY_TENANTS) & _cell_tenants(tokens)
    assert _get("/users/me", tokens["platform"])[1]["portal_role"] == "platform"


def _cell_tenants(tokens) -> set[str]:
    """The tenants that have a cell, as a fleet reader's profile names them."""
    return {t["id"] for t in _get("/users/me", tokens["platform"])[1]["tenants"]}


@tenant_scope
def test_every_answer_says_how_it_was_scoped(tokens, views):
    # Not said where no caller was resolved.
    status, headers, _ = _raw("GET", "/agents")
    assert status == 401 and HEADER not in headers
    status, headers, _ = _raw("GET", "/health")
    assert status == 200 and HEADER not in headers
    for persona in EVERYONE:
        word = _expected_scope(persona)["mode"]
        token = tokens[persona]
        for path in ("/users/me", "/agents", "/mcp-servers", "/fleet/summary", "/agents/export", "/agents/export?format=json"):
            status, headers, _ = _raw("GET", path, token)
            assert status == 200 and headers.get(HEADER) == word, (persona, path, status, headers.get(HEADER))
        # On a 404 too: the caller was resolved, the item was not found.
        status, headers, _ = _raw("GET", f"/agents/{UNKNOWN_AGENT}", token)
        assert status == 404 and headers.get(HEADER) == word, (persona, status, headers.get(HEADER))
        # The second download, for an agent the person reads.
        own = next(iter(views[persona]["agents"]), None)
        if own is not None:
            status, headers, body = _raw("GET", f"/agents/{own}/evidence", token)
            assert status == 200 and headers.get(HEADER) == word, (persona, status, headers.get(HEADER))
            assert "attachment" in headers["content-disposition"]
            assert json.loads(body)["generated_by"]["read_scope"] == _expected_scope(persona), persona
    # A route's own refusal says it too: the platform scope of the metrics is not for the read-only role.
    status, headers, _ = _raw("GET", "/observability/metrics?scope=platform", tokens["readonly"])
    assert status == 403 and headers.get(HEADER) == "tenants", (status, headers.get(HEADER))
    # The aggregate documents say it in the body as well.
    for persona in EVERYONE:
        for path in ("/fleet/summary", "/fleet/health", "/governance-graph", "/observability/metrics?scope=tenant", "/omni/observed-services"):
            status, document = _get(path, tokens[persona])
            assert status == 200, (persona, path, document)
            assert document["read_scope"] == _expected_scope(persona), (persona, path, document["read_scope"])


@tenant_scope
def test_a_browser_at_the_portals_origin_may_read_the_scope_header(tokens):
    """The web application reads the header across origins, which needs the HTTP API to expose it."""
    if not ORIGIN:
        pytest.skip("PORTAL_URL is not set")
    for path in ("/fleet/summary", "/agents/export", f"/agents/{UNKNOWN_AGENT}/evidence"):
        _, headers, _ = _raw("GET", path, tokens["developer"], origin=ORIGIN)
        assert headers.get("access-control-allow-origin") == ORIGIN, (path, headers)
        exposed = {name.strip().lower() for name in headers.get("access-control-expose-headers", "").split(",")}
        assert {HEADER, "content-disposition"} <= exposed, (path, exposed)
        assert headers.get(HEADER) == "tenants", (path, headers.get(HEADER))
    # Twin: another origin is told nothing about what it may read.
    _, headers, _ = _raw("GET", "/fleet/summary", tokens["developer"], origin="https://portal-live-validation.example")
    assert headers.get("access-control-allow-origin") != "https://portal-live-validation.example", headers


@tenant_scope
def test_the_agents_list_holds_only_the_tenants_held(views):
    fleet = views["security"]["agents"]
    assert fleet, "the inventory is empty"
    assert set(views["platform"]["agents"]) == set(fleet), "the two fleet readers list different agents"
    for persona in SCOPED:
        mine = views[persona]["agents"]
        assert set(mine) <= set(fleet), (persona, set(mine) - set(fleet))
        held = set(_expected_scope(persona)["tenants"])
        for agent in mine.values():
            # A registration's tenant is one the caller holds.
            claimed = (agent.get("governance") or {}).get("tenant_id")
            if agent["registration"] == "registered" and claimed:
                assert claimed in held, (persona, agent["id"], claimed)
            # An agent no reader reached and nobody registered belongs to no tenant: fleet readers only.
            assert not (agent["inventory_state"] == "detected_only" and agent["reader_status"] == "none"), (persona, agent["id"])
    # The scoping is real in this deployment: each scoped person misses something the fleet readers list.
    hidden = {persona: set(fleet) - set(views[persona]["agents"]) for persona in SCOPED}
    assert hidden["developer"] or hidden["readonly"], "both scoped people list the whole fleet; nothing is proven"
    assert set(views["developer"]["agents"]) != set(views["readonly"]["agents"]), (
        "the developer and the read-only user list the same agents although their tenants differ"
    )


def _agent_twins(views) -> list[tuple[str, tuple[str, ...], tuple[str, ...]]]:
    """(agent id, who must get 404, who must get 200), one agent for each way the views differ."""
    fleet = views["security"]["agents"]
    developer, readonly = set(views["developer"]["agents"]), set(views["readonly"]["agents"])

    def pick(ids: set[str]) -> str | None:
        # Prefer an agent a cell reader read, so that every panel has something to answer with.
        ranked = sorted(ids, key=lambda i: (fleet[i]["reader_status"] != "ok", i))
        return ranked[0] if ranked else None

    twins = []
    only_readonly, only_developer = pick(readonly - developer), pick(developer - readonly)
    fleet_only = pick(set(fleet) - developer - readonly)
    if only_readonly:
        twins.append((only_readonly, ("developer",), ("readonly", "security")))
    if only_developer:
        twins.append((only_developer, ("readonly",), ("developer", "security")))
    if fleet_only:
        twins.append((fleet_only, ("developer", "readonly"), ("security", "platform")))
    return twins


@tenant_scope
@pytest.mark.parametrize("route", AGENT_ROUTES)
def test_an_agent_of_another_tenant_is_not_found_on_any_route(tokens, views, route):
    twins = _agent_twins(views)
    assert twins, "no agent is read by one person and not by another; nothing is proven"
    for agent_id, refused, readers in twins:
        for persona in refused:
            status, headers, body = _raw("GET", f"/agents/{agent_id}{route}", tokens[persona])
            unknown = _raw("GET", f"/agents/{UNKNOWN_AGENT}{route}", tokens[persona])
            assert status == 404, (persona, agent_id, route, status)
            # Existence is not disclosed: the answer is the one an id that does not exist gets.
            assert unknown[0] == 404 and body == unknown[2], (persona, agent_id, route, body, unknown[2])
            assert json.loads(body) == {"detail": "Agent not found"}, (persona, route, body)
            assert headers.get(HEADER) == "tenants"
        for persona in readers:
            status, _, body = _raw("GET", f"/agents/{agent_id}{route}", tokens[persona])
            assert status == 200, (persona, agent_id, route, status, body[:300])


@tenant_scope
def test_a_tool_gateway_of_another_tenant_is_not_found_or_is_a_reference(tokens, views):
    fleet = views["security"]["servers"]
    proven = 0
    for persona in SCOPED:
        mine = views[persona]["servers"]
        assert set(mine) <= set(fleet), (persona, set(mine) - set(fleet))
        for server_id in sorted(set(fleet) - set(mine))[:2]:
            for route in GATEWAY_ROUTES:
                status, _, body = _raw("GET", f"/mcp-servers/{server_id}{route}", tokens[persona])
                unknown = _raw("GET", f"/mcp-servers/{UNKNOWN_GATEWAY}{route}", tokens[persona])
                assert status == 404 and unknown[0] == 404 and body == unknown[2], (persona, server_id, route, status, body)
                assert json.loads(body) == {"detail": "MCP server not found"}, (persona, route, body)
                # Twin: a fleet reader reads the same gateway on the same route.
                status, answer = _get(f"/mcp-servers/{server_id}{route}", tokens["security"])
                assert status == 200, (server_id, route, answer)
            proven += 1
        for server in mine.values():
            # What a scoped person lists is whole or a reference, and says which.
            assert isinstance(server["reference"], bool), (persona, server["id"])
            if not server["reference"]:
                assert server.get("detail") != REFERENCE_NOTE, (persona, server["id"])
    for persona in FLEET_READERS:
        assert not [s["id"] for s in views[persona]["servers"].values() if s["reference"]], "a fleet reader holds every gateway"
    if not proven:
        pytest.skip("every Tool Gateway of the fleet is read or referenced by both scoped people")


def _assert_reference(server: dict, tokens, persona: str) -> None:
    """One reference gateway as `persona` reads it, beside the same gateway as security reads it."""
    server_id = server["id"]
    assert server["reference"] is True and server["detail"] == REFERENCE_NOTE, server
    for name in REFERENCE_CLEARED:
        assert server.get(name) is None, (name, server.get(name))
    assert server["name"] and server["cedar_enforcement_mode"] in ("none", "log_only", "enforce", "unknown"), server
    assert server.get("reader_status", "ok") == "ok", "a reference a reader read must not say it was not read"
    for tool in server["available_tools"]:
        assert tool["tool_id"], tool
        assert tool.get("target_name") is None and tool.get("target_type") is None and tool.get("target_status") is None, tool

    status, detail = _get(f"/mcp-servers/{server_id}", tokens[persona])
    assert status == 200 and detail["reference"] is True, detail
    status, policies = _get(f"/mcp-servers/{server_id}/policies", tokens[persona])
    assert status == 200, policies
    assert policies == {
        "enforcement_mode": server["cedar_enforcement_mode"],
        "engine_id": None,
        "policies": [],
        "editable": False,
        "warnings": [REFERENCE_NOTE],
    }, policies
    status, enforcement = _get(f"/mcp-servers/{server_id}/policy-enforcement", tokens[persona])
    assert status == 200, enforcement
    assert enforcement["engine_id"] is None and enforcement["detail"] == REFERENCE_NOTE, enforcement
    assert enforcement["enforcement_mode"] == server["cedar_enforcement_mode"], enforcement
    status, grants = _get(f"/mcp-servers/{server_id}/grants", tokens[persona])
    assert status == 200 and isinstance(grants, list), grants

    # The graph draws it as a reference, and no other node says so.
    graph = _get("/governance-graph", tokens[persona])[1]
    marked = {n["ref_id"] for n in graph["nodes"] if n["metadata"].get("reference") is True}
    assert server_id in marked, marked
    assert all(n["type"] == "mcp" for n in graph["nodes"] if "reference" in n["metadata"]), "only a gateway can be a reference"
    # A reference is not one of the caller's gateways: the summary does not count it.
    summary = _get("/fleet/summary", tokens[persona])[1]
    whole = [s for s in _servers(tokens[persona]) if not s["reference"]]
    assert summary["gateways_total"] == len(whole), (summary["gateways_total"], len(whole))

    # Positive twin: security reads the same gateway whole.
    status, full = _get(f"/mcp-servers/{server_id}", tokens["security"])
    assert status == 200 and full["reference"] is False, full
    assert full["detail"] != REFERENCE_NOTE
    assert full.get("account_id") or full.get("gateway_url") or full.get("endpoint_url"), "security reads where the gateway is"
    assert full["gateway_arn"] == server["gateway_arn"] and full["name"] == server["name"]
    assert full["cedar_enforcement_mode"] == server["cedar_enforcement_mode"]
    assert {t["tool_id"] for t in server["available_tools"]} <= {t["tool_id"] for t in full["available_tools"]}
    status, full_policies = _get(f"/mcp-servers/{server_id}/policies", tokens["security"])
    assert status == 200 and REFERENCE_NOTE not in full_policies["warnings"], full_policies


@tenant_scope
def test_a_gateway_of_another_tenant_that_an_agent_links_to_is_a_reference(live, tokens, views):
    for persona in SCOPED:
        existing = [s for s in views[persona]["servers"].values() if s["reference"]]
        if existing:
            _assert_reference(existing[0], tokens, persona)
            print(f"reference gateway: {persona} already reads one through an agent's link")
            return

    # No agent of either person links to a gateway of another tenant. Prove it with a registration
    # of the developer's tenant that names such a gateway, made by the platform user (who holds
    # every tenant, so the registrar accepts the reference) and removed afterwards.
    foreign = [
        s
        for server_id, s in sorted(views["security"]["servers"].items())
        if server_id not in views["developer"]["servers"] and s.get("gateway_arn") and s.get("reader_status", "ok") == "ok"
    ]
    if not foreign:
        pytest.skip("the developer reads every Tool Gateway of the fleet: there is nothing to refer to")
    gateway = foreign[0]
    tool_ids = [t["tool_id"] for t in gateway["available_tools"] if t.get("tool_id")][:1]
    more = {"gateway_arn": gateway["gateway_arn"]}
    if tool_ids:
        more["subscribed_tool_ids"] = tool_ids
    record_id = _create(live, tokens["platform"], _registration(DEVELOPER_TENANTS[0], "reference", **more))
    if record_id is None:
        pytest.skip("no agent links to a gateway of another tenant, and governed actions are not deployed")
    try:
        deadline, reference = time.monotonic() + LISTED_TIMEOUT_SECONDS, None
        while reference is None and time.monotonic() < deadline:
            reference = next((s for s in _servers(tokens["developer"]) if s["id"] == gateway["id"]), None)
            if reference is None:
                time.sleep(10)
        assert reference is not None, "the gateway the marker registration names never appeared for the developer"
        _assert_reference(reference, tokens, "developer")
        assert [t["tool_id"] for t in reference["available_tools"]] == tool_ids, "only the subscribed tools are shown"
        # The registration brought the developer a reference and nothing else of that tenant.
        now = {s["id"] for s in _servers(tokens["developer"])}
        assert now - set(views["developer"]["servers"]) - {gateway["id"]} == set(), "more than the reference appeared"
        print(f"reference gateway: proven with marker registration {record_id}, removed afterwards")
    finally:
        assert _remove(record_id, tokens) == 200
        live["records"].remove(record_id)
    # Without the link the gateway is gone again for the developer.
    deadline = time.monotonic() + LISTED_TIMEOUT_SECONDS
    while time.monotonic() < deadline and any(s["id"] == gateway["id"] for s in _servers(tokens["developer"])):
        time.sleep(10)
    assert _get(f"/mcp-servers/{gateway['id']}", tokens["developer"])[0] == 404


# --- Aggregates -----------------------------------------------------------------------------------


@tenant_scope
@pytest.mark.parametrize("persona", EVERYONE)
def test_the_fleet_summary_adds_up_to_what_the_same_person_lists(tokens, persona):
    token = tokens[persona]

    def check():
        agents, servers = _agents(token), _servers(token)
        status, summary = _get("/fleet/summary", token)
        assert status == 200, summary
        assert sorted(a["id"] for a in _agents(token)) == sorted(a["id"] for a in agents), "the inventory changed between reads"
        total = len(agents)
        assert summary["agents_total"] == total, (summary["agents_total"], total)
        assert set(summary["by_inventory_state"]) <= STATES and sum(summary["by_inventory_state"].values()) == total
        assert set(summary["by_risk_level"]) <= set(SEVERITIES) and sum(summary["by_risk_level"].values()) == total
        for flag in FLAGS:
            assert summary["flags"].get(flag, 0) == sum(1 for a in agents if a["flags"][flag] is True), flag
        # A reference is not counted as a gateway.
        whole = [s for s in servers if not s["reference"]]
        assert summary["gateways_total"] == len(whole), (summary["gateways_total"], len(whole))
        assert sum(summary["gateways_by_policy_mode"].values()) == len(whole)
        ids = {a["id"] for a in agents}
        assert {item["agent_id"] for item in summary["needs_attention"]} <= ids, "the summary names an agent the caller does not list"
        assert summary["read_scope"] == _expected_scope(persona)
        return summary

    summary = _eventually(check)
    if persona in SCOPED:
        # No count of what is hidden: nothing in the summary is as large as the fleet's total.
        fleet_total = _get("/fleet/summary", tokens["security"])[1]["agents_total"]
        assert summary["agents_total"] <= fleet_total


@tenant_scope
def test_fleet_health_lists_only_the_cells_of_held_tenants(tokens):
    def cells(persona: str) -> set[tuple]:
        status, health = _get("/fleet/health", tokens[persona])
        assert status == 200, health
        assert health["totals"]["cells"] == len(health["cells"]), (persona, health["totals"])
        return {(c["tenant_id"], c["agent_id"], c["environment"]) for c in health["cells"]}

    fleet = cells("security")
    assert fleet == cells("platform")
    for persona in SCOPED:
        held = set(_expected_scope(persona)["tenants"])
        mine = cells(persona)
        assert {tenant for tenant, _, _ in mine} <= held, (persona, mine)
        # Exactly the fleet's cells of those tenants: none missing, none added.
        assert mine == {cell for cell in fleet if cell[0] in held}, (persona, mine)


@tenant_scope
def test_the_governance_graph_and_the_omni_read_name_nothing_outside_the_inventory(tokens, views):
    fleet_arns = {a["agent_arn"]: a["id"] for a in views["security"]["agents"].values() if a.get("agent_arn")}
    for persona in SCOPED:
        token = tokens[persona]

        def check(token=token, persona=persona):
            agents, servers = {a["id"]: a for a in _agents(token)}, {s["id"] for s in _servers(token)}
            graph = _get("/governance-graph", token)[1]
            assert {n["ref_id"] for n in graph["nodes"] if n["type"] == "agent"} <= set(agents), persona
            assert {n["ref_id"] for n in graph["nodes"] if n["type"] == "mcp"} <= servers, persona
            node_ids = {n["id"] for n in graph["nodes"]}
            assert all(e["source"] in node_ids and e["target"] in node_ids for e in graph["edges"]), persona
            status, observed = _get("/omni/observed-services", token)
            assert status == 200, observed
            own_arns = {a["agent_arn"] for a in agents.values() if a.get("agent_arn")}
            for service in observed["services"]:
                if service["matched_agent_id"]:
                    assert service["matched_agent_id"] in agents, (persona, service["name"])
                # A Runtime of an agent the caller does not read is never named.
                arn = service.get("runtime_arn")
                assert not (arn in fleet_arns and arn not in own_arns), (persona, service["name"])

        _eventually(check)
    # Positive twin: the fleet reader's graph draws every agent of the fleet.
    graph = _get("/governance-graph", tokens["security"])[1]
    drawn = {n["ref_id"] for n in graph["nodes"] if n["type"] == "agent"}
    hidden = set(views["security"]["agents"]) - set(views["developer"]["agents"])
    if hidden:
        assert drawn & hidden, "the fleet reader's graph draws none of the agents the developer does not read"


@tenant_scope
def test_a_principal_only_another_tenants_agents_name_is_not_found(tokens):
    fleet = {n["ref_id"] for n in _get("/governance-graph", tokens["security"])[1]["nodes"] if n["type"] == "group"}
    proven = 0
    for persona in SCOPED:
        mine = {n["ref_id"] for n in _get("/governance-graph", tokens[persona])[1]["nodes"] if n["type"] == "group"}
        for group in sorted(fleet - mine)[:2]:
            path = f"/principals/{urllib.parse.quote(group, safe='')}"
            if _get(path, tokens["security"])[0] != 200:
                continue  # not a principal the route serves; it proves nothing either way
            status, _, body = _raw("GET", path, tokens[persona])
            unknown = _raw("GET", f"/principals/no-such-group-{RUN}", tokens[persona])
            assert status == 404 and unknown[0] == 404 and body == unknown[2], (persona, group, status, body)
            proven += 1
    if not proven:
        pytest.skip("no owner group is named only by agents a scoped person does not read")


@tenant_scope
@pytest.mark.parametrize("persona", EVERYONE)
def test_the_export_holds_exactly_what_the_person_lists_and_its_name_says_so(tokens, persona):
    token = tokens[persona]
    scoped = persona in SCOPED
    name = r"agents-scoped-\d{4}-\d{2}-\d{2}" if scoped else r"agents-\d{4}-\d{2}-\d{2}"

    def check():
        listed = sorted(a["id"] for a in _agents(token))
        status, headers, body = _raw("GET", "/agents/export", token)
        assert status == 200 and headers["content-type"].startswith("text/csv")
        assert re.search(rf'filename="{name}\.csv"', headers["content-disposition"]), headers["content-disposition"]
        rows = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
        assert sorted(r["agent_id"] for r in rows) == listed, persona
        status, headers, body = _raw("GET", "/agents/export?format=json", token)
        assert status == 200 and headers["content-type"].startswith("application/json")
        assert re.search(rf'filename="{name}\.json"', headers["content-disposition"]), headers["content-disposition"]
        assert sorted(r["agent_id"] for r in json.loads(body)) == listed, persona
        return rows

    rows = _eventually(check)
    if scoped:
        # The columns are the same for everyone; only the rows differ.
        fleet = list(csv.DictReader(io.StringIO(_raw("GET", "/agents/export", tokens["security"])[2].decode("utf-8"))))
        assert fleet and (not rows or list(rows[0]) == list(fleet[0]))
        assert len(rows) <= len(fleet)


# --- Registrations --------------------------------------------------------------------------------


@tenant_scope
def test_a_registration_and_its_history_are_read_by_its_tenant_only(live, tokens):
    only_developer = [t for t in DEVELOPER_TENANTS if t not in READONLY_TENANTS]
    if not only_developer:
        pytest.skip("the developer holds no tenant that the read-only user does not hold")
    tenant = only_developer[0]
    record_id = _create(live, tokens["developer"], _registration(tenant, "scope"))
    if record_id is None:
        pytest.skip("governed actions are not deployed: no marker registration can be made")
    detail_path, history_path = f"/registrations/{record_id}", f"/registrations/{record_id}/history"

    # Its tenant and the fleet readers read it, in the list, by id, and its history.
    for persona in ("developer", "security", "platform"):
        status, listed = _get("/registrations", tokens[persona])
        assert status == 200 and record_id in {r["record_id"] for r in listed}, (persona, status)
        status, detail = _get(detail_path, tokens[persona])
        assert status == 200 and detail["tenant_id"] == tenant, (persona, detail)
        status, history = _get(history_path, tokens[persona])
        assert status == 200, (persona, history)
        assert any(e["action"] == "create" and e["outcome"] == "allowed" for e in history["events"]), (persona, history)
        assert all(e["tenant_id"] == tenant for e in history["events"] if e.get("tenant_id")), persona
    # A scoped person lists registrations of held tenants only.
    for persona in SCOPED:
        held = set(_expected_scope(persona)["tenants"])
        listed = _get("/registrations", tokens[persona])[1]
        assert all(r["tenant_id"] in held for r in listed), (persona, {r["tenant_id"] for r in listed} - held)

    # The other tenant's reader: not listed, and not found, with the answer an unknown id gets.
    listed = _get("/registrations", tokens["readonly"])[1]
    assert record_id not in {r["record_id"] for r in listed}
    for path, unknown_path, sentence in (
        (detail_path, f"/registrations/{UNKNOWN_RECORD}", "Registration not found"),
        (history_path, f"/registrations/{UNKNOWN_RECORD}/history", "No history for this registration"),
    ):
        status, headers, body = _raw("GET", path, tokens["readonly"])
        unknown = _raw("GET", unknown_path, tokens["readonly"])
        assert status == 404 and json.loads(body) == {"detail": sentence}, (path, status, body)
        assert unknown[0] == 404 and body == unknown[2], (path, body, unknown[2])
        assert headers.get(HEADER) == "tenants"

    # The same holds for the agent the registration makes: listed for its tenant, not found for the other.
    deadline = time.monotonic() + LISTED_TIMEOUT_SECONDS
    while _get(f"/agents/{record_id}", tokens["security"])[0] != 200:
        assert time.monotonic() < deadline, "the registration never appeared as an agent for security"
        time.sleep(10)
    status, agent = _get(f"/agents/{record_id}", tokens["developer"])
    assert status == 200 and agent["inventory_state"] == "registered_only", agent
    assert agent["governance"]["tenant_id"] == tenant
    status, _, body = _raw("GET", f"/agents/{record_id}", tokens["readonly"])
    assert status == 404 and json.loads(body) == {"detail": "Agent not found"}, (status, body)
    assert record_id in {a["id"] for a in _agents(tokens["developer"])}
    assert record_id not in {a["id"] for a in _agents(tokens["readonly"])}

    assert _remove(record_id, tokens) == 200
    live["records"].remove(record_id)


# --- The opt-out ----------------------------------------------------------------------------------


@fleet_opt_out
def test_with_the_fleet_option_every_mapped_role_reads_the_fleet(tokens):
    """The portal is deployed with agenticai/portalReadScope=fleet: nobody's reads are narrowed."""
    fleet = sorted(a["id"] for a in _agents(tokens["security"]))
    assert fleet, "the inventory is empty"
    for persona in EVERYONE:
        token = tokens[persona]
        status, me = _get("/users/me", token)
        assert status == 200 and me["read_scope"] == {"mode": "fleet", "tenants": []}, (persona, me.get("read_scope"))

        def check(token=token, persona=persona):
            assert sorted(a["id"] for a in _agents(token)) == sorted(a["id"] for a in _agents(tokens["security"])), persona
            assert sorted(s["id"] for s in _servers(token)) == sorted(s["id"] for s in _servers(tokens["security"])), persona

        _eventually(check)
        assert not [s for s in _servers(token) if s["reference"]], persona
        status, headers, _ = _raw("GET", "/agents/export", token)
        assert status == 200 and headers.get(HEADER) == "fleet", (persona, headers.get(HEADER))
        assert re.search(r'filename="agents-\d{4}-\d{2}-\d{2}\.csv"', headers["content-disposition"]), headers["content-disposition"]
        summary = _get("/fleet/summary", token)[1]
        assert summary["read_scope"] == {"mode": "fleet", "tenants": []}, persona
    # Still a refusal without a token: the option widens reads, it does not open the API.
    status, headers, _ = _raw("GET", "/agents")
    assert status == 401 and HEADER not in headers
