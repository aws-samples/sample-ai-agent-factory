# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Live checks of release approval in the Agent Factory Portal, against a fixture pipeline.

A Workload pipeline stops before production at a manual approval. With
release approval switched on, the portal shows that approval beside the
evidence of the release, and a person who may decide it approves or rejects
it there, with a reason. A function of the portal with a role of its own
then gives the pipeline the answer. This module proves on a deployed portal
that the approval which waits is the one that is shown, that only a person
who may decide it can, that the pipeline is told what was decided with the
portal's own summary and by the portal's own role, and that a rejection is
a decision like an approval.

IT NEVER TOUCHES A PIPELINE THAT RELEASES ANYTHING. The pipeline it is
pointed at must be a fixture: it carries the tag
`purpose=portal-release-validation`, holds no action but a source and
manual approvals, and so releases nothing when it is approved. The module
refuses any other pipeline before it starts, decides or stops anything.
Such a fixture is a pipeline of type V2 with an Amazon S3 source and one
stage named `Prod` that holds one manual approval action named
`ProdApproval` (the names of the Workload pipeline's production approval,
which are the only ones the portal's release function may answer). The
cell of the agent that is named must name the fixture as its pipeline.

Every refusal has its positive twin in the same run:

  no token                               -> 401            a person who may decide -> 200
  a user in no persona group             -> refused        (403 by the API, or 401 by the gateway
                                                            behind the distribution)
  a developer, a read-only person        -> 403, and the   a person whose role may decide and who
                                            approval          holds the pipeline's tenant -> 200,
                                            still waits       and the approval is decided
  a person whose role may decide and
    who does not hold the pipeline's
    tenant                               -> 404, as for a cell that is not configured
  a cell that is not configured          -> 404
  the execution the caller reviewed is
    not the one that waits               -> 409            the one that waits -> 200
  an approval of a pipeline that has no
    evaluation gate, not attested        -> 403            the same, attested -> 200
  the same refusal asked for again       -> on record      the first time -> on record
                                            once
  the proposer of a change that was
    approved for this Workstream         -> 403 for an     a second person -> 200; the proposer
                                            approval          rejects the next release -> 200
                                                              (where the deployment takes change
                                                              proposals; skipped, and said, elsewhere)
  a decision that was taken, taken again -> 409            the first -> 200
  an approval                            -> the action     a rejection -> the action Failed,
                                            Succeeded,        the execution Failed, and the same
                                            the execution     summary and the same role on record
                                            Succeeded

and no answer of the portal, to anybody, ever holds the approval token of
the pipeline, nor does a log line of its two functions, where a line that is
known to be there is found by the same search.

What the release approval function's role may do is asked of IAM itself
(SimulatePrincipalPolicy, which evaluates the role's policies and calls
nothing): it may answer this approval and read the pipeline's state, and it
may not answer an approval of another name or of another pipeline, nor
start, stop, retry, change or delete a pipeline.

WHAT IT CHANGES, AND WHAT PUTS IT BACK. It starts executions of the fixture
pipeline with the Platform credentials (one for the rejection, and one for
the approval when none waits already) and has them decided through the
portal. Where the deployment takes change proposals, it also has one of its
people propose a tool subscription for the Workstream and a second one
approve it, so that the proposer can be shown to be refused: that changes
nothing that is deployed. Each start, and that the run proposes, is written
to a state file before it is done (portal-live-recover-release-<run>.json
in the report directory). When the run ends, whatever ends it, the
executions it started that still wait are stopped (abandoned), a proposal
of the run that still waits is withdrawn, and its users are deleted. After
`kill -9`:

    python3 tests/integration/portal_live_recover.py <state file> --execute

An approval that already waits when the run starts (the pipeline service
starts an execution when a pipeline is made) is the first one the run has
decided. It was not started by the run, so a run that is cut short leaves
it waiting, as it found it.

What stays: the decisions, and the refusals of the run's people who may
decide, are in the portal's audit trail under the agent's Workstream, which
is never shortened. Each carries the run's marker in its reason or in the
name of who asked. So does the one proposal the run had approved: for 30
days the release evidence of the Workstream lists it as an approved change.
Its proposer was a user of this run, which no longer exists, so it stops
nobody from approving a release.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_RELEASE=1                    opt in to this module
  PORTAL_RELEASE_AGENT_ID             the agent (its id in GET /agents) whose cell names the
                                      fixture as its pipeline
  PORTAL_RELEASE_PIPELINE             the fixture pipeline's name
  PORTAL_RELEASE_ACTION               optional: the fixture's approval action, ProdApproval (the
                                      default) or ProdGatewayApproval. Its stage is always Prod
  PORTAL_RELEASE_EXPECT_OTHER_TENANT=1
                                      optional: one of the run's people whose role may decide
                                      must not hold the pipeline's tenant (the 404 check is
                                      skipped otherwise when every one of them holds it)
  PORTAL_RELEASE_TOOL_ID              optional, with change proposals: the tool the run's proposal
                                      asks a subscription for, an APPROVED record of the Platform
                                      Registry (default: the first approved tool of
                                      GET /catalog/tools)
  PORTAL_RELEASE_EXPECT_PROPOSER=1    optional: the deployment takes change proposals, so the
                                      check of the proposer must not be skipped
  PORTAL_STACK_NAME                   optional (default AgenticAI-AgentFactoryPortal-<environment>)
  PORTAL_LIVE_REPORT_DIR              optional: where the run's figures and its state file
                                      are written (default: the temporary directory)

The Platform credentials need, beyond those of the other modules:
codepipeline:GetPipeline, ListTagsForResource, GetPipelineState,
GetPipelineExecution, ListPipelineExecutions, StartPipelineExecution and
StopPipelineExecution on the fixture pipeline; cloudformation:ListStackResources
on the portal stack and lambda:GetFunctionConfiguration on its release
approval function; iam:SimulatePrincipalPolicy on that function's role; and
logs:FilterLogEvents on the log groups of the read function and of the
release approval function. Without one of the last two, the check that
needs it is skipped and says so.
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
if not API or os.environ.get("PORTAL_RELEASE") != "1":
    pytest.skip("PORTAL_API_BASE_URL and PORTAL_RELEASE=1 are not set", allow_module_level=True)

_SPEC = importlib.util.spec_from_file_location("portal_live_support", Path(__file__).with_name("portal_live_support.py"))
support = importlib.util.module_from_spec(_SPEC)
sys.modules["portal_live_support"] = support
_SPEC.loader.exec_module(support)

REGION = support.required("PORTAL_REGION")
POOL = support.required("PORTAL_USER_POOL_ID")
CLIENT = support.required("PORTAL_CLIENT_ID")
AGENT_ID = support.required("PORTAL_RELEASE_AGENT_ID")
PIPELINE = support.required("PORTAL_RELEASE_PIPELINE")
# The production approval of a Workload pipeline, by the names the blueprint gives it. The portal's
# release approval function answers an approval of these names and no other.
STAGE = support.RELEASE_APPROVAL_STAGE
ACTION = os.environ.get("PORTAL_RELEASE_ACTION") or support.RELEASE_APPROVAL_ACTIONS[0]
if ACTION not in support.RELEASE_APPROVAL_ACTIONS:
    raise RuntimeError(f"live mode: PORTAL_RELEASE_ACTION is one of {', '.join(support.RELEASE_APPROVAL_ACTIONS)}: the portal answers no other approval")
EXPECT_OTHER_TENANT = support.opted_in("PORTAL_RELEASE_EXPECT_OTHER_TENANT")
TOOL_ID = os.environ.get("PORTAL_RELEASE_TOOL_ID", "")
EXPECT_PROPOSER = support.opted_in("PORTAL_RELEASE_EXPECT_PROPOSER")
ENVIRONMENT = os.environ.get("PORTAL_ENVIRONMENT", "nonprod")
STACK = os.environ.get("PORTAL_STACK_NAME") or f"AgenticAI-AgentFactoryPortal-{ENVIRONMENT}"

RUN = uuid.uuid4().hex[:10]
MARKER = f"portal-live-{RUN}"
GROUPS = {
    "approver": "human-approvers",
    "security": "security-and-risk",
    "platform": "platform-engineering",
    "platform_b": "platform-engineering",
    "developer": "product-teams",
    "readonly": "portal-readonly",
    "nogroup": None,
}
# The people whose role may decide a release, in the order one of them is picked to decide.
MAY_DECIDE = ("approver", "security", "platform_b", "platform")
NO_ROLE_FOR_IT = ("developer", "readonly")
STATES = ("not_active", "no_pipeline", "not_readable", "none", "not_decidable", "waiting")
# The states that waiting does not change: the deployment, or the agent's cell, is not set up for it.
NOT_SET_UP = ("not_active", "no_pipeline")
# The whole answer for a cell that is not configured, and for one of a tenant the caller does not hold.
NOT_FOUND = {"detail": "Agent not found"}
# How long an execution may take from its start to its approval, and from a decision to its end.
APPROVAL_WAITS_WITHIN_SECONDS = 300
ENDS_WITHIN_SECONDS = 120
# The portal keeps what it read of a pipeline for half a minute: what it shows follows the pipeline within this.
SHOWN_WITHIN_SECONDS = 90
POLL_SECONDS = 5
# A decision that the API's request budget did not let through is sent again, this often in all and after this pause.
TRIES_WHEN_LIMITED = 3
LIMITED_PAUSE_SECONDS = 2
# How long a log line may take from the function to where it can be searched.
LOGGED_WITHIN_SECONDS = 120
NOT_ALLOWED_TO_ASK = ("AccessDenied", "AccessDeniedException", "UnauthorizedOperation")
PROPOSALS_WINDOW_DAYS = 30

# Every answer of the portal in this run, as it came: at the end none of them may hold an approval token.
_ANSWERS: list[bytes] = []


def _send(method: str, path: str, token=None, body: dict | None = None):
    """One request through the helper every live module uses: (status, body). What was answered is kept for the token check.

    A read is tried again when it could not be served. A decision is sent
    once, with one exception: "too many requests" says that it was not
    taken, so it is sent again after a pause (each decision route has a
    request budget of its own).
    """
    for attempt in range(1, TRIES_WHEN_LIMITED + 1):
        status, _, raw = support.api_request(API, method, path, token, body, tries=3 if method == "GET" else 1)
        _ANSWERS.append(raw)
        if status != 429 or method == "GET" or attempt == TRIES_WHEN_LIMITED:
            break
        time.sleep(LIMITED_PAUSE_SECONDS * attempt)
    return status, support.decoded(raw)


def _get(path: str, token=None):
    return _send("GET", path, token)


def _post(path: str, token=None, body: dict | None = None):
    return _send("POST", path, token, body)


@pytest.fixture(scope="module")
def live(request, platform_session):
    """The fixture pipeline, seven signed-in people, and what the run started, on record before it is started."""

    def say(text: str) -> None:
        support.announce(request.config, text)

    support.refuse_leftovers(API)
    pipelines = platform_session.client("codepipeline", region_name=REGION)
    # Refused here, before a user is created or anything is started, when the pipeline is not a fixture.
    declaration = support.require_fixture_pipeline(pipelines, PIPELINE)
    approvals = [
        (stage["name"], action["name"])
        for stage in declaration["stages"]
        for action in stage["actions"]
        if action["actionTypeId"]["category"] == "Approval"
    ]
    if (STAGE, ACTION) not in approvals:
        raise RuntimeError(f"the fixture pipeline {PIPELINE} has no manual approval {STAGE}/{ACTION}; it has {approvals}")
    journal = support.Journal(
        "release",
        MARKER,
        {
            "api": API,
            "region": REGION,
            "pool": POOL,
            "pipeline": PIPELINE,
            "agent_id": AGENT_ID,
            "platform_account": platform_session.client("sts").get_caller_identity()["Account"],
            "credentials": {"platform": support.credential_source("PLATFORM")},
        },
    )
    say(journal.notice())
    personas = support.LocalPersonas(platform_session.client("cognito-idp", region_name=REGION), POOL, CLIENT, MARKER, journal)
    state = {
        "say": say,
        "pipelines": pipelines,
        "session": platform_session,
        "journal": journal,
        "started": [],  # the executions this run started
        "since": None,  # from when on an execution is this run's
        "tokens": set(),  # every approval token the pipeline's state held during the run; never printed
        "started_at": time.time(),
        "logged": [],  # request ids of refusals the release approval function says it logs
        "report": {"run": MARKER, "pipeline": PIPELINE, "approval": f"{STAGE}/{ACTION}", "checks": {}},
    }
    with support.cleanup_on_termination():
        try:
            for persona, group in GROUPS.items():
                personas.add(persona, group)
            state["people"] = {persona: personas.token(persona) for persona in GROUPS}
            yield state
        finally:
            support.in_turn(
                lambda: _stop_what_was_started(state),
                lambda: _withdraw_what_waits(state),
                lambda: support.insist(
                    personas.remove,
                    "deleting this run's users",
                    say,
                    f"Delete them by hand: the users of the pool {POOL} whose names begin with {MARKER}-.",
                ),
                lambda: support.write_report("release", state["report"]),
                lambda: journal.close(say),
            )


def _stop_what_was_started(live) -> None:
    """Stop the executions this run started that are still on their way. Insists, and says how to do it by hand."""
    journal = live["journal"]
    if not journal.is_pending("executions"):
        return
    by_hand = (
        f"By hand: aws codepipeline list-pipeline-executions --pipeline-name {PIPELINE} --region {REGION}, and for each that is "
        f"InProgress: aws codepipeline stop-pipeline-execution --pipeline-name {PIPELINE} --pipeline-execution-id <id> --abandon --region {REGION}"
    )
    stopped = support.insist(
        lambda: support.stop_executions(
            live["pipelines"], PIPELINE, live["started"], live["since"], f"Stopped by the live validation run {MARKER}, which started it."
        ),
        "stopping the executions this run started",
        live["say"],
        by_hand,
    )
    live["report"]["stopped_at_the_end"] = stopped
    journal.done("executions")


def _withdraw_what_waits(live) -> None:
    """Withdraw the run's proposal when it still waits for a decision, as its proposer. Insists, and says how to do it by hand."""
    journal = live["journal"]
    made = journal.entry("proposals")
    if made is None:
        return
    where = (made["tenant_id"], made["agent_id"])
    by_hand = (
        f"By hand: sign in to the portal as a person who may decide changes of the Workstream {'/'.join(where)}, and reject every "
        f"proposal that waits and whose reason names {MARKER}."
    )

    def withdraw() -> list[str]:
        withdrawn = support.settle_proposals(API, live["people"][live["proposed_by"]], *where, MARKER, "withdraw")
        left = support.waiting_proposals(API, live["people"]["security"], *where, MARKER)
        if left:
            raise RuntimeError(f"{len(left)} proposals of this run still wait for a decision")
        return withdrawn

    live["report"]["withdrawn_at_the_end"] = support.insist(withdraw, "withdrawing the proposal of this run that still waits", live["say"], by_hand)
    journal.done("proposals")


# --- the pipeline, as the operator's credentials see it ------------------------------------------


def _waiting(live, execution_id: str | None = None) -> dict | None:
    """The approval as the pipeline service gives it when it waits. Its token is kept for the last check and never shown."""
    found = support.waiting_approval(live["pipelines"], PIPELINE, STAGE, ACTION, execution_id)
    if found is not None:
        live["tokens"].add(found["token"])
    return found


def _start(live) -> str:
    """Start one execution of the fixture, on record before it is started. Its id, once its approval waits."""
    journal = live["journal"]
    if live["since"] is None:
        # From when on an execution is this run's: a little before now (the pipeline service's clock and this
        # machine's need not agree to the second), and after everything that had started before the run's first start.
        before = support.newest_start(live["pipelines"], PIPELINE)
        live["since"] = max(time.time() - 120, (before or 0) + 0.001)
    journal.intend("executions", "pipeline_execution", pipeline=PIPELINE, execution_ids=list(live["started"]), since=live["since"])
    execution_id = support.start_execution(live["pipelines"], PIPELINE, f"{MARKER}-{len(live['started']) + 1}")
    live["started"].append(execution_id)
    journal.note("executions", execution_ids=list(live["started"]))
    live["say"](f"execution {execution_id} of the fixture pipeline started; waiting for its approval")
    waits = support.wait_until(lambda: _waiting(live, execution_id), timeout=APPROVAL_WAITS_WITHIN_SECONDS, every=POLL_SECONDS)
    assert waits, f"execution {execution_id} was started and its approval does not wait after {APPROVAL_WAITS_WITHIN_SECONDS} seconds"
    return execution_id


def _pending(live) -> dict:
    """The approval that waits, as the pipeline service gives it. Starts an execution when none waits."""
    found = _waiting(live)
    if found is None:
        found = _waiting(live, _start(live))
        assert found is not None
    return found


def _decided(live, execution_id: str, status: str) -> dict:
    """The approval action once the pipeline service says it has the given status for this execution.

    Asked every second: how soon the pipeline shows a decision is one of the figures the run reports.
    """

    def look() -> dict | None:
        found = support.approval_of(live["pipelines"], PIPELINE, STAGE, ACTION)
        return found if found and found["execution_id"] == execution_id and found["status"] == status else None

    found = support.wait_until(look, timeout=ENDS_WITHIN_SECONDS, every=min(POLL_SECONDS, 1))
    if not found:
        seen = support.approval_of(live["pipelines"], PIPELINE, STAGE, ACTION) or {}
        pytest.fail(f"the pipeline's approval of execution {execution_id} did not become {status}: it is {seen.get('status')} for {seen.get('execution_id')}")
    return found


def _ended(live, execution_id: str) -> str:
    """The status an execution ends with, once it is no longer on its way."""

    def look() -> str | None:
        status = support.execution_status(live["pipelines"], PIPELINE, execution_id)
        return None if status in support.EXECUTION_RUNNING else status

    status = support.wait_until(look, timeout=ENDS_WITHIN_SECONDS, every=POLL_SECONDS)
    assert status, f"execution {execution_id} is still on its way {ENDS_WITHIN_SECONDS} seconds after its approval was decided"
    return status


def _portal_stack(live) -> list[dict]:
    """The resources of the portal's stack, read once."""
    if "stack" not in live:
        live["stack"] = support.stack_resources(live["session"].client("cloudformation", region_name=REGION), STACK)
    return live["stack"]


def _release_role_arn(live) -> str:
    """The role the portal's release approval function runs as, read from the function itself."""
    if "release_role_arn" not in live:
        function = support.pick(_portal_stack(live), "AWS::Lambda::Function", "ReleaseApprover")
        live["release_role_arn"] = live["session"].client("lambda", region_name=REGION).get_function_configuration(FunctionName=function)["Role"]
    return live["release_role_arn"]


def _release_role(live) -> str:
    """The name of that role."""
    return _release_role_arn(live).rsplit("/", 1)[-1]


def _is_the_release_role(decided_by: str | None, role: str) -> bool:
    """Whether the principal the pipeline names as who decided is the given role, or a session of it.

    The pipeline service gives an ARN. Of an assumed role it is the ARN of
    the session (`...:assumed-role/<role>/<session>`); the role's name is
    looked for as a whole part of the path, so that no other form of the ARN
    and no role with a longer name passes for it.
    """
    return f"/{role}/" in f"{decided_by or ''}/"


# --- the portal, as the run's people see it ------------------------------------------------------


def _view(live, persona: str = "security") -> dict:
    """The release evidence of the agent as one of the run's people reads it."""
    status, body = _get(f"/agents/{AGENT_ID}/evals/runs", live["people"][persona])
    assert status == 200, (persona, status, body)
    assert body["release_approval"]["state"] in STATES, body["release_approval"]
    return body


def _shown(live, execution_id: str, persona: str = "security") -> dict:
    """The agent's release evidence once it shows the approval of `execution_id` as waiting."""

    def look() -> dict | None:
        body = _view(live, persona)
        pending = body["pending_approval"]
        if body["release_approval"]["state"] in NOT_SET_UP:
            return body
        return body if pending and pending["execution_id"] == execution_id else None

    body = support.wait_until(look, timeout=SHOWN_WITHIN_SECONDS, every=POLL_SECONDS)
    if not body or body["release_approval"]["state"] in NOT_SET_UP:
        approval = (body or _view(live, persona))["release_approval"]
        pytest.fail(
            f"the approval of execution {execution_id} waits in the pipeline and the portal does not show it "
            f"(waited up to {SHOWN_WITHIN_SECONDS} seconds): it says {approval['state']} ({approval['detail']})"
        )
    return body


def _standing(live) -> dict[str, str]:
    """What each of the run's people is to the release: `decides`, `another tenant` or `no role`.

    Taken from what the person's own profile says, and not from what the
    release read tells them. `no role`: the role may not decide a release.
    `decides`: it may, and the person's groups hold the tenant of the cell
    (the platform role holds every tenant). `another tenant`: it may, and
    they do not. The checks hold the release read and the release approval
    function to it.
    """
    if "standing" not in live:
        tenant = _shown(live, _pending(live)["execution_id"])["pending_approval"]["cell"]["tenant_id"]
        found = {}
        for persona in (*MAY_DECIDE, *NO_ROLE_FOR_IT):
            status, me = _get("/users/me", live["people"][persona])
            assert status == 200, (persona, status, me)
            held = me["registration_tenants"] or []
            if not me["can_approve_release"]:
                found[persona] = "no role"
            else:
                found[persona] = "decides" if "*" in held or tenant in held else "another tenant"
        live["standing"] = found
        live["report"]["checks"]["people"] = found
    return live["standing"]


def _deciders(live) -> list[str]:
    found = [persona for persona in MAY_DECIDE if _standing(live)[persona] == "decides"]
    assert found, (
        "none of the run's people may decide a release of this agent's pipeline: is release approval switched on "
        f"(agenticai/portalReleaseApproval), and does a group hold the pipeline's tenant? {_standing(live)}"
    )
    return found


def _body(live, execution_id: str, reason: str, attested: bool | None = None) -> tuple[dict, dict]:
    """A decision on the approval of `execution_id`, as the page sends it: the cell it names and the request's body."""
    shown = _shown(live, execution_id)
    cell = shown["pending_approval"]["cell"]
    body = {
        "tenant_id": cell["tenant_id"],
        "environment": cell["environment"],
        "execution_id": execution_id,
        "reason": reason,
        "evidence_sha256": shown["release_evidence"]["evidence_sha256"],
    }
    if attested is not None:
        body["evidence_attested"] = attested
    return cell, body


def _decide(
    live, action: str, persona: str | None, reviewed: str, reason: str, attested: bool | None = None, agent_id: str | None = None, changes: dict | None = None
):
    """One decision request of one person on the approval of the execution `reviewed`: (status, answer).

    `agent_id` replaces the agent id of the path, and `changes` fields of the body, in what the page would send.
    """
    cell, body = _body(live, reviewed, reason, attested)
    token = live["people"][persona] if persona else None
    return _post(f"/agents/{agent_id or cell['agent_id']}/release/{action}", token, {**body, **(changes or {})})


def _decisions(live) -> list[dict]:
    """The release decisions of the agent's Workstream that were taken through the portal, as security is shown them."""
    return _view(live)["release_decisions"]


def _still_waits(live, waiting: dict) -> None:
    still = _waiting(live, waiting["execution_id"])
    assert still is not None and still["token"] == waiting["token"], "a refused request decided or replaced the approval"


def test_a_pending_approval_is_shown_with_its_evidence_and_without_its_token(live):
    people = live["people"]
    waiting = _pending(live)
    path = f"/agents/{AGENT_ID}/evals/runs"
    assert _get(path)[0] == 401
    assert _get(path, "a.b.c")[0] == 401
    # Refused by the API (403) where it is reached directly, and by the gateway (401) behind the
    # distribution: a person the profile read refuses is never handed a caller key.
    assert _get(path, people["nogroup"])[0] == support.refusal_without_a_role(API, people["security"])
    unknown = _get(f"/agents/no-such-agent-{RUN}/evals/runs", people["security"])
    assert unknown[0] == 404, unknown
    body = _shown(live, waiting["execution_id"])
    approval, pending, evidence = body["release_approval"], body["pending_approval"], body["release_evidence"]
    # The approval that waits in the pipeline is the one that is shown: the same execution, stage and action.
    assert approval["state"] == "waiting" and approval["detail"] is None, approval
    shown = (pending["execution_id"], pending["stage"], pending["action"], pending["pipeline_name"])
    assert shown == (waiting["execution_id"], STAGE, ACTION, PIPELINE), pending
    assert pending["waiting_since"] and set(pending["cell"]) == {"tenant_id", "agent_id", "environment"}, pending
    # What a person decides on stands beside it, and it is of this agent, this cell and this execution.
    assert evidence["agent_id"] == AGENT_ID and evidence["cell"] == pending["cell"], evidence
    for key in ("pipeline_name", "execution_id", "stage", "action", "waiting_since"):
        assert evidence[key] == pending[key], (key, evidence[key], pending[key])
    status, agent = _get(f"/agents/{AGENT_ID}", people["security"])
    assert status == 200, (status, agent)
    of_the_agent = (agent["name"], agent["risk"]["level"], agent["flags"]["contained"])
    assert (evidence["agent_name"], evidence["risk_level"], evidence["contained"]) == of_the_agent, evidence
    assert evidence["risk_reasons"] == [reason["code"] for reason in agent["risk"]["reasons"]], evidence["risk_reasons"]
    registration = evidence["registration"]
    assert (registration["registered"], registration["status"], registration["lifecycle_state"]) == (
        agent["registration"] == "registered",
        agent["registry_status"],
        agent["lifecycle_state"],
    ), registration
    assert evidence["proposals_window_days"] == PROPOSALS_WINDOW_DAYS and isinstance(evidence["proposals_read"], bool), evidence
    # What the evidence does not hold is named, so that nobody takes it for everything there is to look at.
    assert evidence["not_included"] and all(isinstance(line, str) and line for line in evidence["not_included"]), evidence["not_included"]
    # A fixture has no evaluation gate: the evidence says so, and an approval then needs the person's own word.
    assert evidence["evaluation_gate"]["in_pipeline"] is False and evidence["evaluation_gate"]["status"] is None, evidence["evaluation_gate"]
    assert approval["attestation_required"] is True, approval
    # Two people can tell whether they were shown the same evidence: the hash is of the document without the hash.
    document = json.dumps({key: value for key, value in evidence.items() if key != "evidence_sha256"}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    assert evidence["evidence_sha256"] == hashlib.sha256(document.encode()).hexdigest(), "the hash is not that of the evidence"
    for persona in _deciders(live):
        assert _shown(live, waiting["execution_id"], persona)["release_evidence"]["evidence_sha256"] == evidence["evidence_sha256"], persona
    # The revision the execution releases is the one the pipeline itself names for it.
    listed = live["pipelines"].list_pipeline_executions(pipelineName=PIPELINE, maxResults=20)["pipelineExecutionSummaries"]
    mine = [summary for summary in listed if summary["pipelineExecutionId"] == waiting["execution_id"]]
    revisions = [revision.get("revisionId") for summary in mine for revision in summary.get("sourceRevisions") or []]
    if evidence["source_revision"] is not None and revisions:
        assert evidence["source_revision"] == revisions[0], (evidence["source_revision"], revisions)
    live["report"]["checks"]["pending_approval"] = {"shown": pending, "evidence": {key: evidence[key] for key in evidence if key != "not_included"}}
    # The token is the pipeline's, and stays there.
    assert waiting["token"] not in json.dumps(body)


def test_each_person_is_told_what_they_may_do_about_the_approval_and_it_is_what_their_profile_says(live):
    waiting = _pending(live)
    standing = _standing(live)
    unknown = _get(f"/agents/no-such-agent-{RUN}/evals/runs", live["people"]["security"])
    assert unknown[0] == 404, unknown
    said = {}
    for persona, part in standing.items():
        token = live["people"][persona]
        reads = _get(f"/agents/{AGENT_ID}", token)[0]
        status, body = _get(f"/agents/{AGENT_ID}/evals/runs", token)
        # The release evidence of an agent is read by those who read the agent, and by nobody else.
        assert status == reads and status in (200, 404), (persona, reads, status)
        if status == 404:
            # Answered as for an agent that does not exist. Who does not read the agent holds none of its tenants.
            assert body == unknown[1] and part != "decides", (persona, part, body)
            said[persona] = "does not read the agent"
            continue
        approval = _shown(live, waiting["execution_id"], persona)["release_approval"]
        if part == "decides":
            # A rejection is open to everybody who may decide. An approval is too, unless a rule of an approval refuses the
            # person. (A pipeline that cells of several tenants name is decided only by somebody who holds them all.)
            assert approval["can_reject"] is True and approval["reject_refusal"] is None, (persona, approval)
            assert approval["can_approve"] is (approval["approve_refusal"] is None), (persona, approval)
            assert approval["can_approve"] or "REL-03-N" in approval["approve_refusal"], (persona, approval)
        else:
            # The role may not decide, or the person does not hold the pipeline's tenant: both are refused by the first rule.
            assert (approval["can_approve"], approval["can_reject"]) == (False, False), (persona, part, approval)
            assert "REL-01-N" in approval["approve_refusal"] and "REL-01-N" in approval["reject_refusal"], (persona, approval)
        said[persona] = {"can_approve": approval["can_approve"], "can_reject": approval["can_reject"]}
    live["report"]["checks"]["told"] = said


def test_a_person_who_may_not_decide_a_release_is_refused_and_the_approval_still_waits(live):
    people = live["people"]
    waiting = _pending(live)
    standing, decider = _standing(live), _deciders(live)[0]
    others = [persona for persona, part in standing.items() if part == "another tenant"]
    reason = f"Live validation {MARKER}: an attempt that must be refused."
    # A cell that is not configured: the whole answer, which a cell of another tenant must equal.
    unknown = _decide(live, "approve", decider, waiting["execution_id"], reason, True, agent_id=f"no-such-agent-{RUN}")
    assert unknown == (404, NOT_FOUND), unknown
    refusals = {}
    for action in ("approve", "reject"):
        assert _decide(live, action, None, waiting["execution_id"], reason, True)[0] == 401, action
        status, answer = _decide(live, action, "nogroup", waiting["execution_id"], reason, True)
        assert status == support.refusal_without_a_role(API, people["security"]), (action, status, answer)
        for persona in NO_ROLE_FOR_IT:
            # Refused for the role, before anything is looked up: the answer is the same whatever cell is named.
            status, answer = _decide(live, action, persona, waiting["execution_id"], reason, True)
            assert status == 403 and "REL-01-N" in json.dumps(answer), (action, persona, status, answer)
            # Such a refusal is in the function's log under this id, and in no history.
            live["logged"].append(answer["request_id"])
            again = _decide(live, action, persona, waiting["execution_id"], reason, True, agent_id=f"no-such-agent-{RUN}")
            assert again[0] == 403 and again[1]["detail"] == answer["detail"], (action, persona, again)
            refusals[f"{action} {persona}"] = status
        for persona in others:
            # The role may decide, and the person does not hold the pipeline's tenant: answered as for a cell that is not configured.
            assert _decide(live, action, persona, waiting["execution_id"], reason, True) == unknown, (action, persona)
            refusals[f"{action} {persona} (another tenant)"] = 404
        # A request says which execution was reviewed, and why.
        for change in ({"reason": "too short"}, {"execution_id": "not-an-execution"}, {"evidence_sha256": "abc"}, {"note": "something more"}):
            status, answer = _decide(live, action, decider, waiting["execution_id"], reason, True, changes=change)
            assert status == 422, (action, change, status, answer)
    live["report"]["checks"]["refusals"] = refusals
    # Nothing was decided, and none of those who have no part in the release is in its history.
    _still_waits(live, waiting)
    strangers = [f"{MARKER}-{persona}@" for persona in (*NO_ROLE_FOR_IT, *others, "nogroup")]
    written = [event for event in _decisions(live) if any(name in (event.get("actor_label") or "") for name in strangers)]
    assert not written, f"people with no part in the release wrote {len(written)} entries into its history"
    if not others:
        if EXPECT_OTHER_TENANT:
            pytest.fail(f"every one of the run's people whose role may decide holds the pipeline's tenant: {standing}")
        pytest.skip("every one of the run's people whose role may decide holds the pipeline's tenant: the 404 of another tenant was not shown")


def test_an_approval_is_for_the_execution_that_was_reviewed_and_needs_the_evidence_attested(live):
    waiting = _pending(live)
    decider = _deciders(live)[0]
    reason = f"Live validation {MARKER}: an attempt that must be refused."
    # An execution that is not the one that waits: what the caller reviewed is not what would be decided.
    # Asked twice for each decision, with an execution id that is made up anew each time.
    for action in ("approve", "reject"):
        for _ in range(2):
            status, answer = _decide(live, action, decider, waiting["execution_id"], reason, True, changes={"execution_id": str(uuid.uuid4())})
            assert status == 409 and "REL-02-N" in json.dumps(answer), (action, status, answer)
    # The fixture has no evaluation gate. An approval then needs the person to state that the evidence was reviewed.
    for attested in (None, False, None):
        status, answer = _decide(live, "approve", decider, waiting["execution_id"], reason, attested)
        assert status == 403 and "REL-04-N" in json.dumps(answer), (attested, status, answer)
    _still_waits(live, waiting)
    # These refusals are of a person who has a part in the release, so they are in its history: once for the
    # person, the rule, the decision that was asked for and the execution that waits, however often they
    # are asked for and whatever execution the request names. A history is never shortened, so a person
    # must not be able to fill it.
    mine = [event for event in _decisions(live) if f"{MARKER}-{decider}@" in (event.get("actor_label") or "") and event["outcome"] == "denied"]
    by_rule = {rule: sorted(event["action"] for event in mine if rule in event["reason"]) for rule in ("REL-02-N", "REL-04-N")}
    assert by_rule["REL-04-N"] == ["release_approve"], f"three refusals of one approval left the entries {by_rule['REL-04-N']}"
    assert by_rule["REL-02-N"] == ["release_approve", "release_reject"], f"two refusals of each decision left the entries {by_rule['REL-02-N']}"
    assert all(event["execution_id"] == waiting["execution_id"] for event in mine), "a refusal is on record under an execution the request made up"
    live["report"]["checks"]["recorded_refusals"] = by_rule


def test_the_proposer_of_an_approved_change_cannot_approve_its_release(live):
    waiting = _pending(live)
    deciders = _deciders(live)
    profiles = {}
    for persona in deciders:
        status, profiles[persona] = _get("/users/me", live["people"][persona])
        assert status == 200, (persona, status, profiles[persona])
    # The rule is about a person who may propose a change and may decide a release: of the run's people, the platform role.
    both = [persona for persona in deciders if profiles[persona].get("can_propose") and profiles[persona]["portal_role"] == "platform"]
    if not both or len(deciders) < 2:
        why = "none of the run's people may both propose a change and decide this release, or only one may decide it"
        if EXPECT_PROPOSER:
            pytest.fail(f"{why}: are change proposals switched on (agenticai/portalChangeProposals)? {_standing(live)}")
        pytest.skip(f"this deployment does not take change proposals, or {why}: that a proposer is refused was not shown")
    proposer = both[-1]
    second = next(persona for persona in deciders if persona != proposer)
    cell = _shown(live, waiting["execution_id"])["pending_approval"]["cell"]
    tool = TOOL_ID
    if not tool:
        status, tools = _get("/catalog/tools", live["people"][proposer])
        assert status == 200, (status, tools)
        approved = [item["tool_id"] for item in tools if item["status"] == "APPROVED"]
        assert approved, "the catalog holds no approved tool to ask a subscription for: name one with PORTAL_RELEASE_TOOL_ID"
        tool = approved[0]
    # A change of the Workstream, proposed by one of the run's people and approved by another. On record before it is
    # made: a proposal that is left waiting is withdrawn when the run ends, and rejected by the recovery after `kill -9`.
    live["proposed_by"] = proposer
    live["journal"].intend("proposals", "proposals", tenant_id=cell["tenant_id"], agent_id=cell["agent_id"], pool=POOL, client=CLIENT, group=GROUPS[second])
    change = {"tenant_id": cell["tenant_id"], "agent_id": cell["agent_id"], "kind": "tool_subscription", "change": {"add": [tool], "remove": []}}
    why = f"Live validation {MARKER}: a change whose proposer must not approve the release."
    status, made = _post("/proposals", live["people"][proposer], {**change, "reason": why})
    assert status == 201, (status, made)
    proposal_id = made["proposal_id"]
    status, answer = _post(f"/proposals/{proposal_id}/approve", live["people"][second], {"reason": f"Live validation {MARKER}: approved by {second}."})
    assert status == 200 and answer["status"] == "approved", (status, answer)
    live["journal"].done("proposals")

    # The release evidence lists the change, for every reader, as soon as the portal reads the Workstream's proposals again.
    def listed() -> dict | None:
        evidence = _view(live)["release_evidence"] or {}
        return evidence if proposal_id in [item["proposal_id"] for item in evidence.get("approved_proposals", [])] else None

    evidence = support.wait_until(listed, timeout=SHOWN_WITHIN_SECONDS, every=POLL_SECONDS)
    assert evidence and evidence["proposals_read"] is True, "a change of the Workstream was approved and the release evidence does not list it"

    # The proposer is told that the approval is not theirs to give and that a rejection is, and the function holds to it.
    def told() -> dict | None:
        approval = _shown(live, waiting["execution_id"], proposer)["release_approval"]
        return approval if not approval["can_approve"] else None

    approval = support.wait_until(told, timeout=SHOWN_WITHIN_SECONDS, every=POLL_SECONDS)
    assert approval and "REL-03-N" in approval["approve_refusal"], "the proposer of an approved change is told that the approval is theirs to give"
    assert approval["can_reject"] is True and approval["reject_refusal"] is None, approval
    reason = f"Live validation {MARKER}: an attempt that must be refused."
    for _ in range(2):
        status, answer = _decide(live, "approve", proposer, waiting["execution_id"], reason, True)
        assert status == 403 and "REL-03-N" in json.dumps(answer), (status, answer)
    _still_waits(live, waiting)
    refused = [event for event in _decisions(live) if f"{MARKER}-{proposer}@" in (event.get("actor_label") or "") and "REL-03-N" in event["reason"]]
    assert len(refused) == 1 and refused[0]["outcome"] == "denied", f"two refusals of the proposer left {len(refused)} entries"
    # Twin: the person who approved the change proposed nothing, and is not stopped. The approval that follows is theirs or another's.
    assert _shown(live, waiting["execution_id"], second)["release_approval"]["can_approve"] is True, second
    live["proposer"] = proposer
    live["report"]["checks"]["proposer"] = {"proposal_id": proposal_id, "proposed_by": proposer, "approved_by": second, "refused": "REL-03-N"}


def test_an_approver_approves_and_the_pipelines_action_shows_the_portals_summary(live):
    waiting = _pending(live)
    deciders = _deciders(live)
    # Somebody an approval is open to: not the proposer of a change that was approved for the Workstream.
    told = {persona: _shown(live, waiting["execution_id"], persona)["release_approval"] for persona in deciders}
    open_to = [persona for persona in deciders if told[persona]["can_approve"]]
    assert open_to, f"an approval is open to none of those who may decide: {({persona: told[persona]['approve_refusal'] for persona in deciders})}"
    decider = open_to[0]
    status, me = _get("/users/me", live["people"][decider])
    assert status == 200, (status, me)
    reason = f"Live validation {MARKER}: approved by {decider}."
    cell, sent = _body(live, waiting["execution_id"], reason, True)
    status, answer = _decide(live, "approve", decider, waiting["execution_id"], reason, True)
    answered = time.monotonic()
    assert status == 200, (status, answer)
    # What the person who decided is shown by the very next read. The portal reads the pipeline again after a
    # decision; whether the pipeline service says "answered" that soon is a figure of the run, not a rule.
    right_after = (_view(live, decider)["pending_approval"] or {}).get("execution_id") == waiting["execution_id"]
    assert (answer["action"], answer["decision"], answer["outcome"], answer["audit_complete"]) == ("release_approve", "Approved", "allowed", True), answer
    assert (answer["pipeline_name"], answer["approval_action"], answer["execution_id"]) == (PIPELINE, f"{STAGE}/{ACTION}", waiting["execution_id"]), answer
    assert (answer["tenant_id"], answer["agent_id"], answer["environment"]) == (cell["tenant_id"], cell["agent_id"], cell["environment"]), answer
    assert answer["evidence_sha256"] == sent["evidence_sha256"] and answer["reason"] == reason, answer
    # The summary names the portal's request, the role and the reason, and no person.
    assert answer["summary"] == f"Agent Factory Portal request {answer['request_id']}; role {me['portal_role']}; {reason}", answer["summary"]
    live["approved"] = {"execution_id": waiting["execution_id"], "request_id": answer["request_id"], "by": decider, "cell": cell}
    # The pipeline was told: the action is approved, with that summary, by the portal's own role.
    decided = _decided(live, waiting["execution_id"], "Succeeded")
    pipeline_showed_it_within = round(time.monotonic() - answered, 1)
    assert decided["summary"] == answer["summary"], (decided["summary"], answer["summary"])
    role = _release_role(live)
    assert _is_the_release_role(decided["last_updated_by"], role), "the pipeline does not name the portal's release role as who decided"
    # Nothing follows the approval in a fixture: the execution ends, succeeded.
    assert _ended(live, waiting["execution_id"]) == "Succeeded"
    live["report"]["checks"]["approval"] = {
        "by": decider,
        "summary": answer["summary"],
        "decided_by_role": role,
        # As the pipeline service gives it. An account id in it is masked where the report is written.
        "last_updated_by": decided["last_updated_by"],
        "decided_at": answer["decided_at"],
        "pipeline_showed_it_within_seconds": pipeline_showed_it_within,
        "still_shown_as_waiting_by_the_read_right_after": right_after,
    }

    # The portal no longer shows it as waiting, and the decision is in the Workstream's history with the person who took it.
    def no_longer_shown() -> bool:
        return (_view(live)["pending_approval"] or {}).get("execution_id") != waiting["execution_id"]

    gone = support.wait_until(no_longer_shown, timeout=SHOWN_WITHIN_SECONDS, every=min(POLL_SECONDS, 1))
    assert gone, "the approval was decided and the portal still shows it as waiting"
    live["report"]["checks"]["approval"]["portal_showed_it_within_seconds"] = round(time.monotonic() - answered, 1)
    results = [event for event in _decisions(live) if event["request_id"] == answer["request_id"] and event["phase"] == "result"]
    assert len(results) == 1, results
    event = results[0]
    recorded = (event["action"], event["outcome"], event["status_after"], event["execution_id"])
    assert recorded == ("release_approve", "allowed", "Approved", waiting["execution_id"]), event
    assert f"{MARKER}-{decider}@" in event["actor_label"] and event["evidence_sha256"] == sent["evidence_sha256"] and event["evidence_attested"] is True, event


def test_a_decision_that_was_taken_cannot_be_taken_again(live):
    approved = live.get("approved")
    if not approved:
        pytest.skip("no approval was decided in this run")
    cell = approved["cell"]
    body = {
        "tenant_id": cell["tenant_id"],
        "environment": cell["environment"],
        "execution_id": approved["execution_id"],
        "reason": f"Live validation {MARKER}: a second decision.",
        "evidence_sha256": "0" * 64,
        "evidence_attested": True,
    }
    for action in ("approve", "reject"):
        status, answer = _post(f"/agents/{cell['agent_id']}/release/{action}", live["people"][approved["by"]], body)
        assert status == 409 and "REL-02-N" in json.dumps(answer), (action, status, answer)
    decided = support.approval_of(live["pipelines"], PIPELINE, STAGE, ACTION) or {}
    if decided.get("execution_id") == approved["execution_id"]:
        assert decided["status"] == "Succeeded" and approved["request_id"] in decided["summary"], "a second decision changed the first"


def test_a_rejection_fails_the_execution_and_is_on_record_like_an_approval(live):
    # Twin of the approval: a new execution, which this run starts, and a rejection.
    execution_id = _start(live)
    assert execution_id != (live.get("approved") or {}).get("execution_id")
    # Anyone who may decide may reject, without attesting anything. Where the run has a proposer of an approved
    # change, who was refused the approval, the rejection is theirs: the rule stops an approval and nothing else.
    decider = live.get("proposer") or _deciders(live)[-1]
    status, me = _get("/users/me", live["people"][decider])
    assert status == 200, (status, me)
    reason = f"Live validation {MARKER}: rejected by {decider}."
    status, answer = _decide(live, "reject", decider, execution_id, reason)
    assert status == 200, (status, answer)
    assert (answer["action"], answer["decision"], answer["execution_id"]) == ("release_reject", "Rejected", execution_id), answer
    assert answer["summary"] == f"Agent Factory Portal request {answer['request_id']}; role {me['portal_role']}; {reason}", answer["summary"]
    decided = _decided(live, execution_id, "Failed")
    assert decided["summary"] == answer["summary"], (decided["summary"], answer["summary"])
    assert _is_the_release_role(decided["last_updated_by"], _release_role(live)), "the pipeline does not name the portal's release role as who decided"
    assert _ended(live, execution_id) == "Failed"
    results = [event for event in _decisions(live) if event["request_id"] == answer["request_id"] and event["phase"] == "result"]
    assert len(results) == 1 and (results[0]["action"], results[0]["outcome"], results[0]["status_after"]) == ("release_reject", "allowed", "Rejected"), results
    live["report"]["checks"]["rejection"] = {
        "by": decider,
        "summary": answer["summary"],
        "last_updated_by": decided["last_updated_by"],
        "decided_at": answer["decided_at"],
    }


def test_the_release_role_may_answer_this_approval_and_no_other_and_cannot_change_a_pipeline(live):
    """Asked of IAM, which evaluates the role's policies and calls nothing with the role."""
    role = _release_role_arn(live)
    partition, account = role.split(":")[1], role.split(":")[4]
    pipeline = f"arn:{partition}:codepipeline:{REGION}:{account}:{PIPELINE}"
    iam = live["session"].client("iam")

    def decision(action: str, resource: str) -> str:
        try:
            results = iam.simulate_principal_policy(PolicySourceArn=role, ActionNames=[action], ResourceArns=[resource])["EvaluationResults"]
        except Exception as error:  # noqa: BLE001 - what the operator may not ask is said, everything else is raised
            if support.error_code(error) not in NOT_ALLOWED_TO_ASK:
                raise
            pytest.skip("these credentials may not ask IAM to evaluate the role's policies (iam:SimulatePrincipalPolicy): what the role may do was not shown")
        assert len(results) == 1, results
        return results[0]["EvalDecision"]

    may = {
        "answer this approval": ("codepipeline:PutApprovalResult", f"{pipeline}/{STAGE}/{ACTION}"),
        "read the pipeline's state": ("codepipeline:GetPipelineState", pipeline),
    }
    may_not = {
        "answer an approval of another name in the same stage": ("codepipeline:PutApprovalResult", f"{pipeline}/{STAGE}/AnotherApproval"),
        "answer the approval that stands before the registry roles": ("codepipeline:PutApprovalResult", f"{pipeline}/RegistryRoles/GatewayPermissionReady"),
        "answer this approval in a pipeline that no cell names": ("codepipeline:PutApprovalResult", f"{pipeline}-{RUN}/{STAGE}/{ACTION}"),
        "start an execution": ("codepipeline:StartPipelineExecution", pipeline),
        "stop an execution": ("codepipeline:StopPipelineExecution", pipeline),
        "retry a stage": ("codepipeline:RetryStageExecution", f"{pipeline}/{STAGE}"),
        "change the pipeline": ("codepipeline:UpdatePipeline", pipeline),
        "delete the pipeline": ("codepipeline:DeletePipeline", pipeline),
    }
    allowed = {what: decision(*asked) for what, asked in may.items()}
    refused = {what: decision(*asked) for what, asked in may_not.items()}
    live["report"]["checks"]["role"] = {"may": allowed, "may_not": refused}
    assert set(allowed.values()) == {"allowed"}, f"the release role may not do what the function does: {allowed}"
    wider = sorted(what for what, found in refused.items() if found == "allowed")
    assert not wider, f"the release role may also: {', '.join(wider)}"


def test_no_log_line_of_the_portals_functions_holds_an_approval_token(live):
    # Only the tokens of approvals that were answered or have ended are searched for: a search is a request to
    # AWS CloudWatch Logs that AWS CloudTrail records with its pattern, and a token that still opens an approval
    # is not put there.
    open_now = (support.waiting_approval(live["pipelines"], PIPELINE, STAGE, ACTION) or {}).get("token")
    tokens = sorted(token for token in live["tokens"] if token and token != open_now)
    if not tokens or not live["logged"]:
        pytest.skip("no approval was answered, or no refusal was logged, in this run: there is nothing to search the logs for")
    groups = {
        "release approval function": support.pick(_portal_stack(live), "AWS::Logs::LogGroup", "ReleaseApproverLogs"),
        "read function": support.pick(_portal_stack(live), "AWS::Logs::LogGroup", "ApiHandlerLogs"),
    }
    # What is known to be in each log: a refusal the release approval function says it logs, under the request
    # id of its answer, and the read of an agent that does not exist, which this run alone asked for.
    known = {"release approval function": live["logged"][-1], "read function": f"no-such-agent-{RUN}"}
    logs = live["session"].client("logs", region_name=REGION)
    since = int((live["started_at"] - 300) * 1000)

    def lines(group: str, text: str) -> int:
        """How many log lines of the run hold the text. A pattern between percent signs is matched anywhere in a line."""
        search = {"logGroupName": group, "startTime": since, "filterPattern": f"%{text}%"}
        pages = logs.get_paginator("filter_log_events").paginate(**search, PaginationConfig={"MaxItems": 20})
        return sum(len(page.get("events", [])) for page in pages)

    searched = {}
    for name, group in groups.items():
        try:
            reached = support.wait_until(lambda group=group, name=name: lines(group, known[name]), timeout=LOGGED_WITHIN_SECONDS, every=POLL_SECONDS)
        except Exception as error:  # noqa: BLE001 - what the operator may not read is said, everything else is raised
            if support.error_code(error) not in NOT_ALLOWED_TO_ASK:
                raise
            pytest.skip("these credentials may not search the functions' logs (logs:FilterLogEvents): that no log line holds a token was not shown")
        if not reached:
            # A search that does not find what is there proves nothing by finding no token.
            searched[name] = "a line that is known to be there was not found, so nothing is said of this log"
            continue
        held = [index for index, token in enumerate(tokens) if lines(group, token)]
        assert not held, f"the log of the {name} holds {len(held)} of the {len(tokens)} approval tokens of this run"
        searched[name] = f"none of {len(tokens)} approval tokens, where {reached} lines of this run were found by the same search"
    live["report"]["checks"]["logs"] = searched
    if not any(found.startswith("none of") for found in searched.values()):
        pytest.skip(f"no log could be searched with a result that means something: {searched}")


def test_no_answer_of_the_portal_held_an_approval_token(live):
    tokens = {token for token in live["tokens"] if token}
    assert tokens, "no approval waited during this run, so there was no token to look for"
    held = [index for index, raw in enumerate(_ANSWERS) if any(token.encode() in raw for token in tokens)]
    assert not held, f"{len(held)} of {len(_ANSWERS)} answers of the portal held an approval token of the pipeline"
    live["report"]["checks"]["answers_looked_at"] = len(_ANSWERS)
