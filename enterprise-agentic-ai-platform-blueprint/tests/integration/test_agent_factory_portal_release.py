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
cell of the agent that is named must name the fixture as its pipeline. For
the check of a pause it also holds one more stage, before `Prod`, with one
more manual approval: see "A PAUSE AT A STEP THE PORTAL DOES NOT DECIDE".
For the check of a pipeline that takes its approval only with a release
receipt it holds one action more, which can start nothing: see "A PIPELINE
THAT TAKES ITS APPROVAL ONLY WITH A RELEASE RECEIPT".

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
  a manual approval that is not the
    production approval waits, and no
    production approval does             -> the portal     a production approval that waits ->
                                            says where,       shown and decided, as above
                                            and offers        (with PORTAL_RELEASE_HOLD_STAGE and
                                            nothing           PORTAL_RELEASE_HOLD_ACTION; skipped,
                                                              and said, without them)
  an approval of a pipeline that takes
    it only with a release receipt (the
    fixture with the receipt marker)     -> 403 by REL-05  a rejection of it -> 200, the action
                                            for everyone      Failed and the execution Failed
                                            who may           (with PORTAL_RELEASE_RECEIPT=1;
                                            decide; it        skipped, and said, without it)
                                            still waits

and no answer of the portal, to anybody, ever holds the approval token of
the pipeline, nor does a log line of its two functions, where a line that is
known to be there is found by the same search.

What the release approval function's role may do is asked of IAM itself
(SimulatePrincipalPolicy, which evaluates the role's policies and calls
nothing): it may answer this approval and read the pipeline's state and its
declaration, and it may not answer an approval of another name or of
another pipeline, nor start, stop, retry, change or delete a pipeline.

SINCE WHEN THE APPROVAL WAITS. The state of a pipeline holds no time for an
approval that still waits (measured on a deployed pipeline on 2026-11-30):
the time is the start of the approval's own action execution, which the
pipeline service lists (ListActionExecutions) and the state names by its
id. The portal shows that time, and the module holds it against the same
listing, read with the Platform credentials. When the portal shows none,
the failure says what the service listed, and whether the id the state
names is the one the listing holds, so that it tells a portal that did not
read the time from a service that does not give it. A fixture deploys
nothing, so the portal must also say that nothing was deployed before the
approval: `deployed_before` is an empty list. It is null when the portal
cannot tell, which it cannot when the listing does not say of what kind
each action is, so an empty list also shows that the listing says it.

A PAUSE AT A STEP THE PORTAL DOES NOT DECIDE. A Workload pipeline also
stops at manual approvals that are not its production approval: a hand-off
before a stage, or the review of a change set before it is executed. The
portal decides none of them, and none of its roles can answer one. While
no production approval waits and the pipeline is paused at such a step,
the release evidence says so: the state `paused_elsewhere`, with the stage
and the action as the pipeline names them. One check shows that on the
fixture. It runs only when the step is named: with
PORTAL_RELEASE_HOLD_STAGE and PORTAL_RELEASE_HOLD_ACTION, or with
PORTAL_RELEASE_OTHER_APPROVAL=<stage>/<action>, which is the same.

What the fixture needs for it: one more stage, between the source and the
stage `Prod`, that holds one manual approval action and nothing else. For
example a stage `Roles` with the action `GatewayPermissionReady`, the
names of the Workload pipeline's own hand-off. Any names the pipeline
service takes will do, and the stage is not `Prod`. Everything else stays
as it is: the tag, the type V2, executions that do not run in parallel,
the stage `Prod` with the production approval, and the cell that names
the pipeline. An execution of such a fixture waits at the step first, and
at its production approval once the step was answered in the pipeline.
The module refuses, before it starts anything, a step the fixture does not
hold, one that is in the stage `Prod` or behind it, and a fixture that
holds a second manual approval before `Prod`.

The run answers the step itself, in the pipeline and with the Platform
credentials, because that is where such a step is answered: for an
execution it started, and for one that waits at the step when the run
needs a production approval. That is a request to the pipeline service,
and none to the portal. So with the variable the checks above run as they
do without it, each on a production approval whose execution came through
the step.

The check of the pause is the first of the run, so that it also runs on a
fixture whose production approval this run never has approved. No
production approval waits then, and an execution waits at the step: one
that is there already, else one the run starts. It is not let on yet. The
portal is held to what the state of the pipeline itself says, read with
the Platform credentials: every approval that waits there and is not the
production approval, by the names the state gives and in its order. No
name of a step is taken from this run's configuration for that.

  the step waits and no production     -> the portal says `paused_elsewhere`, with the stage, the
    approval does                         action and the execution the state of the pipeline names,
                                          to everyone who reads the agent; it offers no decision and
                                          shows no evidence
  a person who does not read the agent -> 404, as for an agent that does not exist
  a decision that is sent all the same -> 409 by REL-02, with where the pipeline is paused. A person
                                          whose role may not decide -> 403 by REL-01, a person who
                                          does not hold the pipeline's tenant -> 404, and neither is
                                          told of the pause
  the same decision, sent again        -> on record once for the person, the decision and the
                                          execution at the step; the entry names no execution, and
                                          the record holds no approval token
  afterwards                           -> the step still waits for the same execution, with the
                                          token and the run it had: nothing of the portal answered it
  the step is answered in the pipeline -> the portal shows the production approval of that execution
                                          as waiting, and lists nothing as paused. The checks that
                                          follow are of that approval

`since` of the step is the time the state of the pipeline gives for it,
and null where the state gives none: the portal makes no other request for
a step it does not decide. The token of the step is among those that no
answer of the portal and no log line may hold, and the release role is
asked of IAM whether it may answer the step: it may not.

Where a production approval waits when the run begins (one that was left
from before), the portal shows that approval, as it should, and the check
is skipped and says so. The cell a decision names is not shown while
nothing waits to be decided, so the check reads it from the health of the
fleet (GET /fleet/health), which lists each cell with the agent that is
deployed in it, and holds it to the cell the production approval names
once that waits. Where the agent is in no cell that is listed there, what
the portal says of the pause is held to the pipeline all the same, and the
check says at its end that the refusal of a decision was not shown.

Without the variables the run answers no such step, and the check is
skipped and says that the fixture has no hold. On a fixture that holds
one all the same, an execution then reaches its production approval only
when the step is answered in the pipeline by hand: the run says so when it
starts, and a check that waits in vain names the step and the variable.

A PIPELINE THAT TAKES ITS APPROVAL ONLY WITH A RELEASE RECEIPT. A Workload
pipeline with the managed runtime canary takes its production approval
only from the approver the pipeline names, with a release receipt as the
approval's summary. An approval given through the portal would fail such
an execution past recovery, so the portal takes none (rule REL-05) and
still takes a rejection. It tells such a pipeline by its declaration: the
stage `Prod` holds an action named `CanaryDeploy` that is handed the
execution's id in the environment variable CANARY_PIPELINE_EXECUTION_ID.

What the fixture needs for the check: that mark, on an action that can
start nothing. One AWS CodeBuild action named `CanaryDeploy` in the stage
`Prod`, placed after the production approval, with that variable among its
environment variables, whose build project is
`agenticai-portal-release-fixture-absent`: a project that nothing creates,
in a pipeline whose role holds no AWS CodeBuild permission. It is the one
action besides a source and manual approvals that the module takes in a
fixture, and it refuses any other (`require_fixture_pipeline` in
portal_live_support.py says what is checked of it and what is not).

On a fixture with that action THE RUN HAS NO PRODUCTION APPROVAL TAKEN, by
any path, whatever its configuration says. (With the variables of a hold
it answers that hold in the pipeline, as on any fixture: a step before the
stage `Prod`, which is no production approval.) It answers nothing in the
stage `Prod` with the Platform credentials, and every approval it sends to
the portal goes without the statement that the evidence was reviewed. A
fixture holds no action that the portal takes for an evaluation gate (the
guard refuses one by its name), so such an approval is refused by REL-04
even by a portal that did not ask REL-05.

The run does not rest on that argument alone. Before it sends an approval
it reads the portal's own answer for the execution that waits, and it
sends nothing unless that answer says that the statement is required
(`attestation_required`): a portal that takes the fixture for a pipeline
with a gate that succeeded fails the check there, and is sent no approval.
While the pipeline is paused at a hold the portal says nothing of the
statement, because no production approval waits. So at a pause the run
sends the rejection alone, and that an approval is refused there is shown
on a fixture without the marker.

The checks that need an approval to be taken (the proposer of an approved
change, the approval itself, a decision taken twice) are skipped and say
so. An execution ends by the rejection through the portal, or is stopped
when the run ends.

With PORTAL_RELEASE_RECEIPT=1 the run must find the marker, with the
variable, and stops before it starts anything when it does not. One check
then holds the portal to the rule, on the production approval that waits:

  the read, for everybody who may      -> `waiting`, no approval (`can_approve` false, with the
    decide                                sentence of REL-05), a rejection open, and no warning that
                                          the declaration could not be read
  an approval, sent all the same       -> 403 with that same sentence, for each of them, and on
                                          record once for the person however often it is sent
  afterwards                           -> the approval still waits, with the token and the run it
                                          had, and the action `CanaryDeploy` ran in no execution of
                                          it: nothing was answered
  the rejection (the check after it)   -> 200; the action Failed with the portal's summary and by
                                          the portal's role, the execution Failed, and the action
                                          `CanaryDeploy` did not run

Without the variable that check is skipped and says so, and nothing is
assumed about the fixture: its declaration says whether the marker is
there, and every other check follows what is declared. On a fixture
without the marker an approval must be open to somebody and must be taken.
A portal whose roles cannot read the declaration of the pipeline
(codepipeline:GetPipeline) fails there, or in the check of the proposer
before it where the deployment takes change proposals: it offers no
approval (the read function) or takes none (the release approval
function, 502).

What this does not show: that a real canary refuses an approval given
through the portal. The fixture's action is a mark and runs nothing. That
part rests on the blueprint's own source, which a conformance test pins.

WHAT IT CHANGES, AND WHAT PUTS IT BACK. It starts executions of the fixture
pipeline with the Platform credentials (one for the rejection, and one for
the approval when none waits already) and has them decided through the
portal. On a fixture with the receipt marker it has none approved: one
execution serves the run, and ends by the rejection. Where a step before
the stage `Prod` is named, it also answers that step of the fixture, in
the pipeline and with the Platform credentials (approved, with a summary
that says the live validation released it and names the run), for each
execution whose production approval it needs: nothing has to put that
back, and an execution that was let on is stopped with the others when the
run started it. Where the deployment takes change proposals, it also has
one of its people propose a tool subscription for the Workstream and a
second one approve it, so that the proposer can be shown to be refused:
that changes nothing that is deployed. Each start, and that the run
proposes, is written to a state file before it is done
(portal-live-recover-release-<run>.json in the report directory). When the
run ends, whatever ends it, the executions it started that still wait are
stopped (abandoned), a proposal of the run that still waits is withdrawn,
and its users are deleted. After `kill -9`:

    python3 tests/integration/portal_live_recover.py <state file> --execute

An execution is the run's when the pipeline service answered the run's
start with its id, and those are the ones that are stopped. Only when a
start was never answered is an execution taken by when it started, and then
only one that began within five minutes of that start. An execution that a
person starts by hand while the run goes on is left on its way.

An approval that already waits when the run starts (the pipeline service
starts an execution when a pipeline is made) is the first one the run has
decided. It was not started by the run, so a run that is cut short leaves
it waiting, as it found it. A stage holds one execution at a time: while an
approval waits, an execution that is started behind it does not reach its
own. So the run starts an execution only when no approval waits, and the
rejection is of the approval that waits where the approval before it was
not taken. With a step before the stage `Prod` the same holds there: an
execution that waits at the step is let on, and none is started behind it.

What stays: the decisions, and the refusals of the run's people who may
decide, are in the portal's audit trail under the agent's Workstream, which
is never shortened. Each carries the run's marker in its reason or in the
name of who asked. So does the one proposal the run had approved: for 30
days the release evidence of the Workstream lists it as an approved change.
Its proposer was a user of this run, which no longer exists, so it stops
nobody from approving a release.

Configuration: the variables of test_agent_factory_portal.py, plus

  PORTAL_RELEASE=1                    opt in to this module
  PORTAL_RELEASE_AGENT_ID             an agent of the cell that names the fixture as its pipeline
                                      (`pipelineName` of that cell in agenticai/portalCells), by
                                      its id in GET /agents. Not any agent of that account: a
                                      Runtime there that the portal only detected, and that is of
                                      no cell, has another id, and the portal answers
                                      `no_pipeline` for it, which is right. The module then says
                                      for which agents the portal does show the approval
  PORTAL_RELEASE_PIPELINE             the fixture pipeline's name
  PORTAL_RELEASE_ACTION               optional: the fixture's approval action, ProdApproval (the
                                      default) or ProdGatewayApproval. Its stage is always Prod
  PORTAL_RELEASE_EXPECT_OTHER_TENANT_DECIDER=1
                                      optional: the deployment has a group whose role may decide
                                      a release and that does not hold the pipeline's tenant, so
                                      that a decider of another tenant must be shown to be
                                      refused (404). Without it that check is skipped, and says
                                      so, when every one of the run's people whose role may
                                      decide holds the tenant. PORTAL_RELEASE_EXPECT_OTHER_TENANT=1
                                      is the same
  PORTAL_RELEASE_HOLD_STAGE           optional, with PORTAL_RELEASE_HOLD_ACTION: the stage and the
                                      action of a manual approval of the fixture that is not its
                                      production approval, in a stage before Prod (see "A PAUSE AT
                                      A STEP THE PORTAL DOES NOT DECIDE"). With them the run
                                      answers that step in the pipeline for the executions it
                                      needs, and shows that the portal reports a pause there and
                                      decides nothing. Without them that check is skipped, and
                                      says that the fixture has no hold.
                                      PORTAL_RELEASE_OTHER_APPROVAL=<stage>/<action> is the same,
                                      as one value
  PORTAL_RELEASE_RECEIPT=1            optional: the fixture holds the receipt marker (see "A
                                      PIPELINE THAT TAKES ITS APPROVAL ONLY WITH A RELEASE
                                      RECEIPT"), and the run shows that the portal takes no
                                      approval of it and takes a rejection. The run stops before
                                      it starts anything when the fixture holds no such marker.
                                      Without it that check is skipped, and says so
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
GetPipelineExecution, ListPipelineExecutions, ListActionExecutions,
StartPipelineExecution and StopPipelineExecution on the fixture pipeline,
and, where a step before the stage Prod is named, PutApprovalResult on that
step of it;
cloudformation:ListStackResources on the portal stack and
lambda:GetFunctionConfiguration on its release approval function;
iam:SimulatePrincipalPolicy on that function's role; and
logs:FilterLogEvents on the log groups of the read function and of the
release approval function. Without one of the last two, the check that
needs it is skipped and says so. Without ListActionExecutions the time the
portal shows is held against nothing, and the report says so.
"""
from __future__ import annotations

import datetime as dt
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
# Whether one of the run's people whose role may decide must be of another tenant. Either name says so.
EXPECT_OTHER_TENANT = support.opted_in("PORTAL_RELEASE_EXPECT_OTHER_TENANT_DECIDER") or support.opted_in("PORTAL_RELEASE_EXPECT_OTHER_TENANT")
TOOL_ID = os.environ.get("PORTAL_RELEASE_TOOL_ID", "")
EXPECT_PROPOSER = support.opted_in("PORTAL_RELEASE_EXPECT_PROPOSER")
# The fixture holds the receipt marker, and the run shows that the portal takes no approval of such a pipeline.
RECEIPT = support.opted_in("PORTAL_RELEASE_RECEIPT")
# The rule that refuses an approval of a pipeline that takes it only with a release receipt, as a refusal names it.
RECEIPT_RULE = "REL-05-N"
# The marker, as this module says it.
RECEIPT_ACTION = f"{support.RELEASE_APPROVAL_STAGE}/{support.RELEASE_CANARY_ACTION}"


def _other_approval() -> tuple[str, str] | None:
    """The fixture's manual approval that is not its production approval, as (stage, action). None when no variable names one.

    PORTAL_RELEASE_OTHER_APPROVAL names it as <stage>/<action>. PORTAL_RELEASE_HOLD_STAGE with
    PORTAL_RELEASE_HOLD_ACTION is the same, as two values.
    """
    named = os.environ.get("PORTAL_RELEASE_OTHER_APPROVAL", "")
    stage, _, action = named.partition("/")
    pair = (os.environ.get("PORTAL_RELEASE_HOLD_STAGE", ""), os.environ.get("PORTAL_RELEASE_HOLD_ACTION", ""))
    if any(pair):
        if named and (stage, action) != pair:
            raise RuntimeError("live mode: PORTAL_RELEASE_OTHER_APPROVAL and PORTAL_RELEASE_HOLD_STAGE with PORTAL_RELEASE_HOLD_ACTION name different steps")
        stage, action = pair
    elif not named:
        return None
    if not support.PIPELINE_NAME.fullmatch(stage) or not support.PIPELINE_NAME.fullmatch(action):
        raise RuntimeError(
            "live mode: PORTAL_RELEASE_OTHER_APPROVAL is <stage>/<action>, the names of a manual approval of the fixture pipeline "
            "(or PORTAL_RELEASE_HOLD_STAGE and PORTAL_RELEASE_HOLD_ACTION, both)"
        )
    if stage == STAGE:
        raise RuntimeError(
            f"live mode: the step PORTAL_RELEASE_OTHER_APPROVAL names is in the stage {STAGE}. It stands in a stage of its own before {STAGE}: "
            f"in {STAGE} the portal decides {' or '.join(support.RELEASE_APPROVAL_ACTIONS)}, and this run answers nothing there itself"
        )
    return stage, action


# A manual approval of the fixture that is not its production approval, in a stage before Prod: (stage, action), or None.
OTHER = _other_approval()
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
STATES = ("not_active", "no_pipeline", "not_readable", "none", "not_decidable", "paused_elsewhere", "waiting")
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
NOT_ALLOWED_TO_ASK = support.NOT_ALLOWED_TO_ASK
PROPOSALS_WINDOW_DAYS = 30
# How many agents are asked for their release evidence to say which of them PORTAL_RELEASE_AGENT_ID can be.
LOOKED_AT = 40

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
    approvals, marker, receipt = _fixture_pipeline(pipelines, say)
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
        "approvals": approvals,  # (stage, action) of every manual approval the fixture declares
        "marker": marker,  # the receipt marker as the fixture declares it, or None: with it, no production approval is taken
        "receipt": receipt,  # the marker is there with the variable the portal reads: every approval must be refused by REL-05
        "cell": None,  # the cell a decision on the agent's pipeline names, once an answer of the portal gave it
        "started": [],  # the executions this run started: the ids the pipeline service answered its starts with
        "since": None,  # the moment before the run's first start
        "asked": 0,  # how many starts the run asked for
        "asked_at": None,  # when it asked for the last one
        "shown": set(),  # the executions whose waiting approval, or whose pause at the step, an answer of the portal showed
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


def _fixture_pipeline(pipelines, say) -> tuple[list[tuple[str, str]], dict | None, bool]:
    """What the run may do with the fixture pipeline, read from its declaration before a user is created or anything is started.

    The manual approvals it declares as (stage, action), its receipt marker or None, and whether that
    marker is handed the variable the portal reads. Raises when the pipeline is no fixture, when it
    lacks the production approval this run decides, when PORTAL_RELEASE_RECEIPT=1 and the marker with
    its variable is not there, and when the step the run answers itself is not the one manual approval
    before the stage of the production approval.
    """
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
    # The one action a fixture may hold besides a source and manual approvals: the mark of a pipeline that takes its
    # production approval only with a release receipt. Read from the declaration, whatever the configuration says. With
    # it this run has no production approval taken, and with the variable the portal reads, the portal must refuse every
    # approval.
    marker = support.receipt_marker(declaration, PIPELINE)
    receipt = marker is not None and support.names_the_receipt_variable(marker)
    if RECEIPT and not receipt:
        found = "no such action" if marker is None else f"that action without the environment variable {support.RELEASE_RECEIPT_VARIABLE}"
        raise RuntimeError(
            f"PORTAL_RELEASE_RECEIPT=1, and the fixture pipeline {PIPELINE} holds {found}. The portal tells a pipeline that takes its "
            f"approval only with a release receipt by the action {RECEIPT_ACTION} and that variable: put the receipt marker into the "
            "fixture, or run without PORTAL_RELEASE_RECEIPT"
        )
    if marker is not None:
        say(
            f"the fixture pipeline {PIPELINE} holds the receipt marker {RECEIPT_ACTION}"
            + ("" if receipt else f", without the variable {support.RELEASE_RECEIPT_VARIABLE}")
            + ": this run has no production approval taken, by any path, and the checks that need one are skipped"
            + ("" if RECEIPT else ". PORTAL_RELEASE_RECEIPT is not set, so the check of the rule about a release receipt is skipped as well")
        )
    # The manual approvals an execution meets before the stage of its production approval.
    order = [stage["name"] for stage in declaration["stages"]]
    before = [(stage, action) for stage, action in approvals if order.index(stage) < order.index(STAGE)]
    if OTHER is not None:
        # The step this run answers in the pipeline: the one manual approval before the stage of the production approval.
        if OTHER not in approvals:
            raise RuntimeError(
                f"the fixture pipeline {PIPELINE} has no manual approval {OTHER[0]}/{OTHER[1]} (PORTAL_RELEASE_OTHER_APPROVAL); it has {approvals}"
            )
        if before != [OTHER]:
            raise RuntimeError(
                f"PORTAL_RELEASE_OTHER_APPROVAL names {OTHER[0]}/{OTHER[1]}, and the manual approvals of the fixture pipeline {PIPELINE} before the "
                f"stage {STAGE} are {before}. The step is the one manual approval before {STAGE}: this run answers it in the pipeline so that "
                "an execution reaches its production approval, and it answers no other"
            )
    elif before:
        # Said at the start, and nothing is refused: somebody may answer the step in the pipeline by hand while the run waits.
        say(
            f"the fixture pipeline {PIPELINE} holds a manual approval before the stage {STAGE} ({before[0][0]}/{before[0][1]}) that "
            "PORTAL_RELEASE_OTHER_APPROVAL does not name: this run does not answer it, so an execution reaches its production approval "
            "only when that step is answered in the pipeline by hand"
        )
    return approvals, marker, receipt


def _stop_what_was_started(live) -> None:
    """Stop the executions this run started that are still on their way. Insists, and says how to do it by hand."""
    journal = live["journal"]
    if not journal.is_pending("executions"):
        return
    by_hand = (
        f"By hand: aws codepipeline list-pipeline-executions --pipeline-name {PIPELINE} --region {REGION}, and for each that is "
        f"InProgress: aws codepipeline stop-pipeline-execution --pipeline-name {PIPELINE} --pipeline-execution-id <id> --abandon --region {REGION}"
    )
    # By their ids. By when it started only where a start was never answered, and then only what began at that time.
    since, until = support.unanswered_window(live["since"], live["asked"], len(live["started"]), live["asked_at"])
    stopped = support.insist(
        lambda: support.stop_executions(
            live["pipelines"],
            PIPELINE,
            live["started"],
            since,
            f"Stopped by the live validation run {MARKER}, which started it.",
            until=until,
            reason_by_start=f"Stopped by the live validation run {MARKER}: a start of that run was not answered, and this execution began at that time.",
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


def _other_waits(live, execution_id: str | None = None) -> dict | None:
    """The fixture's step that is not its production approval, as the pipeline service gives it when it waits.

    Its token is kept for the last checks, like that of the production approval, and never shown.
    """
    found = support.waiting_approval(live["pipelines"], PIPELINE, *OTHER, execution_id)
    if found is not None:
        live["tokens"].add(found["token"])
    return found


def _begin(live) -> str:
    """Start one execution of the fixture, on record before it is started. Its id."""
    journal = live["journal"]
    if live["since"] is None:
        # From when on an execution is this run's: a little before now (the pipeline service's clock and this
        # machine's need not agree to the second), and after everything that had started before the run's first start.
        before = support.newest_start(live["pipelines"], PIPELINE)
        live["since"] = max(time.time() - 120, (before or 0) + 0.001)
    # On record with how many starts were asked for and when: a start that is never answered is then
    # known to be missing, and the execution it may have made is looked for by that moment alone. A
    # start that follows an unanswered one is the same request again (the same request token), so
    # the pipeline service starts nothing new for it and answers with the execution it had made.
    live["asked"], live["asked_at"] = len(live["started"]) + 1, round(time.time(), 3)
    journal.intend(
        "executions",
        "pipeline_execution",
        pipeline=PIPELINE,
        execution_ids=list(live["started"]),
        since=live["since"],
        asked=live["asked"],
        asked_at=live["asked_at"],
    )
    execution_id = support.start_execution(live["pipelines"], PIPELINE, f"{MARKER}-{live['asked']}")
    live["started"].append(execution_id)
    journal.note("executions", execution_ids=list(live["started"]))
    return execution_id


def _start(live) -> str:
    """Start one execution of the fixture. Its id, once its production approval waits.

    With a step before the stage Prod (PORTAL_RELEASE_OTHER_APPROVAL) an execution waits there
    first, and the run answers the step in the pipeline (`_let_on`). An execution that waits at
    the step already is let on instead, and none is started behind it: a stage holds one
    execution at a time. The id is then that execution's.
    """
    if OTHER is not None:
        return _let_on(live, _at_the_step(live))
    execution_id = _begin(live)
    live["say"](f"execution {execution_id} of the fixture pipeline started; waiting for its approval")
    waits = support.wait_until(lambda: _waiting(live, execution_id), timeout=APPROVAL_WAITS_WITHIN_SECONDS, every=POLL_SECONDS)
    assert waits, (
        f"execution {execution_id} was started and its approval does not wait after {APPROVAL_WAITS_WITHIN_SECONDS} seconds: "
        f"{_held_up(live, execution_id)}"
    )
    return execution_id


def _at_the_step(live) -> dict:
    """The fixture's step with an execution that waits at it: one that is there already, else one this run starts."""
    stage, action = OTHER
    found = _other_waits(live)
    if found is not None:
        return found
    execution_id = _begin(live)
    live["say"](f"execution {execution_id} of the fixture pipeline started; waiting for it at {stage}/{action}")
    found = support.wait_until(lambda: _other_waits(live, execution_id), timeout=APPROVAL_WAITS_WITHIN_SECONDS, every=POLL_SECONDS)
    assert found, (
        f"execution {execution_id} was started and does not wait at {stage}/{action} after {APPROVAL_WAITS_WITHIN_SECONDS} seconds: "
        f"{_held_up(live, execution_id)}"
    )
    return found


def _let_on(live, paused: dict) -> str:
    """Answer the step for the execution that waits at it, in the pipeline and as the operator. Its id, once its production approval waits.

    That is where such a step is answered: in the pipeline service, by somebody who may answer
    it there. The portal has no part in it. Asked of a fixture only, which is checked again
    first, and never of an action in the stage Prod: the step is of another stage.
    """
    stage, action = OTHER
    execution_id = paused["execution_id"]
    support.require_fixture_pipeline(live["pipelines"], PIPELINE)
    try:
        live["pipelines"].put_approval_result(
            pipelineName=PIPELINE,
            stageName=stage,
            actionName=action,
            result={"summary": f"Released by the live validation run {MARKER}: this step is answered in the pipeline, not in the portal.", "status": "Approved"},
            token=paused["token"],
        )
    except Exception as error:  # noqa: BLE001 - what the operator may not do is said, everything else is raised
        if support.error_code(error) not in NOT_ALLOWED_TO_ASK:
            raise
        raise RuntimeError(
            f"these credentials may not answer {stage}/{action} of the fixture pipeline (codepipeline:PutApprovalResult, "
            f"{support.error_code(error)}), so execution {execution_id} stays there and reaches no production approval. Answer it in the "
            "pipeline by hand, or run without PORTAL_RELEASE_OTHER_APPROVAL on a fixture without that stage"
        ) from error
    live["say"](f"{stage}/{action} of execution {execution_id} was answered in the pipeline; waiting for its production approval")
    waits = support.wait_until(lambda: _waiting(live, execution_id), timeout=APPROVAL_WAITS_WITHIN_SECONDS, every=POLL_SECONDS)
    assert waits, (
        f"{stage}/{action} of execution {execution_id} was answered in the pipeline and its production approval does not wait after "
        f"{APPROVAL_WAITS_WITHIN_SECONDS} seconds: {_held_up(live, execution_id)}"
    )
    return execution_id


def _held_up(live, execution_id: str) -> str:
    """Why an execution that was started has not reached its approval, as the pipeline service says it."""
    other = _waiting(live)
    if other is not None:
        return f"the approval of execution {other['execution_id']} still waits and holds the stage, which takes one execution at a time"
    said = f"the execution is {support.execution_status(live['pipelines'], PIPELINE, execution_id)}"
    source = support.source_of(live["pipelines"], PIPELINE) or {}
    if source.get("execution_id") == execution_id and source.get("status") == "Failed":
        said += f", and its source action failed ({source.get('message')})"
    # A manual approval of the fixture that is not its production approval, and that nothing told this run to answer.
    for stage, action in live["approvals"]:
        if (stage, action) in ((STAGE, ACTION), OTHER) or support.waiting_approval(live["pipelines"], PIPELINE, stage, action) is None:
            continue
        said += (
            f", and the fixture is paused at {stage}/{action}, a manual approval that is not its production approval: name it with "
            f"PORTAL_RELEASE_OTHER_APPROVAL={stage}/{action} and the run answers it in the pipeline, or answer it there by hand"
        )
    return said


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
            f"(waited up to {SHOWN_WITHIN_SECONDS} seconds): it says {approval['state']} ({approval['detail']}){_what_to_name(live, approval['state'])}"
        )
    # The portal read the pipeline and showed this approval: an answer could have carried its token.
    live["shown"].add(execution_id)
    # The cell a decision on this pipeline names, for a check that has no approval to read it from. Where the
    # health of the fleet gave it before any approval was shown, it is the same cell.
    cell = body["pending_approval"]["cell"]
    assert live.get("cell_from_the_fleet") in (None, cell), (
        f"the health of the fleet lists the agent {AGENT_ID} in the cell {live.get('cell_from_the_fleet')}, and its production approval names {cell}"
    )
    live["cell"] = cell
    return body


def _agents_the_approval_is_shown_for(live) -> list[str]:
    """The agents security reads for which the portal shows the fixture's approval: what PORTAL_RELEASE_AGENT_ID can be."""
    if "shown_for" not in live:

        def asked_once(path: str):
            """One read that is not tried again: this is a hint for a run that has failed, and must not hold it up."""
            status, _, raw = support.api_request(API, "GET", path, live["people"]["security"], tries=1)
            _ANSWERS.append(raw)
            return status, support.decoded(raw)

        status, listed = asked_once("/agents")
        agents = listed if isinstance(listed, list) else (listed.get("agents") or []) if isinstance(listed, dict) else []
        found = []
        for agent in agents[:LOOKED_AT] if status == 200 else []:
            status, body = asked_once(f"/agents/{agent.get('id')}/evals/runs")
            pending = body.get("pending_approval") if status == 200 and isinstance(body, dict) else None
            if isinstance(pending, dict) and pending.get("pipeline_name") == PIPELINE:
                found.append(str(agent.get("id")))
        live["shown_for"] = found
    return live["shown_for"]


def _what_to_name(live, state: str) -> str:
    """What to set when the portal says that it has nothing to decide for the agent that was named."""
    if state == "not_active":
        return ". Release approval is not switched on in this deployment (agenticai/portalReleaseApproval=true)."
    if state != "no_pipeline":
        return ""
    found = _agents_the_approval_is_shown_for(live)
    shown_for = f"Of the agents security reads, the portal shows this approval for: {', '.join(found)}" if found else (
        f"The portal shows this approval for none of the first {LOOKED_AT} agents security reads: does a cell name the pipeline {PIPELINE} "
        "(`pipelineName` in agenticai/portalCells)?"
    )
    return (
        f". PORTAL_RELEASE_AGENT_ID ({AGENT_ID}) must be an agent of the cell that names the pipeline {PIPELINE}, by its id in "
        "GET /agents. A Runtime of the same account that is of no cell has another id and is answered no_pipeline, which is "
        f"right. {shown_for}"
    )


def _standing(live) -> dict[str, str]:
    """What each of the run's people is to the release: `decides`, `another tenant` or `no role`.

    Taken from what the person's own profile says, and not from what the
    release read tells them. `no role`: the role may not decide a release.
    `decides`: it may, and the person's groups hold the tenant of the cell
    (the platform role holds every tenant). `another tenant`: it may, and
    they do not. The checks hold the release read and the release approval
    function to it. The cell is the one an answer of the portal gave for
    the agent; where none has yet, the one a production approval names.
    """
    if "standing" not in live:
        cell = live["cell"] or _shown(live, _pending(live)["execution_id"])["pending_approval"]["cell"]
        tenant = cell["tenant_id"]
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


def _body(shown: dict, execution_id: str, reason: str, attested: bool | None = None) -> tuple[dict, dict]:
    """A decision on the approval of `execution_id`, as the page sends it: the cell it names and the request's body.

    `shown` is the release evidence that shows that approval as waiting (`_shown`).
    """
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
    An approval of a fixture that holds the receipt marker is never sent attested, whatever the caller asks for
    (`_never_attested`), and is sent only when the portal itself says that it takes none without that statement
    (`_requires_the_statement`): no request of this run can then be taken as a production approval.
    """
    shown = _shown(live, reviewed)
    cell, body = _body(shown, reviewed, reason, attested)
    token = live["people"][persona] if persona else None
    sent = {**body, **(changes or {})}
    if _never_attested(live, action):
        # Stops here, with nothing sent, unless the portal's own answer for the execution that waits says so.
        _requires_the_statement(shown, reviewed)
        sent.pop("evidence_attested", None)
    return _post(f"/agents/{agent_id or cell['agent_id']}/release/{action}", token, sent)


def _never_attested(live, action: str) -> bool:
    """Whether a request must go without the statement that the evidence was reviewed: an approval, of a fixture with the marker.

    Such a fixture stands for a pipeline whose execution an approval through the portal would fail past
    recovery, so this run has no production approval taken. A fixture holds no action that the portal takes
    for an evaluation gate (the guard refuses one by its name): an approval that is not attested is refused
    by REL-04 even by a portal that did not ask the rule about the receipt (REL-05) first. That the portal
    does ask for the statement is read from its own answer before the approval is sent
    (`_requires_the_statement`).
    """
    return action == "approve" and live["marker"] is not None


def _requires_the_statement(shown: dict, execution_id: str) -> None:
    """Stop, before an approval is sent, unless the portal says that it takes none of this execution without the statement.

    Asked on a fixture that holds the receipt marker, of the portal's own answer for the execution whose
    production approval waits: the answer shows that approval as waiting and says `attestation_required`.
    The field is what the read gives for REL-04: true in a pipeline in which the portal finds no
    evaluation gate, where an approval needs the person's statement that the evidence was reviewed.
    The approvals of this run go without that statement, so with the field true none of them can be
    taken. With anything else the run does not know that, and sends nothing: the check fails here.
    """
    approval, pending = shown["release_approval"], shown["pending_approval"] or {}
    if approval["state"] == "waiting" and pending.get("execution_id") == execution_id and approval["attestation_required"] is True:
        return
    pytest.fail(
        f"the fixture holds the receipt marker {RECEIPT_ACTION}, and the portal does not say that an approval of execution {execution_id} "
        f"needs the statement that the evidence was reviewed: it says {approval['state']} for execution {pending.get('execution_id')}, with "
        f"attestation_required {approval['attestation_required']!r}. This run sends its approvals without that statement so that none of them "
        "can be taken, which holds only while the portal asks for it. No approval was sent. Does the portal take an action of the fixture "
        "for an evaluation gate?"
    )


def _takes_no_approval(live, what: str) -> None:
    """Skip a check that needs an approval to be taken, on a fixture that holds the receipt marker."""
    if live["marker"] is not None:
        pytest.skip(
            f"the fixture holds the receipt marker {RECEIPT_ACTION}, so this run has no production approval taken, through the portal or "
            f"in the pipeline: {what} was not shown"
        )


def _receipt_rule_without_the_marker(live, refusals) -> str:
    """What to add to a failure when the portal refuses an approval by the rule about a release receipt and the fixture has no marker.

    The portal tells such a pipeline from its declaration. Where the fixture declares no such action, a
    refusal by that rule says that the portal does not know what is declared: its role may not read the
    declaration, or it does not tell from it what is there.
    """
    if live["marker"] is not None or not any(RECEIPT_RULE in (refusal or "") for refusal in refusals):
        return ""
    return (
        f". The fixture declares no action {RECEIPT_ACTION}, and the portal refuses by the rule about a release receipt: it could not "
        "read the declaration of the pipeline (codepipeline:GetPipeline for the read function's role), or does not tell from it what "
        "is declared"
    )


def _cell_of_the_agent(live) -> dict | None:
    """The cell a decision on the agent's pipeline names, where no production approval has shown it yet. None when it is not known.

    A release read names the cell only beside an approval that waits. The health of the fleet lists every
    cell the reader holds, with the agent that is deployed in it: the cell of the agent that was named is
    read there. It is held to the cell an approval names as soon as one is shown (`_shown`).
    """
    if live["cell"] is None:
        status, fleet = _get("/fleet/health", live["people"]["security"])
        cells = (fleet.get("cells") or []) if status == 200 and isinstance(fleet, dict) else []
        mine = [cell for cell in cells if isinstance(cell, dict) and cell.get("agent_ref") == AGENT_ID]
        if len(mine) == 1 and all(isinstance(mine[0].get(key), str) for key in ("tenant_id", "agent_id", "environment")):
            live["cell"] = {key: mine[0][key] for key in ("tenant_id", "agent_id", "environment")}
            live["cell_from_the_fleet"] = dict(live["cell"])
    return live["cell"]


def _paused_in_the_pipeline(live) -> list[dict]:
    """Where the pipeline itself says it waits for an answer the portal does not give, by the names its state has.

    Every approval that waits now, in the order of the state, but the production approval. Nothing is
    looked up by the name of a step. The tokens are kept for the last checks and never shown.
    """
    waits = support.approvals_that_wait(live["pipelines"], PIPELINE)
    live["tokens"].update(entry["token"] for entry in waits)
    return [entry for entry in waits if not (entry["stage"] == STAGE and entry["action"] in support.RELEASE_APPROVAL_ACTIONS)]


def _ran_in(live, execution_id: str) -> list[str] | None:
    """The actions that ran in an execution, as <stage>/<action>, as the pipeline service lists them. None when that may not be asked."""
    try:
        listed = live["pipelines"].list_action_executions(pipelineName=PIPELINE, filter={"pipelineExecutionId": execution_id})
    except Exception as error:  # noqa: BLE001 - told from any other failure by its code
        if support.error_code(error) not in NOT_ALLOWED_TO_ASK:
            raise
        return None
    return sorted({f"{run.get('stageName')}/{run.get('actionName')}" for run in listed.get("actionExecutionDetails") or []})


def _decisions(live) -> list[dict]:
    """The release decisions of the agent's Workstream that were taken through the portal, as security is shown them."""
    return _view(live)["release_decisions"]


def _began_to_wait(live, waiting: dict) -> dict:
    """What the pipeline service itself lists of the approval that waits: when its action execution started.

    Read with the Platform credentials, and read only. Not being allowed
    to ask is said, and nothing is then held against the listing.
    """
    try:
        return support.approval_began(live["pipelines"], PIPELINE, STAGE, ACTION, waiting["execution_id"], waiting.get("action_execution_id"))
    except Exception as error:  # noqa: BLE001 - told from any other failure by its code
        if support.error_code(error) not in NOT_ALLOWED_TO_ASK:
            raise
        return {"not_read": f"these credentials may not list the action executions of the fixture ({support.error_code(error)})"}


def _seconds(moment: str) -> float:
    """A time as the portal writes it (ISO-8601 in UTC), as time.time counts."""
    return dt.datetime.fromisoformat(moment.replace("Z", "+00:00")).timestamp()


def _still_waits(live, waiting: dict) -> None:
    still = _waiting(live, waiting["execution_id"])
    assert still is not None and still["token"] == waiting["token"], "a refused request decided or replaced the approval"


def _holds_no_token(live, what: str, value) -> None:
    """Fail when something the portal answered or put on record holds an approval token of the pipeline.

    Asked before a check compares the same thing with a message that would print it: what held a
    token is never printed, only that it did.
    """
    text = json.dumps(value, default=str)
    held = sum(1 for token in live["tokens"] if token and token in text)
    assert not held, f"{what} holds an approval token of the pipeline"


def _decisions_at_a_pause(live) -> tuple[list[str], list[str]]:
    """The decisions the run sends while the pipeline is paused at a step the portal does not decide, and those it does not send.

    On a fixture that holds the receipt marker no approval is sent there. An approval of such a fixture is
    sent only when the portal's own answer says that it takes none without the statement that the evidence
    was reviewed (`_requires_the_statement`), and at a pause that answer says nothing of the statement: no
    production approval waits. The rejection is sent, which is what the portal takes of such a pipeline in
    any case.
    """
    sent = [decision for decision in ("approve", "reject") if not _never_attested(live, decision)]
    return sent, [decision for decision in ("approve", "reject") if decision not in sent]


def _offers_nothing(body: dict) -> bool:
    """Whether a release read offers no decision, gives no refusal of one, and shows nothing to decide on."""
    approval = body["release_approval"]
    return (
        (approval["can_approve"], approval["can_reject"]) == (False, False)
        and approval["approve_refusal"] is None
        and approval["reject_refusal"] is None
        and approval["attestation_required"] is False
        and body["pending_approval"] is None
        and body["release_evidence"] is None
    )


def test_a_pause_at_a_step_the_portal_does_not_decide_is_reported_and_nothing_is_offered(live):
    if OTHER is None:
        pytest.skip(
            "the fixture has no hold: neither PORTAL_RELEASE_HOLD_STAGE with PORTAL_RELEASE_HOLD_ACTION nor PORTAL_RELEASE_OTHER_APPROVAL "
            "names a manual approval of it that is not its production approval, so that the portal reports a pause at a step it does not "
            "decide was not shown"
        )
    step = "/".join(OTHER)
    people = live["people"]
    held = _waiting(live)
    if held is not None:
        # An approval that was left waiting before this run. The portal shows what can be decided, as it should.
        pytest.skip(
            f"the production approval of execution {held['execution_id']} waited when the run began, so the portal shows that approval and "
            "not a pause: that it reports a pause at a step it does not decide was not shown"
        )
    # The pipeline: an execution waits at the hold. One that is there already, else one this run starts. It is not let on yet.
    paused = _at_the_step(live)
    # Where the pipeline itself says it is paused: every approval that waits, by the names its state gives and in its order.
    elsewhere = _paused_in_the_pipeline(live)
    named = [(entry["stage"], entry["action"], entry["execution_id"]) for entry in elsewhere]
    assert (*OTHER, paused["execution_id"]) in named, f"{step} waits, and the state of the pipeline names as waiting: {named}"

    # The portal: no production approval waits, so it says where the pipeline is paused.
    def reported() -> dict | None:
        body = _view(live)
        return body if body["release_approval"]["state"] == "paused_elsewhere" else None

    body = support.wait_until(reported, timeout=SHOWN_WITHIN_SECONDS, every=POLL_SECONDS)
    if not body:
        said = _view(live)["release_approval"]
        _holds_no_token(live, "what the portal says of the release while the pipeline is paused", said)
        pytest.fail(
            f"{step} waits in the pipeline for execution {paused['execution_id']}, no production approval does, and the portal does not say "
            f"that the pipeline is paused there (waited up to {SHOWN_WITHIN_SECONDS} seconds): it says {said['state']} ({said['detail']})"
            f"{_what_to_name(live, said['state'])}"
        )
    # The tokens are the pipeline's, and stay there: that of the step, and every other the state held. Asked first,
    # so that no message of a check that follows prints an answer that holds one.
    _holds_no_token(live, "the release read at a pause", body)
    approval = body["release_approval"]
    # The stages, the steps and the executions are the ones the state of the pipeline names, in its order, and nothing else is listed.
    listed = [(entry["stage"], entry["action"], entry["execution_id"]) for entry in approval["paused_at"]]
    assert listed == named and approval["paused_more"] == 0, (approval, named)
    for stage, action, _execution in named:
        assert stage in approval["detail"] and action in approval["detail"], (stage, action, approval["detail"])
    # The portal read the state of the pipeline, which held the token of the step: an answer could have carried it.
    live["shown"].add(paused["execution_id"])
    # Since when: the time the state of the pipeline gives for a step, and none where it gives none. The
    # portal makes no other request for a step it does not decide.
    for entry, in_the_state in zip(approval["paused_at"], elsewhere, strict=True):
        since, changed = entry["since"], in_the_state["changed_at"]
        if hasattr(changed, "timestamp"):
            assert since and abs(_seconds(since) - changed.timestamp()) <= 1.0, (
                f"the portal says {entry['stage']}/{entry['action']} waits since {since}, and the state of the pipeline says {changed}"
            )
        else:
            assert since is None, (
                f"the state of the pipeline holds no time for {entry['stage']}/{entry['action']}, and the portal says it waits since {since}"
            )
    since, changed = approval["paused_at"][named.index((*OTHER, paused["execution_id"]))]["since"], paused["changed_at"]
    # Nothing is offered, and nothing is shown to decide on.
    assert _offers_nothing(body), body
    # Everyone who reads the agent is told the same, whatever their role. Who does not read it is told nothing.
    unknown = _get(f"/agents/no-such-agent-{RUN}/evals/runs", people["security"])
    assert unknown[0] == 404, unknown
    told = {}
    for persona in (*MAY_DECIDE, *NO_ROLE_FOR_IT):
        reads = _get(f"/agents/{AGENT_ID}", people[persona])[0]
        status, answer = _get(f"/agents/{AGENT_ID}/evals/runs", people[persona])
        assert status == reads and status in (200, 404), (persona, reads, status)
        if status == 404:
            assert answer == unknown[1], (persona, answer)
            told[persona] = "does not read the agent"
            continue
        _holds_no_token(live, f"the release read of {persona} at a pause", answer)
        said = answer["release_approval"]
        assert said["state"] == "paused_elsewhere" and said["paused_at"] == approval["paused_at"], (persona, said)
        assert said["detail"] == approval["detail"] and _offers_nothing(answer), (persona, said)
        told[persona] = "the pause"
    # A decision that is sent all the same is refused as when nothing waits, and the sentence says where the
    # pipeline is paused. It names the execution at the step: that is not what makes it refused. The cell it
    # names is not shown while nothing waits to be decided: it is the cell the fleet's health lists the agent in.
    cell = _cell_of_the_agent(live)
    standing = _standing(live) if cell else {}
    deciders = [persona for persona in MAY_DECIDE if standing.get(persona) == "decides"]
    others = [persona for persona in MAY_DECIDE if standing.get(persona) == "another tenant"]
    refusals = {}
    decisions, not_sent = _decisions_at_a_pause(live) if cell else ([], [])
    if not_sent:
        live["say"](
            f"the fixture holds the receipt marker {RECEIPT_ACTION}: no approval is sent while the pipeline is paused at {step}, where the "
            "portal does not say whether an approval needs the statement that the evidence was reviewed. That an approval is refused at a "
            "pause is shown with the rejection alone"
        )
    for decision in decisions:
        path = f"/agents/{cell['agent_id']}/release/{decision}"
        sent = {
            "tenant_id": cell["tenant_id"],
            "environment": cell["environment"],
            "execution_id": paused["execution_id"],
            "reason": f"Live validation {MARKER}: a decision sent at a step that is not the portal's to decide.",
            "evidence_sha256": "0" * 64,
            "evidence_attested": True,
        }
        for persona in deciders[:1]:
            # Asked twice, so that the record of it can be shown to be one.
            for _ in range(2):
                status, answer = _post(path, people[persona], sent)
                _holds_no_token(live, "the refusal of a decision that was sent at a pause", answer)
                assert status == 409 and "REL-02-N" in json.dumps(answer), (decision, persona, status, answer)
                for stage, action, _execution in named:
                    assert stage in answer["detail"] and action in answer["detail"], (decision, stage, action, answer["detail"])
            refusals[decision] = answer["detail"]
        # Twins: a person whose role may not decide is refused by the first rule, and one who does not hold the
        # pipeline's tenant is answered as for a cell that is not configured. Neither is told of the pause.
        for persona in NO_ROLE_FOR_IT:
            status, answer = _post(path, people[persona], sent)
            _holds_no_token(live, "the refusal of a person whose role may not decide, sent at a pause,", answer)
            assert status == 403 and "REL-01-N" in json.dumps(answer) and "paused" not in json.dumps(answer), (decision, persona, status, answer)
        for persona in others:
            assert _post(path, people[persona], sent) == (404, NOT_FOUND), (decision, persona)
    # The refusal of a person who may decide is in the Workstream's history: once for each decision that was sent,
    # however often it was sent, with the sentence that was answered. The entry names no execution (none waits to be
    # decided). The record holds no approval token: not that of the step, and no other.
    recorded = []
    for persona in deciders[:1]:
        recorded = [
            event
            for event in _decisions(live)
            if f"{MARKER}-{persona}@" in (event.get("actor_label") or "") and event["outcome"] == "denied" and "REL-02-N" in event["reason"]
        ]
        # Asked before the entries are compared, with a message that would print them.
        _holds_no_token(live, "the record of a refusal at a pause", recorded)
        on_record = sorted((event["action"], event["reason"], event["execution_id"]) for event in recorded)
        expected = sorted((f"release_{decision}", sentence, None) for decision, sentence in refusals.items())
        assert on_record == expected, f"two refusals of each decision at a pause left the entries {on_record}"
    # Nothing of the portal answered the step: it waits as it did, for the same execution, with the token and the run it had.
    still = _other_waits(live, paused["execution_id"])
    assert still is not None and (still["token"], still["action_execution_id"]) == (paused["token"], paused["action_execution_id"]), (
        f"a request to the portal answered or replaced {step}"
    )
    live["report"]["checks"]["pause"] = {
        "step": step,
        "as_the_state_of_the_pipeline_names_it": [f"{stage}/{action}" for stage, action, _execution in named],
        "execution_id": paused["execution_id"],
        "started_by_this_run": paused["execution_id"] in live["started"],
        "since": since,
        "the_state_gives_a_time_for_the_step": hasattr(changed, "timestamp"),
        "detail": approval["detail"],
        "told": told,
        "refusals": refusals,
        "refusals_on_record": len(recorded),
        # The decisions that were not sent at the pause: an approval, on a fixture that holds the receipt marker.
        "not_sent": not_sent,
    }
    # The step is answered where such a step is answered: in the pipeline, by the operator. The portal then shows
    # the production approval of the same execution as waiting and lists nothing as paused. The checks that
    # follow are of that approval.
    execution_id = _let_on(live, still)
    assert execution_id == paused["execution_id"]
    shown = _shown(live, execution_id)["release_approval"]
    assert shown["state"] == "waiting" and shown["paused_at"] == [] and shown["paused_more"] == 0, shown
    live["report"]["checks"]["pause"]["then"] = "answered in the pipeline, and the portal showed the production approval of that execution as waiting"
    if not deciders:
        pytest.skip(
            f"the health of the fleet lists the agent {AGENT_ID} in no cell, or none of the run's people is known to decide a release of "
            f"this pipeline ({standing}): that a decision is refused while the pipeline is paused was not shown"
        )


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
    assert set(pending["cell"]) == {"tenant_id", "agent_id", "environment"}, pending
    # Since when it waits: the start of the approval's own action execution, which the state of the pipeline
    # names by its id and the pipeline service lists. The state itself holds no time for an approval that waits.
    began = _began_to_wait(live, waiting)
    assert pending["waiting_since"], (
        f"the portal shows no time for the approval that waits (its warnings: {body.get('warnings')}). "
        f"What the pipeline service lists of the approval's action execution, read with the Platform credentials: {began}"
    )
    if began.get("started") is not None:
        # The portal writes the time to the second.
        apart = _seconds(pending["waiting_since"]) - began["started"]
        assert abs(apart) <= 1.0, (
            f"the portal says the approval waits since {pending['waiting_since']}, {apart:+.0f} s from the start the pipeline service lists"
        )
    # A fixture holds a source and approvals, and no action that deploys: nothing was deployed before the approval,
    # and the portal says so. Null would say that it cannot be told, as when the pipeline's listing did not say
    # of what kind each action is.
    deployed = pending.get("deployed_before", "absent")
    assert deployed == [], f"the portal does not say that this execution deployed nothing before its approval: deployed_before is {deployed!r}"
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
    live["report"]["checks"]["pending_approval"] = {
        "shown": pending,
        "evidence": {key: evidence[key] for key in evidence if key != "not_included"},
        # Whether the two answers of the pipeline service agree on which run of the approval waits, and
        # whether the time the portal shows was held against the listing.
        "began_to_wait_as_the_pipeline_lists_it": began,
    }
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
            # person, or the pipeline takes none through the portal (the rule about a release receipt, which the check of
            # it holds to the fixture). (A pipeline that cells of several tenants name is decided only by somebody who
            # holds them all.)
            assert approval["can_reject"] is True and approval["reject_refusal"] is None, (persona, approval)
            assert approval["can_approve"] is (approval["approve_refusal"] is None), (persona, approval)
            assert approval["can_approve"] or any(rule in approval["approve_refusal"] for rule in ("REL-03-N", RECEIPT_RULE)), (persona, approval)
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
    # Of a pipeline that takes its approval only with a release receipt no approval is taken at all, and that rule
    # is asked before this one: what the fixture declares says which of the two refuses here. On a fixture with the
    # marker each of these approvals is sent only after the portal's own answer said that the statement is required.
    rule = RECEIPT_RULE if live["receipt"] else "REL-04-N"
    for attested in (None, False, None):
        status, answer = _decide(live, "approve", decider, waiting["execution_id"], reason, attested)
        assert status == 403 and rule in json.dumps(answer), (attested, status, answer)
    _still_waits(live, waiting)
    # These refusals are of a person who has a part in the release, so they are in its history: once for the
    # person, the rule, the decision that was asked for and the execution that waits, however often they
    # are asked for and whatever execution the request names. A history is never shortened, so a person
    # must not be able to fill it.
    mine = [event for event in _decisions(live) if f"{MARKER}-{decider}@" in (event.get("actor_label") or "") and event["outcome"] == "denied"]
    # A refusal from while the pipeline was paused at a step the portal does not decide names no execution: none waited.
    made_up = [event for event in mine if event["execution_id"] not in (waiting["execution_id"], None)]
    assert not made_up, "a refusal is on record under an execution the request made up"
    here = [event for event in mine if event["execution_id"] == waiting["execution_id"]]
    by_rule = {name: sorted(event["action"] for event in here if name in event["reason"]) for name in ("REL-02-N", rule)}
    assert by_rule[rule] == ["release_approve"], f"three refusals of one approval left the entries {by_rule[rule]}"
    assert by_rule["REL-02-N"] == ["release_approve", "release_reject"], f"two refusals of each decision left the entries {by_rule['REL-02-N']}"
    live["report"]["checks"]["recorded_refusals"] = by_rule


def test_the_proposer_of_an_approved_change_cannot_approve_its_release(live):
    # The rule about a release receipt is asked before this one, and refuses everybody: the proposer is told that sentence.
    _takes_no_approval(live, "that the proposer of an approved change is refused the approval, and a second person is not,")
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
    assert approval, "the proposer of an approved change is told that the approval is theirs to give"
    assert "REL-03-N" in approval["approve_refusal"], (
        f"the proposer of an approved change is refused the approval, and not by the rule about the proposer: {approval['approve_refusal']}"
        f"{_receipt_rule_without_the_marker(live, [approval['approve_refusal']])}"
    )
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
    _takes_no_approval(live, "that an approval is taken, and that the pipeline is told with the portal's summary and by its role,")
    waiting = _pending(live)
    deciders = _deciders(live)

    # Somebody an approval is open to: not the proposer of a change that was approved for the Workstream. The portal
    # keeps what it read of a pipeline for half a minute, so a fixture that was changed a moment ago is given that long.
    def read() -> dict:
        return {persona: _shown(live, waiting["execution_id"], persona)["release_approval"] for persona in deciders}

    def open_to_somebody() -> dict | None:
        told = read()
        return told if any(approval["can_approve"] for approval in told.values()) else None

    told = support.wait_until(open_to_somebody, timeout=SHOWN_WITHIN_SECONDS, every=POLL_SECONDS) or read()
    open_to = [persona for persona in deciders if told[persona]["can_approve"]]
    refusals = {persona: told[persona]["approve_refusal"] for persona in deciders}
    # (The fixture declares no receipt marker, or this check would have been skipped.)
    assert open_to, f"an approval is open to none of those who may decide: {refusals}{_receipt_rule_without_the_marker(live, refusals.values())}"
    decider = open_to[0]
    status, me = _get("/users/me", live["people"][decider])
    assert status == 200, (status, me)
    reason = f"Live validation {MARKER}: approved by {decider}."
    cell, sent = _body(_shown(live, waiting["execution_id"]), waiting["execution_id"], reason, True)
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


def test_an_approval_of_a_pipeline_that_takes_it_only_with_a_release_receipt_is_refused_and_still_waits(live):
    if not RECEIPT:
        holds = f"the fixture holds the receipt marker {RECEIPT_ACTION}, so this run had no production approval taken, and " if live["marker"] is not None else ""
        pytest.skip(
            f"{holds}PORTAL_RELEASE_RECEIPT is not set: that the portal takes no approval of a pipeline that takes its production approval "
            "only with a release receipt, and takes a rejection of it, was not shown"
        )
    waiting = _pending(live)
    execution_id = waiting["execution_id"]
    deciders = _deciders(live)

    # The read. Everybody who may decide is told that no approval is taken, by the rule about the receipt. The portal
    # keeps what it read of a pipeline for half a minute, so a fixture that was changed a moment ago is given that long.
    def read() -> dict:
        return {persona: _shown(live, execution_id, persona) for persona in deciders}

    def refused_to_all() -> dict | None:
        found = read()
        return found if all(RECEIPT_RULE in (body["release_approval"]["approve_refusal"] or "") for body in found.values()) else None

    found = support.wait_until(refused_to_all, timeout=SHOWN_WITHIN_SECONDS, every=POLL_SECONDS)
    if not found:
        told = read()
        _holds_no_token(live, "the release read of a pipeline that holds the receipt marker", told)
        said = {persona: (body["release_approval"]["can_approve"], body["release_approval"]["approve_refusal"]) for persona, body in told.items()}
        pytest.fail(
            f"the fixture declares the action {RECEIPT_ACTION} with the variable {support.RELEASE_RECEIPT_VARIABLE}, and the portal does not "
            f"refuse the approval by {RECEIPT_RULE} to everybody who may decide (waited up to {SHOWN_WITHIN_SECONDS} seconds): {said}"
        )
    # The token of the approval is the pipeline's, and stays there. Asked first, so that no message of a check that
    # follows prints an answer that holds it.
    _holds_no_token(live, "the release read of a pipeline that holds the receipt marker", found)
    sentences = set()
    for persona, body in found.items():
        approval, pending = body["release_approval"], body["pending_approval"]
        # The approval waits, and is shown with its evidence as for any pipeline: what is refused is the approval alone.
        assert approval["state"] == "waiting" and approval["detail"] is None, (persona, approval)
        assert pending["execution_id"] == execution_id and body["release_evidence"]["evidence_sha256"], (persona, pending)
        assert approval["can_approve"] is False, (persona, approval)
        # A rejection is the safe direction, and stays open.
        assert approval["can_reject"] is True and approval["reject_refusal"] is None, (persona, approval)
        # The portal read the declaration: it does not say that it could not.
        unread = [warning for warning in body.get("warnings") or [] if "declaration" in warning]
        assert not unread, (persona, unread)
        sentences.add(approval["approve_refusal"])
    assert len(sentences) == 1, f"those who may decide are told different sentences: {sentences}"
    sentence = sentences.pop()
    # The function. An approval that is sent all the same is refused with that sentence: 403, which is the answer for a
    # pipeline of this kind (409 says that the declaration does not tell, 502 that it could not be read). Sent twice
    # by each, never attested (`_never_attested`) and only after the portal's own answer said that the statement is
    # required (`_requires_the_statement`), so that nothing this run sends can be taken as a production approval.
    reason = f"Live validation {MARKER}: an approval of a pipeline that takes it only with a release receipt."
    refused = {}
    for persona in deciders:
        for _ in range(2):
            status, answer = _decide(live, "approve", persona, execution_id, reason)
            _holds_no_token(live, "the refusal of an approval by the rule about a release receipt", answer)
            assert status == 403 and answer["detail"] == sentence, (persona, status, answer)
        refused[persona] = status
    # Nothing was answered: the approval waits as it did, for the same execution, with the token and the run it had.
    still = _waiting(live, execution_id)
    assert still is not None and (still["token"], still["action_execution_id"]) == (waiting["token"], waiting["action_execution_id"]), (
        "a refused approval decided or replaced the approval"
    )
    # The action behind the approval, which an approval would have started, ran in no execution of it.
    ran = _ran_in(live, execution_id)
    assert ran is None or RECEIPT_ACTION not in ran, f"an approval was refused and the pipeline lists a run of {RECEIPT_ACTION}: {ran}"
    # On record once for each person, as a refusal of somebody who has a part in the release, under the execution
    # that waits. And nothing in the history says that an approval of this execution was taken or sent on.
    history = _decisions(live)
    _holds_no_token(live, "the history of the release", history)
    for persona in deciders:
        mine = [event for event in history if f"{MARKER}-{persona}@" in (event.get("actor_label") or "") and RECEIPT_RULE in event["reason"]]
        on_record = [(event["action"], event["outcome"], event["execution_id"], event["reason"]) for event in mine]
        assert on_record == [("release_approve", "denied", execution_id, sentence)], f"the refusals of {persona} left the entries {on_record}"
    taken = [event for event in history if event["execution_id"] == execution_id and event["action"] == "release_approve" and event["outcome"] != "denied"]
    assert not taken, f"the history holds {len(taken)} entries of an approval of this execution that was not refused"
    live["report"]["checks"]["receipt"] = {
        "marker": RECEIPT_ACTION,
        "sentence": sentence,
        "refused": refused,
        "the_approval_still_waits_with_the_run_it_had": True,
        "ran_in_the_execution": ran if ran is not None else "these credentials may not list the action executions",
        # The rejection that follows is of this execution: a rejection is what the portal takes of such a pipeline.
        "execution_id": execution_id,
    }


def test_a_rejection_fails_the_execution_and_is_on_record_like_an_approval(live):
    # Twin of the approval: a rejection, of a new execution that this run starts. Where an approval still
    # waits (the approval before it was not taken), that one is rejected: it holds the stage, and an
    # execution that is started behind it would wait before the stage and never reach an approval of its own.
    held = _waiting(live)
    execution_id = held["execution_id"] if held else _start(live)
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
        # False: an approval still waited, and it was that one that was rejected; or an execution that waited at
        # the fixture's step before the stage of the approval was let on, and none was started.
        "of_an_execution_started_for_it": held is None and execution_id in live["started"],
        "of_a_fixture_with_the_receipt_marker": live["marker"] is not None,
    }
    if live["marker"] is not None:
        # A rejection is what the portal takes of such a pipeline, and it is final for the execution. The action
        # behind the approval did not run: nothing an approval would have started was started.
        ran = _ran_in(live, execution_id)
        assert ran is None or RECEIPT_ACTION not in ran, f"the execution was rejected and the pipeline lists a run of {RECEIPT_ACTION}: {ran}"
        live["report"]["checks"]["rejection"]["ran_in_the_execution"] = ran if ran is not None else "these credentials may not list the action executions"


def test_the_release_role_may_answer_this_approval_and_no_other_and_cannot_change_a_pipeline(live):
    """Asked of IAM, which evaluates the role's policies and calls nothing with the role."""
    role = _release_role_arn(live)
    partition, account = role.split(":")[1], role.split(":")[4]
    pipeline = f"arn:{partition}:codepipeline:{REGION}:{account}:{PIPELINE}"
    iam = live["session"].client("iam")

    def decision(action: str, resource: str) -> str:
        try:
            return support.simulated(iam, role, action, resource)
        except Exception as error:  # noqa: BLE001 - what the operator may not ask is said, everything else is raised
            if support.error_code(error) not in NOT_ALLOWED_TO_ASK:
                raise
            pytest.skip("these credentials may not ask IAM to evaluate the role's policies (iam:SimulatePrincipalPolicy): what the role may do was not shown")

    may = {
        "answer this approval": ("codepipeline:PutApprovalResult", f"{pipeline}/{STAGE}/{ACTION}"),
        "read the pipeline's state": ("codepipeline:GetPipelineState", pipeline),
        # Before an approval the function reads whether the pipeline takes it only with a release receipt.
        "read the pipeline's declaration": ("codepipeline:GetPipeline", pipeline),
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
    if OTHER is not None:
        # The step this run answers in the pipeline itself is not the portal's to answer.
        may_not["answer the fixture's manual approval that is not its production approval"] = (
            "codepipeline:PutApprovalResult",
            f"{pipeline}/{OTHER[0]}/{OTHER[1]}",
        )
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
    open_now = {entry["token"] for entry in support.approvals_that_wait(live["pipelines"], PIPELINE)}
    tokens = sorted(token for token in live["tokens"] if token and token not in open_now)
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
    live["report"]["checks"]["approvals_the_portal_showed"] = len(live["shown"])
    if not live["shown"]:
        # The portal never read the pipeline's state for this agent, so it never held a token: that no
        # answer carried one then says nothing about a deployment that does read it.
        pytest.skip(
            f"the portal showed no approval of the pipeline in any of its {len(_ANSWERS)} answers of this run, so it held no "
            "token an answer could have carried: that no answer holds one was not shown"
        )
