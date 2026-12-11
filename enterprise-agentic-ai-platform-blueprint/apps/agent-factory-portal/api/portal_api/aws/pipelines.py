# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""AWS CodePipeline reads for release evidence (platform account, the function's own role)."""

from __future__ import annotations

import datetime as dt
from typing import Any

from portal_api.aws.parallel import pmap
from portal_api.aws.pipeline_state import MAX_ACTION_EXECUTIONS

EVALUATION_GATE_ACTION = "EvaluationGate"


def _evaluation_gate(client: Any, pipeline_name: str, execution_id: str) -> dict[str, Any] | None:
    """The EvaluationGate action of one execution, or ``None`` when it did not run in it."""
    paginator = client.get_paginator("list_action_executions")
    pages = paginator.paginate(
        pipelineName=pipeline_name,
        filter={"pipelineExecutionId": execution_id},
        PaginationConfig={"MaxItems": MAX_ACTION_EXECUTIONS},
    )
    newest = None
    for page in pages:
        for action in page.get("actionExecutionDetails") or []:
            if action.get("actionName") != EVALUATION_GATE_ACTION or action.get("pipelineExecutionId") not in (
                None,
                execution_id,
            ):
                continue
            if newest is None or _started(action) > _started(newest):
                newest = action
    if getattr(pages, "resume_token", None) is not None:
        raise ValueError("Incomplete pipeline action history")
    return newest


def recent_executions(client: Any, pipeline_name: str, limit: int = 10) -> list[dict[str, Any]]:
    """The newest executions of a pipeline, each with its EvaluationGate action when it ran.

    The per-execution ``gate_read`` flag distinguishes an unreadable history from a complete list without a gate.
    """
    response = client.list_pipeline_executions(pipelineName=pipeline_name, maxResults=limit)
    summaries = response.get("pipelineExecutionSummaries") or []

    def gate_for(summary: dict[str, Any]) -> dict[str, Any] | None:
        return _evaluation_gate(client, pipeline_name, summary["pipelineExecutionId"])

    gates = pmap(gate_for, summaries, max_workers=4)
    return [
        {
            "execution": summary,
            "gate": None if isinstance(gate, BaseException) else gate,
            "gate_read": not isinstance(gate, BaseException),
        }
        for summary, gate in zip(summaries, gates, strict=True)
    ]


def _started(summary: dict[str, Any]) -> float:
    started = summary.get("startTime")
    return started.timestamp() if isinstance(started, dt.datetime) else float("-inf")


def latest_execution(client: Any, pipeline_name: str, limit: int = 10) -> dict[str, Any] | None:
    """The execution of a pipeline that started last, with its EvaluationGate action when it ran.

    Two requests: the list of the most recent executions, and the actions of
    the one that started last. ``None`` when the pipeline has no execution.
    Otherwise ``{"execution": summary, "gate": action execution detail or None}``.

    The newest is chosen by its start time among the ``limit`` most recent
    the service returns, not by its place in that list: the service does not
    document the order. Of two that started at the same moment, the one
    listed first.

    Any failure raises, the gate's too: an execution whose actions could not
    be read is never handed on as one whose gate did not run.
    """
    response = client.list_pipeline_executions(pipelineName=pipeline_name, maxResults=limit)
    summaries = [s for s in response.get("pipelineExecutionSummaries") or [] if s.get("pipelineExecutionId")]
    if not summaries:
        return None
    newest = max(summaries, key=_started)
    return {"execution": newest, "gate": _evaluation_gate(client, pipeline_name, newest["pipelineExecutionId"])}
