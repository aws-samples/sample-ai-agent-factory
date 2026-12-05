# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What release approval reads of a Workload pipeline: whether its production approval waits, and for what.

Three reads of AWS CodePipeline, each of the pipeline a cell names and each
with the role of the function that asks:

- the state of the pipeline's stages (``GetPipelineState``): which approval
  is in progress, and for which execution. Not since when: the state holds
  no time for an approval that still waits (measured on a deployed pipeline
  on 2026-11-30). The same answer says at which other manual approval the
  pipeline is paused, which the portal says and does not decide;
- the action executions of one execution (``ListActionExecutions``): when
  its approval began to wait, which is the start of the approval's own
  action execution; the newest run of its ``EvaluationGate`` action; and
  the deployment actions that succeeded in it before the approval;
- the declaration of the pipeline (``GetPipeline``), only while a
  production approval waits: whether the pipeline takes that approval only
  with a release receipt, which an approval through the portal would not
  be (``release.declares_receipt``). Of the declaration nothing else is
  read and nothing is kept.

The read API makes them only where release approval is switched on (its role
holds ``GetPipelineState`` and ``GetPipeline`` only then), and the release
approval function makes them before it decides: the declaration only
before an approval, which is what the answer bears on.

The answer of ``GetPipelineState`` also holds the token of an approval that
waits. ``read`` drops it before it returns: the read API has no use for it,
keeps nothing that holds it and sends it to nobody. ``read_for_decision``
hands it on, and only the release approval function calls that. The answer
of ``ListActionExecutions`` holds no token.

The token of a manual approval that is not the production approval is never
read by either: that its latest run holds one is what marks it as a manual
approval that waits, and only that is looked at (``release._other_approvals``).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Mapping
from typing import Any

from portal_api import release
from portal_api.mappers.common import text

# The most action executions of one execution that are read. The service does not say in which
# order it lists them, so what the list says as a whole (the newest run of the gate, that no
# deployment preceded the approval) is known only when it was read to its end: a longer one is
# reported as not read to its end (``ActionRuns.complete``).
MAX_ACTION_EXECUTIONS = 1000
MAX_GATE_SUMMARY = 500

# The account of an IAM role, from its ARN, as the service model writes the ARN of an action's role.
_ROLE_ACCOUNT = re.compile(r"arn:aws(?:-[a-z]+)*:iam::(?P<account>[0-9]{12}):role/.+", re.ASCII)
# The name of an AWS CloudFormation stack. A setting of an action that is not one is not shown as one.
_STACK_NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,127}", re.ASCII)


def read(client: Any, pipeline_name: str) -> release.ApprovalState:
    """What the pipeline's state says about its production approval, and about a pause elsewhere.

    No token is in what is returned.
    """
    return release.approval_state(client.get_pipeline_state(name=pipeline_name))


def read_for_decision(client: Any, pipeline_name: str) -> tuple[release.ApprovalState, str | None]:
    """The same, and the token of the approval that waits (``None`` when none does).

    For the release approval function alone, in the request that decides.
    """
    state = client.get_pipeline_state(name=pipeline_name)
    found = release.approval_state(state)
    token = release.approval_token(state, found.waiting) if found.waiting is not None else None
    return found, token


def needs_receipt(client: Any, pipeline_name: str) -> bool | None:
    """Whether the pipeline takes its production approval only with a release receipt. ``None``: not known.

    One read of the pipeline's declaration, to be made only while a
    production approval waits. Only this answer leaves here: no role, no
    bucket and no setting of an action that the declaration holds. Any
    failure raises. The read API then says that it is not known and
    offers no approval, and the function decides nothing.
    """
    return release.declares_receipt(client.get_pipeline(name=pipeline_name))


def _part(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _time(value: Any) -> dt.datetime | None:
    return value if isinstance(value, dt.datetime) else None


def _run(detail: Mapping[str, Any]) -> release.ActionRun:
    """One action execution as the service lists it, reduced to what release approval reads of it.

    Of what the action was given, only this is kept: the category and the
    provider of its type, the account of the role it ran with, and for an
    AWS CloudFormation action its mode and the stack it names. The settings
    of an action are read with the execution's variables put in, where the
    service lists them so. Nothing else of them is kept or shown.
    """
    given = _part(detail.get("input"))
    kind = _part(given.get("actionTypeId"))
    settings = {**_part(given.get("configuration")), **_part(given.get("resolvedConfiguration"))}
    role = given.get("roleArn")
    account = _ROLE_ACCOUNT.fullmatch(role) if isinstance(role, str) else None
    stack = text(settings.get("StackName"))
    action = text(detail.get("actionName"))
    reported = _part(_part(detail.get("output")).get("executionResult")).get("externalExecutionSummary")
    return release.ActionRun(
        stage=text(detail.get("stageName")),
        action=action,
        status=text(detail.get("status")),
        started=_time(detail.get("startTime")),
        updated=_time(detail.get("lastUpdateTime")),
        run_id=text(detail.get("actionExecutionId")),
        category=text(kind.get("category")),
        provider=text(kind.get("provider")),
        account=account["account"] if account else None,
        own_role=role is None,
        mode=text(settings.get("ActionMode")),
        stack=stack if stack and _STACK_NAME.fullmatch(stack) else None,
        summary=(text(reported) or "")[:MAX_GATE_SUMMARY] or None if action == release.GATE_ACTION else None,
    )


def action_runs(client: Any, pipeline_name: str, execution_id: str) -> release.ActionRuns:
    """The action executions of one execution of the pipeline, and whether the list was read to its end.

    One request for each page of 100, and at most ``MAX_ACTION_EXECUTIONS``
    action executions. An action execution that names another execution is
    not taken: the list is asked for by execution, and is held to it. Any
    failure raises: an execution whose actions could not be read is never
    handed on as one in which nothing ran.
    """
    paginator = client.get_paginator("list_action_executions")
    pages = paginator.paginate(
        pipelineName=pipeline_name,
        filter={"pipelineExecutionId": execution_id},
        PaginationConfig={"MaxItems": MAX_ACTION_EXECUTIONS},
    )
    runs: list[release.ActionRun] = []
    for page in pages:
        for detail in page.get("actionExecutionDetails") or []:
            if isinstance(detail, Mapping) and detail.get("pipelineExecutionId") in (None, execution_id):
                runs.append(_run(detail))
    # The page iterator of the SDK says so when the limit cut the list short.
    return release.ActionRuns(tuple(runs), getattr(pages, "resume_token", None) is None)


def gate_run(client: Any, pipeline_name: str, execution_id: str) -> release.GateRun:
    """The newest run of the ``EvaluationGate`` action in one execution of the pipeline.

    An execution can run the action more than once (a stage that was
    retried): the run that started last is the one that counts. Any failure
    raises: an execution whose actions could not be read is never handed on
    as one whose gate did not run.
    """
    return release.newest_gate(action_runs(client, pipeline_name, execution_id))
