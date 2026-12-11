# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Offline tests of the evidence required for a sandbox Workload release rehearsal."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import verify_portal_workload_release as verify

PIPELINE = "agenticai-workload-rehearsal-demo"
ACCOUNT = "123456789012"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/portal/ReleaseApprover"
REQUEST = "00000000-1111-4444-8888-000000000001"
SOURCE = "FrozenSource"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEPLOY_ROLE = f"arn:aws:iam::{ACCOUNT}:role/StackDeployment"


def change_set(stage, mode):
    return {
        "name": f"{stage}.{mode}",
        "actionTypeId": {"category": "Deploy", "provider": "CloudFormation"},
        "roleArn": DEPLOY_ROLE,
        "configuration": {
            "ActionMode": mode,
            "StackName": stage + "Stack",
            "ChangeSetName": "PipelineChange",
        },
    }


class PipelineHistory:
    def __init__(self, *, managed=False):
        self.source = {
            "name": SOURCE,
            "configuration": {"S3Bucket": "archive", "S3ObjectKey": "source.zip"},
            "outputArtifacts": [{"name": "source"}],
            "actionTypeId": {"category": "Source", "provider": "S3"},
        }
        specs = [
            ("EvaluationGate", "Test", "CodeBuild"),
            ("ProdGatewayApproval", "Approval", "Manual"),
            ("CanaryDeploy", "Build", "CodeBuild"),
            ("CanarySoak", "Build", "CodeBuild"),
        ]
        actions = [
            {
                "name": name,
                "actionTypeId": {"category": category, "provider": provider},
                "configuration": {},
            }
            for name, category, provider in specs
        ]
        modes = ("CHANGE_SET_REPLACE", "CHANGE_SET_EXECUTE")
        preview = [change_set("Nonprod", mode) for mode in modes]
        actions.extend(change_set("Prod", mode) for mode in modes)
        if managed:
            actions[2]["configuration"]["EnvironmentVariables"] = (
                '[{"name":"CANARY_PIPELINE_EXECUTION_ID","value":"binding"}]'
            )
        self.pipeline = {
            "name": PIPELINE,
            "version": 3,
            "roleArn": f"arn:aws:iam::{ACCOUNT}:role/Pipeline",
            "stages": [
                {"name": "Source", "actions": [self.source]},
                {"name": "Nonprod", "actions": preview},
                {"name": "Prod", "actions": actions},
            ],
        }
        self.execution = {
            "pipelineExecutionId": "run",
            "pipelineName": PIPELINE,
            "status": "Succeeded",
            "pipelineVersion": 3,
            "artifactRevisions": [{"name": "source", "revisionId": "immutable-version"}],
        }
        self.actions = [
            {
                "pipelineExecutionId": "run",
                "startTime": START + timedelta(minutes=2 * i),
                "lastUpdateTime": START + timedelta(minutes=2 * i + 1),
                "status": "Succeeded",
                "stageName": stage,
                "actionName": spec["name"],
                "input": {
                    "actionTypeId": spec["actionTypeId"],
                    "roleArn": spec.get("roleArn"),
                    "configuration": deepcopy(spec["configuration"]),
                    "resolvedConfiguration": deepcopy(spec["configuration"]),
                },
            }
            for i, (stage, spec) in enumerate(
                [
                    (stage, spec)
                    for stage, items in (("Nonprod", preview), ("Prod", actions))
                    for spec in items
                ]
            )
        ]
        self.approval = next(a for a in self.actions if a["actionName"] == "ProdGatewayApproval")
        self.approval.update(
            updatedBy=f"arn:aws:sts::{ACCOUNT}:assumed-role/ReleaseApprover/session",
            output={
                "executionResult": {
                    "externalExecutionSummary": f"Agent Factory Portal request {REQUEST}; role security; test"
                }
            },
        )

    def get_pipeline_execution(self, **kwargs):
        assert kwargs == {"pipelineName": PIPELINE, "pipelineExecutionId": "run"}
        return {"pipelineExecution": self.execution}

    def get_pipeline(self, **kwargs):
        assert kwargs == {"name": PIPELINE, "version": 3}
        return {"pipeline": self.pipeline}

    def get_paginator(self, name):
        assert name == "list_action_executions"
        return self

    def paginate(self, **kwargs):
        assert kwargs == {"pipelineName": PIPELINE, "filter": {"pipelineExecutionId": "run"}}
        return [
            {"actionExecutionDetails": self.actions[:2]},
            {"actionExecutionDetails": self.actions[2:]},
        ]

    def read(self):
        return verify.workload_run(self, PIPELINE, "run", ROLE, "eu-west-1")


def test_preview_cannot_touch_the_same_physical_stack_as_release():
    cp = PipelineHistory()
    for spec in cp.pipeline["stages"][1]["actions"]:
        spec["configuration"]["StackName"] = "ProdStack"
    for row in cp.actions[:2]:
        for config in ("configuration", "resolvedConfiguration"):
            row["input"][config]["StackName"] = "ProdStack"
    with pytest.raises(verify.EvidenceError, match="release stack"):
        cp.read()


@pytest.mark.parametrize("case", ["early", "late", "duplicate", "undeclared", "wrong-type"])
def test_evaluation_gate_in_another_stage(case):
    cp = PipelineHistory()
    actions = cp.pipeline["stages"][2]["actions"]
    spec = next(a for a in actions if a["name"] == "EvaluationGate")
    row = next(r for r in cp.actions if r["actionName"] == "EvaluationGate")
    if case != "duplicate":
        actions.remove(spec)
    if case != "undeclared":
        cp.pipeline["stages"][1]["actions"].append(spec)
    row["stageName"] = "Nonprod"
    if case == "late":
        row["lastUpdateTime"] = cp.approval["startTime"] + timedelta(seconds=1)
    if case == "wrong-type":
        spec["actionTypeId"] = row["input"]["actionTypeId"] = {"category": "Approval", "provider": "Manual"}
    if case == "early":
        assert cp.read().request_id == REQUEST
    else:
        with pytest.raises(verify.EvidenceError, match="[Ee]valuation"):
            cp.read()


def test_portal_release_and_exact_previous_source_restore():
    release = PipelineHistory().read()
    assert release.canary_ran and release.request_id == REQUEST
    assert release.targets == [
        ("Nonprod", ACCOUNT, "eu-west-1", "NonprodStack"),
        ("Prod", ACCOUNT, "eu-west-1", "ProdStack"),
    ]
    baseline = replace(
        release,
        execution_id="baseline",
        source="previous",
        started=START - timedelta(days=2),
        ended=START - timedelta(days=1),
    )
    restore = replace(
        release,
        execution_id="restore",
        source="previous",
        request_id="other",
        started=START + timedelta(days=1),
        ended=START + timedelta(days=2),
    )
    verify.verify_restore(baseline, release, restore, ACCOUNT)
    for field, value in [
        ("source", release.source),
        ("execution_id", "run"),
        ("request_id", REQUEST),
        ("targets", [("Nonprod", "111111111111", "eu-west-1", "NonprodStack"), release.targets[1]]),
        ("targets", [("Nonprod", ACCOUNT, "eu-west-1", "OtherPreview"), release.targets[1]]),
        ("targets", [("Nonprod", ACCOUNT, "eu-north-1", "NonprodStack"), release.targets[1]]),
        ("started", START),
    ]:
        with pytest.raises(verify.EvidenceError):
            verify.verify_restore(baseline, release, replace(restore, **{field: value}), ACCOUNT)
    with pytest.raises(verify.EvidenceError, match="rehearsal account"):
        verify.verify_restore(baseline, release, restore, "111111111111")
    # Even identical runs with a consistent preview outside the sandbox cannot certify a rehearsal.
    targets = [("Nonprod", "111111111111", "eu-west-1", "NonprodStack"), release.targets[1]]
    with pytest.raises(verify.EvidenceError, match="rehearsal account"):
        verify.verify_restore(
            *(replace(run, targets=targets) for run in (baseline, release, restore)), ACCOUNT
        )


def test_managed_canary_is_a_distinct_approval_path_and_role_is_exact():
    cp = PipelineHistory(managed=True)
    with pytest.raises(verify.EvidenceError, match="Receipt-protected"):
        cp.read()
    # A valid looking summary signed in a different account cannot count as a Portal decision.
    cp.approval["updatedBy"] = "arn:aws:sts::111111111111:assumed-role/ReleaseApprover/session"
    result = cp.read()
    assert result.receipt_required and result.request_id is None
    cp.approval["updatedBy"] = ROLE
    cp.approval["output"]["executionResult"]["externalExecutionSummary"] = "Approved elsewhere"
    with pytest.raises(verify.EvidenceError, match="request ID"):
        cp.read()


def test_fixture_partial_history_and_unordered_runs_fail():
    for mutation in ("fixture", "prepare", "missing", "foreign", "out-of-order", "failed-retry"):
        cp = PipelineHistory()
        if mutation == "fixture":
            cp.pipeline["stages"].pop(1)
        elif mutation == "prepare":
            cp.pipeline["stages"][-1]["actions"][-1]["configuration"]["ActionMode"] = "CHANGE_SET_REPLACE"
        elif mutation == "missing":
            cp.actions.pop()
        elif mutation == "foreign":
            cp.actions[-1]["pipelineExecutionId"] = "unrelated"
        elif mutation == "out-of-order":
            cp.actions[-1]["startTime"] = START
        else:
            last_try = deepcopy(cp.actions[-1])
            last_try.update(startTime=START + timedelta(days=1), status="Failed")
            cp.actions.append(last_try)
        with pytest.raises(verify.EvidenceError):
            cp.read()


def test_revision_tracks_origin_and_rejects_mutable_sources():
    cp = PipelineHistory()
    original = cp.read().source
    cp.source["configuration"]["S3ObjectKey"] = "different.zip"
    assert cp.read().source != original
    cp.execution["artifactRevisions"][0]["revisionId"] = "null"
    with pytest.raises(verify.EvidenceError, match="immutable"):
        cp.read()
    cp.source.update(
        actionTypeId={"category": "Source", "provider": "CodeStarSourceConnection"},
        configuration={"ConnectionArn": "connection", "FullRepositoryId": "aws-samples/repo"},
    )
    cp.execution["artifactRevisions"][0]["revisionId"] = "main"
    with pytest.raises(verify.EvidenceError, match="full commit"):
        cp.read()
    cp.execution["artifactRevisions"][0]["revisionId"] = "a" * 40
    assert cp.read().source != original


@pytest.mark.parametrize("mode", ["CREATE_UPDATE", "REPLACE_ON_FAILURE", "DELETE_ONLY", "UNKNOWN"])
def test_extra_direct_deployment_is_never_ignored(mode):
    cp = PipelineHistory()
    cp.pipeline["stages"][-1]["actions"].append(change_set("Extra", mode))
    with pytest.raises(verify.EvidenceError, match="Unsupported deployment"):
        cp.read()


@pytest.mark.parametrize(
    "problem",
    [
        "missing-preview",
        "no-history",
        "different-change-set",
        "wrong-role",
        "order",
        "unknown-deploy",
        "changed-retry-target",
    ],
)
def test_cannot_verify_unbound_preview(problem):
    cp = PipelineHistory()
    prepare, execute = cp.actions[:2]
    if problem == "missing-preview":
        cp.pipeline["stages"][1]["actions"].clear()
        del cp.actions[:2]
    elif problem == "no-history":
        del cp.actions[1]
    elif problem == "different-change-set":
        execute["input"]["resolvedConfiguration"]["ChangeSetName"] = "AnotherChange"
    elif problem == "wrong-role":
        execute["input"]["roleArn"] = DEPLOY_ROLE.replace(ACCOUNT, "111111111111")
    elif problem == "order":
        prepare["lastUpdateTime"] = execute["startTime"] + timedelta(seconds=1)
    elif problem == "unknown-deploy":
        cp.actions.append({**execute, "actionName": "UnknownDeploy"})
    else:
        retry = deepcopy(execute)
        retry["input"]["resolvedConfiguration"]["StackName"] = "AnotherStack"
        retry["startTime"] -= timedelta(seconds=1)
        cp.actions.append(retry)
    with pytest.raises(verify.EvidenceError):
        cp.read()
