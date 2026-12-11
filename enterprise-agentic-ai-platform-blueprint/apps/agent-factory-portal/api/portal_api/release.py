# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Release approval: the production approval of a Workload pipeline, and who may answer it. Pure, no AWS call.

A Workload pipeline stops before production at a manual approval. With
release approval switched on, a person answers it in the portal, with a
reason and beside the evidence of the release, and a function with a role of
its own hands the pipeline that answer. This module holds what the two sides
share: the read API, which shows the approval that waits and says what the
caller may do about it, and the release approval function, which decides.

What is decided is named by configuration and never by the caller:

- the pipeline is the one the agent's cell names (``pipelineName``);
- the stage and the approval action are the ones the Workload pipeline gives
  its production approval: stage ``Prod``, action ``ProdGatewayApproval`` (a
  Workstream with a Tool Gateway) or ``ProdApproval`` (without one). The
  function's role can answer those two actions and no other.

A pipeline can also stand still at a manual approval that is not its
production approval: a hold, a hand-off, the review of a change set before
it is executed. The portal decides none of those. It says that the pipeline
is paused there, at which stage and at which action (``Pause``,
``ApprovalState.pauses``), so that a person is not told that nothing waits
while the pipeline waits for an answer that is given in the pipeline. Which
actions those are is read from the pipeline's state and is in no list here.

One kind of pipeline takes its production approval from one approver alone
and only with a release receipt as the approval's summary: a Workload
pipeline with the managed runtime canary. An approval given through the
portal would end such a release, so none is taken (REL-05). Which pipeline
is of that kind is read from its declaration (``declares_receipt``), when a
production approval waits and at no other time.

The rules, in the order they are applied. The first that fails decides.

- REL-01: the caller's role is ``approver``, ``security`` or ``platform``,
  and the caller holds the tenant of every cell that names the pipeline.
  ``platform`` holds every tenant. Usually one tenant: a pipeline that cells
  of two tenants name can be decided only by someone who holds both.
- REL-02: a production approval waits, and it is for the execution the caller
  reviewed. A decision is about what was shown, never about whatever waits
  when the request arrives.
- REL-05 (approve only): the pipeline does not take its production approval
  only with a release receipt, and that is known. The rule has the newest
  number and the third place: it is about the pipeline and holds for
  everybody, so a person is told of it before anything about their own part
  (REL-03) or about the gate (REL-04). A rejection is not asked: it fails
  the execution at the approval in every pipeline.
- REL-03 (approve only): the caller did not propose a change that was
  approved for the pipeline's Workstream in the last 30 days. Whoever
  proposed a change does not also approve the release that may carry it. The
  ``platform`` role does not bypass it. Anyone who may decide may reject.
- REL-04 (approve only): the ``EvaluationGate`` action of that execution
  succeeded. A pipeline that has no such action can be approved only when the
  caller states that the evidence was reviewed (``evidence_attested``).

``access_refusal`` holds REL-01. A caller it refuses has no part in the
release: nothing is read of the pipeline for such a caller and nothing is
written into its history. ``evaluate`` applies all five.

The read API also says since when the approval waits and what its execution
deployed before it. Neither is in the state of a pipeline: both are taken
from the action executions of the execution that waits (``waiting_run``,
``began_to_wait``, ``deployments_before``), as ``aws/pipeline_state`` read
them. No rule rests on either.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from portal_api.authorities import RELEASE_APPROVER_ROLES
from portal_api.config import Cell
from portal_api.mappers.common import iso, text

# The production approval of a Workload pipeline (``pipelines/workload-pipeline-stack.ts``). The
# stack names the same stage and the same two actions in the one statement that lets the release
# approval function answer an approval: keep the two alike.
APPROVAL_STAGE = "Prod"
APPROVAL_ACTIONS = ("ProdGatewayApproval", "ProdApproval")
# The action whose result an approval rests on.
GATE_ACTION = "EvaluationGate"
GATE_SUCCEEDED = "Succeeded"
# What the pipeline service calls an action that is running: an approval that waits is one.
IN_PROGRESS = "InProgress"
# What it calls an action that ended well, and the category of an action that deploys.
SUCCEEDED = "Succeeded"
DEPLOY_CATEGORY = "Deploy"
# An AWS CloudFormation action in this mode makes a change set and executes none: it deploys nothing.
CHANGE_SET_ONLY = ("CloudFormation", "CHANGE_SET_REPLACE")
# The environment of a cell that is production, as the cell configuration spells it.
PRODUCTION = "prod"
# What marks a pipeline that takes its production approval only with a release receipt, in its
# declaration. The managed runtime canary of a Workload pipeline
# (``pipelines/workload-pipeline-stack.ts``, ``runtimeCanary``) starts in the action
# ``CanaryDeploy``, which follows the production approval in the stage ``Prod``. That action
# takes the approval only when the IAM user the pipeline names gave it, once, with the pointer
# to the release receipt as its summary (``pipelines/runtime_canary_publication.py``,
# ``approved_pointer``), and fails the execution otherwise. The pipeline hands the action the id
# of its execution in this environment variable, and only with the managed canary.
RECEIPT_ACTION = "CanaryDeploy"
RECEIPT_VARIABLE = "CANARY_PIPELINE_EXECUTION_ID"
# The setting of an AWS CodeBuild action that lists its environment variables: a JSON text of a
# list of objects, each with a ``name`` (AWS CodePipeline user guide, the CodeBuild action).
ENVIRONMENT_SETTING = "EnvironmentVariables"

# The rules that refuse a caller for who the caller is: the role and the tenant, and having
# proposed a change that was approved. The other three refuse for what the pipeline is, or is
# at that moment, whoever asks. Every refusal's sentence ends with the id of its rule, so a front end that
# words a refusal tells the two apart by that id. One line, as a frozenset of rule ids, like the
# role lists of ``authorities.py``: the front end's tests can read it and hold their own list equal.
AUTHORITY_RULES = frozenset({"REL-01", "REL-03"})

ACTIONS = ("approve", "reject")
# The answer the pipeline is given for each, in the two words AWS CodePipeline takes.
PIPELINE_STATUS = {"approve": "Approved", "reject": "Rejected"}
# What the audit trail calls each. Not "approve" and "reject" (a registration's decisions), and
# not "release" (the release of a contained Runtime).
EVENT_ACTION = {"approve": "release_approve", "reject": "release_reject"}

# For how long the proposer of an approved change may not approve a release of its Workstream.
PROPOSER_WINDOW_DAYS = 30
REASON_MIN, REASON_MAX = 10, 500
# The summary the pipeline is given holds at most this much of the person's reason. The pipeline
# service takes 512 characters in all.
SUMMARY_REASON_MAX = 300
SUMMARY_MAX = 512

# A pipeline execution id, and the token of an approval, as the pipeline service writes them.
# ASCII only and applied with ``fullmatch``.
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
EXECUTION_ID_PATTERN = rf"^{_UUID}$"
_TOKEN = re.compile(_UUID, re.ASCII)
_EXECUTION_ID = re.compile(_UUID, re.ASCII)

# The name of a stage or of an action, as the pipeline service allows one: letters, digits and
# these four marks, at most 100 characters. A name of a pause is shown and recorded as that and
# nothing else, so it cannot carry a sentence of its own into an answer or into the audit trail.
MAX_NAME = 100
_NOT_IN_A_NAME = re.compile(r"[^A-Za-z0-9.@_-]", re.ASCII)
NOT_NAMED = "not named"
# The most manual approvals that are listed as pauses. A pipeline holds at most one execution in
# a stage, so more than a few at once is a pipeline with many stages that each stand still.
MAX_PAUSES = 20
# How many of them a sentence names. The rest are counted.
MAX_PAUSES_NAMED = 3

ROLE_REFUSED = (
    "a release decision requires the approver, security or platform role; principal holds '{role}' (REL-01-N)"
)
TENANT_REFUSED = (
    "a release decision needs the tenant of the agent's cell, and of every other cell that uses the same "
    "pipeline; the principal does not hold them all (REL-01-N)"
)
NOTHING_WAITS = "no production approval of this agent's pipeline waits for a decision (REL-02-N)"
# The same refusal, said of a pipeline that is paused at a manual approval the portal does not
# decide. ``nothing_waits`` puts the two together.
NOTHING_WAITS_PAUSED = (
    "no production approval of this agent's pipeline waits for a decision; the pipeline is paused at {where}, "
    "which {verb} answered in the pipeline and not in the portal (REL-02-N)"
)
PAUSED_AT = "the manual approval {action} in stage {stage}"
PAUSED_MORE = "{count} more"
ANOTHER_EXECUTION = (
    "the production approval that waits is for another execution than the one that was reviewed; "
    "read the release evidence again (REL-02-N)"
)
NOT_DECIDABLE = (
    "a production approval of this agent's pipeline is in progress and cannot be decided here: the pipeline "
    "gives no token for it, or more than one waits; decide it in the AWS CodePipeline console (REL-02-N)"
)
# The pipeline said so when it was handed the decision: somebody answered first, or it expired.
ANSWERED_MEANWHILE = (
    "the production approval was answered or has expired since it was read ({code}); nothing was decided by "
    "this request; read the release evidence again (REL-02-N)"
)
# The id of a refusal's rule, where every sentence above and below puts it: at its end.
_RULE_AT_THE_END = re.compile(r"\((REL-[0-9]{2}-[A-Z])\)\Z", re.ASCII)
PROPOSER_REFUSED = (
    f"the proposer of a change that was approved for this Workstream in the last {PROPOSER_WINDOW_DAYS} days "
    "cannot approve its release; another person approves, and the proposer may still reject (REL-03-N)"
)
PROPOSERS_NOT_KNOWN = (
    f"who proposed the changes that were approved for this Workstream in the last {PROPOSER_WINDOW_DAYS} days "
    "could not be established, so no approval can be taken; a rejection can (REL-03-N)"
)
GATE_NOT_READ = (
    "the evaluation gate of this execution could not be read, so no approval can be taken; a rejection can (REL-04-N)"
)
GATE_DID_NOT_RUN = (
    "the evaluation gate did not run in this execution; an approval needs it to have succeeded (REL-04-N)"
)
GATE_NOT_SUCCEEDED = (
    "the evaluation gate of this execution is {status}; an approval needs it to have succeeded (REL-04-N)"
)
NOT_ATTESTED = (
    "this pipeline has no evaluation gate, so an approval needs evidence_attested: the person states that "
    "the evidence was reviewed (REL-04-N)"
)
# Said to everybody who may decide, whoever they are: it is the pipeline that takes no approval
# from the portal. Neither sentence sends a person to the pipeline's console to approve there:
# only the approver the pipeline names can, and only with the receipt.
RECEIPT_REQUIRED = (
    "this pipeline's canary takes a production approval only from the approver the pipeline names, with the "
    "release receipt as its summary; an approval given here would fail the execution, so none can be taken; "
    "a rejection can (REL-05-N)"
)
RECEIPT_NOT_KNOWN = (
    "whether this pipeline takes its production approval only with a release receipt is not known, so no "
    "approval can be taken; a rejection can (REL-05-N)"
)


@dataclass(frozen=True)
class Waiting:
    """A production approval that waits for an answer. It holds no token."""

    stage: str
    action: str
    execution_id: str
    # When the approval began to wait, ISO-8601 in UTC: the start of its action execution
    # (``waiting_run``). The state of a pipeline holds no time for an approval that still waits,
    # so this is None as the state is read, and stays None when the action executions of the
    # execution were not read or do not hold the approval.
    waiting_since: str | None
    # The id of the approval's action execution, as the state names it. It is no token: it
    # answers nothing, and only tells this run of the approval from an earlier one of the same
    # execution (a stage that was retried).
    action_execution_id: str | None = None


@dataclass(frozen=True)
class Pause:
    """A manual approval that waits and is not the pipeline's production approval. It holds no token.

    The portal decides none of these: the release approval function's role
    can answer the two production approvals and no other action, and no
    rule lets a caller name another one. A pause is read so that it can be
    said, and for nothing else.
    """

    stage: str
    action: str
    # The execution the stage holds, as the state names it. None when the state names none.
    execution_id: str | None = None
    # Since when it waits, ISO-8601 in UTC, when the state says so. It usually does not: the
    # state held no time for a manual approval that still waited when that was measured on a
    # deployed pipeline (2026-11-30, the production approval). No other request is made for it.
    since: str | None = None


@dataclass(frozen=True)
class ActionRun:
    """One action execution of a pipeline execution, as far as release approval reads it."""

    stage: str | None
    action: str | None
    status: str | None  # the pipeline service's word: InProgress | Succeeded | Failed | Abandoned
    started: dt.datetime | None = None
    updated: dt.datetime | None = None
    run_id: str | None = None  # the id of the action execution
    # The pipeline service's category of the action: Source, Build, Test, Deploy, Approval,
    # Invoke or Compute. None when the action execution does not say.
    category: str | None = None
    provider: str | None = None  # for example CloudFormation, CodeBuild, Manual
    # The account of the role the action ran with, which is the account it acted in.
    account: str | None = None
    # True when the action names no role: the pipeline's own role ran it, in the pipeline's own
    # account. False with no account: it names a role whose account could not be read.
    own_role: bool = False
    mode: str | None = None  # of an AWS CloudFormation action: its ActionMode
    stack: str | None = None  # of an AWS CloudFormation action: the stack it names
    summary: str | None = None  # of the evaluation gate: what it reported of its run


@dataclass(frozen=True)
class ActionRuns:
    """The action executions of one pipeline execution, in the order the service listed them."""

    runs: tuple[ActionRun, ...] = ()
    # False when the list was not read to its end: an action execution can then be missing from it.
    complete: bool = True


@dataclass(frozen=True)
class ApprovalState:
    """What a pipeline's state says about its production approval."""

    waiting: Waiting | None
    # An approval of one of the two names is in progress and cannot be decided through the
    # portal: the state holds no token for it or names no execution, or more than one waits.
    undecidable: bool = False
    # The pipeline has an action named ``EvaluationGate``, whether it has run or not.
    has_gate: bool = False
    # The manual approvals in progress that are not one of the two production approvals, in the
    # order the state lists its stages and their actions: at most ``MAX_PAUSES``. They are read
    # whether a production approval waits or not. What is said of them when one does is the
    # caller's to decide: the read API says a pause only when no production approval waits.
    pauses: tuple[Pause, ...] = ()
    # How many more there are than ``pauses`` lists.
    pauses_more: int = 0


@dataclass(frozen=True)
class GateRun:
    """The newest run of the ``EvaluationGate`` action in one execution, as far as it was read."""

    found: bool  # the action ran, or is running, in that execution
    status: str | None = None  # the pipeline service's own word: InProgress | Succeeded | Failed | Abandoned
    summary: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    # False when the actions of the execution were not read to their end: the newest run is then not known.
    complete: bool = True

    @property
    def succeeded(self) -> bool:
        return self.complete and self.found and self.status == GATE_SUCCEEDED


def _part(value: Any) -> Mapping[str, Any]:
    """A part of the state as a mapping. Anything else reads as a part that holds nothing."""
    return value if isinstance(value, Mapping) else {}


def _parts(value: Any) -> list[Mapping[str, Any]]:
    return [item for item in value if isinstance(item, Mapping)] if isinstance(value, (list, tuple)) else []


def _in_progress_approvals(state: Mapping[str, Any]) -> list[tuple[str, str, Any, Mapping[str, Any]]]:
    """Every approval of the two names that is in progress: (stage, action, the stage's execution, the action's run)."""
    found = []
    for stage in _parts(_part(state).get("stageStates")):
        if stage.get("stageName") != APPROVAL_STAGE:
            continue
        execution = _part(stage.get("latestExecution")).get("pipelineExecutionId")
        for action in _parts(stage.get("actionStates")):
            latest = _part(action.get("latestExecution"))
            if action.get("actionName") in APPROVAL_ACTIONS and latest.get("status") == IN_PROGRESS:
                found.append((APPROVAL_STAGE, str(action["actionName"]), execution, latest))
    return found


def _token_of(run: Mapping[str, Any]) -> str | None:
    token = run.get("token")
    return token if isinstance(token, str) and _TOKEN.fullmatch(token) else None


def _name(value: Any) -> str:
    """A stage's or an action's name as plain text: the characters the pipeline service allows, at most 100."""
    kept = _NOT_IN_A_NAME.sub("", value)[:MAX_NAME] if isinstance(value, str) else ""
    return kept or NOT_NAMED


def _other_approvals(state: Mapping[str, Any]) -> list[Pause]:
    """Every manual approval in progress that is not one of the two production approvals, in the state's order.

    The state of a pipeline does not say which category an action is of.
    What marks a manual approval that waits is that its latest run is in
    progress and holds a token: the pipeline service issues one for an open
    approval request and for no other action (AWS CodePipeline API
    reference, ``ActionExecution``). Only whether that member is there is
    looked at. Its value is not read here, so nothing of it can be kept,
    compared, logged or handed on, and ``approval_token`` never returns it:
    that function looks at the two production approvals alone.

    The names are the state's own, whatever they are: no name of such an
    action is written in this module. A pipeline that runs its executions
    in parallel gives no token in its state, so a pause of such a pipeline
    is not seen here.
    """
    found: list[Pause] = []
    for stage in _parts(_part(state).get("stageStates")):
        stage_name = stage.get("stageName")
        execution = _part(stage.get("latestExecution")).get("pipelineExecutionId")
        if not isinstance(execution, str) or not _EXECUTION_ID.fullmatch(execution):
            execution = None
        for action in _parts(stage.get("actionStates")):
            latest = _part(action.get("latestExecution"))
            if latest.get("status") != IN_PROGRESS or "token" not in latest:
                continue
            if stage_name == APPROVAL_STAGE and action.get("actionName") in APPROVAL_ACTIONS:
                continue
            changed = latest.get("lastStatusChange")
            found.append(
                Pause(
                    stage=_name(stage_name),
                    action=_name(action.get("actionName")),
                    execution_id=execution,
                    since=iso(changed) if isinstance(changed, dt.datetime) else None,
                )
            )
    return found


def approval_state(state: Mapping[str, Any]) -> ApprovalState:
    """What the answer of ``GetPipelineState`` says about the production approval. Nothing of the token is kept.

    An approval waits when the pipeline has one in-progress action of the two
    names in the stage ``Prod``, the stage names the execution it is for, and
    the action holds a token (the pipeline service asks for it with the
    answer). An approval that is in progress without those cannot be decided
    through the portal, and neither can two at once: which one a decision
    would be for is not the caller's to say. A pipeline that runs its
    executions in parallel gives no token in its state (AWS CodePipeline API
    reference, ``PutApprovalResult``).

    Since when it waits is not read here. The state holds no time for an
    approval that still waits: measured on a deployed pipeline on
    2026-11-30, its latest execution said ``InProgress`` and held no
    ``lastStatusChange``, which comes with the decision. The time is the
    start of the approval's action execution (``waiting_run``,
    ``began_to_wait``), which the state names by its id.

    The manual approvals that wait and are not the production approval are
    read from the same answer (``_other_approvals``) and returned beside
    it, whether a production approval waits or not.
    """
    has_gate = any(
        action.get("actionName") == GATE_ACTION
        for stage in _parts(_part(state).get("stageStates"))
        for action in _parts(stage.get("actionStates"))
    )
    others = _other_approvals(state)
    pauses, more = tuple(others[:MAX_PAUSES]), max(len(others) - MAX_PAUSES, 0)
    running = _in_progress_approvals(state)
    if not running:
        return ApprovalState(None, False, has_gate, pauses, more)
    stage, action, execution, run = running[0]
    if len(running) > 1 or not isinstance(execution, str) or not execution or _token_of(run) is None:
        return ApprovalState(None, True, has_gate, pauses, more)
    waiting = Waiting(stage, action, execution, None, text(run.get("actionExecutionId")))
    return ApprovalState(waiting, False, has_gate, pauses, more)


def approval_token(state: Mapping[str, Any], waiting: Waiting) -> str | None:
    """The token of the approval that waits, from the same answer ``approval_state`` read it from.

    Only the release approval function asks for it, in the request that
    decides, and hands it to the pipeline service and to nothing else: it is
    in no answer, no log line and no audit event.
    """
    for stage, action, execution, run in _in_progress_approvals(state):
        if (stage, action, execution) == (waiting.stage, waiting.action, waiting.execution_id):
            return _token_of(run)
    return None


# --- what the declaration of the pipeline says -----------------------------------------------------


def _names_the_receipt(setting: Any) -> bool | None:
    """Whether the environment variables of an action name ``RECEIPT_VARIABLE``. ``None``: they cannot be read.

    ``setting`` is the action's ``EnvironmentVariables`` as the service
    returns it: a JSON text of a list of objects, each with a ``name``.
    Anything else is not read as a list that holds no such name.
    """
    if not isinstance(setting, str):
        return None
    try:
        variables = json.loads(setting)
    except (ValueError, RecursionError):
        return None
    if not isinstance(variables, list):
        return None
    names = [variable.get("name") if isinstance(variable, Mapping) else None for variable in variables]
    if not all(isinstance(name, str) for name in names):
        return None
    return RECEIPT_VARIABLE in names


def declares_receipt(declaration: Any) -> bool | None:
    """Whether the pipeline takes its production approval only with a release receipt. ``None``: not known.

    ``declaration`` is the answer of ``GetPipeline``. Nothing of it is
    kept: not a role, not a bucket, not a setting of any action.

    - ``True``: the stage ``Prod`` has an action named ``CanaryDeploy``
      whose environment variables name ``CANARY_PIPELINE_EXECUTION_ID``.
      That is the managed runtime canary of a Workload pipeline, which
      takes the approval only from the approver the pipeline names and
      only with the release receipt as its summary.
    - ``False``: the declaration was read and holds no such action: no
      stage ``Prod``, no action of that name in it, or one that has no
      environment variables or none of that name. An action of that name
      in another stage does not count, and neither does the variable on
      another action: the canary that reads the approval is that action
      of that stage.
    - ``None``: it cannot be told. The answer is not a declaration as
      the service describes one (no pipeline, no list of stages, a stage
      or an action of the stage ``Prod`` that is no object or has no
      name), or the environment variables of that action are there and
      cannot be read. Never read as ``False``: an approval of a pipeline
      that may be of this kind is not taken.
    """
    pipeline = declaration.get("pipeline") if isinstance(declaration, Mapping) else None
    stages = pipeline.get("stages") if isinstance(pipeline, Mapping) else None
    if not isinstance(stages, list) or not all(isinstance(stage, Mapping) for stage in stages):
        return None
    found = False
    for stage in stages:
        if not isinstance(stage.get("name"), str):
            return None
        if stage["name"] != APPROVAL_STAGE:
            continue
        actions = stage.get("actions")
        if not isinstance(actions, list) or not all(isinstance(action, Mapping) for action in actions):
            return None
        for action in actions:
            if not isinstance(action.get("name"), str):
                return None
            if action["name"] != RECEIPT_ACTION:
                continue
            settings = action.get("configuration")
            if settings is None:
                continue
            if not isinstance(settings, Mapping):
                return None
            if ENVIRONMENT_SETTING not in settings:
                continue
            named = _names_the_receipt(settings[ENVIRONMENT_SETTING])
            if named is None:
                return None
            found = found or named
    return found


def structure_version(value: Any) -> int | None:
    """The version of a pipeline's structure as the pipeline service counts it. ``None``: no such number.

    A whole number: the service gives a new pipeline the version 1 and adds
    one with every update (AWS CodePipeline API reference,
    ``PipelineDeclaration``). A text or a truth value is none.
    """
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def version_of_state(state: Any) -> int | None:
    """The version of the pipeline whose state the answer of ``GetPipelineState`` is (``pipelineVersion``)."""
    return structure_version(_part(state).get("pipelineVersion"))


def version_declared(declaration: Any) -> int | None:
    """The version of the pipeline that the answer of ``GetPipeline`` declares (``pipeline.version``)."""
    return structure_version(_part(_part(declaration).get("pipeline")).get("version"))


def receipt_as_declared(
    needs_receipt: bool | None, state_version: int | None, declared_version: int | None
) -> bool | None:
    """What the declaration says about the receipt, when it declares the pipeline whose state was read.

    The release approval function reads the state of the pipeline, which
    holds the approval that waits and its token, and after it the
    declaration. A pipeline that was updated between the two reads is
    decided on neither: what a later version declares says nothing about
    the approval that waits in the version before it. So what the
    declaration says (``declares_receipt``) counts only when both answers
    name the same version. When they name different ones, or one of them
    names none, it is not known (``None``), which refuses an approval like
    a declaration that does not tell (``receipt_refusal``).

    Only the function compares. The read API offers what it read and
    decides nothing: the function reads both again and decides on those.
    """
    if state_version is None or declared_version is None or state_version != declared_version:
        return None
    return needs_receipt


# --- what the action executions of the execution that waits say -----------------------------------


def _began(run: ActionRun) -> float:
    return run.started.timestamp() if run.started is not None else float("-inf")


def waiting_run(listing: ActionRuns, waiting: Waiting) -> ActionRun | None:
    """The action execution of the approval that waits, among those of its execution, or ``None``.

    The run of that action the state named by its id, when the list holds
    a run of that id. Otherwise the one run of that action that the list
    shows in progress: the state may name no id, and that the two answers
    of the service give one action execution the same id is not written in
    its documentation. ``None`` when the list holds neither, and when two
    runs of the action are in progress and cannot be told apart. A stage
    that was retried leaves the earlier run of the approval in the list as
    one that ended: it is never taken, so a time is the time of the
    approval that waits now, or none.
    """
    named = [run for run in listing.runs if (run.stage, run.action) == (waiting.stage, waiting.action)]
    by_id = [run for run in named if waiting.action_execution_id and run.run_id == waiting.action_execution_id]
    found = by_id or [run for run in named if run.status == IN_PROGRESS]
    return found[0] if len(found) == 1 else None


def began_to_wait(run: ActionRun | None) -> str | None:
    """When the approval began to wait: the start of its action execution, ISO-8601 in UTC. ``None``: not known."""
    return iso(run.started) if run is not None and run.started is not None else None


def newest_gate(listing: ActionRuns) -> GateRun:
    """The newest run of the ``EvaluationGate`` action among the action executions of one execution.

    An execution can run the action more than once (a stage that was
    retried): the run that started last is the one that counts. The service
    does not say in which order it lists them, so the newest is known only
    when the list was read to its end (``GateRun.complete``).
    """
    runs = [run for run in listing.runs if run.action == GATE_ACTION]
    if not runs:
        return GateRun(found=False, complete=listing.complete)
    newest = max(runs, key=_began)
    return GateRun(
        found=True,
        status=newest.status,
        summary=newest.summary,
        started_at=iso(newest.started),
        finished_at=iso(newest.updated),
        complete=listing.complete,
    )


def deployments_before(listing: ActionRuns, approval: ActionRun | None) -> tuple[ActionRun, ...] | None:
    """The deployment actions of the execution that succeeded before its approval began to wait, oldest first.

    What a rejection does not take back: a rejection fails the execution at
    the approval, and the pipeline service undoes nothing that an earlier
    action did. A deployment action is one the pipeline service files under
    its category ``Deploy``. An AWS CloudFormation action that only makes a
    change set is left out: it deploys nothing until another action executes
    the change set. Whether a deployment changed anything is not known here:
    one that found nothing to change succeeds as well. A deployment that
    started after the approval began to wait is not among them, and one
    whose start the list does not say is: it succeeded, and nothing shows
    that it followed the approval.

    ``None`` says that it cannot be told, which is never the same as an
    empty answer: the list was not read to its end; it does not hold the
    approval, so nothing in it can be placed before it; or an action that
    succeeded before the approval does not say which category it is of.

    Not among them, by what this reads: what a build, test, invoke or
    compute action did. Such an action runs the pipeline's own code (the
    synth, the publishing of the release's files, a gate), and what that
    code wrote, and where, is not in the pipeline service's record of it.
    """
    if approval is None or approval.started is None or not listing.complete:
        return None
    found: list[ActionRun] = []
    for run in listing.runs:
        if run is approval or run.status != SUCCEEDED:
            continue
        if run.started is not None and run.started > approval.started:
            continue
        if run.category is None:
            return None
        if run.category != DEPLOY_CATEGORY or (run.provider, run.mode) == CHANGE_SET_ONLY:
            continue
        found.append(run)
    return tuple(sorted(found, key=_began))


# --- the cells a pipeline belongs to --------------------------------------------------------------


def cell_named(cells: Iterable[Cell], tenant_id: str, agent_id: str, environment: str) -> Cell | None:
    """The configured cell with this tenant, agent id and environment, or ``None``."""
    for cell in cells:
        if (cell.tenant_id, cell.agent_id, cell.environment) == (tenant_id, agent_id, environment):
            return cell
    return None


def pipeline_tenants(cells: Iterable[Cell], pipeline_name: str | None) -> frozenset[str]:
    """The tenants of every configured cell that names this pipeline. Empty for no pipeline."""
    if not pipeline_name:
        return frozenset()
    return frozenset(cell.tenant_id for cell in cells if cell.pipeline_name == pipeline_name)


def pipeline_workstreams(cells: Iterable[Cell], pipeline_name: str | None) -> tuple[tuple[str, str], ...]:
    """The Workstreams this pipeline releases: the (tenant, agent id) of every cell that names it, each once."""
    if not pipeline_name:
        return ()
    return tuple(sorted({(cell.tenant_id, cell.agent_id) for cell in cells if cell.pipeline_name == pipeline_name}))


def workstream_accounts(cells: Iterable[Cell], tenant_id: str, agent_id: str) -> tuple[frozenset[str], frozenset[str]]:
    """The accounts of one Workstream's production cells, and those of its nonproduction cells.

    From the portal's cell configuration, which is the operator's. Both are
    empty for a Workstream with no configured cell, and the first is empty
    for one whose production cell is not configured: the portal then does
    not know which account is production.
    """
    own = [cell for cell in cells if (cell.tenant_id, cell.agent_id) == (tenant_id, agent_id)]
    production = frozenset(cell.account_id for cell in own if cell.environment == PRODUCTION)
    return production, frozenset(cell.account_id for cell in own if cell.environment != PRODUCTION)


# --- the rules ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReleaseDecision:
    allowed: bool
    reason: str
    # The HTTP status of a refusal: 403, or 409 when the state of the pipeline is what refuses.
    status: int = 200


def _deny(status: int, reason: str) -> ReleaseDecision:
    return ReleaseDecision(False, reason, status)


def role_refusal(*, action: str, role: str, principal_id: str) -> ReleaseDecision | None:
    """The refusal for a caller whose role may not decide a release, or ``None``. Needs nothing looked up."""
    if action not in ACTIONS:
        return _deny(403, f"unknown action '{action}' - fail closed")
    if not principal_id or not role:
        return _deny(403, "missing or incomplete principal - fail closed")
    if role not in RELEASE_APPROVER_ROLES:
        return _deny(403, ROLE_REFUSED.format(role=role))
    return None


def tenant_refusal(
    *, pipeline_tenants: Iterable[str], held_tenants: Iterable[str], holds_all_tenants: bool
) -> ReleaseDecision | None:
    """The refusal for a caller who does not hold every tenant of the pipeline, or ``None``.

    A pipeline with no tenant at all is one no configured cell names: only
    a mistake reaches here with it, and it is refused.
    """
    wanted = set(pipeline_tenants)
    if not wanted:
        return _deny(403, "the tenant of the agent's pipeline cannot be determined - fail closed (REL-01-N)")
    if not holds_all_tenants and not wanted <= set(held_tenants):
        return _deny(403, TENANT_REFUSED)
    return None


def access_refusal(
    *,
    action: str,
    role: str,
    principal_id: str,
    pipeline_tenants: Iterable[str],
    held_tenants: Iterable[str],
    holds_all_tenants: bool,
) -> ReleaseDecision | None:
    """REL-01: the refusal for a caller who has no part in the releases of this pipeline, or ``None``."""
    return role_refusal(action=action, role=role, principal_id=principal_id) or tenant_refusal(
        pipeline_tenants=pipeline_tenants, held_tenants=held_tenants, holds_all_tenants=holds_all_tenants
    )


def paused_where(pauses: Iterable[Pause], more: int = 0) -> tuple[str, int]:
    """Where the pipeline is paused, as part of a sentence, and at how many manual approvals in all.

    The first ``MAX_PAUSES_NAMED`` by their action and stage, and the rest
    counted: "the manual approval A in stage S", "... and the manual
    approval B in stage T", "..., ... and 4 more". ``more`` is how many
    wait beyond those listed (``ApprovalState.pauses_more``).
    """
    listed = list(pauses)
    named = [PAUSED_AT.format(action=pause.action, stage=pause.stage) for pause in listed[:MAX_PAUSES_NAMED]]
    count = len(listed) + max(more, 0)
    if count > len(named):
        named.append(PAUSED_MORE.format(count=count - len(named)))
    return (named[0] if len(named) == 1 else f"{', '.join(named[:-1])} and {named[-1]}"), count


def nothing_waits(pauses: Iterable[Pause] = (), more: int = 0) -> str:
    """The refusal by REL-02 when no production approval waits, with where the pipeline is paused instead.

    Without a pause it is ``NOTHING_WAITS``. With one or more it names
    them (``paused_where``). The rule and the status are the same either
    way: the sentence ends with the rule's id, and a pause changes nothing
    about what may be decided.
    """
    listed = list(pauses)
    if not listed:
        return NOTHING_WAITS
    where, count = paused_where(listed, more)
    return NOTHING_WAITS_PAUSED.format(where=where, verb="is" if count == 1 else "are")


def refusal_rule(reason: str) -> str | None:
    """The id of the rule a refusal's sentence ends with, for example ``REL-02-N``. ``None``: it ends with none.

    Read at the end, where every refusal of this module puts it. A sentence
    that names a stage or an action of the pipeline can hold something
    shaped like an id before that, which is not the rule.
    """
    found = _RULE_AT_THE_END.search(reason)
    return found.group(1) if found else None


def pending_refusal(
    *,
    waiting_execution_id: str | None,
    undecidable: bool,
    reviewed_execution_id: str,
    pauses: Iterable[Pause] = (),
    pauses_more: int = 0,
) -> ReleaseDecision | None:
    """REL-02: an approval waits, it can be decided here, and it is for the execution the caller reviewed.

    ``pauses`` are the manual approvals at which the pipeline waits instead
    (``ApprovalState.pauses``). They are named in the refusal when nothing
    else waits, and decide nothing: with or without them the refusal is
    the same rule and the same status.
    """
    if waiting_execution_id is None:
        return _deny(409, NOT_DECIDABLE if undecidable else nothing_waits(pauses, pauses_more))
    if not reviewed_execution_id or reviewed_execution_id != waiting_execution_id:
        return _deny(409, ANOTHER_EXECUTION)
    return None


# What stands before the execution's id in what a refusal at a pause is on record under. No id of
# an execution begins with it (``EXECUTION_ID_PATTERN``).
PAUSED_RECORD = "paused:"


def recorded_for(*, waiting_execution_id: str | None, undecidable: bool, pauses: Iterable[Pause] = ()) -> str:
    """What a refusal is on record once under, beside the person, the decision and the rule.

    The execution whose production approval waits. While none waits and the
    pipeline is paused at another manual approval: the execution that the
    first such step holds, marked as a pause (``PAUSED_RECORD``). A pause
    of a later execution is then on record again, and a refusal at a pause
    does not stand for one that follows while the production approval of
    the same execution waits. Otherwise the empty text: nothing waits at
    all, a production approval is in progress that cannot be decided here
    (it comes first, as in ``pending_refusal``), or the stage of the step
    names no execution. Every part is the pipeline's own word. None is the
    request's: a person could otherwise add a record with every execution
    id they make up.
    """
    if waiting_execution_id is not None:
        return waiting_execution_id
    first = next(iter(pauses), None)
    if undecidable or first is None or not first.execution_id:
        return ""
    return f"{PAUSED_RECORD}{first.execution_id}"


def receipt_refusal(*, needs_receipt: bool | None) -> ReleaseDecision | None:
    """REL-05, for an approval: the pipeline does not take its production approval only with a release receipt.

    ``needs_receipt`` is what the pipeline's declaration says
    (``declares_receipt``), or ``None`` when that is not known: then no
    approval is taken. The refusal is about the pipeline and is the same
    for everybody. A pipeline of that kind is refused with 403, like a
    gate that did not succeed: the release is as the person was shown
    it, and an approval of it is not taken here. One of which it is not
    known is refused with 409, like a gate whose runs do not tell. That
    is what the read API says of a declaration it could not read, and
    what the function answers for one that was read and does not tell.
    A read of the function's own that fails is no refusal by this rule:
    the function answers that the declaration could not be read.
    """
    if needs_receipt is None:
        return _deny(409, RECEIPT_NOT_KNOWN)
    if needs_receipt:
        return _deny(403, RECEIPT_REQUIRED)
    return None


def proposer_refusal(*, principal_id: str, approved_proposers: Iterable[str] | None) -> ReleaseDecision | None:
    """REL-03, for an approval: the caller is not the proposer of a change approved in the window.

    ``approved_proposers`` are the subjects of those proposers, or ``None``
    when they could not be established: then no approval is taken.
    """
    if approved_proposers is None:
        return _deny(409, PROPOSERS_NOT_KNOWN)
    if principal_id in set(approved_proposers):
        return _deny(403, PROPOSER_REFUSED)
    return None


def gate_refusal(*, has_gate: bool, gate: GateRun | None, evidence_attested: bool) -> ReleaseDecision | None:
    """REL-04, for an approval: the evaluation gate of the execution succeeded, or the evidence is attested.

    ``gate`` is the newest run of the gate in the execution, or ``None``
    when it was not read. The attestation counts only for a pipeline that
    has no such action: it never stands in for a gate that did not succeed.
    """
    if not has_gate:
        return None if evidence_attested else _deny(403, NOT_ATTESTED)
    if gate is None or not gate.complete:
        return _deny(409, GATE_NOT_READ)
    if not gate.found:
        return _deny(403, GATE_DID_NOT_RUN)
    if gate.status != GATE_SUCCEEDED:
        return _deny(403, GATE_NOT_SUCCEEDED.format(status=gate.status or "not known"))
    return None


def allow_reason(action: str, has_gate: bool) -> str:
    """What is recorded for a decision that is allowed: each rule that held, by its id."""
    held = (
        "by a person who holds the role and the pipeline's tenants (REL-01-P), for the execution that waits (REL-02-P)"
    )
    if action != "approve":
        return f"rejection of the production release {held}"
    gate = (
        "with the evaluation gate of that execution succeeded (REL-04-P)"
        if has_gate
        else "with the evidence attested, the pipeline having no evaluation gate (REL-04-P)"
    )
    return (
        f"approval of the production release {held}, who proposed no change that was approved for the "
        f"Workstream in the last {PROPOSER_WINDOW_DAYS} days (REL-03-P), {gate}, in a pipeline that asks for no "
        "release receipt with its production approval (REL-05-P)"
    )


def evaluate(
    *,
    action: str,
    role: str,
    principal_id: str,
    pipeline_tenants: Iterable[str],
    held_tenants: Iterable[str],
    holds_all_tenants: bool,
    waiting_execution_id: str | None,
    reviewed_execution_id: str,
    undecidable: bool = False,
    approved_proposers: Iterable[str] | None = None,
    has_gate: bool = False,
    gate: GateRun | None = None,
    evidence_attested: bool = False,
    pauses: Iterable[Pause] = (),
    pauses_more: int = 0,
    needs_receipt: bool | None = None,
) -> ReleaseDecision:
    """Decide one release decision request. Fails closed on anything unexpected.

    The five rules in their order: REL-01, REL-02, and for an approval
    REL-05, REL-03 and REL-04. The last three are asked only of an
    approval: anyone who may decide may reject. ``pauses`` only word the
    refusal by REL-02 when no production approval waits. ``needs_receipt``
    is what the pipeline's declaration says (``declares_receipt``): left out,
    it is not known, and no approval is taken.
    """
    refusal = access_refusal(
        action=action,
        role=role,
        principal_id=principal_id,
        pipeline_tenants=pipeline_tenants,
        held_tenants=held_tenants,
        holds_all_tenants=holds_all_tenants,
    ) or pending_refusal(
        waiting_execution_id=waiting_execution_id,
        undecidable=undecidable,
        reviewed_execution_id=reviewed_execution_id,
        pauses=pauses,
        pauses_more=pauses_more,
    )
    if refusal is None and action == "approve":
        refusal = (
            receipt_refusal(needs_receipt=needs_receipt)
            or proposer_refusal(principal_id=principal_id, approved_proposers=approved_proposers)
            or gate_refusal(has_gate=has_gate, gate=gate, evidence_attested=evidence_attested)
        )
    return refusal or ReleaseDecision(True, allow_reason(action, has_gate))


# --- what the pipeline is told, and the hash of what a person was shown ----------------------------------


def approval_summary(request_id: str, role: str, reason: str) -> str:
    """The summary the pipeline is given with a decision: the portal's request, the role, the reason.

    It names no person. The person is in the portal's audit trail, under the
    same request id, and the pipeline's own record names the function's
    role. The reason is put on one line and cut to ``SUMMARY_REASON_MAX``.
    """
    one_line = " ".join(reason.split())[:SUMMARY_REASON_MAX]
    return f"Agent Factory Portal request {request_id}; role {role}; {one_line}"[:SUMMARY_MAX]


def evidence_sha256(document: Mapping[str, Any]) -> str:
    """SHA-256 of the release evidence as canonical JSON (sorted keys, no white space), without the hash itself.

    Equal for two people who were shown the same evidence, and different as
    soon as one fact differs. It identifies what a person decided on; the
    release approval function stores it and does not work it out again.
    """
    body = {key: value for key, value in document.items() if key != "evidence_sha256"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
