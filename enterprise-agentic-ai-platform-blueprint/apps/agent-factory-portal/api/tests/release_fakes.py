# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A stand-in for AWS CodePipeline as release approval uses it. Nothing here touches the network.

It holds pipelines with stages and actions, and executions that stop at a
manual approval, and answers the five operations the portal calls the way
the service documents them (AWS CodePipeline API reference):

- ``GetPipelineState``: every stage with its actions; the latest run of each
  action that has run, with the id of that action execution; the execution a
  stage holds; and, for an approval that is in progress, its token. That is
  every manual approval, the production approval and any other. The state
  says of no action which category it is of. A pipeline that runs its
  executions in parallel gives no token there.
- ``ListActionExecutions`` with an execution id: the action runs of that
  execution, a page at a time, in no order a caller may rely on. Each says
  when it started, what kind of action it is (the category and the provider
  of its type) and what it was given: its settings and, for an action that
  runs with a role of another account, that role.

One thing it does as it was measured on a deployed pipeline on 2026-11-30,
because a stand-in that was kinder than the service had hidden what the
service does: the latest run of an approval that still waits holds no
``lastStatusChange`` in the state. That time comes with the decision. When
the approval began to wait is the ``startTime`` of its action execution in
``ListActionExecutions``.
- ``ListPipelineExecutions``: the execution summaries, newest first.
- ``GetPipeline``: the declaration of the pipeline: its stages and, of each
  action, its name, its type, its place in the stage and its settings. The
  settings of an AWS CodeBuild action hold its environment variables as
  one JSON text of a list (``EnvironmentVariables``). Nothing in it says
  what an execution is doing. It names the version of the pipeline it
  declares (``version``), and the state names the version it is the state
  of (``pipelineVersion``): the same number, unless the pipeline was
  updated between the two requests.
- ``PutApprovalResult``: takes ``Approved`` or ``Rejected`` with a summary of
  at most 512 characters and the token of an approval that is in progress.
  Any other token is refused with ``InvalidApprovalTokenException``: the
  approval was answered, or it never was this one.

``allowed`` plays the part of the function's IAM policy: when it is set, an
answer to an approval that is not among ``<pipeline>/<stage>/<action>`` is
refused with ``AccessDeniedException``, as IAM would refuse it.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from botocore.exceptions import ReadTimeoutError

from tests.fakes import client_error

T0 = dt.datetime(2026, 11, 30, 9, 0, tzinfo=dt.UTC)
FUNCTION_ROLE = "arn:aws:sts::111111111111:assumed-role/AgenticAI-PortalReleaseApprover-nonprod/release"
# The stages of a Workload pipeline of the blueprint, as far as release approval looks at them.
WORKLOAD_STAGES = (
    ("Source", ("Source",)),
    ("Build", ("Synth",)),
    ("RegistryRoles", ("GatewayPermissionReady",)),
    ("Prod", ("EvaluationGate", "ProdApproval", "CanaryDeploy", "CanarySoak", "Deploy")),
)


def workload_stages(approval: str = "ProdApproval", gate: bool = True) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The stages of a Workload pipeline with the given production approval, with or without an evaluation gate."""
    prod = tuple(
        action
        for action in ("EvaluationGate", approval, "CanaryDeploy", "CanarySoak", "Deploy")
        if gate or action != "EvaluationGate"
    )
    return (*WORKLOAD_STAGES[:3], ("Prod", prod))


# The manual approvals of the blueprint's Workload pipeline that are not its production approval,
# as ``pipelines/workload-pipeline-stack.ts`` names them. The hold after the assets is an action
# of that name. The hand-off after the roles is a step of that name. Each review of a production
# change set is a step of a stack, so CDK Pipelines names its action ``<stack>.<step>``. The
# stand-in knows them by name because it plays the pipeline. The portal's own code names none.
ASSETS_HOLD = "AssetsQualifiedBeforeRegistryRoles"
# The step that starts the canary after the production approval, and the variable in which the
# pipeline hands it the id of its execution when the canary is the managed one
# (``runtimeCanary``): that canary takes the approval only with a release receipt.
CANARY_START = "CanaryDeploy"
CANARY_EXECUTION_VARIABLE = "CANARY_PIPELINE_EXECUTION_ID"
PIPELINE_ROLE = "arn:aws:iam::111111111111:role/agenticai-workload-pipeline"
HAND_OFF = "GatewayPermissionReady"
PLAN_REVIEWS = ("ProdRegistryRolesPlanReview", "ProdToolGatewayPlanReview", "ProdRuntimeMemoryPlanReview")


def action_type(action: str) -> tuple[str, str]:
    """The category and the provider the pipeline service lists for an action of a Workload pipeline, by its name.

    As CDK Pipelines makes them: the deployment of a stack is two AWS
    CloudFormation actions, ``<stack>.Prepare`` and ``<stack>.Deploy``; a
    manual approval is an approval; every step that runs commands (the
    synth, the publishing of assets, a gate, the canary) is a build.
    """
    if action == "Source":
        return "Source", "CodeStarSourceConnection"
    if action.endswith(("Approval", "Ready", "PlanReview")) or action == ASSETS_HOLD:
        return "Approval", "Manual"
    if action == "Deploy" or action.endswith((".Deploy", ".Prepare")):
        return "Deploy", "CloudFormation"
    return "Build", "CodeBuild"


def stack_actions(stack: str) -> tuple[str, str]:
    """The two actions CDK Pipelines gives the deployment of one stack."""
    return f"{stack}.Prepare", f"{stack}.Deploy"


def blueprint_stages(
    tenant: str, agent: str, *, gateway: bool, evaluation: bool = False
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The stages of the blueprint's Workload pipeline, as ``pipelines/workload-pipeline-stack.ts`` builds them.

    ``gateway``: a Workstream with a Tool Gateway. Its pipeline has the
    stage ``RegistryRoles``, which deploys the Workstream's roles to the
    nonproduction and to the production account and then waits at
    ``GatewayPermissionReady``, and its production approval is
    ``ProdGatewayApproval``. Without one there is no such stage, the
    approval is ``ProdApproval``, and no action deploys to the production
    account before it. ``evaluation``: the evaluation gate, the canary and
    its soak stand around the approval. A pipeline without a Tool Gateway
    always has them.

    ``gateway`` with ``evaluation`` is the pipeline of a generated agent
    with a Runtime and Memory, which the source gates the evaluation on.
    It stops at five manual approvals beside its production approval, in
    this order: the hold after the release's assets were published; the
    review of the production roles' change set; the hand-off after the
    roles; then ``ProdGatewayApproval``; then the review of the production
    Tool Gateway's change set and that of the production Runtime and
    Memory. The order of the actions within a stage is the order of their
    ``RunOrder`` in the synthesized pipeline.
    """
    name = f"AgenticAI-{tenant}-{agent}"
    gated = evaluation or not gateway
    approval = "ProdGatewayApproval" if gateway else "ProdApproval"
    before = ("EvaluationGate",) if gated else ()
    after = ("CanaryDeploy", "CanarySoak") if gated else ()
    if gateway and evaluation:
        roles_nonprod, roles_prod = f"{name}-nonprod-RegistryRoles", f"{name}-prod-RegistryRoles"
        reviewed = tuple(
            action
            for stack, review in zip(("ToolGateway", "RuntimeMemory"), PLAN_REVIEWS[1:], strict=True)
            for action in reviewed_stack_actions(f"{name}-prod-{stack}", review)
        )
        return (
            ("Source", ("Source",)),
            ("Build", ("Synth",)),
            ("UpdatePipeline", ("SelfMutate",)),
            ("Assets", ("DockerAssets", "FileAssets", ASSETS_HOLD)),
            (
                "RegistryRoles",
                (
                    f"{roles_nonprod}.Prepare",
                    f"{roles_prod}.Prepare",
                    f"{roles_nonprod}.Deploy",
                    f"{roles_prod}.{PLAN_REVIEWS[0]}",
                    f"{roles_prod}.Deploy",
                    HAND_OFF,
                    "RuntimeRolePropagation",
                ),
            ),
            (
                "Nonprod",
                (*stack_actions(f"{name}-nonprod-ToolGateway"), *stack_actions(f"{name}-nonprod-RuntimeMemory")),
            ),
            ("Prod", (*before, approval, *after, *reviewed)),
        )
    workload = "ToolGateway" if gateway else "WorkloadApp"
    roles = (
        "RegistryRoles",
        (
            *stack_actions(f"{name}-nonprod-RegistryRoles"),
            *stack_actions(f"{name}-prod-RegistryRoles"),
            HAND_OFF,
        ),
    )
    return (
        ("Source", ("Source",)),
        ("Build", ("Synth",)),
        ("UpdatePipeline", ("SelfMutate",)),
        ("Assets", ("FileAssets",)),
        *((roles,) if gateway else ()),
        ("Nonprod", stack_actions(f"{name}-nonprod-{workload}")),
        ("Prod", (*before, approval, *after, *stack_actions(f"{name}-prod-{workload}"))),
    )


def reviewed_stack_actions(stack: str, review: str) -> tuple[str, str, str]:
    """The three actions of a stack whose change set a person reviews before it is executed."""
    return f"{stack}.Prepare", f"{stack}.{review}", f"{stack}.Deploy"


def other_approvals(stages: tuple[tuple[str, tuple[str, ...]], ...]) -> tuple[tuple[str, str], ...]:
    """The manual approvals of a pipeline that are not its production approval, as (stage, action), in its order."""
    production = ("ProdGatewayApproval", "ProdApproval")
    return tuple(
        (stage, action)
        for stage, actions in stages
        for action in actions
        if action_type(action)[0] == "Approval" and not (stage == "Prod" and action in production)
    )


@dataclass
class Run:
    """One run of one action in one execution."""

    execution_id: str
    stage: str
    action: str
    status: str
    started: dt.datetime
    updated: dt.datetime
    summary: str | None = None
    token: str | None = None
    updated_by: str | None = None
    run_id: str = field(default_factory=lambda: str(uuid.uuid4()))


@dataclass
class Execution:
    execution_id: str
    status: str
    started: dt.datetime
    revision: str | None
    summary: str | None
    stage: str  # the stage the execution is in


@dataclass
class Pipeline:
    name: str
    stages: tuple[tuple[str, tuple[str, ...]], ...]
    parallel: bool = False  # runs its executions in parallel: its state holds no approval token
    executions: list[Execution] = field(default_factory=list)  # in the order they started
    runs: list[Run] = field(default_factory=list)  # in the order they started
    # What the service lists as given to an action, by (stage, action): see ``FakeCodePipeline.describe``.
    given: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    # The whole answer of ``GetPipeline``, when a test puts one in the place of the declaration the
    # stand-in makes from the stages: see ``FakeCodePipeline.get_pipeline``.
    declared: Any = None
    # The version of the pipeline as its state names it and as its declaration names it. A test
    # that sets one of the two plays a pipeline that was updated between the two requests, and
    # ``None`` leaves the member out of the answer.
    state_version: Any = 1
    declared_version: Any = 1


class FakeCodePipeline:
    def __init__(self) -> None:
        self.pipelines: dict[str, Pipeline] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # An operation to the exception it raises. For PutApprovalResult: before anything is applied.
        self.fail: dict[str, Exception] = {}
        # PutApprovalResult takes the answer and the reply is lost: the caller sees a timeout.
        self.lose_reply = False
        self.allowed: set[str] | None = None
        self.caller = FUNCTION_ROLE
        self.page_size = 100
        self.newest_actions_first = False
        self.spent: set[str] = set()  # the tokens of the approvals that were answered
        # The ids of action executions the list does not hold yet, though the state names them.
        self.unlisted: set[str] = set()
        self._clocks: dict[str, Any] = {}

    # --- building a scene --------------------------------------------------------------------------

    def now(self, name: str) -> dt.datetime:
        """The time of the next thing that happens in a pipeline. Each pipeline has a clock of its own.

        So what one pipeline shows does not change with what another one did before it.
        """
        clock = self._clocks.setdefault(name, itertools.count(1))
        return T0 + dt.timedelta(seconds=next(clock))

    def add(
        self,
        name: str,
        stages: tuple[tuple[str, tuple[str, ...]], ...] | None = None,
        *,
        parallel: bool = False,
    ) -> Pipeline:
        self.pipelines[name] = Pipeline(name, stages or WORKLOAD_STAGES, parallel)
        return self.pipelines[name]

    def add_blueprint(
        self,
        name: str,
        tenant: str,
        agent: str,
        *,
        gateway: bool,
        nonprod_account: str,
        prod_account: str,
        evaluation: bool = False,
        region: str = "eu-west-1",
    ) -> Pipeline:
        """The blueprint's Workload pipeline of one Workstream, with each stack deployed to its account.

        Each AWS CloudFormation action runs with the deployment role of the
        account its stack is in, as CDK Pipelines makes it, and says in its
        settings which stack it is for and whether it makes a change set
        (``Prepare``) or executes it (``Deploy``).
        """
        pipeline = self.add(name, blueprint_stages(tenant, agent, gateway=gateway, evaluation=evaluation))
        for stage, actions in pipeline.stages:
            for action in actions:
                if action_type(action) != ("Deploy", "CloudFormation"):
                    continue
                stack, step = action.rsplit(".", 1)
                account = prod_account if f"-{agent}-prod-" in stack else nonprod_account
                self.describe(
                    name,
                    stage,
                    action,
                    configuration={
                        "ActionMode": "CHANGE_SET_REPLACE" if step == "Prepare" else "CHANGE_SET_EXECUTE",
                        "ChangeSetName": "PipelineChange",
                        "StackName": stack,
                    },
                    role_arn=f"arn:aws:iam::{account}:role/cdk-hnb659fds-deploy-role-{account}-{region}",
                    region=region,
                )
        return pipeline

    def describe(
        self,
        name: str,
        stage: str,
        action: str,
        *,
        category: str | None = None,
        provider: str | None = None,
        configuration: dict[str, str] | None = None,
        role_arn: str | None = None,
        region: str | None = None,
    ) -> None:
        """Say what the service lists as given to an action: its type, its settings, the role it runs with.

        Without it an action is of the type its name says (``action_type``),
        has no settings and runs with the pipeline's own role.
        """
        named = action_type(action)
        given: dict[str, Any] = {
            "actionTypeId": {
                "category": category or named[0],
                "owner": "AWS",
                "provider": provider or named[1],
                "version": "1",
            },
            "configuration": dict(configuration or {}),
        }
        if role_arn is not None:
            given["roleArn"] = role_arn
        if region is not None:
            given["region"] = region
        self.pipelines[name].given[(stage, action)] = given

    def with_managed_canary(self, name: str, stage: str = "Prod", action: str = CANARY_START) -> None:
        """Make a pipeline one with the managed runtime canary, as its declaration shows it.

        As ``pipelines/workload-pipeline-stack.ts`` declares the step with
        ``runtimeCanary``: the step is handed the id of the pipeline's
        execution in an environment variable, which CDK Pipelines writes
        into the action's settings as a JSON text of a list.
        """
        variables = [
            {"name": CANARY_EXECUTION_VARIABLE, "type": "PLAINTEXT", "value": "#{codepipeline.PipelineExecutionId}"}
        ]
        settings = {"ProjectName": "CanaryDeployProject", "EnvironmentVariables": json.dumps(variables)}
        self.describe(name, stage, action, configuration=settings)

    def _given(self, name: str, stage: str, action: str) -> dict[str, Any]:
        """What an action was described as, or else what its name says: its type and no settings."""
        described = self.pipelines[name].given.get((stage, action))
        if described is not None:
            return described
        category, provider = action_type(action)
        kind = {"category": category, "owner": "AWS", "provider": provider, "version": "1"}
        return {"actionTypeId": kind, "configuration": {}}

    def given_to(self, name: str, run: Run) -> dict[str, Any]:
        """What the service lists as the input of one action execution."""
        return self._given(name, run.stage, run.action)

    def is_approval(self, name: str, stage: str, action: str) -> bool:
        """Whether an action is a manual approval: what it was described as, or else what its name says."""
        described = self.pipelines[name].given.get((stage, action))
        category = described["actionTypeId"]["category"] if described else action_type(action)[0]
        return bool(category == "Approval")

    def run(self, name: str, execution_id: str, stage: str, action: str, status: str, **more: Any) -> Run:
        """Record one run of an action in an execution. A manual approval that is in progress is given a token."""
        at = self.now(name)
        token = str(uuid.uuid4()) if status == "InProgress" and self.is_approval(name, stage, action) else None
        made = Run(execution_id, stage, action, status, at, at, token=token, **more)
        self.pipelines[name].runs.append(made)
        return made

    def start(
        self,
        name: str,
        execution_id: str | None = None,
        *,
        gate: str | None = "Succeeded",
        revision: str | None = "0123456789abcdef0123456789abcdef01234567",
        summary: str | None = "Add the returns tool",
        gate_summary: str | None = "regression pass rate 100 %",
    ) -> str:
        """Start an execution and take it to the production approval, which then waits. Returns its id.

        ``gate`` is the status its evaluation gate ends with, when the
        pipeline has one; ``None`` leaves the gate out of the execution.
        """
        pipeline = self.pipelines[name]
        execution_id = execution_id or str(uuid.uuid4())
        pipeline.executions.append(Execution(execution_id, "InProgress", self.now(name), revision, summary, "Prod"))
        for stage, actions in pipeline.stages:
            if stage != "Prod":
                for action in actions:
                    self.run(name, execution_id, stage, action, "Succeeded")
                continue
            for action in actions:
                if action == "EvaluationGate":
                    if gate is not None:
                        self.run(name, execution_id, stage, action, gate, summary=gate_summary)
                elif action.endswith("Approval"):
                    self.run(name, execution_id, stage, action, "InProgress")
        return execution_id

    def pause_at(
        self,
        name: str,
        stage: str,
        action: str,
        execution_id: str | None = None,
        *,
        gate: str | None = "Succeeded",
        revision: str | None = "0123456789abcdef0123456789abcdef01234567",
        summary: str | None = "Add the returns tool",
    ) -> str:
        """Start an execution and take it to one manual approval, which then waits. Returns its id.

        Every action the pipeline lists before that one succeeded: a manual
        approval on the way was approved, the production approval too when
        it comes first. The execution is in the stage of the approval it
        waits at. ``gate`` is as for ``start``.
        """
        pipeline = self.pipelines[name]
        if not any((stage, action) == (at, step) for at, steps in pipeline.stages for step in steps):
            raise AssertionError(f"{name} has no action {stage}/{action}")
        if not self.is_approval(name, stage, action):
            raise AssertionError(f"{stage}/{action} of {name} is no manual approval")
        execution_id = execution_id or str(uuid.uuid4())
        pipeline.executions.append(Execution(execution_id, "InProgress", self.now(name), revision, summary, stage))
        for at, steps in pipeline.stages:
            for step in steps:
                if (at, step) == (stage, action):
                    self.run(name, execution_id, at, step, "InProgress")
                    return execution_id
                if step != "EvaluationGate":
                    self.run(name, execution_id, at, step, "Succeeded")
                elif gate is not None:
                    self.run(name, execution_id, at, step, gate, summary="regression pass rate 100 %")
        raise AssertionError("unreachable")

    def move_on(self, name: str, execution_id: str, stage: str, action: str) -> Run:
        """Take an execution on, within the stage it is in, to a later manual approval, which then waits.

        The approval it waited at was answered, and every action of the
        stage between that one and this one succeeded. Returns the run of
        the approval it waits at now.
        """
        pipeline = self.pipelines[name]
        steps = dict(pipeline.stages)[stage]
        if not self.is_approval(name, stage, action):
            raise AssertionError(f"{stage}/{action} of {name} is no manual approval")
        ran = [run for run in pipeline.runs if (run.execution_id, run.stage) == (execution_id, stage)]
        if not ran or any(run.status == "InProgress" for run in ran):
            raise AssertionError(f"{execution_id} is not in {stage}, or still waits there")
        reached = max(steps.index(run.action) for run in ran)
        for step in steps[reached + 1 : steps.index(action)]:
            self.run(name, execution_id, stage, step, "Succeeded")
        return self.run(name, execution_id, stage, action, "InProgress")

    def go_on_to_the_approval(self, name: str, execution_id: str, *, gate: str | None = "Succeeded") -> Run:
        """Take an execution that waits at a manual approval before its production approval on to that approval.

        The step it waited at was approved in the pipeline, and every action
        between that one and the production approval succeeded, a manual
        approval on the way included. The execution is in the stage ``Prod``
        then. Returns the run of the production approval, which waits now.
        ``gate`` is as for ``start``.
        """
        pipeline = self.pipelines[name]
        execution = next(found for found in pipeline.executions if found.execution_id == execution_id)
        waits = [run for run in pipeline.runs if run.execution_id == execution_id and run.status == "InProgress"]
        if len(waits) != 1 or waits[0].token is None:
            raise AssertionError(f"{execution_id} does not wait at one manual approval")
        held = waits[0]
        held.status, held.token = "Succeeded", None
        order = [(stage, step) for stage, steps in pipeline.stages for step in steps]
        for stage, step in order[order.index((held.stage, held.action)) + 1 :]:
            if stage == "Prod" and step.endswith("Approval"):
                execution.stage = stage
                return self.run(name, execution_id, stage, step, "InProgress")
            if step != "EvaluationGate":
                self.run(name, execution_id, stage, step, "Succeeded")
            elif gate is not None:
                self.run(name, execution_id, stage, step, gate, summary="regression pass rate 100 %")
        raise AssertionError(f"{name} has no production approval behind {held.stage}/{held.action}")

    def waiting_at(self, name: str, stage: str, action: str) -> Run:
        """The newest run of one action, as the pipeline holds it."""
        return [run for run in self.pipelines[name].runs if (run.stage, run.action) == (stage, action)][-1]

    def approval(self, name: str, action: str | None = None) -> Run:
        """The newest run of the pipeline's production approval, as the pipeline holds it."""
        runs = [
            run
            for run in self.pipelines[name].runs
            if run.stage == "Prod" and (run.action == action if action else run.action.endswith("Approval"))
        ]
        return runs[-1]

    def finish(self, name: str, execution_id: str, status: str = "Succeeded") -> None:
        """End an execution: it leaves the production stage."""
        execution = next(e for e in self.pipelines[name].executions if e.execution_id == execution_id)
        execution.status, execution.stage = status, "Done"

    def tokens(self) -> set[str]:
        """Every approval token the pipelines hold or held. A test looks for them in what the portal says."""
        return {run.token for pipeline in self.pipelines.values() for run in pipeline.runs if run.token} | self.spent

    # --- the service -------------------------------------------------------------------------------

    def _enter(self, operation: str, arguments: dict[str, Any]) -> None:
        self.calls.append((operation, arguments))
        if operation in self.fail:
            raise self.fail[operation]

    def _pipeline(self, name: str, operation: str) -> Pipeline:
        if name not in self.pipelines:
            raise client_error("PipelineNotFoundException", operation)
        return self.pipelines[name]

    def operations(self) -> list[str]:
        return [operation for operation, _ in self.calls]

    @staticmethod
    def _held(pipeline: Pipeline, stage: str) -> Execution | None:
        """The execution a stage holds, as the state names it.

        The stage ``Prod`` holds the newest execution that is in it. Any
        other stage holds the execution whose action ran in it last, and a
        stage in which nothing ran is said to hold the newest execution,
        as this stand-in always said it.
        """
        if stage == "Prod":
            inside = [execution for execution in pipeline.executions if execution.stage == stage]
            return inside[-1] if inside else None
        ran = [run.execution_id for run in pipeline.runs if run.stage == stage]
        if ran:
            return next((execution for execution in pipeline.executions if execution.execution_id == ran[-1]), None)
        return pipeline.executions[-1] if pipeline.executions else None

    def get_pipeline_state(self, name: str) -> dict[str, Any]:
        self._enter("get_pipeline_state", {"name": name})
        pipeline = self._pipeline(name, "GetPipelineState")
        stages = []
        for stage, actions in pipeline.stages:
            held = self._held(pipeline, stage)
            states = []
            for action in actions:
                runs = [run for run in pipeline.runs if (run.stage, run.action) == (stage, action)]
                state: dict[str, Any] = {"actionName": action}
                if runs:
                    latest = runs[-1]
                    # An approval that still waits holds no time (measured): it comes with the decision.
                    waits = latest.status == "InProgress" and latest.token is not None
                    state["latestExecution"] = {
                        "actionExecutionId": latest.run_id,
                        "status": latest.status,
                        **({} if waits else {"lastStatusChange": latest.updated}),
                        **({"summary": latest.summary} if latest.summary else {}),
                        **({"lastUpdatedBy": latest.updated_by} if latest.updated_by else {}),
                        **({"token": latest.token} if latest.token and not pipeline.parallel else {}),
                    }
                states.append(state)
            entry: dict[str, Any] = {"stageName": stage, "actionStates": states}
            if held is not None and not pipeline.parallel:
                entry["latestExecution"] = {
                    "pipelineExecutionId": held.execution_id,
                    # An execution that has left a stage succeeded in it. One that is in it has its own status.
                    "status": held.status if held.stage == stage else "Succeeded",
                }
            stages.append(entry)
        version = {} if pipeline.state_version is None else {"pipelineVersion": pipeline.state_version}
        return {"pipelineName": name, **version, "stageStates": stages, "created": T0, "updated": T0}

    def get_pipeline(self, name: str) -> dict[str, Any]:
        """The declaration of a pipeline: its stages and, of each action, its type, its place and its settings."""
        self._enter("get_pipeline", {"name": name})
        pipeline = self._pipeline(name, "GetPipeline")
        if pipeline.declared is not None:
            return dict(pipeline.declared)
        stages = []
        for stage, actions in pipeline.stages:
            declared = []
            for order, action in enumerate(actions, start=1):
                given = self._given(name, stage, action)
                entry: dict[str, Any] = {
                    "name": action,
                    "actionTypeId": dict(given["actionTypeId"]),
                    "runOrder": order,
                    "configuration": dict(given["configuration"]),
                }
                entry.update({key: given[key] for key in ("roleArn", "region") if key in given})
                declared.append(entry)
            stages.append({"name": stage, "actions": declared})
        return {
            "pipeline": {
                "name": name,
                "roleArn": PIPELINE_ROLE,
                "stages": stages,
                **({} if pipeline.declared_version is None else {"version": pipeline.declared_version}),
                "executionMode": "PARALLEL" if pipeline.parallel else "SUPERSEDED",
                "pipelineType": "V2",
            },
            "metadata": {
                "pipelineArn": f"arn:aws:codepipeline:eu-west-1:111111111111:{name}",
                "created": T0,
                "updated": T0,
            },
        }

    def list_pipeline_executions(self, pipelineName: str, maxResults: int = 100) -> dict[str, Any]:  # noqa: N803
        self._enter("list_pipeline_executions", {"pipelineName": pipelineName, "maxResults": maxResults})
        pipeline = self._pipeline(pipelineName, "ListPipelineExecutions")
        summaries = []
        for execution in reversed(pipeline.executions):
            item: dict[str, Any] = {
                "pipelineExecutionId": execution.execution_id,
                "status": execution.status,
                "startTime": execution.started,
                "lastUpdateTime": execution.started + dt.timedelta(minutes=9),
                "trigger": {"triggerType": "Webhook"},
            }
            if execution.revision is not None:
                source: dict[str, Any] = {"actionName": "Source", "revisionId": execution.revision}
                if execution.summary is not None:
                    source["revisionSummary"] = execution.summary
                item["sourceRevisions"] = [source]
            summaries.append(item)
        return {"pipelineExecutionSummaries": summaries[:maxResults]}

    def get_paginator(self, operation: str) -> Any:
        if operation != "list_action_executions":
            raise AssertionError(f"unexpected paginator {operation}")
        fake = self

        class Pages(list):  # type: ignore[type-arg]
            resume_token: str | None = None

        class Paginator:
            def paginate(self, pipelineName: str, filter: dict[str, str], **more: Any) -> Pages:  # noqa: A002, N803
                arguments = {"pipelineName": pipelineName, "filter": filter, **more}
                fake._enter("list_action_executions", arguments)
                pipeline = fake._pipeline(pipelineName, "ListActionExecutions")
                execution_id = filter["pipelineExecutionId"]
                if execution_id not in {e.execution_id for e in pipeline.executions}:
                    raise client_error("PipelineExecutionNotFoundException", "ListActionExecutions")
                runs = [
                    run for run in pipeline.runs if run.execution_id == execution_id and run.run_id not in fake.unlisted
                ]
                if fake.newest_actions_first:
                    runs = list(reversed(runs))
                details = [
                    {
                        "pipelineExecutionId": run.execution_id,
                        "actionExecutionId": run.run_id,
                        "pipelineVersion": 1,
                        "stageName": run.stage,
                        "actionName": run.action,
                        "status": run.status,
                        "startTime": run.started,
                        "lastUpdateTime": run.updated,
                        "input": fake.given_to(pipelineName, run),
                        "output": {"executionResult": {"externalExecutionSummary": run.summary} if run.summary else {}},
                    }
                    for run in runs
                ]
                limit = (more.get("PaginationConfig") or {}).get("MaxItems")
                kept = details[:limit] if limit else details
                size = fake.page_size
                pages = Pages({"actionExecutionDetails": kept[i : i + size]} for i in range(0, max(len(kept), 1), size))
                pages.resume_token = "more" if len(details) > len(kept) else None  # noqa: S105 - not a secret
                return pages

        return Paginator()

    def put_approval_result(
        self,
        pipelineName: str,  # noqa: N803
        stageName: str,  # noqa: N803
        actionName: str,  # noqa: N803
        result: dict[str, str],
        token: str,
    ) -> dict[str, Any]:
        # The token is the pipeline's secret of the moment: what is recorded of the call leaves it out.
        self._enter(
            "put_approval_result",
            {"pipelineName": pipelineName, "stageName": stageName, "actionName": actionName, "result": dict(result)},
        )
        if self.allowed is not None and f"{pipelineName}/{stageName}/{actionName}" not in self.allowed:
            raise client_error("AccessDeniedException", "PutApprovalResult", 400)
        pipeline = self._pipeline(pipelineName, "PutApprovalResult")
        stages = dict(pipeline.stages)
        if stageName not in stages:
            raise client_error("StageNotFoundException", "PutApprovalResult")
        if actionName not in stages[stageName]:
            raise client_error("ActionNotFoundException", "PutApprovalResult")
        if result.get("status") not in ("Approved", "Rejected") or len(result.get("summary", "")) > 512:
            raise client_error("ValidationException", "PutApprovalResult")
        waiting = next(
            (
                run
                for run in reversed(pipeline.runs)
                if (run.stage, run.action, run.status) == (stageName, actionName, "InProgress") and run.token == token
            ),
            None,
        )
        if waiting is None:
            raise client_error("InvalidApprovalTokenException", "PutApprovalResult")
        at = self.now(pipelineName)
        self.spent.add(token)
        approved = result["status"] == "Approved"
        waiting.status = "Succeeded" if approved else "Failed"
        waiting.summary, waiting.updated_by, waiting.updated, waiting.token = result["summary"], self.caller, at, None
        if not approved:
            execution = next(e for e in pipeline.executions if e.execution_id == waiting.execution_id)
            execution.status = "Failed"
        if self.lose_reply:
            raise ReadTimeoutError(endpoint_url="https://codepipeline.eu-west-1.amazonaws.com/")
        return {"approvedAt": at}
