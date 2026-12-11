# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of the data-access read of the Agent Factory Portal: declared beside observed. Read-only.

For an agent the portal puts what its registration declares about data
(its data classification, its Memory) beside what the role its Runtime runs
as can reach, read from that role's identity policies where the agent's
cell granted the read, and lists the differences as findings. It reads no
object, no document, no memory event and no secret. This module proves on a
deployed portal that the answer says what it rests on and what it does not
cover, that an empty list of findings is never worded as "no difference"
when something was not compared, and that the names of the role and of its
stores reach only the roles that are shown them.

Every refusal has its positive twin in the same run:

  no token                              -> 401                 a signed-in persona -> 200
  a user in no persona group            -> refused             (403 by the API, or 401 by the
                                                                gateway behind the distribution)
  an agent id that does not exist       -> 404                 an agent the caller reads -> 200
  an agent whose cell did not grant
    the read                            -> `readable: false`,  an agent whose cell granted it ->
                                           the reason, nothing    what the role can reach, and the
                                           observed               findings
  an agent in an account with no reader -> `readable: false`
                                           and the reason
  a role that is not shown the names
    (developer, read-only)              -> the findings, the   security, approver -> also the role
                                           limits and how many    and each store by its ARN
                                           stores of each kind
  an approver on the security posture   -> no finding of a     the same approver on data access ->
                                           security service       the names
  a reach that is not bounded           -> DATA_REACH_UNBOUNDED   every store named -> no such finding
  something not read or not compared    -> `comparison:        everything compared -> `complete`,
                                           partial`, and the      and only the four standing limits
                                           limit that says what

It reads, and changes nothing but its own users: five users whose names
carry a per-run marker are created and exactly those are deleted. They are
on record in a state file before they are created
(portal-live-recover-data-access-<run>.json in the report directory); after
`kill -9`: python3 tests/integration/portal_live_recover.py <state file> --execute

What an agent's role can reach is changed in the cell, by the cell's
pipeline, and never by this module. To see a finding come and go, change the
role's policy or a store's tag there, then run this module with the finding
codes that are expected: PORTAL_DATA_ACCESS_EXPECT_FINDINGS. The portal keeps
what it read of a role for 15 minutes, so set PORTAL_DATA_ACCESS_FRESH_READ=1
after a change: the check then waits for a read that is newer than the start
of the run.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_DATA_ACCESS=1                      opt in to this module
  PORTAL_DATA_ACCESS_AGENT_ID               optional: the agent (its id in GET /agents) of a
                                            cell that granted the read; default: the first
                                            agent whose role was read
  PORTAL_DATA_ACCESS_EXPECT_GRANTED=1       optional: such an agent must exist
  PORTAL_DATA_ACCESS_EXPECT_NOT_GRANTED=1   optional: an agent of a cell that did not grant
                                            the read must exist
  PORTAL_DATA_ACCESS_EXPECT_FINDINGS        optional: the finding codes that agent must have,
                                            exactly, as a JSON list ([] for none)
  PORTAL_DATA_ACCESS_EXPECT_COMPARISON      optional: complete, partial or not_registered
  PORTAL_DATA_ACCESS_FRESH_READ=1           optional: wait, for up to 17 minutes, for a read
                                            of the role that is newer than the start of the run
  PORTAL_LIVE_REPORT_DIR                    optional: where the run's figures and its state
                                            file are written (default: the temporary directory)
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

API = os.environ.get("PORTAL_API_BASE_URL", "").rstrip("/")
if not API or os.environ.get("PORTAL_DATA_ACCESS") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_DATA_ACCESS=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
AGENT_ID = os.environ.get("PORTAL_DATA_ACCESS_AGENT_ID", "")
EXPECT_GRANTED = support.opted_in("PORTAL_DATA_ACCESS_EXPECT_GRANTED")
EXPECT_NOT_GRANTED = support.opted_in("PORTAL_DATA_ACCESS_EXPECT_NOT_GRANTED")
FRESH_READ = support.opted_in("PORTAL_DATA_ACCESS_FRESH_READ")
# Each finding and its severity.
FINDINGS = {
    "DATA_REACH_UNBOUNDED": "high",
    "DATA_CLASSIFICATION_EXCEEDED": "high",
    "MEMORY_NOT_DECLARED": "medium",
    "SENSITIVE_DATA_WITHOUT_PII_POLICY": "medium",
    "MEMORY_WITHOUT_CUSTOMER_KEY": "medium",
    "DATA_STORE_UNCLASSIFIED": "low",
    "MEMORY_DECLARED_NOT_GRANTED": "low",
}
COMPARISONS = ("complete", "partial", "not_registered")
_EXPECT_FINDINGS = os.environ.get("PORTAL_DATA_ACCESS_EXPECT_FINDINGS")
EXPECT_FINDINGS = json.loads(_EXPECT_FINDINGS) if _EXPECT_FINDINGS else None
if EXPECT_FINDINGS is not None and (not isinstance(EXPECT_FINDINGS, list) or set(EXPECT_FINDINGS) - set(FINDINGS)):
    raise RuntimeError(f"live mode: PORTAL_DATA_ACCESS_EXPECT_FINDINGS must be a JSON list of {', '.join(FINDINGS)}")
EXPECT_COMPARISON = os.environ.get("PORTAL_DATA_ACCESS_EXPECT_COMPARISON", "")
if EXPECT_COMPARISON and EXPECT_COMPARISON not in COMPARISONS:
    raise RuntimeError(f"live mode: PORTAL_DATA_ACCESS_EXPECT_COMPARISON must be one of {', '.join(COMPARISONS)}")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
# When this run started, to the whole second: the API says when a role was read to the second.
STARTED = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)  # noqa: UP017 - also on a Python older than 3.11
GROUPS = {
    "security": "security-and-risk",
    "approver": "human-approvers",
    "developer": "product-teams",
    "readonly": "portal-readonly",
    "nogroup": None,
}
KINDS = {"s3_bucket", "knowledge_base", "memory", "dynamodb_table", "secret"}
# The kinds of which "every store is allowed" is also a finding.
BOUNDED_BY_A_FINDING = {"s3_bucket", "knowledge_base", "memory"}
CLASSIFICATIONS = {"public", "internal", "confidential", "restricted", None}
GUARDRAIL_STATES = {"named", "none", "inference_gateway", "not_attributable", "not_readable"}
SEVERITY_ORDER = ("high", "medium", "low")
BASIS = "the identity policies of the role the Runtime runs as"
NOT_GRANTED_DETAIL = "The agent's cell has not granted the data-access reads."
NO_READER_DETAIL = "There is no reader in this agent's account, so what its role can reach cannot be read."
NO_RUNTIME_DETAIL = "This agent has no Runtime."
# How long the portal keeps what it read of a role, and how much longer a fresh read is waited for.
KEPT_SECONDS = 900
# What no sentence of a finding or of a limit may hold: an account id, or the ARN of a store or a role.
_NAMES = re.compile(r"\d{12}|arn:")
# How many agents are asked while one of each case is looked for.
LOOKED_AT = 12


def _get(path: str, token=None):
    """One read through the helper every live module uses: (status, body)."""
    return support.api_call(API, "GET", path, token, tries=3)


def _data_access(agent_id: str, token) -> dict:
    status, body = _get(f"/agents/{agent_id}/data-access", token)
    assert status == 200, (agent_id, status, body)
    assert body["agent_id"] == agent_id
    return body


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Five signed-in people, one agent of each case as security reads it, and the run's figures."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    report: dict = {"run": MARKER, "checks": {}}
    with support.signed_in("data-access", MARKER, API, REGION, POOL, CLIENT, platform_session, GROUPS, say) as personas:
        tokens = {persona: personas.token(persona) for persona in GROUPS}
        status, agents = _get("/agents", tokens["security"])
        assert status == 200 and agents, (status, agents)
        # Which agent is of which case is not on the list of agents: it is asked, for a few of them.
        cases: dict[str, dict] = {}
        wanted = [agent for agent in agents if agent["id"] == AGENT_ID] + [agent for agent in agents if agent["id"] != AGENT_ID]
        for agent in wanted[:LOOKED_AT]:
            answer = _data_access(agent["id"], tokens["security"])
            case = "read" if answer["readable"] else answer["detail"]
            cases.setdefault(case, {"agent": agent, "answer": answer})
        try:
            yield {"say": say, "tokens": tokens, "agents": agents, "cases": cases, "report": report["checks"]}
        finally:
            support.write_report("data-access", report)


def _read_agent(live) -> dict:
    """The agent whose role was read, and the answer about it. Skips when the deployment holds none."""
    found = live["cases"].get("read")
    if AGENT_ID:
        assert found and found["agent"]["id"] == AGENT_ID, (
            f"PORTAL_DATA_ACCESS_AGENT_ID names {AGENT_ID}, whose role was not read: "
            f"{sorted(case for case in live['cases'] if case != 'read')}"
        )
    if not found:
        if EXPECT_GRANTED:
            pytest.fail(f"no agent's role was read: {sorted(live['cases'])}")
        pytest.skip("no cell of this deployment has granted the data-access read")
    return found


def _names_nothing(sentences: list[str]) -> None:
    named = [sentence for sentence in sentences if _NAMES.search(sentence)]
    assert not named, f"a sentence names an account, a store or a role: {named}"


def _check_answer(answer: dict, detail_role: bool) -> None:
    """What an answer about a role that was read must hold, whoever asked."""
    assert answer["readable"] is True and answer["detail"] is None and answer["assessed_at"], (answer["readable"], answer["detail"])
    assert answer["details_shown"] is detail_role
    declared, observed = answer["declared"], answer["observed"]
    assert set(declared) == {"data_classification", "memory_id", "registered"} and isinstance(declared["registered"], bool), declared
    assert observed["basis"] == BASIS, observed["basis"]
    assert isinstance(observed["policies_read"], int) and observed["policies_read"] >= 0 and isinstance(observed["policies_truncated"], bool)
    assert set(observed["unbounded"]) <= KINDS and set(observed["counts"]) <= KINDS, (observed["unbounded"], observed["counts"])
    assert all(isinstance(count, int) and count >= 0 for count in observed["counts"].values()), observed["counts"]
    guardrail = observed["guardrail"]
    assert guardrail is None or guardrail["state"] in GUARDRAIL_STATES, guardrail
    if guardrail and guardrail["state"] == "named":
        assert guardrail["count"] >= 1, guardrail
        assert guardrail["sensitive_information"] is None or set(guardrail["sensitive_information"]) == {"pii_entity_types", "blocked", "anonymized", "regexes"}
    for memory in observed["memory"]:
        assert memory["declared"] in (True, False, None) and memory["granted"] in (True, False, None), memory
        assert memory["classification"] in CLASSIFICATIONS, memory
    if detail_role:
        assert str(observed["role_arn"]).startswith("arn:"), "the role was read and was not sent to a role that is shown it"
        listed: dict[str, int] = {}
        for store in observed["stores"]:
            assert store["kind"] in KINDS and str(store["resource"]).startswith("arn:"), store
            assert store["access"] in ("read", "write", "read_write", None) and isinstance(store["conditional"], bool), store
            assert store["label"] in ("code_artifact", None) and store["classification"] in CLASSIFICATIONS and store["declared"] in (True, False, None), store
            listed[store["kind"]] = listed.get(store["kind"], 0) + 1
        # How many stores of each kind is said to every role; the list is of those.
        assert all(observed["counts"].get(kind, 0) >= count for kind, count in listed.items()), (observed["counts"], listed)
    else:
        assert observed["role_arn"] is None and observed["stores"] == [], "a name was sent to a role that is not shown it"
        for memory in observed["memory"]:
            # The ARN of a Memory follows the stores. Its id is sent when it is the one the registration names.
            named = memory["resource"] is not None or (memory["memory_id"] is not None and memory["declared"] is not True)
            assert not named, "a Memory was named to a role that is not shown it"
    findings = answer["findings"]
    for finding in findings:
        assert FINDINGS.get(finding["code"]) == finding["severity"] and finding["detail"], finding
    ranks = [SEVERITY_ORDER.index(finding["severity"]) for finding in findings]
    assert ranks == sorted(ranks), "the findings are not listed most severe first"
    # What is not bounded is a finding for the three kinds a registration bounds, and for those only.
    unbounded = bool(set(observed["unbounded"]) & BOUNDED_BY_A_FINDING)
    assert ("DATA_REACH_UNBOUNDED" in {finding["code"] for finding in findings}) == unbounded, (observed["unbounded"], [f["code"] for f in findings])
    # What an empty list of findings means is said, and it follows from what was compared.
    limits, comparison = answer["limits"], answer["comparison"]
    assert comparison in COMPARISONS and len(limits) >= 4 and all(isinstance(limit, str) and limit for limit in limits), (comparison, limits)
    assert (comparison == "not_registered") == (declared["registered"] is False), (comparison, declared)
    assert (comparison == "complete") == (declared["registered"] and len(limits) == 4), (comparison, len(limits))
    if comparison == "not_registered":
        assert {finding["code"] for finding in findings} <= {"DATA_REACH_UNBOUNDED"}, findings
    _names_nothing(limits + [finding["detail"] for finding in findings])


def _newer_than_the_start(agent_id: str, token, say) -> dict:
    """The answer of a read of the role that was made after this run started. Waits for it: the portal keeps a read."""
    deadline = time.monotonic() + KEPT_SECONDS + 120
    said = 0.0
    while True:
        answer = _data_access(agent_id, token)
        read_at = dt.datetime.fromisoformat(str(answer["assessed_at"]).replace("Z", "+00:00"))
        if not answer["readable"] or read_at >= STARTED or time.monotonic() > deadline:
            return answer
        if time.monotonic() - said >= 120:
            said = time.monotonic()
            say(f"waiting for a read of the role that is newer than the start of this run (the one served was made at {answer['assessed_at']})")
        time.sleep(30)


def test_the_data_access_read_needs_a_signed_in_persona_who_reads_the_agent(live):
    tokens = live["tokens"]
    path = f"/agents/{live['agents'][0]['id']}/data-access"
    assert _get(path)[0] == 401
    assert _get(path, "a.b.c")[0] == 401
    # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
    # distribution: a person the profile read refuses is never handed a caller key.
    assert _get(path, tokens["nogroup"])[0] == support.refusal_without_a_role(API, tokens["security"])
    status, body = _get(path, tokens["security"])
    assert status == 200, (status, body)
    status, body = _get(f"/agents/no-such-agent-{RUN}/data-access", tokens["security"])
    assert status == 404, (status, body)


def test_an_agent_whose_role_was_read_is_told_what_it_can_reach_and_what_differs_from_what_is_declared(live):
    token = live["tokens"]["security"]
    found = _read_agent(live)
    agent = found["agent"]
    answer = _newer_than_the_start(agent["id"], token, live["say"]) if FRESH_READ else found["answer"]
    _check_answer(answer, detail_role=True)
    observed = answer["observed"]
    codes = sorted(finding["code"] for finding in answer["findings"])
    live["report"]["read_agent"] = {
        "comparison": answer["comparison"],
        "findings": codes,
        "limits": answer["limits"],
        "declared": {**answer["declared"], "memory_id": bool(answer["declared"]["memory_id"])},
        "policies_read": observed["policies_read"],
        "policies_truncated": observed["policies_truncated"],
        "unbounded": observed["unbounded"],
        "counts": observed["counts"],
        "stores": [{key: store[key] for key in ("kind", "access", "conditional", "label", "classification", "declared")} for store in observed["stores"]],
        "guardrail": observed["guardrail"],
        "assessed_at": answer["assessed_at"],
    }
    # What is declared is what the agent's registration says.
    assert answer["declared"]["registered"] == (agent["registration"] == "registered"), (answer["declared"], agent["registration"])
    if FRESH_READ:
        read_at = dt.datetime.fromisoformat(answer["assessed_at"].replace("Z", "+00:00"))
        waited = KEPT_SECONDS + 120
        assert read_at >= STARTED, f"no read of the role newer than the start of this run was served within {waited} seconds: {answer['assessed_at']}"
    if EXPECT_FINDINGS is not None:
        assert codes == sorted(EXPECT_FINDINGS), f"the findings are {codes}, expected {sorted(EXPECT_FINDINGS)}"
    if EXPECT_COMPARISON:
        assert answer["comparison"] == EXPECT_COMPARISON, answer["comparison"]
    # The time that is said is when the role was read, not when the answer was asked for: asked
    # four times in a row, the answers do not carry four different times.
    times = [answer["assessed_at"]]
    for _ in range(3):
        time.sleep(2)
        times.append(_data_access(agent["id"], token)["assessed_at"])
    live["report"]["read_agent"]["assessed_at_values_in_four_reads"] = len(set(times))
    assert len(set(times)) < len(times), f"every answer carries a time of its own: {times}"
    # The evidence document says the same.
    status, evidence = _get(f"/agents/{agent['id']}/evidence", token)
    assert status == 200, (status, evidence)
    section = evidence["data_access"]
    assert section["readable"] is True and section["comparison"] in COMPARISONS, section
    if section["assessed_at"] == answer["assessed_at"]:
        assert section["comparison"] == answer["comparison"]
        assert sorted(finding["code"] for finding in section["findings"]) == codes


def test_the_names_reach_only_the_roles_that_are_shown_them(live):
    tokens = live["tokens"]
    found = _read_agent(live)
    agent_id, shown = found["agent"]["id"], found["answer"]
    readers = {}
    for persona, detail_role in (("approver", True), ("developer", False), ("readonly", False)):
        status, answer = _get(f"/agents/{agent_id}/data-access", tokens[persona])
        if status == 404:
            # Reads are scoped by tenant: this person does not hold the agent's tenant.
            scope = (_get("/users/me", tokens[persona])[1] or {}).get("read_scope") or {}
            assert scope.get("mode") == "tenants", f"{persona} reads the fleet and was still refused the agent: {scope}"
            continue
        assert status == 200, (persona, status, answer)
        readers[persona] = detail_role
        _check_answer(answer, detail_role=detail_role)
        if answer["assessed_at"] == shown["assessed_at"]:
            # The same read, cut to what the role is sent: nothing but the names differs.
            for key in ("declared", "findings", "limits", "comparison"):
                assert answer[key] == shown[key], (persona, key)
            for key in ("basis", "policies_read", "policies_truncated", "unbounded", "counts", "guardrail"):
                assert answer["observed"][key] == shown["observed"][key], (persona, key)
    live["report"]["readers"] = readers
    not_shown = []
    if "approver" in readers:
        # Twin: an approver decides on the data classification and is shown the names here, and is
        # not shown the findings of the security services.
        status, posture = _get(f"/agents/{agent_id}/posture", tokens["approver"])
        assert status == 200 and posture["details_shown"] is False, (status, posture.get("details_shown"))
    else:
        not_shown.append(
            "the human-approvers group does not hold the agent's tenant, so no approver reads it: that an approver is shown "
            "the names, and not the findings of the security services, was not shown"
        )
    if not [persona for persona, detail_role in readers.items() if not detail_role]:
        not_shown.append("neither the product-teams nor the portal-readonly group holds the agent's tenant, so no role without the names reads it")
    if not_shown:
        pytest.skip("; ".join(not_shown))


def test_an_agent_of_a_cell_that_did_not_grant_the_read_says_so_and_holds_nothing_observed(live):
    found = live["cases"].get(NOT_GRANTED_DETAIL)
    if not found:
        if EXPECT_NOT_GRANTED:
            pytest.fail(f"no agent of a cell that did not grant the data-access read was found: {sorted(live['cases'])}")
        pytest.skip("no agent of a cell that did not grant the data-access read is among those that were asked")
    answer = found["answer"]
    assert answer["readable"] is False and answer["observed"] is None and answer["findings"] == [] and answer["comparison"] is None, answer
    # What is declared, and what the comparison never covers, is still said.
    assert set(answer["declared"]) == {"data_classification", "memory_id", "registered"}
    read = live["cases"].get("read")
    assert len(answer["limits"]) == 4 and (not read or answer["limits"] == read["answer"]["limits"][:4]), answer["limits"]
    _names_nothing(answer["limits"])
    live["report"]["not_granted"] = {"detail": answer["detail"], "limits": len(answer["limits"])}


def test_an_agent_whose_role_cannot_be_read_answers_with_the_reason_and_not_with_an_error(live):
    seen = {}
    for detail in (NO_READER_DETAIL, NO_RUNTIME_DETAIL):
        found = live["cases"].get(detail)
        if not found:
            continue
        answer = found["answer"]
        assert answer["readable"] is False and answer["observed"] is None and answer["findings"] == [] and answer["comparison"] is None, answer
        assert len(answer["limits"]) == 4, answer["limits"]
        seen[detail] = found["agent"]["inventory_state"]
    # Whatever else was answered for an agent whose role was not read is a sentence, and names nothing.
    others = [case for case in live["cases"] if case not in ("read", NOT_GRANTED_DETAIL, NO_READER_DETAIL, NO_RUNTIME_DETAIL)]
    assert all(isinstance(case, str) and case for case in others), others
    live["report"]["not_read"] = {"seen": seen, "other_reasons": [support.redact(case) for case in others]}
    if not seen:
        pytest.skip("every agent that was asked has a Runtime that a cell reader reads")
