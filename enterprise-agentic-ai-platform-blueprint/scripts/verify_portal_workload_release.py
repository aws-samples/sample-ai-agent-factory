# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Read completed Workload pipeline executions to verify a Portal-approved release rehearsal."""

from __future__ import annotations

import argparse
from collections import defaultdict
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
    targets: list[tuple[str, str, str, str]]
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
            "deployment_stages": sorted({stage for stage, _, _, _ in self.targets}),
            "managed_receipt_required": self.receipt_required,
            "portal_approval_request_id": self.request_id,
            "canary_start_and_soak_succeeded": self.canary_ran,
        }


def change_set_target(spec, row, pipeline_role, region):
    """Bind an observed change set to its versioned declaration and action account."""
    data = row["input"]
    declared = spec["configuration"]
    resolved = data["resolvedConfiguration"]
    action_role = spec.get("roleArn") or pipeline_role
    account = re.fullmatch(r"arn:[^:]+:iam::([0-9]{12}):role/.+", action_role)
    require(
        account
        and data["actionTypeId"] == spec["actionTypeId"]
        and data.get("configuration") == declared
        and (data.get("roleArn") or pipeline_role) == action_role
        and (data.get("region") or region) == (spec.get("region") or region)
        and resolved.get("ActionMode") == declared["ActionMode"]
        and all(
            isinstance(declared.get(k), str)
            and isinstance(resolved.get(k), str)
            and re.fullmatch(r"[a-zA-Z][-a-zA-Z0-9]{0,127}", resolved[k])
            and ("#{" in declared[k] or resolved[k] == declared[k])
            for k in ("StackName", "ChangeSetName")
        ),
        "Unable to bind the CloudFormation change set to its declared workload target",
    )
    return (
        row["stageName"],
        account[1],
        data.get("region") or region,
        resolved["StackName"],
        resolved["ChangeSetName"],
    )


def deployment_targets(pipeline, history, completed, region, approval_start, release_boundary):
    """Verify every declared deploy action, including any RegistryRoles stage before the preview."""
    prepared, executed = {}, {}
    declared_keys = set()
    for stage in pipeline["stages"]:
        for spec in stage["actions"]:
            kind = spec["actionTypeId"]
            if kind["category"] != "Deploy":
                continue
            mode = spec["configuration"].get("ActionMode")
            require(
                kind["provider"] == "CloudFormation" and mode in ("CHANGE_SET_REPLACE", "CHANGE_SET_EXECUTE"),
                "Unsupported deployment action or CloudFormation action mode",
            )
            key = (stage["name"], spec["name"])
            declared_keys.add(key)
            latest = completed(*key)
            targets = {change_set_target(spec, row, pipeline["roleArn"], region) for row in history[key]}
            require(len(targets) == 1, "A deployment retry changed its workload target")
            target = targets.pop()
            if stage["name"] == "Nonprod":
                require(latest["lastUpdateTime"] <= approval_start, "Preview did not finish before approval")
            if mode == "CHANGE_SET_EXECUTE" and stage["name"] == release.APPROVAL_STAGE:
                require(
                    all(release_boundary <= row["startTime"] for row in history[key]),
                    "A deploy ran before completion of the approval or canary",
                )
            entries = prepared if mode == "CHANGE_SET_REPLACE" else executed
            require(target not in entries, "Ambiguous change-set actions for a workload target")
            entries[target] = latest
    require(
        declared_keys
        == {
            key
            for key, rows in history.items()
            if any(r["input"]["actionTypeId"]["category"] == "Deploy" for r in rows)
        },
        "Deployment history does not match the versioned declaration",
    )
    require(
        prepared.keys() == executed.keys(),
        "Each deployment needs a matching change-set preparation and execution",
    )
    require(
        {"Nonprod", release.APPROVAL_STAGE} <= {target[0] for target in executed},
        "A Workload rollout must execute change sets in both Nonprod and Prod",
    )
    release_stacks = {target[1:4] for target in executed if target[0] == release.APPROVAL_STAGE}
    require(
        all(target[1:4] not in release_stacks for target in executed if target[0] != release.APPROVAL_STAGE),
        "A release stack was also deployed by another stage",
    )
    for target, row in executed.items():
        require(prepared[target]["lastUpdateTime"] <= row["startTime"], "A change set ran before preparation")
    # A change set can include the execution ID. Compare stage, account, Region and stack across runs.
    return sorted(target[:4] for target in executed)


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

    history = defaultdict(list)
    specs = {(s["name"], a["name"]): a for s in pipeline["stages"] for a in s["actions"]}
    for row in rows:
        history[row["stageName"], row["actionName"]].append(row)

    def completed(stage, action):
        attempts = history.get((stage, action))
        require(attempts, f"Missing action history for {action}")
        latest = max(attempts, key=lambda r: r["startTime"])
        require(
            latest["status"] == "Succeeded"
            and latest["input"]["actionTypeId"] == specs[stage, action]["actionTypeId"],
            f"The final {action} action did not succeed as declared",
        )
        return latest

    approval = completed(release.APPROVAL_STAGE, approvals[0])
    request_id = portal_request(approval, role)
    require(not (receipt and request_id), "Receipt-protected release unexpectedly has a Portal approval")
    gate_keys = [key for key in specs if key[1] == release.GATE_ACTION]
    require(
        len(gate_keys) <= 1 and set(gate_keys) == {key for key in history if key[1] == release.GATE_ACTION},
        "Ambiguous or incomplete evaluation gate declaration and history",
    )
    if gate_keys:
        gate = completed(*gate_keys[0])
        gate_type = gate["input"]["actionTypeId"]
        require(
            gate_type["provider"] == "CodeBuild" and gate_type["category"] in ("Build", "Test"),
            "Expected a Blueprint CodeBuild evaluation gate",
        )
        require(gate["lastUpdateTime"] <= approval["startTime"], "Evaluation did not precede approval")
    present = {"CanaryDeploy", "CanarySoak"} & actions.keys()
    boundary = approval["lastUpdateTime"]
    if present:
        require(len(present) == 2, "Only one of the two canary actions was declared")
        for action in ("CanaryDeploy", "CanarySoak"):
            step = completed(release.APPROVAL_STAGE, action)
            require(boundary <= step["startTime"], f"{action} ran out of order")
            boundary = step["lastUpdateTime"]
    targets = deployment_targets(pipeline, history, completed, region, approval["startTime"], boundary)
    return Run(
        execution_id,
        version,
        artifact_identity(pipeline, execution),
        targets,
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
        and all(account == rehearsal_account for _, account, _, _ in baseline.targets),
        "The deployment stages, stacks, Regions and rehearsal account must match across all three runs",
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
