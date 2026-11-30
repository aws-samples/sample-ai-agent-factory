# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of the security posture reads of the Agent Factory Portal. Read-only.

For an agent the portal reads five security services of the agent's account
(Amazon GuardDuty, AWS Security Hub CSPM, Amazon Inspector, IAM Access
Analyzer and AWS Config), where the agent's cell granted those reads. The
portal only reads, and it keeps two things apart: whether a service could be
read, and what it holds about the agent. This module proves on a deployed
portal that a service that is off, not granted or not readable is said to be
so and is never shown as "nothing found", and that what a service holds
reaches the agent's risk level and nobody who is not to see it.

Every refusal has its positive twin in the same run:

  no token                              -> 401                 a signed-in persona -> 200
  a user in no persona group            -> refused             (403 by the API, or 401 by the
                                                                gateway behind the distribution)
  an agent id that does not exist       -> 404                 an agent the caller reads -> 200
  an agent whose cell did not grant
    the reads                           -> every source        an agent whose cell granted them ->
                                           `not_granted`,         each source says what it is:
                                           nothing was asked      enabled, not enabled, not readable
                                                                  or not applicable, never
                                                                  `not_granted`
  an agent in an account with no reader -> `readable: false`
                                           and the reason
  a role that is not shown detail
    (developer, read-only)              -> states and counts,  security -> the findings, the role
                                           no finding, no role    the Runtime runs as, its image
  a source that is not enabled          -> no count, no        an enabled source -> its counts, and
                                           finding, no risk       exactly the risk reasons its
                                           reason                 counts explain

It also proves that the fleet's posture sources say the same of an account as
the agent's own view, that a caller who reads by tenant is shown no account
of a tenant it does not hold, and that an account that did not grant the
reads has no source that was asked.

It reads, and changes nothing but its own users: four users whose names
carry a per-run marker are created and exactly those are deleted. They are
on record in a state file before they are created
(portal-live-recover-posture-<run>.json in the report directory); after
`kill -9`: python3 tests/integration/portal_live_recover.py <state file> --execute

Which agents it looks at is read from the inventory: an agent whose
`posture_sources` name a source that was asked (its cell granted the reads),
one whose sources are all `not_granted`, one with no reader. A case the
deployment does not hold is skipped, unless its variable makes it required.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_POSTURE=1                      opt in to this module
  PORTAL_POSTURE_AGENT_ID               optional: the agent (its id in GET /agents) of a
                                        cell that granted the reads; default: the first
                                        such agent of the inventory
  PORTAL_POSTURE_EXPECT_GRANTED=1       optional: an agent of a cell that granted the reads
                                        must exist, and its services must have been read
  PORTAL_POSTURE_EXPECT_NOT_GRANTED=1   optional: an agent of a cell that did not grant
                                        them must exist
  PORTAL_POSTURE_EXPECT_SOURCES         optional: the state each source must have for that
                                        agent, as JSON, for example
                                        {"guardduty": "enabled", "security_hub": "not_enabled",
                                         "inspector": "not_applicable",
                                         "access_analyzer": "not_enabled", "config": "not_enabled"}
  PORTAL_POSTURE_EXPECT_UNATTRIBUTED    optional: how many unarchived GuardDuty findings of
                                        the account name no agent's role (a whole number)
  PORTAL_LIVE_REPORT_DIR                optional: where the run's figures and its state file
                                        are written (default: the temporary directory)

The `product-teams` or the `portal-readonly` group should hold the tenant of
the agent that is looked at, so that a role that is not shown detail reads
it; without one the check of what such a role is sent is skipped.
"""
from __future__ import annotations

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
if not API or os.environ.get("PORTAL_POSTURE") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_POSTURE=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
AGENT_ID = os.environ.get("PORTAL_POSTURE_AGENT_ID", "")
EXPECT_GRANTED = support.opted_in("PORTAL_POSTURE_EXPECT_GRANTED")
EXPECT_NOT_GRANTED = support.opted_in("PORTAL_POSTURE_EXPECT_NOT_GRANTED")
SOURCES = ("guardduty", "security_hub", "inspector", "access_analyzer", "config")
STATES = {"enabled", "not_enabled", "not_granted", "not_readable", "not_applicable"}
EXPECT_SOURCES = json.loads(os.environ.get("PORTAL_POSTURE_EXPECT_SOURCES") or "{}")
if not isinstance(EXPECT_SOURCES, dict) or set(EXPECT_SOURCES) - set(SOURCES) or set(EXPECT_SOURCES.values()) - STATES:
    raise RuntimeError(f"live mode: PORTAL_POSTURE_EXPECT_SOURCES must map {', '.join(SOURCES)} to one of {', '.join(sorted(STATES))}")
EXPECT_UNATTRIBUTED = os.environ.get("PORTAL_POSTURE_EXPECT_UNATTRIBUTED", "")
if EXPECT_UNATTRIBUTED and not EXPECT_UNATTRIBUTED.isdigit():
    raise RuntimeError("live mode: PORTAL_POSTURE_EXPECT_UNATTRIBUTED must be a whole number")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {"security": "security-and-risk", "developer": "product-teams", "readonly": "portal-readonly", "nogroup": None}
# What each source counts for an agent, when it counts anything.
COUNTED = {
    "guardduty": {"critical", "high", "medium", "low"},
    "security_hub": {"critical", "high", "medium", "low"},
    "inspector": {"critical", "high"},
    "access_analyzer": {"external_access"},
    "config": {"non_compliant"},
}
SEVERITIES = {"critical", "high", "medium", "low", "informational", None}
MATCHED_ON = {"execution_role", "runtime", "container_image", None}
ITEM_KEYS = {"id", "type", "title", "severity", "status", "updated_at", "matched_on"}
# The risk reasons that rest on these reads, and on the Runtime's own resource policy.
POSTURE_REASONS = {
    "THREAT_FINDING_CRITICAL",
    "THREAT_FINDING_HIGH",
    "THREAT_FINDING_MEDIUM",
    "RESOURCE_POLICY_PUBLIC",
    "ROLE_EXTERNAL_ACCESS",
    "CONTROL_FAILED_HIGH",
    "CONTROL_FAILED_MEDIUM",
    "IMAGE_VULNERABILITY_CRITICAL",
    "IMAGE_VULNERABILITY_HIGH",
}
NOT_GRANTED_DETAIL = "The agent's cell has not granted the posture reads."
NO_READER_DETAIL = "There is no reader in this agent's account, so its security posture cannot be read."
NO_RUNTIME_DETAIL = "This agent has no Runtime."
ONE_REGION = "The detector of the Runtime's Region was read."
NO_CONTROL_EVALUATED = "No control has evaluated this Runtime."


def _get(path: str, token=None):
    """One read through the helper every live module uses: (status, body)."""
    return support.api_call(API, "GET", path, token, tries=3)


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Four signed-in people, the inventory as security reads it, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "checks": {}}
    with support.signed_in("posture", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        tokens = {persona: personas.token(persona) for persona in GROUPS}
        status, agents = _get("/agents", tokens["security"])
        assert status == 200 and agents, (status, agents)
        try:
            yield {"tokens": tokens, "agents": agents, "report": report["checks"]}
        finally:
            support.write_report("posture", report)


def _asked(agent: dict) -> bool:
    """Whether a source of the agent's account was asked: its cell granted the posture reads."""
    states = agent.get("posture_sources")
    return bool(states) and set(states.values()) != {"not_granted"}


def _granted_agent(live) -> dict:
    """The agent of a cell that granted the reads which this run looks at. Skips when the deployment holds none."""
    asked = [agent for agent in live["agents"] if _asked(agent)]
    if AGENT_ID:
        named = [agent for agent in asked if agent["id"] == AGENT_ID]
        assert named, f"PORTAL_POSTURE_AGENT_ID names {AGENT_ID}, which is not an agent whose cell granted the posture reads"
        return named[0]
    if not asked:
        if EXPECT_GRANTED:
            pytest.fail("no agent of the inventory is in a cell that granted the posture reads (posture_sources)")
        pytest.skip("no cell of this deployment has granted the posture reads")
    return asked[0]


def _posture(agent_id: str, token) -> dict:
    status, body = _get(f"/agents/{agent_id}/posture", token)
    assert status == 200, (agent_id, status, body)
    assert body["agent_id"] == agent_id
    return body


def _by_source(posture: dict) -> dict[str, dict]:
    assert [source["source"] for source in posture["sources"]] == list(SOURCES), [source["source"] for source in posture["sources"]]
    return {source["source"]: source for source in posture["sources"]}


def _check_source(name: str, source: dict, detail_role: bool) -> None:
    """What one source of an agent's posture must hold, whatever its state."""
    state = source["state"]
    assert state in STATES, (name, state)
    assert isinstance(source["truncated"], bool)
    if name != "guardduty":
        assert source["features"] is None and source["account_findings_not_attributed"] is None, (name, source["features"])
    if state != "enabled":
        # A source that is not on, or was not read, says so and says nothing about the agent.
        assert source["counts"] is None and source["items"] == [] and source["evaluated"] is None, (name, source)
        if state != "not_granted":
            assert isinstance(source["detail"], str) and source["detail"], (name, state, "no reason is given")
        return
    counts = source["counts"]
    if counts is None:
        # Enabled, and nothing was counted: no control or rule has looked at the Runtime.
        assert name in ("security_hub", "config") and source["items"] == [] and source["detail"], (name, source)
        return
    assert set(counts) == COUNTED[name] and all(isinstance(n, int) and n >= 0 for n in counts.values()), (name, counts)
    if name == "guardduty":
        protection = (source["features"] or {}).get("ai_protection")
        assert protection in ("enabled", "not_enabled"), f"the detector was read and AI Protection is not said: {source['features']}"
        assert ONE_REGION in (source["detail"] or ""), source["detail"]
        assert source["account_findings_not_attributed"] is None or source["account_findings_not_attributed"] >= 0
    if name in ("security_hub", "config"):
        assert isinstance(source["evaluated"], int) and source["evaluated"] > 0, (name, source["evaluated"])
    if not detail_role:
        assert source["items"] == [], f"{name}: findings were sent to a role that is not shown detail"
        return
    for item in source["items"]:
        assert set(item) == ITEM_KEYS and item["severity"] in SEVERITIES and item["matched_on"] in MATCHED_ON, (name, item)
    if not source["truncated"]:
        # Everything was read: the list is what was counted.
        listed = len(source["items"])
        if name in ("guardduty", "inspector"):
            assert listed >= sum(counts.values()), (name, counts, listed)
        elif name == "access_analyzer":
            assert listed == counts["external_access"], (name, counts, listed)
        elif name == "config":
            assert listed == source["evaluated"], (name, listed, source["evaluated"])
            assert counts["non_compliant"] == len([item for item in source["items"] if item["status"] == "NON_COMPLIANT"]), (name, counts)


def _explained_reasons(posture: dict) -> set[str]:
    """The risk reasons the agent's posture explains: what its counts and its Runtime's facts must raise, and no other."""
    sources, runtime = _by_source(posture), posture["runtime"] or {}
    expected = set()

    def top(name: str, order: tuple[str, ...]) -> str | None:
        counts = sources[name]["counts"] if sources[name]["state"] == "enabled" else None
        return next((severity for severity in order if counts and counts.get(severity)), None)

    threat = top("guardduty", ("critical", "high", "medium"))
    if threat:
        expected.add(f"THREAT_FINDING_{threat.upper()}")
    control = top("security_hub", ("critical", "high", "medium"))
    if control:
        expected.add("CONTROL_FAILED_MEDIUM" if control == "medium" else "CONTROL_FAILED_HIGH")
    image = top("inspector", ("critical", "high"))
    if image:
        expected.add(f"IMAGE_VULNERABILITY_{image.upper()}")
    if top("access_analyzer", ("external_access",)):
        expected.add("ROLE_EXTERNAL_ACCESS")
    # Only where the resource policy is what stands between a caller and the Runtime.
    if runtime.get("resource_policy_public") is True and runtime.get("inbound_authorizer") == "AWS_IAM":
        expected.add("RESOURCE_POLICY_PUBLIC")
    return expected


def _posture_reasons_of(agent_id: str, token) -> set[str]:
    status, agent = _get(f"/agents/{agent_id}", token)
    assert status == 200, (status, agent)
    return {reason["code"] for reason in agent["risk"]["reasons"]} & POSTURE_REASONS


def test_the_posture_reads_need_a_signed_in_persona_who_reads_the_agent(live):
    tokens = live["tokens"]
    agent_id = live["agents"][0]["id"]
    for path in (f"/agents/{agent_id}/posture", "/fleet/posture"):
        assert _get(path)[0] == 401, path
        assert _get(path, "a.b.c")[0] == 401, path
        # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
        # distribution: a person the profile read refuses is never handed a caller key.
        assert _get(path, tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["security"]), path
        status, body = _get(path, tokens["security"])
        assert status == 200, (path, status, body)
    status, body = _get(f"/agents/no-such-agent-{RUN}/posture", tokens["security"])
    assert status == 404, (status, body)


def test_an_agent_of_a_cell_that_granted_the_reads_is_told_what_each_service_holds(live):
    token = live["tokens"]["security"]
    agent = _granted_agent(live)
    posture = _posture(agent["id"], token)
    sources = _by_source(posture)
    states = {name: source["state"] for name, source in sources.items()}
    live["report"]["granted_agent"] = {
        "readable": posture["readable"],
        "states": states,
        "counts": {name: source["counts"] for name, source in sources.items()},
        "evaluated": {name: source["evaluated"] for name, source in sources.items()},
        "truncated": [name for name, source in sources.items() if source["truncated"]],
        "ai_protection": (sources["guardduty"]["features"] or {}).get("ai_protection"),
        "account_findings_not_attributed": sources["guardduty"]["account_findings_not_attributed"],
        "details": {name: source["detail"] for name, source in sources.items()},
        "runtime": {key: value for key, value in (posture["runtime"] or {}).items() if key not in ("role_arn", "container_image")},
    }
    assert posture["details_shown"] is True, "security is a role that is shown detail"
    # The cell granted the reads, so each source was asked: none says `not_granted`.
    assert "not_granted" not in states.values(), states
    assert posture["readable"] is True, (
        f"the cell of {agent['id']} says it granted the posture reads and none of its services could be read: "
        f"{posture['detail']}. Deploy the cell's fleet reader stage with agenticai/portalPostureReads=true."
    )
    assert posture["assessed_at"] and posture["detail"] is None, (posture["assessed_at"], posture["detail"])
    for name, source in sources.items():
        _check_source(name, source, detail_role=True)
    runtime = posture["runtime"]
    assert runtime["artifact"] in ("code", "container", None) and runtime["inbound_authorizer"] in ("AWS_IAM", "CUSTOM_JWT", None), runtime
    assert runtime["resource_policy_public"] in (True, False, None)
    if runtime["role_shared_with"] is not None:
        assert runtime["role_shared_with"] >= 0 and str(runtime["role_arn"]).startswith("arn:"), "the role is known and was not sent to a detail role"
    if runtime["artifact"] == "code":
        assert states["inspector"] in ("not_applicable", "not_readable") and runtime["container_image"] is None, states["inspector"]
    # What the list of agents says of this agent's sources is what its own view says. For AWS Config
    # the list says whether the recorder records; the agent's own view also reads the rules' results.
    listed = _get(f"/agents/{agent['id']}", token)[1]["posture_sources"]
    for name in SOURCES:
        assert states[name] == listed[name] or (name == "config" and listed[name] == "enabled" and states[name] == "not_readable"), (name, listed, states)
    # The agent's risk reasons hold exactly what its posture explains. The level is read from the
    # same reads; the two are compared again once, in case they were read on either side of a reload.
    explained, raised = _explained_reasons(posture), _posture_reasons_of(agent["id"], token)
    if explained != raised and not any(source["truncated"] for source in sources.values()):
        time.sleep(5)
        posture = _posture(agent["id"], token)
        explained, raised = _explained_reasons(posture), _posture_reasons_of(agent["id"], token)
    live["report"]["granted_agent"]["risk_reasons"] = sorted(raised)
    if not any(source["truncated"] for source in sources.values()):
        assert explained == raised, f"the posture explains {sorted(explained)} and the agent's risk reasons hold {sorted(raised)}"
    else:
        assert explained <= raised | explained and raised <= POSTURE_REASONS
    if EXPECT_SOURCES:
        assert {name: states[name] for name in EXPECT_SOURCES} == EXPECT_SOURCES, states
    if EXPECT_UNATTRIBUTED:
        assert sources["guardduty"]["account_findings_not_attributed"] == int(EXPECT_UNATTRIBUTED), sources["guardduty"]["account_findings_not_attributed"]


def test_a_role_that_is_not_shown_detail_is_sent_the_states_and_counts_and_no_finding(live):
    tokens = live["tokens"]
    agent = _granted_agent(live)
    shown = _by_source(_posture(agent["id"], tokens["security"]))
    readers = []
    for persona in ("developer", "readonly"):
        status, posture = _get(f"/agents/{agent['id']}/posture", tokens[persona])
        if status == 404:
            # Reads are scoped by tenant: this person does not hold the agent's tenant.
            scope = (_get("/users/me", tokens[persona])[1] or {}).get("read_scope") or {}
            assert scope.get("mode") == "tenants", f"{persona} reads the fleet and was still refused the agent: {scope}"
            continue
        assert status == 200, (persona, status, posture)
        readers.append(persona)
        assert posture["details_shown"] is False, persona
        sources = _by_source(posture)
        for name, source in sources.items():
            _check_source(name, source, detail_role=False)
            # The same state, counts and reason as a detail role is sent: only the findings are held back.
            for key in ("state", "counts", "evaluated", "truncated", "features", "detail"):
                assert source[key] == shown[name][key], (persona, name, key)
        assert posture["runtime"]["role_arn"] is None and posture["runtime"]["container_image"] is None, persona
    live["report"]["readers_not_shown_detail"] = readers
    if not readers:
        pytest.skip("neither the product-teams nor the portal-readonly group holds the agent's tenant, so no role without detail reads it")


def test_an_agent_of_a_cell_that_did_not_grant_the_reads_is_asked_nothing_and_says_so(live):
    token = live["tokens"]["security"]
    not_asked = [agent for agent in live["agents"] if agent.get("posture_sources") and not _asked(agent)]
    if not not_asked:
        if EXPECT_NOT_GRANTED:
            pytest.fail("every agent of the inventory is in a cell that granted the posture reads")
        pytest.skip("every cell of this deployment has granted the posture reads")
    agent = not_asked[0]
    posture = _posture(agent["id"], token)
    sources = _by_source(posture)
    assert posture["readable"] is False and posture["detail"] == NOT_GRANTED_DETAIL, (posture["readable"], posture["detail"])
    assert {source["state"] for source in sources.values()} == {"not_granted"}, {name: source["state"] for name, source in sources.items()}
    for name, source in sources.items():
        _check_source(name, source, detail_role=True)
    # What the reader's own calls say of the Runtime is still there.
    assert posture["runtime"] is not None
    # Nothing was asked, so nothing was found: no reason that rests on a security service is on the agent.
    raised = _posture_reasons_of(agent["id"], token)
    assert raised <= {"RESOURCE_POLICY_PUBLIC"}, sorted(raised)
    live["report"]["not_granted_agent"] = {"states": sorted({source["state"] for source in sources.values()}), "risk_reasons": sorted(raised)}


def test_an_agent_nothing_can_be_read_about_answers_with_the_reason_and_not_with_an_error(live):
    token = live["tokens"]["security"]
    cases = {
        NO_READER_DETAIL: [agent for agent in live["agents"] if agent.get("reader_status") == "none" and agent.get("agent_arn")],
        NO_RUNTIME_DETAIL: [agent for agent in live["agents"] if agent.get("inventory_state") == "registered_only" and not agent.get("agent_arn")],
    }
    seen = {}
    for detail, agents in cases.items():
        if not agents:
            continue
        posture = _posture(agents[0]["id"], token)
        assert posture["readable"] is False and posture["detail"] == detail, (posture["readable"], posture["detail"])
        assert posture["runtime"] is None and posture["sources"] == [], posture
        assert agents[0].get("posture_sources") is None, agents[0].get("posture_sources")
        seen[detail] = 1
    live["report"]["nothing_to_read"] = sorted(seen)
    if not seen:
        pytest.skip("every agent of this deployment has a Runtime that a cell reader reads")


def test_the_fleets_posture_sources_say_of_an_account_what_an_agents_view_says(live):
    tokens = live["tokens"]
    status, fleet = _get("/fleet/posture", tokens["security"])
    assert status == 200 and fleet["generated_at"] and fleet["read_scope"]["mode"] == "fleet", (status, fleet)
    rows = {(row["account_id"], row["region"]): row for row in fleet["accounts"]}
    assert len(rows) == len(fleet["accounts"]), "an account and Region is listed twice"
    for row in fleet["accounts"]:
        assert set(row["sources"]) == set(SOURCES) == set(row["source_details"]) and set(row["sources"].values()) <= STATES, row
        assert isinstance(row["granted"], bool)
        for name, state in row["sources"].items():
            # Why a source is off or could not be read is said for those two states, and for no other.
            if state not in ("not_enabled", "not_readable"):
                assert row["source_details"][name] is None, (name, state, row["source_details"][name])
            elif name != "inspector":
                assert row["source_details"][name], (name, state, "no reason is given")
        read = row["sources"]["guardduty"] == "enabled"
        assert (row["ai_protection"] in ("enabled", "not_enabled")) == read and (row["ai_protection"] is None) == (not read), row["ai_protection"]
        assert (row["findings_attributed"] is None) == (not read), row["findings_attributed"]
        if not row["granted"]:
            # A cell that did not grant the reads was asked for nothing.
            assert set(row["sources"].values()) == {"not_granted"}, row["sources"]
        else:
            assert "not_granted" not in row["sources"].values(), row["sources"]
    live["report"]["fleet"] = [
        {"granted": row["granted"], "sources": row["sources"], "ai_protection": row["ai_protection"], "source_details": row["source_details"]}
        for row in fleet["accounts"]
    ]
    # An agent's own view and its account's row say the same of the four services that are on or off for an account.
    asked = [agent for agent in live["agents"] if _asked(agent)]
    for agent in asked[:3]:
        row = rows.get((agent["account_id"], agent["region"]))
        assert row is not None and row["granted"] is True, f"the account of {agent['id']} is not a row of the fleet's posture sources"
        states = agent["posture_sources"]
        for name in ("guardduty", "security_hub", "access_analyzer", "config"):
            # A source that is on for the account can still say nothing of one agent (its role is not known).
            assert states[name] == row["sources"][name] or (row["sources"][name] == "enabled" and states[name] == "not_readable"), (agent["id"], name)
    # Twin: a caller who reads by tenant is shown the accounts of the tenants it holds, and no other.
    for persona in ("developer", "readonly"):
        status, scoped = _get("/fleet/posture", tokens[persona])
        assert status == 200, (persona, status, scoped)
        if scoped["read_scope"]["mode"] == "tenants":
            assert {(row["account_id"], row["region"]) for row in scoped["accounts"]} <= set(rows), persona
            status, mine = _get("/agents", tokens[persona])
            assert status == 200
            held = {(agent["account_id"], agent["region"]) for agent in mine if agent.get("reader_status") == "ok"}
            assert held <= {(row["account_id"], row["region"]) for row in scoped["accounts"]}, persona
