# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""A stand-in for AWS CodePipeline as release approval uses it. Nothing here touches the network.

It holds pipelines with stages and actions, and executions that stop at a
manual approval, and answers the four operations the portal calls the way
the service documents them (AWS CodePipeline API reference):

- ``GetPipelineState``: every stage with its actions; the latest run of each
  action that has run, with the id of that action execution; the execution a
  stage holds; and, for an approval that is in progress, its token. A
  pipeline that runs its executions in parallel gives no token there.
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


def action_type(action: str) -> tuple[str, str]:
    """The category and the provider the pipeline service lists for an action of a Workload pipeline, by its name.

    As CDK Pipelines makes them: the deployment of a stack is two AWS
    CloudFormation actions, ``<stack>.Prepare`` and ``<stack>.Deploy``; a
    manual approval is an approval; every step that runs commands (the
    synth, the publishing of assets, a gate, the canary) is a build.
    """
    if action == "Source":
        return "Source", "CodeStarSourceConnection"
    if action.endswith(("Approval", "Ready")):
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
    """
    name = f"AgenticAI-{tenant}-{agent}"
    workload = "ToolGateway" if gateway else "WorkloadApp"
    gated = evaluation or not gateway
    approval = "ProdGatewayApproval" if gateway else "ProdApproval"
    before = ("EvaluationGate",) if gated else ()
    after = ("CanaryDeploy", "CanarySoak") if gated else ()
    roles = (
        "RegistryRoles",
        (
            *stack_actions(f"{name}-nonprod-RegistryRoles"),
            *stack_actions(f"{name}-prod-RegistryRoles"),
            "GatewayPermissionReady",
        ),
    )
    return (
        ("Source", ("Source",)),
        ("Build", ("Synth",)),
        ("UpdatePipeline", ("SelfMutate",)),
        ("Assets", ("FileAsset1",)),
        *((roles,) if gateway else ()),
        ("Nonprod", stack_actions(f"{name}-nonprod-{workload}")),
        ("Prod", (*before, approval, *after, *stack_actions(f"{name}-prod-{workload}"))),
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

    def given_to(self, name: str, run: Run) -> dict[str, Any]:
        """What the service lists as the input of one action execution."""
        described = self.pipelines[name].given.get((run.stage, run.action))
        if described is not None:
            return described
        category, provider = action_type(run.action)
        kind = {"category": category, "owner": "AWS", "provider": provider, "version": "1"}
        return {"actionTypeId": kind, "configuration": {}}

    def run(self, name: str, execution_id: str, stage: str, action: str, status: str, **more: Any) -> Run:
        """Record one run of an action in an execution."""
        at = self.now(name)
        token = str(uuid.uuid4()) if status == "InProgress" and action.endswith(("Approval", "Ready")) else None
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

    def get_pipeline_state(self, name: str) -> dict[str, Any]:
        self._enter("get_pipeline_state", {"name": name})
        pipeline = self._pipeline(name, "GetPipelineState")
        stages = []
        for stage, actions in pipeline.stages:
            inside = [e for e in pipeline.executions if e.stage == stage or stage != "Prod"]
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
            if inside and not pipeline.parallel:
                entry["latestExecution"] = {
                    "pipelineExecutionId": inside[-1].execution_id,
                    "status": inside[-1].status if stage == "Prod" else "Succeeded",
                }
            stages.append(entry)
        return {"pipelineName": name, "pipelineVersion": 1, "stageStates": stages, "created": T0, "updated": T0}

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
