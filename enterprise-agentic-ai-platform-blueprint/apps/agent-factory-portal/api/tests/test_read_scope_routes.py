# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Reads are scoped by tenant on every GET route: the properties that hold across the whole application.

1. Coverage: every GET route is classified, and every route whose answer
   depends on the tenants a caller reads gets its service from the scoped
   dependency. A route added later fails here until it is classified.
2. Non-interference: what a caller who reads by tenant receives does not
   change when everything that caller may not read is removed or altered, and
   it equals what the same caller receives, with scoping switched off, from a
   fleet that holds only the caller's tenants.
3. Canary: nothing that names another tenant's resources occurs in any answer
   to such a caller, on any route. The same words do occur for the callers
   who may read them.
4. By id: an item of another tenant answers exactly as an id that does not exist.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError
from fastapi.routing import APIRoute, iter_route_contexts

from portal_api import deps
from portal_api.app import API_PREFIX, create_app
from portal_api.aws import registry
from tests import read_scope_world as w
from tests.fakes import control_finding, threat
from tests.read_scope_world import ROUTE_SCOPE, World, all_urls, sample_urls

ROUTES_DIR = Path(deps.__file__).resolve().parent / "routes"
HEADER = "x-portal-read-scope"


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


# --- 1. coverage ----------------------------------------------------------------------------------


def _all_routes() -> list[Any]:
    """Every route of the application, with the path it is served under, whatever router declared it."""
    return list(iter_route_contexts(create_app().routes))


def _get_routes() -> dict[str, Any]:
    routes = {}
    for route in _all_routes():
        if isinstance(route.original_route, APIRoute) and "GET" in (route.methods or ()):
            routes[(route.path or "").removeprefix(API_PREFIX)] = route
    return routes


def _dependency_calls(dependant: Any) -> set[Any]:
    calls = {dependant.call}
    for child in dependant.dependencies:
        calls |= _dependency_calls(child)
    return calls


def test_every_get_route_is_classified():
    routes = _get_routes()
    assert len(routes) >= 41  # the walk found the application's routes
    unclassified = sorted(set(routes) - set(ROUTE_SCOPE))
    assert not unclassified, f"classify these routes in tests/read_scope_world.py::ROUTE_SCOPE: {unclassified}"
    assert not sorted(set(ROUTE_SCOPE) - set(routes)), "ROUTE_SCOPE lists a route that no longer exists"
    assert set(ROUTE_SCOPE.values()) == {"tenant", "global", "self", "public"}
    # The application serves nothing but GET, so this is every route that returns data.
    everything = _all_routes()
    assert len(everything) == len(routes)
    assert all(isinstance(r.original_route, APIRoute) and r.methods == {"GET"} for r in everything)


def test_an_unclassified_route_fails_the_coverage_check():
    """The twin of the test above: the check is not vacuous."""
    routes = {**_get_routes(), "/new-read": object()}
    assert sorted(set(routes) - set(ROUTE_SCOPE)) == ["/new-read"]


def test_every_tenant_route_gets_its_service_from_the_scoped_dependency():
    for path, route in _get_routes().items():
        calls = _dependency_calls(route.dependant)
        kind = ROUTE_SCOPE[path]
        if kind == "tenant":
            assert deps.scoped_service in calls, f"{path} does not use deps.Service"
        if kind == "public":
            assert deps.caller_scope not in calls and deps.scoped_service not in calls, path
        else:
            # Every route with a caller settles the caller's scope, which the header reports.
            assert deps.caller_scope in calls, f"{path} does not resolve its caller through deps.CurrentPrincipal"
        if kind in ("self", "public"):
            assert deps.scoped_service not in calls, path


def test_no_route_reaches_the_service_another_way():
    """No route file names the unbound service, builds a service, or calls a loader of the fleet."""
    forbidden = re.compile(
        r"get_service|PortalService\(|_fleet_inventory|_fleet_health|\.records\(|\.agent_registry_records\(|for_scope"
    )
    files = sorted(ROUTES_DIR.glob("*.py"))
    assert len(files) >= 10
    for file in files:
        found = forbidden.findall(file.read_text(encoding="utf-8"))
        assert not found, f"{file.name}: {found}"
    # Twin: the pattern does find the one module that is allowed to do these things.
    assert forbidden.findall((ROUTES_DIR.parent / "deps.py").read_text(encoding="utf-8"))


def test_the_unbound_service_serves_no_route(world, monkeypatch):
    """A route that took the process-wide service without the scoped dependency would answer 500, not the fleet."""
    world.app.dependency_overrides[deps.scoped_service] = lambda: world.service
    status, body = world.get("/agents", w.PLATFORM)
    assert (status, body) == (500, {"detail": "Portal configuration error"})
    del world.app.dependency_overrides[deps.scoped_service]
    assert world.get("/agents", w.PLATFORM)[0] == 200


# --- helpers for the properties ----------------------------------------------------------------------

_VOLATILE = {"read_scope", "generated_at", "checked_at", "assessed_at", "evaluated_at"}


def _stable(value: Any) -> Any:
    """A body without what differs from one run to the next, or says how it was scoped."""
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in value.items() if k not in _VOLATILE}
    if isinstance(value, list):
        return [_stable(v) for v in value]
    return value


# The counts that are of an account and not of an agent the caller reads. A caller who reads by
# tenant is sent null for them, wherever its tenant runs.
ACCOUNT_COUNTS = ("findings_not_attributed", "account_findings_not_attributed")


def _without_account_counts(value: Any) -> Any:
    """A body with the counts of the account set to null, as a caller who reads by tenant is sent them."""
    if isinstance(value, dict):
        return {k: None if k in ACCOUNT_COUNTS else _without_account_counts(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_account_counts(v) for v in value]
    return value


def _account_counts(value: Any) -> list[Any]:
    """Every value that some answers carry under one of ``ACCOUNT_COUNTS``, for a source that was read."""
    if isinstance(value, dict):
        found = []
        for key, inner in value.items():
            if key == "account_findings_not_attributed" and value.get("source") != "guardduty":
                continue  # every source carries the field, and only GuardDuty has such a count
            found += [inner] if key in ACCOUNT_COUNTS else _account_counts(inner)
        return found
    if isinstance(value, (list, tuple)):
        return [count for inner in value for count in _account_counts(inner)]
    return []


def _answers(
    world: World, claims: dict[str, str], kind: str | None = "tenant"
) -> dict[tuple[str, str], tuple[int, Any]]:
    answers = {}
    for _, path, query in all_urls(kind):
        status, body = world.get(path, claims, query)
        answers[(path, query)] = (status, _stable(body))
    return answers


def _everything(world: World, claims: dict[str, str], skip: Any = None) -> str:
    """Every answer to one caller on every sample of every GET route, bodies and headers, as one text.

    ``skip`` leaves out the answers of the paths it is true for.
    """
    parts = []
    for _, path, query in all_urls():
        status, body, headers = world.call(path, claims, query)
        assert status in (200, 403, 404), (path, query, status, body)
        if skip is None or not skip(path):
            # Not the address: it holds the id that was asked for, which is the caller's own words.
            parts.append(f"{status} {json.dumps(headers)} {body}")
    return "\n".join(parts)


@pytest.mark.parametrize("claims", [w.PLATFORM, w.DEV1, w.READER0], ids=["fleet", "tenant", "no-tenants"])
def test_dashboard_projects_one_inventory_even_with_the_cache_disabled(monkeypatch, claims):
    world = World(monkeypatch, omni_in_place_one=True)
    world.service.settings = replace(world.settings, cache_ttl_seconds=0)
    registry_reads: list[str] = []
    original = registry.list_records

    def count(client, registry_id):
        registry_reads.append(registry_id)
        return original(client, registry_id)

    monkeypatch.setattr(registry, "list_records", count)
    status, dashboard = world.get("/fleet/dashboard", claims)
    assert status == 200 and dashboard["errors"] == {}
    assert registry_reads == [world.settings.registry_id]  # shared governance registry, paged once
    for section, route in (
        ("agents", "/agents"),
        ("summary", "/fleet/summary"),
        ("health", "/fleet/health"),
        ("posture", "/fleet/posture"),
        ("observed", "/omni/observed-services"),
    ):
        status, previous = world.get(route, claims)
        assert status == 200 and _stable(dashboard[section]) == _stable(previous), section


@pytest.mark.parametrize("claims", [w.PLATFORM, w.DEV1], ids=["fleet", "tenant"])
@pytest.mark.parametrize("partial", [False, True], ids=["list-failed", "descriptor-failed"])
def test_dashboard_retains_cell_health_and_recovers_after_a_registry_failure(world, monkeypatch, partial, claims):
    world.service.settings = replace(world.settings, cache_ttl_seconds=60)
    original = registry.list_records

    def broken(client, registry_id):
        if partial:
            return [*original(client, registry_id), registry.UnreadRecord(recordId="hidden-record")]
        raise ClientError({"Error": {"Code": "ThrottlingException", "Message": "private record"}}, "List")

    monkeypatch.setattr(registry, "list_records", broken)
    status, dashboard = world.get("/fleet/dashboard", claims)
    assert status == 200 and dashboard["health"]["cells"]
    assert all(cell["agent_ref"] is None for cell in dashboard["health"]["cells"])
    assert set(dashboard["errors"]) == {"agents", "summary", "posture", "observed"}
    assert all(dashboard[key] is None for key in dashboard["errors"])
    assert "private record" not in str(dashboard) and "hidden-record" not in str(dashboard)
    monkeypatch.setattr(registry, "list_records", original)
    status, recovered = world.get("/fleet/dashboard", claims)
    assert status == 200 and recovered["errors"] == {} and recovered["agents"]


# --- 2. non-interference ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("claims", "visible"),
    [
        # ws1 keeps its own part and the gateway of hub9 its registration links to, with everything
        # a reference does not show changed. The registration of ws1 that claims a Runtime of ws2
        # stays: it is a record of ws1, and it stays hidden as an agent.
        (w.DEV1, {"parts": ("ws1",), "hub": "altered"}),
        (w.APPROVER1, {"parts": ("ws1",), "hub": "altered"}),
        (w.READER1, {"parts": ("ws1",), "hub": "altered"}),
        (w.DEV2, {"parts": ("ws2",), "hub": None}),
        # A caller who holds no tenant: nothing at all may exist.
        (w.READER0, {"parts": (), "hub": None}),
    ],
    ids=["developer-ws1", "approver-ws1", "readonly-ws1", "developer-ws2", "readonly-no-tenant"],
)
def test_what_a_scoped_caller_receives_does_not_depend_on_what_it_may_not_read(monkeypatch, claims, visible):
    whole = _answers(World(monkeypatch), claims)
    reduced = _answers(World(monkeypatch, **visible), claims)
    assert whole.keys() == reduced.keys() and len(whole) > 60
    for key in whole:
        assert whole[key] == reduced[key], key
    # Twin: a fleet reader does notice the difference, so the two fleets are not the same fleet.
    assert _answers(World(monkeypatch), w.SECURITY) != _answers(World(monkeypatch, **visible), w.SECURITY)


@pytest.mark.parametrize(("claims", "tenant"), [(w.DEV1, "ws1"), (w.DEV2, "ws2")], ids=["ws1", "ws2"])
def test_a_scoped_answer_equals_the_answer_of_a_fleet_that_holds_only_the_callers_tenants(monkeypatch, claims, tenant):
    """The same caller, on a fleet that is only its tenant's, with scoping switched off."""
    scoped = _answers(World(monkeypatch, foreign_link=False, cross=False), claims)
    alone = World(
        monkeypatch,
        parts=(tenant,),
        tenants=(tenant,),
        hub=None,
        foreign_link=False,
        cross=False,
        read_scope="fleet",
    )
    unscoped = _answers(alone, claims)
    for key in scoped:
        status, body = unscoped[key]
        assert scoped[key] == (status, _without_account_counts(body)), key
    # The one difference between the two: a count that is of the account and not of an agent. It
    # is sent to a caller who reads the fleet, which this caller is in the fleet of its own, and
    # to no caller who reads by tenant (``PortalService._account_counts_shown``).
    assert set(_account_counts(scoped)) == {None} and len(_account_counts(scoped)) >= 2
    assert None not in _account_counts(unscoped) and len(_account_counts(unscoped)) == len(_account_counts(scoped))
    # The reduced fleet is not empty, and the caller is told how each answer was scoped.
    assert len(scoped[("/agents", "")][1]) >= 1
    assert World(monkeypatch).get("/fleet/summary", claims)[1]["read_scope"] == {"mode": "tenants", "tenants": [tenant]}
    assert alone.get("/fleet/summary", claims)[1]["read_scope"] == {"mode": "fleet", "tenants": []}


HUBRT_ARN = w._arn(w.PLACE_ONE, "runtime", "hubrt_agent-HHHHHHHHHH")


def _shared_account(monkeypatch: pytest.MonkeyPatch, neighbour: str) -> World:
    """The fleet, with a finding in the shared account about a role that a Runtime of hub9 can run as.

    ``neighbour``: ``absent`` (no Runtime runs as that role: the finding names no agent's role),
    ``present`` (hub9 runs a Runtime as it) or ``loud`` (and that Runtime holds more findings,
    control results and images than one shared list is read to).
    """
    world = World(monkeypatch, foreign_link=False, cross=False)
    world.cell_one.threats.append(threat("finding-about-hubrt", "hubrt-runtime-role", 9.5, account=w.PLACE_ONE))
    if neighbour == "absent":
        return world
    world.one.runtimes.append(w._runtime(HUBRT_ARN, w._tags("hub9", "hub-agent", "nonprod")))
    if neighbour == "loud":
        world.cell_one.threats += [
            threat(f"hubrt-{n:03}", "hubrt-runtime-role", 9.5, account=w.PLACE_ONE) for n in range(230)
        ]
        world.cell_one.controls += [control_finding(f"Control.{n}", HUBRT_ARN, "FAILED") for n in range(520)]
        registry = f"{w.PLACE_ONE}.dkr.ecr.{w.REGION}.amazonaws.com"
        for n in range(25):
            arn = w._arn(w.PLACE_ONE, "runtime", f"hubimg{n:02}_agent-IIIIIIII{n:02}")
            bundle = w._runtime(arn, w._tags("hub9", f"hub-image-{n:02}", "nonprod"))
            bundle["detail"].update(artifactKind="container", containerUri=f"{registry}/hub/agent-{n:02}:v1")
            world.one.runtimes.append(bundle)
    return world


@pytest.mark.parametrize("claims", [w.DEV1, w.APPROVER1, w.READER1], ids=["developer", "approver", "readonly"])
def test_no_answer_to_a_caller_of_one_tenant_changes_with_what_another_tenant_runs_in_its_account(monkeypatch, claims):
    """TS-3 and TS-4, on every route. The foreign Runtime comes and goes, and the finding about its role stays.

    The properties above remove a foreign Runtime together with everything about it. An account's
    security services do not: a finding about a role outlives the Runtime that ran as it, and a
    bound on what is read is of the account.
    """
    absent = _answers(_shared_account(monkeypatch, "absent"), claims)
    assert len(absent) > 60
    for neighbour in ("present", "loud"):
        there = _answers(_shared_account(monkeypatch, neighbour), claims)
        assert there.keys() == absent.keys()
        for key in absent:
            assert there[key] == absent[key], (neighbour, key)
    # Twin: a caller who reads the fleet is told the difference, so the fleets are not the same fleet.
    fleet = [_answers(_shared_account(monkeypatch, kind), w.SECURITY) for kind in ("absent", "present", "loud")]
    assert fleet[0] != fleet[1] != fleet[2]
    posture_of_the_fleet = [answers[("/fleet/posture", "")][1]["accounts"][0] for answers in fleet]
    assert [row["findings_not_attributed"] for row in posture_of_the_fleet[:2]] == [3, 2]


# --- 3. canary --------------------------------------------------------------------------------------

# What names something of ws2. None of it may reach a caller who holds only ws1.
WS2_WORDS = (
    "ws2",
    "beta",
    "gamma",
    "lone_agent",
    "Wanda Sponsor",
    "Ws2OnlyPolicy",
    "place-two",
    w.PLACE_TWO,
    "beth-ws2-user",
    w.OMNI_URL,
)
# What names something of ws1. None of it may reach a caller who holds only ws2.
WS1_WORDS = (
    "ws1",
    "alpha",
    "omega",
    "Sam Alpha",
    "Ws1OnlyPolicy",
    "place-one",
    w.PLACE_ONE,
    "al-ws1-user",
    "cross-agent",
)
# What belongs to neither: the gateway of hub9 beyond what a reference shows, the Runtime with no
# tag, the Runtime no cell covers, and what telemetry alone shows.
NOBODYS_WORDS = (
    "hub9",
    "Hub gateway description",
    "common_engine",
    "HubOnlyPolicy",
    "p-hub",  # the id and name of that gateway's policy, which an analysis of its policies would name
    "untagged",
    "rogue",
    w.NO_CELL,
    "stray-node",
)
# The Runtime in the place of ws2 that a registration of ws1 claims. The registration is ws1's own
# record, so ws1 reads those words there; the agent is read by neither.
CROSS_WORDS = ("delta",)


def _present(text: str, words: tuple[str, ...]) -> list[str]:
    return [word for word in words if word in text]


@pytest.mark.parametrize("claims", [w.DEV1, w.APPROVER1, w.READER1], ids=["developer", "approver", "readonly"])
def test_nothing_of_another_tenant_reaches_a_caller_of_ws1_on_any_route(monkeypatch, claims):
    text = _everything(World(monkeypatch, cross=False), claims)
    assert _present(text, WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS) == []
    assert "tool-hidden" in text  # the catalog is the same for every caller
    # Its own fleet is there: the canary is not passing on an empty answer.
    mine = ("alpha", "omega", "Ws1OnlyPolicy", "al-ws1-user", "place-one")
    assert _present(text, mine) == list(mine)


@pytest.mark.parametrize("claims", [w.DEV1, w.APPROVER1, w.READER1], ids=["developer", "approver", "readonly"])
def test_a_registration_that_claims_another_tenants_runtime_shows_its_own_words_and_no_agent(world, claims):
    """A record of ws1 names a Runtime in the place of ws2. ws1 wrote that ARN and reads it back, there only."""
    own_record = lambda path: path.startswith("/registrations")  # noqa: E731
    text = _everything(world, claims, skip=own_record)
    assert _present(text, WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS) == []
    records = _everything(world, claims, skip=lambda path: not own_record(path))
    assert _present(records, ("delta", w.PLACE_TWO, "cross-agent")) == ["delta", w.PLACE_TWO, "cross-agent"]
    # Nothing else of ws2 comes with it: the ARN is what the record says, not what the portal read.
    others = tuple(word for word in WS2_WORDS if word != w.PLACE_TWO)
    assert _present(records, others + NOBODYS_WORDS) == []


def test_nothing_of_another_tenant_reaches_a_caller_of_ws2_on_any_route(world):
    text = _everything(world, w.DEV2)
    assert _present(text, WS1_WORDS + NOBODYS_WORDS + CROSS_WORDS) == []
    # Twin: everything of ws2 does reach the developer of ws2.
    assert _present(text, WS2_WORDS) == list(WS2_WORDS)


def test_a_caller_who_holds_no_tenant_receives_nothing_of_anybody(world):
    text = _everything(world, w.READER0)
    assert _present(text, WS1_WORDS + WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS) == []


@pytest.mark.parametrize("role", sorted(w.FLEET_READERS))
def test_the_same_words_reach_every_fleet_reader(world, role):
    text = _everything(world, w.FLEET_READERS[role])
    everything = WS1_WORDS + WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS
    assert _present(text, everything) == list(everything)


def test_a_readonly_group_mapped_to_every_tenant_reads_the_fleet(world):
    text = _everything(world, w.AUDITOR)
    everything = WS1_WORDS + WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS
    assert _present(text, everything) == list(everything)


def test_with_scoping_switched_off_every_role_reads_the_fleet(monkeypatch):
    world = World(monkeypatch, read_scope="fleet")
    everything = WS1_WORDS + WS2_WORDS + NOBODYS_WORDS + CROSS_WORDS
    for claims in (w.DEV1, w.READER0):
        assert _present(_everything(world, claims), everything) == list(everything)


# --- 4. by id ---------------------------------------------------------------------------------------

# For each path parameter: an id of ws2, and an id that does not exist.
HIDDEN_AND_UNKNOWN = {
    "agent_id": [(w.REC_BETA, w.UNKNOWN_RECORD), (w.GAMMA_ID, w.UNKNOWN_AGENT)],
    "server_id": [(w.G2_ID, w.UNKNOWN_GATEWAY)],
    "principal_id": [("beta-owners", "nobody-owners")],
    "record_id": [(w.REC_BETA, w.UNKNOWN_RECORD), (w.GONE_WS2, w.UNKNOWN_RECORD)],
    # A proposal of ws2 in each status, each beside an id of the same form that names no proposal.
    "proposal_id": [(proposal_id, w.UNKNOWN_PROPOSAL) for proposal_id in w.PROPOSALS["ws2"].values()],
}
BY_ID = [
    (template, name, hidden, unknown)
    for template, kind in ROUTE_SCOPE.items()
    if kind == "tenant"
    for name, pairs in HIDDEN_AND_UNKNOWN.items()
    if "{" + name + "}" in template
    for hidden, unknown in pairs
    # A deleted record has a history and nothing else.
    if not (hidden == w.GONE_WS2 and not template.endswith("/history"))
    # Only an approved proposal has a descriptor: its own tenant is answered 404 for every other.
    if not (template.endswith("/descriptor") and hidden != w.PROPOSALS["ws2"]["approved"])
]


def test_every_tenant_route_with_an_id_is_tried():
    with_id = {template for template, kind in ROUTE_SCOPE.items() if kind == "tenant" and "{" in template}
    assert {template for template, *_ in BY_ID} == with_id and len(with_id) == 24


@pytest.mark.parametrize(("template", "name", "hidden", "unknown"), BY_ID)
def test_an_item_of_another_tenant_answers_as_an_id_that_does_not_exist(world, template, name, hidden, unknown):
    marker = "{" + name + "}"
    hidden_path, unknown_path = template.replace(marker, hidden), template.replace(marker, unknown)
    for caller in (w.DEV1, w.APPROVER1, w.READER0):
        status, body, headers = world.call(hidden_path, caller)
        assert status == 404, (hidden_path, body)
        assert (status, body) == world.call(unknown_path, caller)[:2]
        assert headers[HEADER] == "tenants"
    # Twins: the tenant that holds it, and the fleet readers, read it.
    for caller in (w.DEV2, w.SECURITY, w.SRE, w.FINOPS, w.PLATFORM, w.AUDITOR):
        assert world.call(hidden_path, caller)[0] == 200, (hidden_path, caller)
        assert world.call(unknown_path, caller)[0] == 404


def test_the_items_nobody_holds_are_read_by_fleet_readers_only(world):
    for agent_id in (w.UNTAGGED_ID, w.ROGUE_ID, w.REC_CROSS):
        for caller in (w.DEV1, w.DEV2, w.APPROVER1, w.READER1):
            assert world.get(f"/agents/{agent_id}", caller) == (404, {"detail": "Agent not found"}), agent_id
        for caller in (w.SECURITY, w.PLATFORM, w.AUDITOR):
            assert world.get(f"/agents/{agent_id}", caller)[0] == 200
    # The Runtime with no tag runs in a place two tenants share: someone who holds both reads it.
    assert world.get(f"/agents/{w.UNTAGGED_ID}", w.DEV_ONE)[0] == 200
    assert world.get(f"/agents/{w.ROGUE_ID}", w.DEV_ONE)[0] == 404


# --- the header, the export, and how an answer says it is scoped ---------------------------------------


@pytest.mark.parametrize(
    ("claims", "mode"),
    [(w.DEV1, "tenants"), (w.READER0, "tenants"), (w.SECURITY, "fleet"), (w.PLATFORM, "fleet"), (w.AUDITOR, "fleet")],
)
def test_every_answer_to_a_caller_says_how_it_was_scoped(world, claims, mode):
    for template, path, query in all_urls():
        status, _, headers = world.call(path, claims, query)
        if ROUTE_SCOPE[template] == "public":
            assert HEADER not in headers
        else:
            # Also on a 404, on a 403 of the route itself, and on the two downloads.
            assert headers.get(HEADER) == mode, (path, status)


def test_an_answer_to_nobody_carries_no_scope(world):
    for template, path, query in all_urls():
        status, _, headers = world.call(path, None, query)
        assert HEADER not in headers
        assert status == (200 if ROUTE_SCOPE[template] == "public" else 401)
    status, _, headers = world.call("/agents", {"sub": "x", "cognito:groups": "[strangers]"})
    assert status == 403 and HEADER not in headers


def test_a_browser_script_may_read_the_header(world):
    request_headers = {"origin": "https://portal.example.com"}
    from tests.test_api import event

    response = world.handler(event("/agents", "GET", w.DEV1, headers=request_headers), None)
    exposed = {h.strip() for h in response["headers"]["access-control-expose-headers"].split(",")}
    assert exposed == {"content-disposition", "x-portal-read-scope", "x-portal-list-truncated"}


@pytest.mark.parametrize("fmt", ["csv", "json"])
def test_the_export_holds_the_callers_agents_and_its_file_name_says_when_it_is_scoped(world, fmt):
    def export(claims: dict[str, str]) -> tuple[str, str, str]:
        status, body, headers = world.call("/agents/export", claims, f"format={fmt}")
        assert status == 200
        return body, headers["content-disposition"], headers[HEADER]

    body, name, mode = export(w.DEV1)
    assert re.fullmatch(rf'attachment; filename="agents-scoped-\d{{4}}-\d\d-\d\d\.{fmt}"', name) and mode == "tenants"
    assert w.REC_ALPHA in body and w.REC_BETA not in body
    whole, whole_name, whole_mode = export(w.SECURITY)
    assert (
        re.fullmatch(rf'attachment; filename="agents-\d{{4}}-\d\d-\d\d\.{fmt}"', whole_name) and whole_mode == "fleet"
    )
    assert w.REC_ALPHA in whole and w.REC_BETA in whole
    # The columns are the same: the scope is in the name and the header, not in the file.
    first = (lambda text: text.splitlines()[0]) if fmt == "csv" else (lambda text: sorted(json.loads(text)[0]))
    assert first(body) == first(whole)
    ids = [a["id"] for a in world.get("/agents", w.DEV1)[1]]
    assert all(agent_id in body for agent_id in ids) and len(ids) == 2


def test_the_evidence_download_says_how_it_was_scoped(world):
    status, body, headers = world.call(f"/agents/{w.REC_ALPHA}/evidence", w.DEV1)
    assert status == 200 and headers[HEADER] == "tenants" and "attachment" in headers["content-disposition"]
    assert json.loads(body)["generated_by"]["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    whole = json.loads(world.call(f"/agents/{w.REC_ALPHA}/evidence", w.SECURITY)[1])
    assert whole["generated_by"]["read_scope"] == {"mode": "fleet", "tenants": []}


def test_the_descriptor_download_says_how_it_was_scoped(world):
    path = f"/proposals/{w.PROPOSALS['ws1']['approved']}/descriptor"
    status, body, headers = world.call(path, w.DEV1)
    assert status == 200 and headers[HEADER] == "tenants" and "attachment" in headers["content-disposition"]
    assert json.loads(body)["tenant_id"] == "ws1"
    # The file is the same for a fleet reader: the scope decides who is handed it, not what it holds.
    whole = world.call(path, w.SECURITY)
    assert whole[0] == 200 and whole[2][HEADER] == "fleet" and whole[1] == body
    # Twin: a caller who does not read the tenant is handed nothing, and is told how that was scoped.
    status, _, headers = world.call(path, w.DEV2)
    assert status == 404 and headers[HEADER] == "tenants"


AGGREGATES = (
    "/fleet/summary",
    "/fleet/health",
    "/governance-graph",
    "/observability/metrics",
    "/omni/observed-services",
    "/catalog/golden-paths",
    "/me/agents",
    "/fleet/posture",
)


@pytest.mark.parametrize("path", AGGREGATES)
def test_every_aggregate_document_carries_its_scope(world, path):
    query = "scope=tenant" if path == "/observability/metrics" else ""
    assert world.get(path, w.DEV1, query)[1]["read_scope"] == {"mode": "tenants", "tenants": ["ws1"]}
    assert world.get(path, w.READER0, query)[1]["read_scope"] == {"mode": "tenants", "tenants": []}
    assert world.get(path, w.SECURITY, query)[1]["read_scope"] == {"mode": "fleet", "tenants": []}


# --- /users/me --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("claims", "role", "scope", "names"),
    [
        (w.PLATFORM, "platform", {"mode": "fleet", "tenants": []}, ["hub9", "ws1", "ws2"]),
        (w.SECURITY, "security", {"mode": "fleet", "tenants": []}, ["hub9", "ws1", "ws2"]),
        (w.SRE, "sre", {"mode": "fleet", "tenants": []}, ["hub9", "ws1", "ws2"]),
        (w.FINOPS, "finops", {"mode": "fleet", "tenants": []}, ["hub9", "ws1", "ws2"]),
        (w.DEV1, "developer", {"mode": "tenants", "tenants": ["ws1"]}, ["ws1"]),
        (w.DEV_ONE, "developer", {"mode": "tenants", "tenants": ["hub9", "ws1"]}, ["hub9", "ws1"]),
        (w.APPROVER1, "approver", {"mode": "tenants", "tenants": ["ws1"]}, ["ws1"]),
        (w.READER1, "readonly", {"mode": "tenants", "tenants": ["ws1"]}, ["ws1"]),
        (w.READER0, "readonly", {"mode": "tenants", "tenants": []}, []),
        (w.AUDITOR, "readonly", {"mode": "fleet", "tenants": []}, ["hub9", "ws1", "ws2"]),
    ],
)
def test_the_current_user_is_told_what_it_reads(world, claims, role, scope, names):
    status, body = world.get("/users/me", claims)
    assert status == 200 and body["portal_role"] == role
    assert body["read_scope"] == scope
    assert [tenant["id"] for tenant in body["tenants"]] == names
    # Reading the fleet gives no authority: the auditors' group acts for no tenant.
    if claims is w.AUDITOR:
        assert body["registration_tenants"] == [] and not body["can_register"] and not body["can_contain"]
    if claims is w.SECURITY:
        assert body["registration_tenants"] == ["ws1"]  # reads wide, acts for the tenants it holds


def test_with_scoping_switched_off_the_current_user_reads_the_fleet(monkeypatch):
    world = World(monkeypatch, read_scope="fleet")
    for claims in (w.DEV1, w.READER0):
        body = world.get("/users/me", claims)[1]
        assert body["read_scope"] == {"mode": "fleet", "tenants": []}
        assert [tenant["id"] for tenant in body["tenants"]] == ["hub9", "ws1", "ws2"]


def test_without_a_tenant_map_a_scoped_role_reads_nothing_and_a_fleet_role_everything(monkeypatch):
    world = World(monkeypatch, tenant_map=None)
    assert world.get("/users/me", w.DEV1)[1]["read_scope"] == {"mode": "tenants", "tenants": []}
    assert world.get("/agents", w.DEV1) == (200, [])
    assert world.get("/registrations", w.DEV1) == (200, [])
    assert len(world.get("/agents", w.SECURITY)[1]) == 7


# --- lists and aggregates ---------------------------------------------------------------------------


def _ids(world: World, path: str, claims: dict[str, str], query: str = "") -> list[str]:
    status, body = world.get(path, claims, query)
    assert status == 200
    return sorted(item["id"] for item in body)


def test_the_agent_list_holds_the_callers_tenants(world):
    assert _ids(world, "/agents", w.DEV1) == sorted([w.REC_ALPHA, w.REC_OMEGA])
    assert _ids(world, "/agents", w.DEV2) == sorted([w.REC_BETA, w.GAMMA_ID])
    assert _ids(world, "/agents", w.DEV_ONE) == sorted([w.REC_ALPHA, w.REC_OMEGA, w.UNTAGGED_ID])
    assert _ids(world, "/agents", w.READER0) == []
    everything = sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_BETA, w.REC_CROSS, w.GAMMA_ID, w.UNTAGGED_ID, w.ROGUE_ID])
    for claims in (w.SECURITY, w.SRE, w.FINOPS, w.PLATFORM, w.AUDITOR):
        assert _ids(world, "/agents", claims) == everything
    # A filter never widens the scope.
    assert _ids(world, "/agents", w.DEV1, "tenant_id=ws2") == []
    assert _ids(world, "/agents", w.SECURITY, "tenant_id=ws2") == sorted([w.REC_BETA, w.GAMMA_ID])


def test_the_registrations_are_those_of_the_callers_tenants(world):
    def listed(claims: dict[str, str], query: str = "") -> list[str]:
        status, body = world.get("/registrations", claims, query)
        assert status == 200
        return sorted(item["record_id"] for item in body)

    ws1 = sorted([w.REC_ALPHA, w.REC_OMEGA, w.REC_CROSS])
    assert listed(w.DEV1) == ws1 and listed(w.APPROVER1) == ws1
    assert listed(w.DEV2) == [w.REC_BETA]
    assert listed(w.READER0) == []
    assert listed(w.SECURITY) == sorted([*ws1, w.REC_BETA])
    assert listed(w.DEV1, "tenant_id=ws2") == [] and listed(w.SECURITY, "tenant_id=ws2") == [w.REC_BETA]


@pytest.mark.parametrize(
    ("record_id", "holder", "other"),
    [(w.REC_ALPHA, w.DEV1, w.DEV2), (w.REC_BETA, w.DEV2, w.DEV1), (w.REC_CROSS, w.DEV1, w.DEV2)],
)
def test_a_registration_is_read_by_its_tenant_and_not_by_another(world, record_id, holder, other):
    status, body = world.get(f"/registrations/{record_id}", holder)
    assert status == 200 and body["record_id"] == record_id
    assert world.get(f"/registrations/{record_id}", other) == (404, {"detail": "Registration not found"})
    assert world.get(f"/registrations/{record_id}", w.SECURITY)[0] == 200
    # The refusal is settled before the record's history is read.
    world.dynamo.queried.clear()
    world.get(f"/registrations/{record_id}", other)
    assert world.dynamo.queried == []
    world.get(f"/registrations/{record_id}", holder)
    assert world.dynamo.queried != []


@pytest.mark.parametrize(
    ("record_id", "holder", "other"),
    [
        (w.REC_ALPHA, w.DEV1, w.DEV2),
        (w.REC_BETA, w.DEV2, w.DEV1),
        (w.GONE_WS1, w.DEV1, w.DEV2),  # a deleted record: only its history says whose it was
        (w.GONE_WS2, w.DEV2, w.DEV1),
    ],
)
def test_a_history_is_read_by_its_tenant_and_not_by_another(world, record_id, holder, other):
    status, body = world.get(f"/registrations/{record_id}/history", holder)
    assert status == 200 and [e["record_id"] for e in body["events"]] == [record_id]
    missing = (404, {"detail": "No history for this registration"})
    assert world.get(f"/registrations/{record_id}/history", other) == missing
    assert world.get(f"/registrations/{record_id}/history", w.READER0) == missing
    assert world.get(f"/registrations/{w.UNKNOWN_RECORD}/history", holder) == missing
    assert world.get(f"/registrations/{record_id}/history", w.SECURITY)[0] == 200


def test_a_history_whose_events_name_no_tenant_or_two_is_read_by_fleet_readers_only(world):
    from portal_api.actions import audit_writer
    from portal_api.aws import audit as audit_reader

    def write(record_id: str, tenant: str | None, action: str) -> None:
        event = w.history_event(record_id, tenant or "x", action).model_copy(update={"tenant_id": tenant})
        audit_writer.put_event(world.dynamo, w.TABLE, audit_reader.record_key(record_id), event)

    write("recNoTenant1", None, "create")
    write("recTwoTenant", "ws1", "create")
    write("recTwoTenant", "ws2", "update")
    for record_id in ("recNoTenant1", "recTwoTenant"):
        for caller in (w.DEV1, w.DEV2):
            assert world.get(f"/registrations/{record_id}/history", caller)[0] == 404
        assert world.get(f"/registrations/{record_id}/history", w.SECURITY)[0] == 200


def test_fleet_health_lists_the_cells_of_the_callers_tenants_and_totals_them(world):
    def health(claims: dict[str, str]) -> tuple[list[str], dict[str, int]]:
        body = world.get("/fleet/health", claims)[1]
        return sorted(cell["tenant_id"] for cell in body["cells"]), body["totals"]

    cells, totals = health(w.DEV1)
    assert cells == ["ws1"] and (totals["cells"], totals["healthy"], totals["critical"]) == (1, 1, 0)
    cells, totals = health(w.DEV2)
    assert cells == ["ws2"] and (totals["cells"], totals["healthy"], totals["critical"]) == (1, 0, 1)
    assert totals["alarms_in_alarm"] == 1
    cells, totals = health(w.READER0)
    assert cells == [] and totals["cells"] == 0
    cells, totals = health(w.SECURITY)
    assert cells == ["hub9", "ws1", "ws2"] and (totals["cells"], totals["healthy"], totals["critical"]) == (3, 2, 1)
    # The link to the agent of a cell is to an agent the caller reads.
    refs = {c["tenant_id"]: c["agent_ref"] for c in world.get("/fleet/health", w.DEV1)[1]["cells"]}
    assert refs == {"ws1": w.REC_ALPHA}


@pytest.mark.parametrize("claims", [w.DEV1, w.DEV2, w.DEV_ONE, w.READER0, w.SECURITY, w.PLATFORM])
def test_the_summary_adds_up_to_the_callers_agent_list(world, claims):
    agents = world.get("/agents", claims)[1]
    summary = world.get("/fleet/summary", claims)[1]
    assert summary["agents_total"] == len(agents)
    assert sum(summary["by_inventory_state"].values()) == len(agents)
    assert sum(summary["by_risk_level"].values()) == len(agents)
    assert sum(summary["by_lifecycle"].values()) == len(agents)
    ids = {agent["id"] for agent in agents}
    assert {item["agent_id"] for item in summary["needs_attention"]} <= ids
    servers = world.get("/mcp-servers", claims)[1]
    whole = [server for server in servers if not server["reference"]]
    assert summary["gateways_total"] == len(whole) == sum(summary["gateways_by_policy_mode"].values())


def test_the_summary_counts_no_reference_and_names_only_held_omni_domains(world):
    mine = world.get("/fleet/summary", w.DEV1)[1]
    # ws1 reads its own gateway and a reference to the gateway of hub9: one gateway is counted.
    assert len(world.get("/mcp-servers", w.DEV1)[1]) == 2 and mine["gateways_total"] == 1
    assert mine["omni_domains"] == [] and mine["omni_url"] is None
    theirs = world.get("/fleet/summary", w.DEV2)[1]
    assert theirs["gateways_total"] == 1 and [d["url"] for d in theirs["omni_domains"]] == [w.OMNI_URL]
    whole = world.get("/fleet/summary", w.SECURITY)[1]
    assert whole["gateways_total"] == 3 and whole["agents_total"] == 7


def test_an_unreachable_cell_account_is_counted_for_the_tenants_it_hosts(world):
    from botocore.exceptions import ClientError

    denied = ClientError({"Error": {"Code": "AccessDenied", "Message": "x"}}, "AssumeRole")
    world.clients.clients[(w.PLACE_TWO, "bedrock-agentcore-control")] = denied
    assert world.get("/fleet/summary", w.DEV1)[1]["unreachable_cells"] == 0
    assert world.get("/fleet/summary", w.DEV1)[1]["warnings"] == []
    assert world.get("/fleet/summary", w.DEV2)[1]["unreachable_cells"] == 1
    assert world.get("/fleet/summary", w.SECURITY)[1]["unreachable_cells"] == 1


def test_the_graph_holds_no_node_of_another_tenant(world):
    def nodes(claims: dict[str, str]) -> set[str]:
        return {node["id"] for node in world.get("/governance-graph", claims)[1]["nodes"]}

    assert nodes(w.DEV1) == {
        f"agent:{w.REC_ALPHA}",
        f"agent:{w.REC_OMEGA}",
        f"mcp:{w.G1_ID}",
        f"mcp:{w.HUB_ID}",
        "group:alpha-owners",
    }
    assert nodes(w.DEV2) == {f"agent:{w.REC_BETA}", f"agent:{w.GAMMA_ID}", f"mcp:{w.G2_ID}", "group:beta-owners"}
    assert len(nodes(w.SECURITY)) == 12
    # The edge to a reference still says that a policy stands between the agent and the gateway.
    edges = {e["id"]: e for e in world.get("/governance-graph", w.DEV1)[1]["edges"]}
    assert edges[f"can_call:{w.REC_OMEGA}:{w.HUB_ID}"]["has_policy"] is True
    # The node of the reference carries no tenant.
    hub = next(n for n in world.get("/governance-graph", w.DEV1)[1]["nodes"] if n["id"] == f"mcp:{w.HUB_ID}")
    assert hub["metadata"]["tenant_id"] is None and hub["metadata"]["environment"] is None
    # It says that it is a reference, with the gateway's own sentence. No other node carries the keys.
    assert (hub["metadata"]["reference"], hub["metadata"]["detail"]) == (True, REFERENCE_NOTE)
    for claims in (w.DEV1, w.SECURITY):
        others = [
            n for n in world.get("/governance-graph", claims)[1]["nodes"] if n is not hub and n["id"] != hub["id"]
        ]
        assert others and not [n for n in others if "reference" in n["metadata"] or "detail" in n["metadata"]]
    whole = next(n for n in world.get("/governance-graph", w.SECURITY)[1]["nodes"] if n["id"] == f"mcp:{w.HUB_ID}")
    assert "reference" not in whole["metadata"] and whole["metadata"]["tenant_id"] == "hub9"


def test_the_metrics_are_those_of_the_callers_agents(world):
    def rows(claims: dict[str, str]) -> list[str]:
        status, body = world.get("/observability/metrics", claims, "scope=tenant")
        assert status == 200
        return sorted(row["agent_id"] for row in body["by_agent"])

    assert rows(w.DEV1) == [w.REC_ALPHA]
    assert rows(w.DEV2) == sorted([w.REC_BETA, w.GAMMA_ID])
    assert rows(w.READER0) == []
    assert rows(w.SECURITY) == sorted([w.REC_ALPHA, w.REC_BETA, w.REC_CROSS, w.GAMMA_ID, w.UNTAGGED_ID])
    # A caller who reads nothing asks no cell for anything.
    world.clients.cell_calls.clear()
    world.get("/observability/metrics", w.READER0, "scope=tenant")
    assert not [call for call in world.clients.cell_calls if call[1] in ("logs", "cloudwatch")]


# --- reference gateways -----------------------------------------------------------------------------

REFERENCE_NOTE = (
    "This Tool Gateway is not in a tenant you hold. Its policy mode and the tools your agents "
    "subscribe to are shown; its targets, policies and callers are not."
)


def test_a_gateway_of_another_tenant_that_an_agent_links_to_is_a_reference(world):
    servers = {s["id"]: s for s in world.get("/mcp-servers", w.DEV1)[1]}
    assert sorted(servers) == sorted([w.G1_ID, w.HUB_ID])
    own, reference = servers[w.G1_ID], servers[w.HUB_ID]
    assert own["reference"] is False and own["tenant_id"] == "ws1" and own["endpoint_url"]
    assert own["cedar_policy_engine_arn"] == w.E1_ARN and own["detail"] is None
    # Exactly what is kept. Everything else is the model's default.
    shown = {name: value for name, value in reference.items() if value not in (None, [], False, "none", "1")}
    assert shown == {
        "id": w.HUB_ID,
        "name": "common-tools",
        "kind": "gateway",
        "region": w.REGION,
        "gateway_id": w.HUB_ID,
        "gateway_arn": w.HUB_ARN,
        "cedar_enforcement_mode": "enforce",
        "lifecycle_state": "approved",
        "gateway_status": "READY",
        "authorizer_type": "AWS_IAM",
        "protocol": "MCP",
        "detection_sources": ["cell_reader"],
        "reader_status": "ok",
        "created_at": "2026-01-15T12:00:00Z",
        "updated_at": "2026-01-15T12:00:00Z",
        "available_tools": reference["available_tools"],
        "detail": REFERENCE_NOTE,
        "reference": True,
    }
    for cleared in (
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
    ):
        assert reference[cleared] is None, cleared
    # Only the tool the caller's agent subscribes to, and nothing of its target.
    (tool,) = reference["available_tools"]
    assert tool["name"] == tool["tool_id"] == "tool-echo"
    assert (tool["target_name"], tool["target_type"], tool["target_status"]) == (None, None, None)
    assert world.get(f"/mcp-servers/{w.HUB_ID}", w.DEV1) == (200, reference)
    # Twin: the same gateway for a fleet reader, whole.
    whole = world.get(f"/mcp-servers/{w.HUB_ID}", w.SECURITY)[1]
    assert whole["reference"] is False and whole["tenant_id"] == "hub9" and whole["detail"] is None
    assert whole["description"] == "Hub gateway description" and whole["cedar_policy_engine_arn"] == w.HUB_ENGINE_ARN
    assert sorted(t["name"] for t in whole["available_tools"]) == ["tool-echo", "tool-hidden"]
    assert whole["available_tools"][0]["target_name"] is not None
    # And for someone who holds the gateway's tenant.
    assert world.get(f"/mcp-servers/{w.HUB_ID}", w.DEV_ONE)[1]["reference"] is False


def test_a_reference_has_no_policies_and_its_cell_is_not_asked(world):
    world.get("/agents", w.DEV1)  # the inventory is loaded
    calls = []
    monkey = world.one.policies

    class Recording(dict):
        def get(self, key: str, default: Any = None) -> Any:
            calls.append(key)
            return monkey.get(key, default)

    world.one.policies = Recording(monkey)
    status, body = world.get(f"/mcp-servers/{w.HUB_ID}/policies", w.DEV1)
    assert status == 200
    assert body == {
        "enforcement_mode": "enforce",
        "engine_id": None,
        "policies": [],
        "editable": False,
        "warnings": [REFERENCE_NOTE],
    }
    assert calls == []
    assert world.get(f"/mcp-servers/{w.HUB_ID}/policy-enforcement", w.DEV1) == (
        200,
        {"enforcement_mode": "enforce", "engine_id": None, "detail": REFERENCE_NOTE},
    )
    # Twin: a fleet reader reads the policies, and the cell is asked for them.
    status, whole = world.get(f"/mcp-servers/{w.HUB_ID}/policies", w.SECURITY)
    assert status == 200 and whole["engine_id"] == "common_engine-ssssssssss" and whole["warnings"] == []
    assert [p["cedar_text"] for p in whole["policies"]] == [w.HUB_POLICY]
    assert calls == ["common_engine-ssssssssss"]


def test_the_grants_of_a_gateway_list_the_agents_the_caller_reads(world):
    def grants(server_id: str, claims: dict[str, str]) -> list[str]:
        status, body = world.get(f"/mcp-servers/{server_id}/grants", claims)
        assert status == 200
        return sorted(grant["principal_id"] for grant in body)

    assert grants(w.HUB_ID, w.DEV1) == [w.REC_OMEGA]
    assert grants(w.G1_ID, w.DEV1) == [w.REC_ALPHA]
    assert grants(w.G2_ID, w.DEV2) == [w.REC_BETA]
    assert world.get(f"/agents/{w.REC_OMEGA}/mcp-grants", w.DEV1)[1][0]["mcp_name"] == "common-tools"


def test_a_gateway_of_another_tenant_that_no_visible_agent_links_to_is_absent(monkeypatch):
    world = World(monkeypatch, foreign_link=False)
    assert _ids(world, "/mcp-servers", w.DEV1) == [w.G1_ID]
    assert world.get(f"/mcp-servers/{w.HUB_ID}", w.DEV1) == (404, {"detail": "MCP server not found"})
    assert world.get(f"/mcp-servers/{w.HUB_ID}/policies", w.DEV1)[0] == 404
    assert world.get(f"/mcp-servers/{w.HUB_ID}", w.SECURITY)[0] == 200
    # A link of a hidden agent keeps nothing: ws2 never sees the gateway of ws1.
    assert _ids(world, "/mcp-servers", w.DEV2) == [w.G2_ID]


def test_the_evidence_of_an_agent_that_links_to_a_reference_holds_its_mode_and_no_hashes(world):
    status, body = world.get(f"/agents/{w.REC_OMEGA}/evidence", w.DEV1)
    assert status == 200
    (gateway,) = body["policy"]
    assert (gateway["gateway_id"], gateway["gateway_name"], gateway["policy_mode"]) == (
        w.HUB_ID,
        "common-tools",
        "enforce",
    )
    assert (gateway["policy_count"], gateway["cedar_sha256"], gateway["policies"]) == (None, None, [])
    assert f"Tool Gateway {w.HUB_ID}: {REFERENCE_NOTE}" in body["limitations"]
    # Twin: a fleet reader's document holds the hashes.
    whole = world.get(f"/agents/{w.REC_OMEGA}/evidence", w.SECURITY)[1]
    assert whole["policy"][0]["policy_count"] == 1 and whole["policy"][0]["cedar_sha256"]
    assert not [note for note in whole["limitations"] if "not in a tenant you hold" in note]


# --- CloudWatch Omni ----------------------------------------------------------------------------------


def test_observed_services_are_those_the_caller_reads(world):
    def observed(claims: dict[str, str], query: str = "") -> tuple[int, Any]:
        status, body = world.get("/omni/observed-services", claims, query)
        return status, sorted(s["name"] for s in body["services"]) if status == 200 else body

    # ws2: its own agent, and a Runtime of its own place that only telemetry shows. Not the node
    # of the Runtime a registration of ws1 claims (an agent ws2 does not read), nor the node
    # with no Runtime.
    assert observed(w.DEV2) == (200, ["beta_agent", "lone_agent"])
    assert observed(w.SECURITY) == (200, ["beta_agent", "delta_agent", "lone_agent", "stray-node"])
    # ws1 has no cell in the portal's own account: nothing is read for it, and it is told why.
    status, body = world.get("/omni/observed-services", w.DEV1)
    assert status == 200 and body["services"] == [] and body["domains"] == []
    assert body["warnings"] == ["place-one: skipped, Omni is read only in the portal's own account."]
    assert world.get("/omni/observed-services", w.READER0)[1]["warnings"] == []
    # A cell of another tenant is not found, like one that does not exist.
    missing = (404, {"detail": "Cell not found"})
    assert observed(w.DEV1, "cell=ws2/beta-agent") == missing == observed(w.DEV1, "cell=nobody/nothing")
    assert observed(w.DEV1, "cell=hub9/hub-tools") == missing
    assert observed(w.DEV2, "cell=ws2/beta-agent") == (200, ["beta_agent", "lone_agent"])
    assert observed(w.SECURITY, "cell=ws2/beta-agent")[0] == 200
    assert observed(w.DEV1, "cell=ws1/alpha-agent")[0] == 200


def test_an_observed_runtime_in_a_shared_place_is_shown_to_fleet_readers_only(monkeypatch):
    """Telemetry carries no tag: in a place two tenants share nothing says whose such a Runtime is."""
    from portal_api.read_scope import FLEET, ReadScope
    from tests.test_omni import agent_node

    world = World(monkeypatch, omni_in_place_one=True)
    stranger = w.ALPHA_ARN.replace("alpha_agent-AAAAAAAAAA", "stranger_agent-SSSSSSSSSS")
    world.clients.clients[("platform", "cloudwatchomni")].nodes = [
        agent_node("alpha_agent", w.ALPHA_ARN),
        agent_node("untagged_agent", w.UNTAGGED_ARN),
        agent_node("stranger_agent", stranger),
    ]

    def names(scope: ReadScope) -> list[str]:
        result = world.service.for_scope(scope).observed_services(None, w.PLACE_ONE, 24)
        return sorted(s.name for s in result.services)

    assert names(ReadScope(False, frozenset({"ws1"}))) == ["alpha_agent"]
    # Someone who holds both tenants reads the untagged agent, and still not what no source attributes.
    assert names(ReadScope(False, frozenset({"ws1", "hub9"}))) == ["alpha_agent", "untagged_agent"]
    assert names(FLEET) == ["alpha_agent", "stranger_agent", "untagged_agent"]


# --- each sample is answered ------------------------------------------------------------------------


def test_every_route_has_a_sample_and_a_fleet_reader_is_answered_on_each(world):
    for template in ROUTE_SCOPE:
        assert sample_urls(template), template
    seen: dict[str, set[int]] = {}
    for template, path, query in all_urls():
        seen.setdefault(template, set()).add(world.call(path, w.PLATFORM, query)[0])
    # Every route answers 200 for at least one sample: the properties above ran over real answers.
    assert all(200 in statuses for statuses in seen.values()), seen
    assert {status for statuses in seen.values() for status in statuses} <= {200, 404}
