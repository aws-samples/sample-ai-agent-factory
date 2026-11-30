# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of change proposals in the Agent Factory Portal: a tool subscription asked for, decided by a second person.

A person proposes a change to what a Workstream's pipeline deploys (the
tools it subscribes to, or the mode of the policy engine of its Tool
Gateways), and a second person approves or rejects it. An approval yields a
change descriptor: a JSON document that says what to change and where the
pipeline takes that value from. The portal holds no credential of any
repository and changes nothing that is deployed: the descriptor takes
effect only when a person has merged it and the Workstream's pipeline has
run with the new value. This module proves on a deployed portal that the
two-person rule holds, that the descriptor every reader is given is the
proposal that was approved and says what it does not do, and that a
proposal is read and decided only by those who hold its tenant.

Every refusal has its positive twin in the same run:

  no token                              -> 401               a person who may propose -> 201
  a user in no persona group            -> refused           (403 by the API, or 401 by the gateway
                                                              behind the distribution)
  a role that may not propose a change
    of tool subscriptions               -> 403, whatever     a role that may, held by a person who
                                           Workstream is       holds the tenant -> 201
                                           named
  a person whose role may, and who does
    not hold the Workstream's tenant    -> 404, as for a Workstream that is not configured
  a tool that is not an approved record
    of the Platform Registry            -> 403               an approved tool -> 201
  the proposer approves or rejects
    their own proposal                  -> 403, on record    a second person -> 200, with the
                                           once for each        descriptor
  a person who does not read the
    Workstream's tenant reads the
    proposal, or one who does not hold
    it decides or withdraws it          -> 404, as for a     a person who holds the tenant -> 200
                                           proposal that
                                           does not exist
  a proposal that was settled, decided
    or withdrawn again                  -> 409               the first decision -> 200
  a rejection                           -> settled, and no   an approval -> settled, with the
                                           descriptor           descriptor, which every reader is
                                                                given as it was approved
  somebody else withdraws a proposal    -> 403               its proposer -> 200

WHAT IT CHANGES, AND WHAT PUTS IT BACK. It records proposals and decisions
in the portal's audit trail under the Workstream that is named, through the
portal and as the run's own people: six proposals at most, never more than
one that waits. Nothing in any repository, pipeline or account is changed
by an approval: the two functions that take proposals hold no such write.
That the run proposes is on record in a state file before its first
request to propose (portal-live-recover-proposals-<run>.json in the report
directory). When the run ends, whatever ends it, every proposal of the run
that still waits is withdrawn by the person who made it, or rejected by
another of the run's people, and the run's users are deleted. After
`kill -9`:

    python3 tests/integration/portal_live_recover.py <state file> --execute

which rejects what still waits, as a second person it makes for that.

What stays: the proposals and what was decided about them are in the
Workstream's history, which is never shortened. Each names the run in its
reason, and none is left waiting. The one the run had approved counts for
30 days where the portal asks who proposed a change of the Workstream (the
two-person rule of release approval): its proposer was a user of this run,
which no longer exists, so it stops nobody.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_PROPOSALS=1                  opt in to this module
  PORTAL_PROPOSALS_TENANT             the tenant of the Workstream the proposals are made for
  PORTAL_PROPOSALS_AGENT_ID           the agent id of that Workstream, as its cell names it
  PORTAL_PROPOSALS_TOOL_ID            optional: the tool a subscription is asked for, an APPROVED
                                      record of the Platform Registry (default: the first
                                      approved tool of GET /catalog/tools)
  PORTAL_PROPOSALS_EXPECT_OTHER_TENANT=1
                                      optional: one of the run's people must not hold the
                                      Workstream's tenant (the 404 checks are skipped otherwise
                                      when every one of them holds it)
  PORTAL_LIVE_REPORT_DIR              optional: where the run's figures and its state file
                                      are written (default: the temporary directory)
"""
from __future__ import annotations

import hashlib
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
if not API or os.environ.get("PORTAL_PROPOSALS") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_PROPOSALS=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
TENANT = support.required("PORTAL_PROPOSALS_TENANT")
WORKSTREAM = support.required("PORTAL_PROPOSALS_AGENT_ID")
TOOL_ID = os.environ.get("PORTAL_PROPOSALS_TOOL_ID", "")
EXPECT_OTHER_TENANT = support.opted_in("PORTAL_PROPOSALS_EXPECT_OTHER_TENANT")

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {
    # Proposes, and holds a role that may also decide: the one on whom the two-person rule is a rule.
    "platform": "platform-engineering",
    "platform_b": "platform-engineering",
    "developer": "product-teams",
    "approver": "human-approvers",
    "security": "security-and-risk",
    "readonly": "portal-readonly",
    "nogroup": None,
}
KIND = "tool_subscription"
# By portal role: who may propose a change of some kind, and a change of tool subscriptions; who may decide one.
ANY_PROPOSE = ("developer", "platform", "security")
PROPOSE = ("developer", "platform")
DECIDE = ("approver", "security", "platform")
WAITING, APPROVED, REJECTED, WITHDRAWN = "proposed", "approved", "rejected", "withdrawn"
# The whole answers for what does not exist, and for what belongs to a tenant the caller does not hold.
NO_WORKSTREAM = {"detail": "Workstream not found"}
NO_PROPOSAL = {"detail": "Proposal not found"}
# A proposal's id names its Workstream. This one is well formed, of this Workstream, and was never made.
NEVER_MADE = f"{TENANT}.{WORKSTREAM}.20200101T000000Z-{RUN}00"
# What the answer to a proposal, the answer that hands a descriptor out, and every descriptor say of a descriptor.
EFFECT = "takes effect only when it is merged"
# A proposal that the API's request budget did not let through is sent again, this often in all and after this pause.
TRIES_WHEN_LIMITED = 3
LIMITED_PAUSE_SECONDS = 2


def _send(method: str, path: str, token=None, body: dict | None = None):
    """One request through the helper every live module uses: (status, body).

    A read is tried again when it could not be served. A proposal and a
    decision are sent once, with one exception: "too many requests" says
    that it was not taken, so it is sent again after a pause.
    """
    for attempt in range(1, TRIES_WHEN_LIMITED + 1):
        status, answer = support.api_call(API, method, path, token, body, tries=3 if method == "GET" else 1)
        if status != 429 or method == "GET" or attempt == TRIES_WHEN_LIMITED:
            break
        time.sleep(LIMITED_PAUSE_SECONDS * attempt)
    return status, answer


def _get(path: str, token=None):
    return _send("GET", path, token)


def _post(path: str, token=None, body: dict | None = None):
    return _send("POST", path, token, body)


@pytest.fixture(scope="module")
def live(request, platform_session):
    """Seven signed-in people. That the run proposes is on record before it does."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    support.refuse_leftovers(API)
    journal = support.Journal(
        "proposals",
        MARKER,
        {
            "api": API,
            "region": REGION,
            "pool": POOL,
            "platform_account": platform_session.client("sts").get_caller_identity()["Account"],
            "credentials": {"platform": support.credential_source("PLATFORM")},
        },
    )
    say(journal.notice())
    personas = support.LocalPersonas(platform_session.client("cognito-idp", region_name=REGION), POOL, CLIENT, MARKER, journal)
    state = {
        "say": say,
        "journal": journal,
        "report": {"run": MARKER, "tenant_id": TENANT, "agent_id": WORKSTREAM, "checks": {}},
    }
    with support.cleanup_on_termination():
        try:
            for persona, group in GROUPS.items():
                personas.add(persona, group)
            state["people"] = {persona: personas.token(persona) for persona in GROUPS}
            # On record before the first request that can make a proposal, also one the portal should refuse. The group
            # is one whose people may decide every change: a recovery rejects what was left waiting as one of them.
            journal.intend("proposals", "proposals", tenant_id=TENANT, agent_id=WORKSTREAM, pool=POOL, client=CLIENT, group=GROUPS["platform_b"])
            yield state
        finally:
            support.in_turn(
                lambda: _settle_what_waits(state),
                lambda: support.insist(
                    personas.remove,
                    "deleting this run's users",
                    say,
                    f"Delete them by hand: the users of the pool {POOL} whose names begin with {MARKER}-.",
                ),
                lambda: support.write_report("proposals", state["report"]),
                lambda: journal.close(say),
            )


def _settle_what_waits(live) -> None:
    """Settle every proposal of this run that still waits, and see that none is left. Insists.

    Each is withdrawn by the person who made it. One that its maker cannot
    take back (a proposal of a person the portal should have refused) is
    rejected by another of the run's people, as a second person.
    """
    journal = live["journal"]
    if not journal.is_pending("proposals"):
        return
    where = (TENANT, WORKSTREAM, MARKER)
    by_hand = (
        f"By hand: sign in to the portal as a person who may decide changes of the Workstream {TENANT}/{WORKSTREAM}, and reject "
        f"every proposal that waits and whose reason names {MARKER}."
    )

    def settle() -> list[str]:
        settled = []
        for persona in (name for name in GROUPS if name != "nogroup"):
            settled += support.settle_proposals(API, live["people"][persona], *where, "withdraw")
        for persona in ("platform_b", "platform"):
            settled += support.settle_proposals(API, live["people"][persona], *where, "reject")
        left = support.waiting_proposals(API, live["people"]["platform_b"], *where)
        if left:
            raise RuntimeError(f"{len(left)} proposals of this run still wait for a decision")
        return settled

    live["report"]["settled_at_the_end"] = support.insist(settle, "settling the proposals of this run that still wait", live["say"], by_hand)
    journal.done("proposals")


# --- the run's people, and what each is to a change of this Workstream's tool subscriptions -------


def _me(live, persona: str) -> dict:
    if persona not in live.setdefault("profiles", {}):
        status, me = _get("/users/me", live["people"][persona])
        assert status == 200, (persona, status, me)
        live["profiles"][persona] = me
    return live["profiles"][persona]


def _standing(live) -> dict[str, dict]:
    """What each of the run's people is to a change of the Workstream's tool subscriptions, from their own profile.

    `role`: the portal role. `holds`: the person's groups hold the
    Workstream's tenant (the platform role holds every tenant). `reads`:
    the person reads that tenant. `proposes` and `decides`: the role may,
    and the person holds the tenant. Nothing here is taken from what the
    proposal routes answer: the checks hold those routes to it.
    """
    if "standing" not in live:
        found = {}
        for persona in GROUPS:
            if persona == "nogroup":
                continue
            me = _me(live, persona)
            held, scope, role = me["registration_tenants"] or [], me["read_scope"], me["portal_role"]
            holds = "*" in held or TENANT in held
            found[persona] = {
                "role": role,
                "holds": holds,
                "reads": scope["mode"] == "fleet" or TENANT in scope["tenants"],
                "proposes": role in PROPOSE and holds,
                "decides": role in DECIDE and holds,
            }
        live["standing"] = found
        live["report"]["checks"]["people"] = found
    return live["standing"]


def _who(live, part: str, besides: tuple[str, ...] = ()) -> list[str]:
    return [persona for persona, standing in _standing(live).items() if standing[part] and persona not in besides]


def _proposer(live) -> str:
    """A person who may propose and whose role may also decide: only on such a person is the two-person rule a rule."""
    standing = _standing(live)
    both = [persona for persona in _who(live, "proposes") if standing[persona]["decides"]]
    assert both, (
        f"none of the run's people may both propose and decide a change of tool subscriptions for {TENANT}/{WORKSTREAM}: are "
        f"change proposals switched on (agenticai/portalChangeProposals)? {standing}"
    )
    return both[0]


def _second(live, proposer: str) -> str:
    seconds = _who(live, "decides", besides=(proposer,))
    assert seconds, f"nobody besides {proposer} may decide a change for {TENANT}/{WORKSTREAM}: {_standing(live)}"
    return seconds[0]


def _tool(live) -> str:
    """The tool a subscription is asked for: the one that was named, or the first approved tool of the catalog."""
    if "tool" not in live:
        if TOOL_ID:
            live["tool"] = TOOL_ID
        else:
            status, tools = _get("/catalog/tools", live["people"]["platform"])
            assert status == 200, (status, tools)
            approved = [tool["tool_id"] for tool in tools if tool["status"] == "APPROVED"]
            assert approved, "the catalog holds no approved tool: name one with PORTAL_PROPOSALS_TOOL_ID, or have a tool published and approved first"
            live["tool"] = approved[0]
    return live["tool"]


def _input(live, what: str) -> dict:
    """The body of a proposal as the page sends it: one tool to subscribe to, and why."""
    return {
        "tenant_id": TENANT,
        "agent_id": WORKSTREAM,
        "kind": KIND,
        "change": {"add": [_tool(live)], "remove": []},
        "reason": f"Live validation {MARKER}: {what}.",
    }


def _made(live, persona: str, what: str) -> str:
    """A proposal of one person that was accepted: its id."""
    status, answer = _post("/proposals", live["people"][persona], _input(live, what))
    assert status == 201, (persona, status, answer)
    assert (answer["action"], answer["status"], answer["audit_complete"]) == ("proposal_create", WAITING, True), answer
    assert (answer["tenant_id"], answer["agent_id"], answer["kind"]) == (TENANT, WORKSTREAM, KIND), answer
    assert answer["proposal_id"].startswith(f"{TENANT}.{WORKSTREAM}."), answer["proposal_id"]
    # The answer says what a proposal is: nothing is changed by it, nor by its approval, until a descriptor is merged and the pipeline has run.
    assert EFFECT in answer["note"] and "pipeline" in answer["note"], answer["note"]
    return answer["proposal_id"]


def _read(live, proposal_id: str, persona: str = "platform_b"):
    return _get(f"/proposals/{proposal_id}", live["people"][persona])


def _proposal(live, proposal_id: str, persona: str = "platform_b") -> dict:
    status, proposal = _read(live, proposal_id, persona)
    assert status == 200, (persona, status, proposal)
    return proposal


def _settle(live, action: str, persona: str | None, proposal_id: str, what: str = "an attempt that must be refused"):
    """One request to approve, reject or withdraw a proposal: (status, answer)."""
    token = live["people"][persona] if persona else None
    return _post(f"/proposals/{proposal_id}/{action}", token, {"reason": f"Live validation {MARKER}: {what}."})


def _by(event: dict, persona: str) -> bool:
    return f"{MARKER}-{persona}@" in (event.get("actor_label") or "")


def test_a_proposal_is_made_by_those_who_hold_the_role_and_the_tenant_and_by_nobody_else(live):
    people = live["people"]
    standing = _standing(live)
    body = _input(live, "an attempt that must be refused")
    assert _post("/proposals", None, body)[0] == 401
    assert _get("/proposals")[0] == 401
    # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the distribution.
    without_a_role = support.refusal_without_a_role(API, people["platform"])
    assert _post("/proposals", people["nogroup"], body)[0] == without_a_role
    assert _get("/proposals", people["nogroup"])[0] == without_a_role
    proposers = _who(live, "proposes")
    assert proposers, (
        f"none of the run's people may propose a change for {TENANT}/{WORKSTREAM}: are change proposals switched on "
        f"(agenticai/portalChangeProposals), and is the Workstream one a cell names? {standing}"
    )
    # A Workstream that no cell names: the whole answer, which a Workstream of another tenant must equal.
    unknown = _post("/proposals", people[proposers[0]], {**body, "agent_id": f"no-such-agent-{RUN}"})
    assert unknown == (404, NO_WORKSTREAM), unknown
    refused = {}
    for persona, part in standing.items():
        me = _me(live, persona)
        # What the profile says of a person is what the page offers: the role may propose, or decide, a change of some kind.
        assert bool(me["can_propose"]) is (part["role"] in ANY_PROPOSE) and bool(me["can_decide_proposals"]) is (part["role"] in DECIDE), (persona, me)
        if part["proposes"]:
            continue
        status, answer = _post("/proposals", people[persona], body)
        if part["role"] in PROPOSE:
            # The role may propose such a change, and the person does not hold the tenant: answered as for a Workstream that no cell names.
            assert (status, answer) == unknown, (persona, status, answer)
        else:
            # The role may not propose a change of tool subscriptions: refused for that, whatever Workstream is named.
            assert status == 403 and "PRO-01-N" in json.dumps(answer), (persona, status, answer)
        refused[persona] = status
    # A request names a kind, a Workstream, a change and a reason, and nothing else.
    proposer = proposers[0]
    for change in ({"reason": "too short"}, {"kind": "something else"}, {"change": {"add": [], "remove": []}}, {"note": "something more"}):
        status, answer = _post("/proposals", people[proposer], {**body, **change})
        assert status == 422, (change, status, answer)
    # A tool that is no approved record of the Platform Registry cannot be asked for.
    status, answer = _post("/proposals", people[proposer], {**body, "change": {"add": [f"no-such-tool-{RUN}"], "remove": []}})
    assert status == 403 and "PRO-04-N" in json.dumps(answer), (status, answer)
    # Twin: every person who may propose can. Each of these proposals is taken back at once by the person who made it.
    for persona in proposers:
        proposal_id = _made(live, persona, f"proposed by {persona}")
        proposal = _proposal(live, proposal_id)
        assert (proposal["status"], proposal["kind"], proposal["tenant_id"], proposal["agent_id"]) == (WAITING, KIND, TENANT, WORKSTREAM), proposal
        assert proposal["change"] == {"add": [_tool(live)], "remove": []} and proposal["descriptor"] is None, proposal
        assert MARKER in proposal["reason"] and _by({"actor_label": proposal["proposed_by_label"]}, persona), proposal
        status, answer = _settle(live, "withdraw", persona, proposal_id, "withdrawn by the person who made it")
        assert status == 200 and (answer["action"], answer["status"]) == ("proposal_withdraw", WITHDRAWN), (persona, status, answer)
        assert _proposal(live, proposal_id)["status"] == WITHDRAWN
    live["report"]["checks"]["refused_to_propose"] = refused
    live["report"]["checks"]["proposed"] = proposers
    if not [persona for persona, status in refused.items() if status == 404]:
        if EXPECT_OTHER_TENANT:
            pytest.fail(f"every one of the run's people whose role may propose holds the tenant {TENANT}: {standing}")
        pytest.skip(f"every one of the run's people whose role may propose holds the tenant {TENANT}: the 404 of another tenant was not shown")


def test_the_proposer_cannot_decide_their_own_proposal_and_a_second_person_approves_it(live):
    proposer = _proposer(live)
    second = _second(live, proposer)
    proposal_id = _made(live, proposer, f"proposed by {proposer}, to be approved by a second person")
    # The proposer is told so before trying, and is refused both decisions, however often.
    assert _proposal(live, proposal_id, proposer)["proposed_by_me"] is True
    for action in ("approve", "reject", "approve"):
        status, answer = _settle(live, action, proposer, proposal_id)
        assert status == 403 and "PRO-03-N" in json.dumps(answer), (action, status, answer)
    waiting = _proposal(live, proposal_id, second)
    assert waiting["status"] == WAITING and waiting["descriptor"] is None and waiting["proposed_by_me"] is False, waiting
    # A second person approves, and is handed the change descriptor with what it does and does not do.
    status, answer = _settle(live, "approve", second, proposal_id, f"approved by {second}")
    assert status == 200, (second, status, answer)
    assert (answer["action"], answer["status"], answer["proposal_id"], answer["audit_complete"]) == ("proposal_approve", APPROVED, proposal_id, True), answer
    assert answer["descriptor"] and EFFECT in answer["note"] and "pipeline" in answer["note"], answer
    live["approved"] = {"proposal_id": proposal_id, "proposer": proposer, "second": second, "descriptor": answer["descriptor"]}
    approved = _proposal(live, proposal_id)
    assert approved["status"] == APPROVED and _by({"actor_label": approved["decided_by_label"]}, second), approved
    # The proposal's history: the refusals of the proposer once for each decision, however often they were asked for,
    # and the proposal and its approval once each, with the person who took them.
    events = approved["events"]
    denied = sorted(event["action"] for event in events if event["outcome"] == "denied" and _by(event, proposer))
    assert denied == ["proposal_approve", "proposal_reject"], f"three refusals of the proposer left the entries {denied}"
    done = [event for event in events if event["outcome"] == "allowed" and event["phase"] == "result"]
    taken = sorted((event["action"], who) for event in done for who in (proposer, second) if _by(event, who))
    assert taken == sorted([("proposal_create", proposer), ("proposal_approve", second)]), taken
    live["report"]["checks"]["approval"] = {"proposal_id": proposal_id, "proposed_by": proposer, "approved_by": second}


def test_the_descriptor_every_reader_is_given_is_the_proposal_that_was_approved(live):
    approved = live.get("approved")
    if not approved:
        pytest.skip("no proposal was approved in this run")
    descriptor, proposal_id = approved["descriptor"], approved["proposal_id"]
    proposal = _proposal(live, proposal_id)
    # What the page offers for download is what the approval handed over: the same document for every reader.
    for persona in _who(live, "reads"):
        assert _proposal(live, proposal_id, persona)["descriptor"] == descriptor, persona
    # It is the proposal: this Workstream, this kind, this change, and nothing else is changed by it.
    named = (descriptor["proposal_id"], descriptor["kind"], descriptor["tenant_id"], descriptor["agent_id"])
    assert named == (proposal_id, KIND, TENANT, WORKSTREAM), descriptor
    assert descriptor["change"] == proposal["change"] == {"add": [_tool(live)], "remove": []}, (descriptor["change"], proposal["change"])
    applies = descriptor["applies_to"]
    assert (applies["add"], applies["remove"]) == ([_tool(live)], []) and applies["context_key"], applies
    # It says what it is: a file that changes nothing until it is merged and the pipeline has run, and where the
    # pipeline takes the value from today.
    assert EFFECT in descriptor["effect"] and "pipeline" in descriptor["effect"], descriptor["effect"]
    assert descriptor["where_the_pipeline_takes_the_value"] and applies["context_key"] in " ".join(descriptor["where_the_pipeline_takes_the_value"]), descriptor
    # Where it goes in a repository: a relative path that names the Workstream and the proposal.
    serial = proposal_id.rsplit(".", 1)[-1]
    assert descriptor["path"] == f"changes/{TENANT}/{WORKSTREAM}/{serial}.json", descriptor["path"]
    # Who agreed, by role and by the portal's request ids, with the two people's own reasons, and no person by name.
    roles = {persona: _me(live, persona)["portal_role"] for persona in (approved["proposer"], approved["second"])}
    assert (descriptor["proposed"]["by_role"], descriptor["approved"]["by_role"]) == (roles[approved["proposer"]], roles[approved["second"]]), descriptor
    assert descriptor["proposed"]["reason"] == proposal["reason"] and descriptor["approved"]["reason"] == proposal["decision_reason"], descriptor
    requests = {(event["action"], event["request_id"]) for event in proposal["events"] if event["outcome"] == "allowed" and event["phase"] == "result"}
    assert {("proposal_create", descriptor["proposed"]["request_id"]), ("proposal_approve", descriptor["approved"]["request_id"])} <= requests, requests
    text = json.dumps(descriptor, sort_keys=True)
    assert "@" not in text and "sub" not in descriptor["proposed"] and "sub" not in descriptor["approved"], descriptor
    # Its hash is that of the document without the hash, so that whoever merges it can tell that it is the one that was approved.
    document = json.dumps({key: value for key, value in descriptor.items() if key != "sha256"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert descriptor["sha256"] == hashlib.sha256(document.encode()).hexdigest(), "the hash is not that of the descriptor"
    live["report"]["checks"]["descriptor"] = {"path": descriptor["path"], "sha256": descriptor["sha256"], "fields": sorted(descriptor)}


def test_a_proposal_that_was_approved_is_not_decided_or_withdrawn_again(live):
    approved = live.get("approved")
    if not approved:
        pytest.skip("no proposal was approved in this run")
    proposal_id = approved["proposal_id"]
    for persona in _who(live, "decides", besides=(approved["proposer"],)):
        for action in ("approve", "reject"):
            status, answer = _settle(live, action, persona, proposal_id, "a second decision")
            assert status == 409, (persona, action, status, answer)
    status, answer = _settle(live, "withdraw", approved["proposer"], proposal_id, "a withdrawal after the decision")
    assert status == 409, (status, answer)
    after = _proposal(live, proposal_id)
    assert after["status"] == APPROVED and after["descriptor"] == approved["descriptor"], "a later request changed what was approved"


def test_a_rejection_settles_a_proposal_and_yields_no_descriptor(live):
    proposer = _proposer(live)
    second = _who(live, "decides", besides=(proposer,))[-1]
    proposal_id = _made(live, proposer, f"proposed by {proposer}, to be rejected")
    status, answer = _settle(live, "reject", second, proposal_id, f"rejected by {second}")
    assert status == 200, (status, answer)
    assert (answer["action"], answer["status"], answer["descriptor"], answer["note"]) == ("proposal_reject", REJECTED, None, None), answer
    rejected = _proposal(live, proposal_id)
    assert rejected["status"] == REJECTED and rejected["descriptor"] is None, rejected
    assert MARKER in rejected["decision_reason"] and _by({"actor_label": rejected["decided_by_label"]}, second), rejected
    # Settled: neither an approval nor a withdrawal follows a rejection.
    assert _settle(live, "approve", second, proposal_id, "an approval after the rejection")[0] == 409
    assert _settle(live, "withdraw", proposer, proposal_id, "a withdrawal after the rejection")[0] == 409
    assert _proposal(live, proposal_id)["status"] == REJECTED
    live["report"]["checks"]["rejection"] = {"proposal_id": proposal_id, "proposed_by": proposer, "rejected_by": second}


def test_a_proposal_is_read_and_settled_only_by_those_who_hold_its_tenant(live):
    people = live["people"]
    standing = _standing(live)
    proposer = _proposer(live)
    proposal_id = _made(live, proposer, f"proposed by {proposer}, to be looked at by the others")
    live["waits"] = {"proposal_id": proposal_id, "proposer": proposer}
    # A proposal that was never made, and something that is no id of a proposal: one answer for both.
    unknown = _read(live, NEVER_MADE)
    assert unknown == (404, NO_PROPOSAL) and _read(live, f"no-such-proposal-{RUN}") == unknown, unknown
    assert _get(f"/proposals/{proposal_id}")[0] == 401
    assert _read(live, proposal_id, "nogroup")[0] == support.refusal_without_a_role(API, people["platform"])
    shown, hidden = [], []
    for persona, part in standing.items():
        answer = _read(live, proposal_id, persona)
        status, listed = _get(f"/proposals?tenant_id={TENANT}&agent_id={WORKSTREAM}", people[persona])
        assert status == 200, (persona, status, listed)
        in_list = proposal_id in [item["proposal_id"] for item in listed]
        if part["reads"]:
            assert answer[0] == 200 and in_list and answer[1]["proposed_by_me"] is (persona == proposer), (persona, answer[0], in_list)
            shown.append(persona)
        else:
            # Answered as for a proposal that does not exist, and listed nowhere.
            assert answer == unknown and not in_list and not listed, (persona, answer, listed)
            hidden.append(persona)
    # A decision and a withdrawal: the role is asked first, then the tenant, and the proposal only then.
    second = _second(live, proposer)
    assert _settle(live, "approve", second, NEVER_MADE) == (404, NO_PROPOSAL)
    assert _settle(live, "withdraw", proposer, NEVER_MADE) == (404, NO_PROPOSAL)
    assert _settle(live, "approve", None, proposal_id)[0] == 401
    strangers = [persona for persona, part in standing.items() if not part["holds"]]
    for persona in strangers:
        for action in ("approve", "reject", "withdraw"):
            status, answer = _settle(live, action, persona, proposal_id)
            if standing[persona]["role"] in (ANY_PROPOSE if action == "withdraw" else DECIDE):
                # The role may, and the person does not hold the tenant: answered as for a proposal that does not exist.
                assert (status, answer) == (404, NO_PROPOSAL), (persona, action, status, answer)
            else:
                assert status == 403 and "PRO-01-N" in json.dumps(answer), (persona, action, status, answer)
    after = _proposal(live, proposal_id)
    assert after["status"] == WAITING, "a refused request settled the proposal"
    # None of those who have no part in the Workstream's proposals is in the proposal's history.
    written = [event for event in after["events"] if any(_by(event, persona) for persona in strangers)]
    assert not written, f"people who do not hold the tenant wrote {len(written)} entries into the proposal's history"
    live["report"]["checks"]["read_by"] = {"shown": shown, "hidden": hidden, "do_not_hold_the_tenant": strangers}
    if not hidden or not [persona for persona in strangers if standing[persona]["role"] in DECIDE]:
        missing = "nobody who does not read" if not hidden else "no person whose role may decide and who does not hold"
        if EXPECT_OTHER_TENANT:
            pytest.fail(f"among the run's people there is {missing} the tenant {TENANT}: {standing}")
        pytest.skip(f"among the run's people there is {missing} the tenant {TENANT}: that 404 was not shown")


def test_only_its_proposer_withdraws_a_proposal(live):
    waits = live.get("waits")
    if not waits:
        pytest.skip("no proposal of this run waits for a decision")
    proposal_id, proposer = waits["proposal_id"], waits["proposer"]
    standing = _standing(live)
    for persona in _who(live, "holds", besides=(proposer,)):
        status, answer = _settle(live, "withdraw", persona, proposal_id, "a withdrawal by somebody else")
        # Somebody whose role may propose such a change is told that it is not theirs to take back; anyone else, that the role may not.
        rule = "PRO-07-N" if standing[persona]["role"] in PROPOSE else "PRO-01-N"
        assert status == 403 and rule in json.dumps(answer), (persona, status, answer)
    assert _settle(live, "withdraw", None, proposal_id)[0] == 401
    assert _proposal(live, proposal_id)["status"] == WAITING, "a refused withdrawal settled the proposal"
    status, answer = _settle(live, "withdraw", proposer, proposal_id, "withdrawn by the person who made it")
    assert status == 200 and (answer["action"], answer["status"], answer["descriptor"]) == ("proposal_withdraw", WITHDRAWN, None), (status, answer)
    withdrawn = _proposal(live, proposal_id)
    assert withdrawn["status"] == WITHDRAWN and withdrawn["descriptor"] is None and MARKER in withdrawn["withdrawal_reason"], withdrawn
    # Settled: nobody decides a proposal that was taken back, and it is not taken back twice.
    assert _settle(live, "approve", _second(live, proposer), proposal_id, "an approval after the withdrawal")[0] == 409
    assert _settle(live, "withdraw", proposer, proposal_id, "a second withdrawal")[0] == 409


def test_no_proposal_of_this_run_is_left_waiting(live):
    status, listed = _get(f"/proposals?tenant_id={TENANT}&agent_id={WORKSTREAM}", live["people"]["platform_b"])
    assert status == 200, (status, listed)
    mine = [item for item in listed if MARKER in item["reason"]]
    assert mine, "the list holds none of the proposals this run made"
    assert all(item["events"] is None for item in mine), "the list carries the history of each proposal"
    counted = {word: sum(1 for item in mine if item["status"] == word) for word in (WAITING, APPROVED, REJECTED, WITHDRAWN)}
    assert counted[WAITING] == 0, f"proposals of this run still wait for a decision: {counted}"
    assert sum(counted.values()) == len(mine), f"a proposal of this run has a status that is none of the four: {counted}"
    # The filters narrow the list and never widen it: the Workstream's proposals and no other, and with the
    # filter by status exactly those of that status.
    assert {(item["tenant_id"], item["agent_id"]) for item in listed} == {(TENANT, WORKSTREAM)}, "the list holds proposals of another Workstream"
    status, waiting = _get(f"/proposals?tenant_id={TENANT}&agent_id={WORKSTREAM}&status={WAITING}", live["people"]["platform_b"])
    ids = [item["proposal_id"] for item in waiting] if status == 200 else None
    assert ids == [item["proposal_id"] for item in listed if item["status"] == WAITING], (status, ids)
    live["report"]["checks"]["proposals_of_the_run"] = counted
