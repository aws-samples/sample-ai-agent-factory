# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Read completed Workload pipeline executions to verify a Portal-approved release rehearsal."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any

# Use the same approval names, roles and managed-receipt detection as the deployed Portal.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "apps/agent-factory-portal/api"))
from portal_api import release


class EvidenceError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise EvidenceError(reason)


def artifact_identity(pipeline, execution):
    """Identify the source by origin and immutable revision, even across pipeline versions."""
    sources = [
        a for s in pipeline["stages"] for a in s["actions"] if a["actionTypeId"]["category"] == "Source"
    ]
    revisions = execution.get("artifactRevisions", [])
    require(len(sources) == len(revisions) == 1, "A single source and artifact revision are required")
    source, revision = sources[0], revisions[0]
    require(
        [a["name"] for a in source["outputArtifacts"]] == [revision["name"]],
        "Source artifact names differ",
    )
    provider, config, version = (
        source["actionTypeId"]["provider"],
        source["configuration"],
        revision.get("revisionId"),
    )
    if provider == "S3":
        require(
            isinstance(version, str) and version not in ("", "null"),
            "S3 source needs an immutable VersionId",
        )
        origin = [config["S3Bucket"], config["S3ObjectKey"]]
    elif provider == "CodeStarSourceConnection":
        require(
            isinstance(version, str) and re.fullmatch(r"[0-9a-f]{40}", version),
            "Git source needs a full commit SHA",
        )
        origin = [config["ConnectionArn"], config["FullRepositoryId"]]
    else:
        raise EvidenceError("Unsupported Workload source provider")
    return hashlib.sha256(json.dumps([provider, origin, version]).encode()).hexdigest()


def portal_request(approval, role_arn):
    """The full Pipeline principal and its request summary must identify the same decision."""
    match = re.fullmatch(r"arn:([^:]+):iam::([0-9]{12}):role/(?:.*/)?([^/]+)", role_arn)
    require(match, "The Portal stack lacks a valid release approver role ARN")
    partition, account, role = match.groups()
    principal = approval.get("updatedBy", "")
    session = rf"arn:{re.escape(partition)}:sts::{account}:assumed-role/{re.escape(role)}/[^/]+"
    if principal != role_arn and not re.fullmatch(session, principal):
        return None
    summary = approval.get("output", {}).get("executionResult", {}).get("externalExecutionSummary", "")
    decision = re.fullmatch(
        r"Agent Factory Portal request ([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}); role (\w+); (.+)",
        summary,
    )
    require(
        decision and decision[2] in release.RELEASE_APPROVER_ROLES,
        "Portal decision lacks its request ID, authorized role, or reason",
    )
    return decision[1]


@dataclass
class Run:
    execution_id: str
    version: int
    source: str
    targets: list[tuple[str, str, str]]
    receipt_required: bool
    request_id: str | None
    canary_ran: bool
    started: datetime
    ended: datetime

    def summary(self):
        return {
            "execution_id": self.execution_id,
            "pipeline_version": self.version,
            "source_identity_sha256": self.source,
            "deployed_stacks": len(self.targets),
            "managed_receipt_required": self.receipt_required,
            "portal_approval_request_id": self.request_id,
            "canary_start_and_soak_succeeded": self.canary_ran,
        }


def workload_run(cp, name, execution_id, role, region):
    execution = cp.get_pipeline_execution(pipelineName=name, pipelineExecutionId=execution_id)[
        "pipelineExecution"
    ]
    require(
        execution["pipelineExecutionId"] == execution_id
        and execution["pipelineName"] == name
        and execution["status"] == "Succeeded",
        "A completed, successful execution of this pipeline is required",
    )
    version = execution["pipelineVersion"]
    declaration = cp.get_pipeline(name=name, version=version)
    pipeline = declaration["pipeline"]
    require(
        name.startswith("agenticai-workload-")
        and pipeline["name"] == name
        and pipeline["version"] == version,
        "Could not bind the versioned pipeline declaration",
    )
    receipt = release.declares_receipt(declaration)
    require(receipt is not None, "Unable to determine whether the execution required a release receipt")
    stages = {s["name"]: s for s in pipeline["stages"]}
    require(
        {"Nonprod", release.APPROVAL_STAGE} <= stages.keys(),
        "Expected Blueprint Nonprod and Prod stages",
    )
    actions = {a["name"]: a for a in stages[release.APPROVAL_STAGE]["actions"]}
    approvals = [
        a
        for a in release.APPROVAL_ACTIONS
        if a in actions and actions[a]["actionTypeId"]["provider"] == "Manual"
    ]
    require(len(approvals) == 1, "Expected one Blueprint production approval action")
    pages = cp.get_paginator("list_action_executions").paginate(
        pipelineName=name, filter={"pipelineExecutionId": execution_id}
    )
    rows = [row for page in pages for row in page["actionExecutionDetails"]]
    require(
        rows and all(r["pipelineExecutionId"] == execution_id for r in rows),
        "Action history does not match the execution",
    )
    starts = [r["startTime"] for r in rows]
    ends = [r["lastUpdateTime"] for r in rows]

    def completed(action):
        attempts = [
            r for r in rows if r["stageName"] == release.APPROVAL_STAGE and r["actionName"] == action
        ]
        require(attempts, f"Missing action history for {action}")
        latest = max(attempts, key=lambda r: r["startTime"])
        require(
            latest["status"] == "Succeeded"
            and latest["input"]["actionTypeId"] == actions[action]["actionTypeId"],
            f"The final {action} action did not succeed as declared",
        )
        return latest

    approval = completed(approvals[0])
    request_id = portal_request(approval, role)
    require(not (receipt and request_id), "Receipt-protected release unexpectedly has a Portal approval")
    if release.GATE_ACTION in actions:
        gate = completed(release.GATE_ACTION)
        require(gate["lastUpdateTime"] <= approval["startTime"], "Evaluation did not precede approval")
    present = {"CanaryDeploy", "CanarySoak"} & actions.keys()
    boundary = approval["lastUpdateTime"]
    if present:
        require(len(present) == 2, "Only one of the two canary actions was declared")
        for action in ("CanaryDeploy", "CanarySoak"):
            step = completed(action)
            require(boundary <= step["startTime"], f"{action} ran out of order")
            boundary = step["lastUpdateTime"]
    targets = []
    for action, spec in actions.items():
        if (
            spec["actionTypeId"]["provider"] != "CloudFormation"
            or spec["configuration"]["ActionMode"] != "CHANGE_SET_EXECUTE"
        ):
            continue
        row = completed(action)
        require(boundary <= row["startTime"], "A deploy ran before completion of the approval or canary")
        config = row["input"]["resolvedConfiguration"]
        target_role = row["input"].get("roleArn") or pipeline["roleArn"]
        role_match = re.fullmatch(r"arn:[^:]+:iam::([0-9]{12}):role/.+", target_role)
        require(
            role_match and config.get("ActionMode") == "CHANGE_SET_EXECUTE" and config.get("StackName"),
            "Unable to bind the executed CloudFormation change set to a workload target",
        )
        targets.append((role_match[1], row["input"].get("region") or region, config["StackName"]))
    require(targets, "A Workload rollout must execute at least one CloudFormation change set in Prod")
    return Run(
        execution_id,
        version,
        artifact_identity(pipeline, execution),
        sorted(targets),
        receipt,
        request_id,
        bool(present),
        min(starts),
        max(ends),
    )


def verify_restore(baseline, release_run, restore, rehearsal_account):
    require(
        len({r.execution_id for r in (baseline, release_run, restore)}) == 3
        and baseline.ended <= release_run.started
        and release_run.ended <= restore.started,
        "Expected three distinct nonoverlapping runs in baseline, release, restore order",
    )
    require(
        release_run.source != baseline.source and restore.source == baseline.source,
        "Release must change the source revision and restore must redeploy the exact baseline source",
    )
    require(
        release_run.request_id and restore.request_id and release_run.request_id != restore.request_id,
        "Release and restore must each have their own decision by the Portal",
    )
    require(
        baseline.targets == release_run.targets == restore.targets
        and all(account == rehearsal_account for account, _, _ in baseline.targets),
        "The deployed stacks, Regions and rehearsal account must match across all three runs",
    )


def main():
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ("pipeline", "portal-stack", "region", "release-execution"):
        parser.add_argument("--" + opt, required=True)
    parser.add_argument("--profile")
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("inspect", help="Report one completed rollout and its actual approval path")
    verify = commands.add_parser(
        "verify", help="Verify three completed sandbox executions and two Portal approvals"
    )
    for opt in ("baseline-execution", "restore-execution", "rehearsal-account"):
        verify.add_argument("--" + opt, required=True)
    args = parser.parse_args()
    try:
        aws = boto3.Session(profile_name=args.profile, region_name=args.region)
        stack = aws.client("cloudformation").describe_stacks(StackName=args.portal_stack)["Stacks"][0]
        roles = [
            o["OutputValue"]
            for o in stack.get("Outputs", [])
            if o["OutputKey"] == "PortalReleaseApproverRoleArn"
        ]
        require(len(roles) == 1, "The Portal stack must export its release approver role")
        cp = aws.client("codepipeline")

        def read(execution):
            return workload_run(cp, args.pipeline, execution, roles[0], args.region)

        rollout = read(args.release_execution)
        result: dict[str, Any] = {"release": rollout.summary()}
        if args.command == "verify":
            baseline, restore = read(args.baseline_execution), read(args.restore_execution)
            verify_restore(baseline, rollout, restore, args.rehearsal_account)
            result.update(
                baseline=baseline.summary(), restore=restore.summary(), source_restore_verified=True
            )
        print(json.dumps(result, indent=2))
    except (BotoCoreError, ClientError, EvidenceError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, f"Verification failed: {exc}\n")


if __name__ == "__main__":
    main()
