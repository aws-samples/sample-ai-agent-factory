# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of the two reads for product teams: the golden-path catalog and "my agents". Read-only.

A golden path is a template with versions and a support window for each.
The portal serves the catalog its package was built with, says for every
version whether it is supported today, and counts how the agents the caller
reads spread over the support classes, from what their registrations
declare. "My agents" lists the caller's own agents among those the caller
reads, each with the newest execution of its cell's Workload pipeline. This
module proves on a deployed portal that both say what they rest on, that
the counts are the caller's own inventory and add up, and that "my agents"
is a filter and never a way to read more.

Every refusal has its positive twin in the same run:

  no token                           -> 401                 a signed-in persona -> 200
  a user in no persona group         -> refused             (403 by the API, or 401 by the gateway
                                                             behind the distribution)
  a caller who reads by tenant       -> its own agents      a caller who reads the fleet -> the
                                        counted, and no        fleet's agents counted
                                        other
  "my agents" of a caller whose
    group holds every tenant ("*")   -> only the agents     a caller whose group holds a tenant by
                                        its groups own         name -> every agent of that tenant
  an agent in "my agents" that the
    caller does not read             -> never               every row is an agent of GET /agents
  a version whose support has ended  -> `unsupported`, no   a version with no end published ->
                                        days left              `supported`, days left null
  a version announced for a later
    day                              -> `not_released`,     a version that is out -> one of the
                                        never the latest,      other three statuses, and the one
                                        no days left           released last is the latest

It reads, and changes nothing but its own users: five users whose names
carry a per-run marker are created and exactly those are deleted. They are
on record in a state file before they are created
(portal-live-recover-developer-<run>.json in the report directory); after
`kill -9`: python3 tests/integration/portal_live_recover.py <state file> --execute

What a registration declares is changed by registering, in the portal or by
the pipeline that publishes the record, and never by this module. To see an
agent counted as supported or as not in the catalog, publish such records
first, then name the counts that are expected: PORTAL_DEVELOPER_EXPECT_CLASSES.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_DEVELOPER=1                            opt in to this module
  PORTAL_DEVELOPER_EXPECT_BLUEPRINT_CATALOG=1   optional: the portal was built with the
                                                blueprint's own catalog
                                                (blueprints/golden-paths.json): the paths and
                                                versions served must be that file's
  PORTAL_DEVELOPER_EXPECT_CLASSES               optional: how many agents of the fleet are in a
                                                support class, exactly, as JSON, for example
                                                {"supported": 1, "not_in_catalog": 1}
  PORTAL_DEVELOPER_AGENT_ID                     optional: an agent (its id in GET /agents) that
                                                must be in the developer's "my agents"
  PORTAL_DEVELOPER_EXPECT_PIPELINE              optional, with the one above: the state of that
                                                row's pipeline (ok, no_cell,
                                                no_pipeline_configured, no_executions, unreadable)
  PORTAL_DEVELOPER_COMPARE_PIPELINE=1           optional, with the two above and state `ok`:
                                                compare the execution that is shown with the
                                                pipeline's newest one, read with the Platform
                                                credentials (codepipeline:ListPipelineExecutions)
  PORTAL_LIVE_REPORT_DIR                        optional: where the run's figures and its state
                                                file are written (default: the temporary directory)

The `product-teams` and `portal-readonly` groups are expected to read by
tenant (the default of a deployment); a group that reads the fleet is
checked as a fleet reader.
"""
from __future__ import annotations

import collections
import datetime as dt
import importlib.util
import json
import os
import sys
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_DEVELOPER") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_DEVELOPER=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
CLASSES = ("supported", "deprecated", "unsupported", "not_released", "not_in_catalog", "not_declared")
PIPELINE_STATES = ("ok", "no_cell", "no_pipeline_configured", "no_executions", "unreadable")
EXPECT_BLUEPRINT_CATALOG = support.opted_in("PORTAL_DEVELOPER_EXPECT_BLUEPRINT_CATALOG")
EXPECT_CLASSES = json.loads(os.environ.get("PORTAL_DEVELOPER_EXPECT_CLASSES") or "{}")
if not isinstance(EXPECT_CLASSES, dict) or set(EXPECT_CLASSES) - set(CLASSES) or not all(isinstance(n, int) for n in EXPECT_CLASSES.values()):
    raise RuntimeError(f"live mode: PORTAL_DEVELOPER_EXPECT_CLASSES must map {', '.join(CLASSES)} to whole numbers")
AGENT_ID = os.environ.get("PORTAL_DEVELOPER_AGENT_ID", "")
EXPECT_PIPELINE = os.environ.get("PORTAL_DEVELOPER_EXPECT_PIPELINE", "")
if EXPECT_PIPELINE and (EXPECT_PIPELINE not in PIPELINE_STATES or not AGENT_ID):
    raise RuntimeError(f"live mode: PORTAL_DEVELOPER_EXPECT_PIPELINE must be one of {', '.join(PIPELINE_STATES)}, with PORTAL_DEVELOPER_AGENT_ID")
COMPARE_PIPELINE = support.opted_in("PORTAL_DEVELOPER_COMPARE_PIPELINE")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {
    "security": "security-and-risk",
    "platform": "platform-engineering",
    "developer": "product-teams",
    "readonly": "portal-readonly",
    "nogroup": None,
}
EVERYONE = ("security", "platform", "developer", "readonly")
KINDS = {"task", "chatbot", "langgraph", "crewai", "multi-agent"}
STATUSES = {"supported", "deprecated", "unsupported", "not_released"}
NOTE = (
    "This list is a filter over the agents you are shown, not an access rule. It holds the agents whose owner "
    "group is one of your groups, and the agents of the tenants your groups hold by name."
)
MAX_MY_AGENTS = 50
MAX_NOT_IN_CATALOG = 50
PIPELINE_KEYS = {
    "state", "error_code", "pipeline_name", "execution_id", "status",
    "evaluation_gate_status", "started_at", "source_revision", "source_summary",
}  # fmt: skip


def _get(path: str, token=None):
    """One read through the helper every live module uses: (status, body)."""
    return support.api_call(API, "GET", path, token, tries=3)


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


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Five signed-in people, what each is told of themselves, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "checks": {}}
    with support.signed_in("developer", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        tokens = {persona: personas.token(persona) for persona in GROUPS}
        me = {}
        for persona in EVERYONE:
            status, me[persona] = _get("/users/me", tokens[persona])
            assert status == 200, (persona, status, me[persona])
        try:
            yield {"tokens": tokens, "me": me, "session": platform_session, "report": report["checks"]}
        finally:
            support.write_report("developer", report)


def _agents(token) -> list[dict]:
    status, agents = _get("/agents", token)
    assert status == 200, (status, agents)
    return agents


def _catalog(token) -> dict:
    status, catalog = _get("/catalog/golden-paths", token)
    assert status == 200, (status, catalog)
    return catalog


def _declared(agent: dict) -> tuple[str, str] | None:
    """The golden path and version an agent's registration declares, as written, or None when it declares neither."""
    golden_path = (agent.get("governance") or {}).get("golden_path") or {}
    name, version = str(golden_path.get("name") or "").strip(), str(golden_path.get("version") or "").strip()
    return (name, version) if name or version else None


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def test_the_two_reads_need_a_signed_in_persona(live):
    tokens = live["tokens"]
    for path in ("/catalog/golden-paths", "/me/agents"):
        assert _get(path)[0] == 401, path
        assert _get(path, "a.b.c")[0] == 401, path
        # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
        # distribution: a person the profile read refuses is never handed a caller key.
        assert _get(path, tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["security"]), path
        for persona in EVERYONE:
            status, body = _get(path, tokens[persona])
            assert status == 200, (path, persona, status, body)


def test_the_catalog_says_for_every_version_whether_it_is_supported_today(live):
    tokens = live["tokens"]
    catalog = _catalog(tokens["security"])
    assert catalog["basis"] == "declared" and catalog["generated_at"] and isinstance(catalog["warnings"], list), catalog["basis"]
    today = dt.datetime.now(dt.timezone.utc).date()  # noqa: UP017 - also on a Python older than 3.11
    paths = catalog["paths"]
    assert paths, "the catalog lists no golden path"
    assert len({path["name"] for path in paths}) == len(paths), "a golden path is listed twice"
    listed = {}
    for path in paths:
        assert path["title"] and path["framework"] and path["best_fit"] and path["directory"] and path["kind"] in KINDS, path
        versions = path["versions"]
        assert versions and len({version["version"] for version in versions}) == len(versions), (path["name"], "a version is listed twice")
        for version in versions:
            released = dt.date.fromisoformat(version["released"])
            until = dt.date.fromisoformat(version["supported_until"]) if version["supported_until"] else None
            assert version["status"] in STATUSES and isinstance(version["latest"], bool) and isinstance(version["notes"], str), version
            assert isinstance(version["agents"], int) and version["agents"] >= 0, version
            if abs((released - today).days) > 1:
                # Worked out for the day of the request, in UTC. A version the catalog announces for a
                # later day is not there yet, whatever else the catalog says of it: it is never the
                # latest and nothing counts down. Within a day of its release either side is accepted.
                ahead = released > today
                assert (version["status"] == "not_released") == ahead, (path["name"], version)
                if ahead:
                    assert version["latest"] is False and version["days_left"] is None, (path["name"], version)
                    listed[(path["name"], version["version"])] = {"released": released, "until": until, "status": version["status"]}
                    continue
            if until is None:
                # No end of support is published: the version is supported, and nothing counts down.
                assert version["status"] in ("supported", "deprecated", "not_released") and version["days_left"] is None, (path["name"], version)
            elif abs((until - today).days) > 1 and version["status"] != "not_released":
                # Worked out for the day of the request, in UTC: the last day of support is still
                # supported. Within a day of that end either side of midnight is accepted.
                ended = until < today
                assert (version["status"] == "unsupported") == ended, (path["name"], version)
                if ended:
                    assert version["days_left"] is None, (path["name"], version)
                else:
                    assert version["days_left"] is not None and abs(version["days_left"] - (until - today).days) <= 1, (path["name"], version)
            listed[(path["name"], version["version"])] = {"released": released, "until": until, "status": version["status"]}
        # One version of a path is its latest: the one that was released last.
        latest = [version for version in versions if version["latest"]]
        out = [dt.date.fromisoformat(version["released"]) for version in versions if dt.date.fromisoformat(version["released"]) <= today]
        if out:
            assert len(latest) == 1 and dt.date.fromisoformat(latest[0]["released"]) == max(out), (path["name"], [v["version"] for v in latest])
        elif all((dt.date.fromisoformat(version["released"]) - today).days > 1 for version in versions):
            # A path whose versions are all announced for later has no latest version.
            assert not latest, (path["name"], [v["version"] for v in latest])
    live["report"]["catalog"] = {
        "paths": {path["name"]: {version["version"]: version["status"] for version in path["versions"]} for path in paths},
        "warnings": catalog["warnings"],
    }
    # The golden paths and their versions are the same for every caller. Only the counts are the caller's.
    def without_counts(answer: dict) -> list:
        return [{**path, "versions": [{k: v for k, v in version.items() if k != "agents"} for version in path["versions"]]} for path in answer["paths"]]

    for persona in ("developer", "readonly", "platform"):
        assert without_counts(_catalog(tokens[persona])) == without_counts(catalog), persona
    if EXPECT_BLUEPRINT_CATALOG:
        built_with = json.loads((support.BLUEPRINT / "blueprints" / "golden-paths.json").read_text())
        expected = {
            (path["name"], version["version"]): (version["released"], version.get("supportedUntil"))
            for path in built_with["paths"]
            for version in path["versions"]
        }
        served = {key: (value["released"].isoformat(), value["until"].isoformat() if value["until"] else None) for key, value in listed.items()}
        assert served == expected, "the catalog that is served is not the blueprint's own (blueprints/golden-paths.json)"
        assert [path["name"] for path in paths] == [path["name"] for path in built_with["paths"]]


def test_the_adoption_counts_are_the_callers_own_agents_and_add_up(live):
    tokens = live["tokens"]
    figures = {}
    for persona in ("security", "developer", "readonly"):

        def check(persona=persona):
            token = tokens[persona]
            catalog = _catalog(token)
            counted = [agent for agent in _agents(token) if not agent["obligations_closed"]]
            adoption = catalog["adoption"]
            assert catalog["read_scope"] == live["me"][persona]["read_scope"], (persona, catalog["read_scope"])
            # The class of an agent is on the agent, and the counts are those classes, zeros included.
            classes = collections.Counter(agent["golden_path_support"] for agent in counted)
            assert set(classes) <= set(CLASSES), f"{persona}: an agent that is counted has the class {sorted(set(classes) - set(CLASSES), key=str)}"
            assert adoption["by_class"] == {name: classes.get(name, 0) for name in CLASSES}, (persona, adoption["by_class"], dict(classes))
            assert adoption["agents_total"] == len(counted) == sum(adoption["by_class"].values()), (persona, adoption["agents_total"], len(counted))
            on_supported = classes.get("supported", 0) + classes.get("deprecated", 0)
            assert adoption["on_supported_version"] == on_supported, (persona, adoption["on_supported_version"])
            # Two shares with two denominators, each null when its denominator is zero and never 0 for that.
            assert adoption["share_of_all_pct"] == _pct(on_supported, len(counted)), (persona, adoption["share_of_all_pct"])
            declaring = len(counted) - classes.get("not_declared", 0)
            assert adoption["share_of_declared_pct"] == _pct(on_supported, declaring), (persona, adoption["share_of_declared_pct"])
            # What a class rests on is what the registration declares, as written.
            for agent in counted:
                assert (agent["golden_path_support"] == "not_declared") == (_declared(agent) is None), (persona, agent["id"], agent["golden_path_support"])
            unlisted = {agent["id"]: _declared(agent) for agent in counted if agent["golden_path_support"] == "not_in_catalog"}
            named = {row["agent_id"]: (row["declared"]["name"], row["declared"]["version"]) for row in adoption["not_in_catalog"]}
            assert len(named) == min(len(unlisted), MAX_NOT_IN_CATALOG), (persona, named)
            assert all(unlisted.get(agent_id) == stated for agent_id, stated in named.items()), (persona, named)
            # An agent is counted on the version it declares whenever the catalog lists that version,
            # also one that is not released yet.
            listed = ("supported", "deprecated", "unsupported", "not_released")
            per_version = collections.Counter(_declared(agent) for agent in counted if agent["golden_path_support"] in listed)
            for path in catalog["paths"]:
                for version in path["versions"]:
                    assert version["agents"] == per_version.get((path["name"], version["version"]), 0), (persona, path["name"], version["version"])
            return {"read_scope": catalog["read_scope"]["mode"], **{key: adoption[key] for key in adoption if key != "not_in_catalog"}}

        figures[persona] = _eventually(check)
    live["report"]["adoption"] = figures
    # Twin: a caller who reads by tenant is counted its own agents, which are not more than the fleet's.
    for persona in ("developer", "readonly"):
        if figures[persona]["read_scope"] == "tenants":
            assert figures[persona]["agents_total"] <= figures["security"]["agents_total"], persona
    if EXPECT_CLASSES:
        assert {name: figures["security"]["by_class"][name] for name in EXPECT_CLASSES} == EXPECT_CLASSES, figures["security"]["by_class"]


def _check_row(row: dict, agent: dict) -> None:
    """What a row of "my agents" must hold, beside the agent it is a row of."""
    assert row["name"] == agent["name"] and row["tenant_id"] == agent["tenant_id"] and row["environment"] == agent["environment"], row["agent_id"]
    assert row["lifecycle_state"] == agent["lifecycle_state"] and row["inventory_state"] == agent["inventory_state"], row["agent_id"]
    assert row["risk_level"] == agent["risk"]["level"] and row["contained"] == agent["flags"]["contained"], row["agent_id"]
    assert row["golden_path_support"] == agent["golden_path_support"], row["agent_id"]
    stated = _declared(agent)
    assert (row["golden_path"] is None) == (stated is None) and (stated is None or (row["golden_path"]["name"], row["golden_path"]["version"]) == stated), row
    pipeline = row["pipeline"]
    assert set(pipeline) == PIPELINE_KEYS and pipeline["state"] in PIPELINE_STATES, pipeline
    if pipeline["state"] == "ok":
        assert pipeline["pipeline_name"] and pipeline["execution_id"] and pipeline["status"] and pipeline["started_at"], pipeline
        assert pipeline["error_code"] is None, pipeline
        assert pipeline["source_summary"] is None or len(pipeline["source_summary"]) <= 200, pipeline["source_summary"]
    elif pipeline["state"] == "unreadable":
        # The error code and nothing else: no message of the pipeline service is passed on.
        assert pipeline["error_code"] and " " not in pipeline["error_code"] and pipeline["execution_id"] is None, pipeline
    else:
        assert pipeline["error_code"] is None and pipeline["execution_id"] is None and pipeline["status"] is None, pipeline
        if pipeline["state"] in ("no_cell", "no_pipeline_configured"):
            assert pipeline["pipeline_name"] is None, pipeline


def test_my_agents_is_a_filter_over_what_the_caller_reads_and_never_more(live):
    tokens = live["tokens"]
    figures = {}
    for persona in EVERYONE:

        def check(persona=persona):
            token, me = tokens[persona], live["me"][persona]
            status, mine = _get("/me/agents", token)
            assert status == 200, (persona, status, mine)
            read = {agent["id"]: agent for agent in _agents(token)}
            rows = {row["agent_id"]: row for row in mine["agents"]}
            assert mine["note"] == NOTE and mine["read_scope"] == me["read_scope"] and isinstance(mine["truncated"], bool), (persona, mine["note"])
            assert len(rows) == len(mine["agents"]) <= MAX_MY_AGENTS, persona
            # What was looked for is said, also when nothing was found.
            groups, tenants = mine["matched_by"]["groups"], mine["matched_by"]["tenants"]
            assert sorted(groups) == sorted(me["groups"]), (persona, groups, me["groups"])
            # Never an agent the caller does not read.
            assert set(rows) <= set(read), f"{persona}: my agents holds agents that GET /agents does not: {sorted(set(rows) - set(read))}"
            for agent_id, row in rows.items():
                _check_row(row, read[agent_id])
            owned = {agent_id for agent_id, agent in read.items() if (agent.get("governance") or {}).get("owner_group") in groups}
            if me["read_scope"]["mode"] == "tenants":
                # The tenants the groups hold by name are the tenants that are read, and every agent of them is the caller's own.
                assert sorted(tenants) == sorted(me["read_scope"]["tenants"]), (persona, tenants)
                if not mine["truncated"]:
                    assert set(rows) == set(read), f"{persona}: {sorted(set(read) - set(rows))} are read and are not in my agents"
            elif not tenants and not mine["truncated"]:
                # A group that holds every tenant names none: only the agents the caller's groups own are its own.
                assert set(rows) == owned, f"{persona}: my agents of a caller whose groups name no tenant holds {sorted(set(rows) - owned)}"
            else:
                assert owned <= set(rows) or mine["truncated"], persona
            return {"read_scope": me["read_scope"]["mode"], "tenants": len(tenants), "rows": len(rows), "read": len(read), "truncated": mine["truncated"],
                    "pipelines": dict(collections.Counter(row["pipeline"]["state"] for row in rows.values()))}  # fmt: skip

        figures[persona] = _eventually(check)
    live["report"]["my_agents"] = figures
    # Twin: a group that holds every tenant by "*" names none, so its list is what its groups own
    # (checked above) and not the fleet, where the fleet holds an agent they do not own.
    for persona in EVERYONE:
        if figures[persona]["read_scope"] == "fleet" and figures[persona]["tenants"] == 0 and not figures[persona]["truncated"]:
            assert figures[persona]["rows"] <= figures[persona]["read"], persona


def test_the_developers_own_agent_is_listed_with_the_newest_execution_of_its_pipeline(live):
    if not AGENT_ID:
        pytest.skip("PORTAL_DEVELOPER_AGENT_ID is not set")
    status, mine = _get("/me/agents", live["tokens"]["developer"])
    assert status == 200, (status, mine)
    rows = {row["agent_id"]: row for row in mine["agents"]}
    assert AGENT_ID in rows, f"{AGENT_ID} is not in the developer's my agents: {sorted(rows)}"
    pipeline = rows[AGENT_ID]["pipeline"]
    live["report"]["developer_agent"] = {key: pipeline[key] for key in ("state", "error_code", "status", "evaluation_gate_status", "started_at")}
    if EXPECT_PIPELINE:
        assert pipeline["state"] == EXPECT_PIPELINE, pipeline
    if COMPARE_PIPELINE:
        assert pipeline["state"] == "ok", f"there is no execution to compare: {pipeline}"
        # The pipeline's newest execution, by its start: the order of the service's list is not documented.
        listed = live["session"].client("codepipeline", region_name=REGION).list_pipeline_executions(pipelineName=pipeline["pipeline_name"], maxResults=10)
        newest = max(listed["pipelineExecutionSummaries"], key=lambda execution: execution["startTime"])
        shown = (pipeline["execution_id"], pipeline["status"])
        assert shown == (newest["pipelineExecutionId"], newest["status"]), shown
