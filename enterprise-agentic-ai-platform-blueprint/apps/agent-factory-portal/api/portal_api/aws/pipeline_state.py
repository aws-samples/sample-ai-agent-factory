# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""What release approval reads of a Workload pipeline: whether its production approval waits, and for what.

Two reads of AWS CodePipeline, both of the pipeline a cell names and both
with the role of the function that asks:

- the state of the pipeline's stages (``GetPipelineState``): which approval
  is in progress, for which execution and since when;
- the actions of one execution (``ListActionExecutions``): the newest run of
  its ``EvaluationGate`` action.

The read API makes them only where release approval is switched on (its role
holds ``GetPipelineState`` only then), and the release approval function
makes them before it decides.

The answer of ``GetPipelineState`` also holds the token of an approval that
waits. ``read`` drops it before it returns: the read API has no use for it,
keeps nothing that holds it and sends it to nobody. ``read_for_decision``
hands it on, and only the release approval function calls that.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from portal_api import release
from portal_api.mappers.common import iso, text

# The most action executions of one execution that are looked through for its evaluation gate.
# The service does not say in which order it lists them, so the newest run is known only when
# the list was read to its end: a longer one is reported as not read (``GateRun.complete``).
MAX_ACTION_EXECUTIONS = 1000
MAX_GATE_SUMMARY = 500


def read(client: Any, pipeline_name: str) -> release.ApprovalState:
    """What the pipeline's state says about its production approval. The token is not in what is returned."""
    return release.approval_state(client.get_pipeline_state(name=pipeline_name))


def read_for_decision(client: Any, pipeline_name: str) -> tuple[release.ApprovalState, str | None]:
    """The same, and the token of the approval that waits (``None`` when none does).

    For the release approval function alone, in the request that decides.
    """
    state = client.get_pipeline_state(name=pipeline_name)
    found = release.approval_state(state)
    token = release.approval_token(state, found.waiting) if found.waiting is not None else None
    return found, token


def _started(action: dict[str, Any]) -> float:
    started = action.get("startTime")
    return started.timestamp() if isinstance(started, dt.datetime) else float("-inf")


def gate_run(client: Any, pipeline_name: str, execution_id: str) -> release.GateRun:
    """The newest run of the ``EvaluationGate`` action in one execution of the pipeline.

    An execution can run the action more than once (a stage that was
    retried): the run that started last is the one that counts. Any failure
    raises: an execution whose actions could not be read is never handed on
    as one whose gate did not run.
    """
    paginator = client.get_paginator("list_action_executions")
    pages = paginator.paginate(
        pipelineName=pipeline_name,
        filter={"pipelineExecutionId": execution_id},
        PaginationConfig={"MaxItems": MAX_ACTION_EXECUTIONS},
    )
    runs: list[dict[str, Any]] = []
    for page in pages:
        for action in page.get("actionExecutionDetails") or []:
            if action.get("actionName") == release.GATE_ACTION:
                runs.append(action)
    # The page iterator of the SDK says so when the limit cut the list short.
    complete = getattr(pages, "resume_token", None) is None
    if not runs:
        return release.GateRun(found=False, complete=complete)
    newest = max(runs, key=_started)
    output = (newest.get("output") or {}).get("executionResult") or {}
    return release.GateRun(
        found=True,
        status=text(newest.get("status")),
        summary=(text(output.get("externalExecutionSummary")) or "")[:MAX_GATE_SUMMARY] or None,
        started_at=iso(newest.get("startTime")),
        finished_at=iso(newest.get("lastUpdateTime")),
        complete=complete,
    )
