"""Read the exact publication receipt endorsed by this execution's approval.

The approval summary is JSON data containing an immutable S3 VersionId and SHA.
It never contains a command, Lambda candidate guess, mutable object lookup or
approval token. Start exports this same pointer and its verified binding hash;
Soak must consume both rather than select a candidate from later stack outputs.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import re


class PublicationError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise PublicationError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str,
                      allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def strict_json(raw):
    def pairs(rows):
        result = {}
        for key, value in rows:
            require(key not in result, "duplicate JSON key")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=pairs,
                      parse_constant=lambda _: require(False, "nonfinite JSON value"))


def native(response):
    meta = response.get("ResponseMetadata", {})
    require(meta.get("HTTPStatusCode") == 200 and meta.get("RetryAttempts") == 0,
            "publication read requires HTTP200 without retry")
    return response


def pointer_from_summary(summary, *, bucket, prefix, execution_id):
    require(isinstance(summary, str) and 0 < len(summary) <= 512,
            "approval summary must fit the native 512-character limit")
    pointer = strict_json(summary)
    require(isinstance(pointer, dict) and set(pointer) == {"v", "b", "k", "i", "h"}
            and type(pointer["v"]) is int and pointer["v"] == 1
            and pointer["b"] == bucket
            and pointer["k"] == prefix + execution_id + ".json"
            and isinstance(pointer["i"], str) and 0 < len(pointer["i"]) <= 256
            and pointer["i"] != "null"
            and re.fullmatch(r"[A-Za-z0-9._~+/=-]+", pointer["i"])
            and isinstance(pointer["h"], str) and re.fullmatch(r"[0-9a-f]{64}", pointer["h"]),
            "approval must name the exact execution receipt version and SHA")
    return pointer


def approved_pointer(codepipeline, *, pipeline_name, execution_id, approver_arn,
                     bucket, prefix):
    require(re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", execution_id),
            "exact pipeline execution ID is required")
    rows, token = [], None
    for _ in range(2):
        kwargs = {"pipelineName": pipeline_name,
                  "filter": {"pipelineExecutionId": execution_id}, "maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        page = native(codepipeline.list_action_executions(**kwargs))
        require(isinstance(page.get("actionExecutionDetails"), list),
                "native action history is missing")
        rows.extend(page["actionExecutionDetails"])
        token = page.get("nextToken")
        if not token:
            break
    require(not token and all(row.get("pipelineExecutionId") == execution_id for row in rows)
            and len({row.get("actionExecutionId") for row in rows}) == len(rows),
            "complete unique current execution action history is required")
    approvals = [row for row in rows if row.get("stageName") == "Prod"
                 and row.get("actionName") == "ProdGatewayApproval"]
    require(len(approvals) == 1, "exactly one production approval attempt is required")
    approval = approvals[0]
    require(approval.get("status") == "Succeeded" and approval.get("updatedBy") == approver_arn
            and approval.get("input", {}).get("actionTypeId") == {
                "category": "Approval", "owner": "AWS", "provider": "Manual", "version": "1"},
            "publication requires this execution's successful reviewed manual approval")
    pointer = pointer_from_summary(
        approval.get("output", {}).get("executionResult", {}).get("externalExecutionSummary"),
        bucket=bucket, prefix=prefix, execution_id=execution_id)
    return pointer, approval["actionExecutionId"]


def read_receipt(s3, pointer, *, bucket_owner, kms_key_arn):
    response = s3.get_object(Bucket=pointer["b"], Key=pointer["k"],
                             VersionId=pointer["i"], ExpectedBucketOwner=bucket_owner)
    stream = response["Body"]
    try:
        native(response)
        length = response.get("ContentLength")
        require(type(length) is int and 0 < length <= 512 * 1024
                and response.get("VersionId") == pointer["i"]
                and response.get("ServerSideEncryption") == "aws:kms"
                and response.get("SSEKMSKeyId") == kms_key_arn,
                "receipt requires exact bounded immutable SSE-KMS object version")
        raw = stream.read(length + 1)
        require(len(raw) == length and hashlib.sha256(raw).hexdigest() == pointer["h"],
                "approved receipt body SHA or length differs")
        return strict_json(raw)
    finally:
        stream.close()


def outputs(stack):
    rows = stack.get("Outputs")
    require(isinstance(rows, list) and all(isinstance(row, dict)
            and isinstance(row.get("OutputKey"), str)
            and isinstance(row.get("OutputValue"), str) for row in rows)
            and len({row["OutputKey"] for row in rows}) == len(rows),
            "complete typed unique stack outputs are required")
    return {row["OutputKey"]: row["OutputValue"] for row in rows}


def source_revisions(rows):
    """Compare every native field; normalize only optional aware created timestamps.

    A receipt carries JSON strings, while boto3 may return datetime. The creator
    must preserve all original fields and use an aware ISO8601 created value.
    """
    require(isinstance(rows, list) and rows and all(isinstance(row, dict) for row in rows),
            "complete native source revisions are required")
    result = []
    for original in rows:
        row = dict(original)
        if "created" in row:
            observed = row["created"]
            require(isinstance(observed, (str, datetime)), "source created timestamp is malformed")
            try:
                observed = (datetime.fromisoformat(observed.replace("Z", "+00:00"))
                            if isinstance(observed, str) else observed)
            except ValueError:
                raise PublicationError("source created timestamp is malformed") from None
            require(observed.tzinfo is not None and observed.utcoffset() is not None,
                    "source created timestamp requires a timezone")
            row["created"] = observed.astimezone(timezone.utc).isoformat()
        result.append(row)
    return canonical(result)


def validate_receipt(receipt, *, pipeline_name, execution_id, alias_arn, baseline,
                     baseline_runtime, source_revision, router_stack_arn,
                     runtime_stack_arn, minimum_runtime_exclusive, source_version_id,
                     source_bucket, source_key):
    require(isinstance(receipt, dict) and set(receipt) == {
        "schema", "publication", "rootReview", "peerReview"}
        and receipt["schema"] == "runtime-canary-reviewed-publication-v1",
        "reviewed publication receipt schema differs")
    publication = receipt["publication"]
    require(isinstance(publication, dict) and set(publication) == {
        "pipelineName", "pipelineExecutionId", "aliasArn", "baselineVersion",
        "baselineRuntimeVersion", "candidateVersion", "runtimeVersion",
        "runtimeArn", "sourceRevision", "containerDigestUri", "sourceArtifactRevisions",
        "sourcePublication", "baselineAlias", "assetQualificationReviews",
        "routerStack", "runtimeStack", "routerTemplate", "runtimeTemplate"},
        "complete publication fields are required")
    expected = {"pipelineName": pipeline_name, "pipelineExecutionId": execution_id,
                "aliasArn": alias_arn, "baselineVersion": baseline,
                "baselineRuntimeVersion": baseline_runtime, "sourceRevision": source_revision}
    require(all(publication.get(key) == value for key, value in expected.items()),
            "receipt belongs to another execution, source or baseline")
    require(re.fullmatch(r"s3-sha256:[0-9a-f]{64}", source_revision)
            and isinstance(source_version_id, str) and source_version_id
            and source_version_id != "null", "exact published source VersionId and ZIP SHA are required")
    source = publication["sourcePublication"]
    require(isinstance(source, dict) and set(source) == {
        "bucket", "key", "versionId", "zipSha256", "artifactName", "normalAssemblySha256"}
        and source["bucket"] == source_bucket and source["key"] == source_key
        and source["versionId"] == source_version_id
        and source["zipSha256"] == source_revision[len("s3-sha256:"):]
        and isinstance(source["normalAssemblySha256"], str)
        and re.fullmatch(r"[0-9a-f]{64}", source["normalAssemblySha256"])
        and isinstance(publication["sourceArtifactRevisions"], list)
        and len(publication["sourceArtifactRevisions"]) == 1
        and publication["sourceArtifactRevisions"][0].get("name") == source["artifactName"]
        and publication["sourceArtifactRevisions"][0].get("revisionId") == source_version_id,
        "actual source artifact VersionId and ZIP SHA must join the reviewed normal assembly")
    alias = publication["baselineAlias"]
    require(isinstance(alias, dict) and alias.get("AliasArn") == alias_arn
            and alias.get("FunctionVersion") == baseline
            and not alias.get("RoutingConfig", {}).get("AdditionalVersionWeights", {})
            and isinstance(alias.get("RevisionId"), str) and alias["RevisionId"],
            "reviewed whole baseline alias and revision are required")
    candidate, runtime = publication["candidateVersion"], publication["runtimeVersion"]
    require(isinstance(candidate, str) and re.fullmatch(r"[1-9]\d*", candidate)
            and candidate != baseline and isinstance(runtime, str)
            and re.fullmatch(r"[1-9]\d*", runtime)
            and int(runtime) > int(minimum_runtime_exclusive) and runtime != baseline_runtime,
            "candidate requires distinct actual published Router and new Runtime versions")
    match = re.fullmatch(r"arn:aws:lambda:([a-z0-9-]+):(\d{12}):function:([A-Za-z0-9_-]+):live", alias_arn)
    require(match is not None and re.fullmatch(
        rf"arn:aws:bedrock-agentcore:{match[1]}:{match[2]}:runtime/[A-Za-z][A-Za-z0-9_]{{0,99}}-[A-Za-z0-9]{{10}}",
        publication["runtimeArn"]) and re.fullmatch(
        rf"{match[2]}\.dkr\.ecr\.{match[1]}\.amazonaws\.com/[a-z0-9._/-]+@sha256:[0-9a-f]{{64}}",
        publication["containerDigestUri"]),
        "publication runtime and digest must belong to the reviewed account")
    asset_reviews = publication["assetQualificationReviews"]
    require(isinstance(asset_reviews, list) and len(asset_reviews) == 2,
            "actual native asset qualification requires Root and peer review")
    for report in asset_reviews:
        require(isinstance(report, dict) and report.get("status") == "PASS"
                and report.get("reviewKind") == "ACTUAL_NATIVE_ASSET_QUALIFICATION"
                and report.get("sourceVersionId") == source_version_id
                and report.get("sourceZipSha256") == source["zipSha256"]
                and report.get("normalAssemblySha256") == source["normalAssemblySha256"]
                and report.get("containerDigestUri") == publication["containerDigestUri"]
                and report.get("completeNativeScans") is True
                and type(report.get("highFindings")) is int and report["highFindings"] == 0
                and type(report.get("criticalFindings")) is int and report["criticalFindings"] == 0
                and isinstance(report.get("nativeEvidenceBundleSha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", report["nativeEvidenceBundleSha256"]),
                "actual reviewed asset source/digest/complete zero-HIGH/CRITICAL scans differ")
    require(asset_reviews[0].get("reviewer") == "Root"
            and isinstance(asset_reviews[1].get("reviewer"), str)
            and asset_reviews[1]["reviewer"] not in {"", "Root"},
            "native asset reviews must identify Root and a distinct peer")
    for kind, stack_arn in (("router", router_stack_arn), ("runtime", runtime_stack_arn)):
        stack, template = publication[kind + "Stack"], publication[kind + "Template"]
        require(isinstance(stack, dict) and stack.get("StackId") == stack_arn
                and stack.get("StackStatus") in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
                and isinstance(template, dict) and isinstance(template.get("Resources"), dict),
                "publication requires the exact complete native owner and template")
    ro, rt = outputs(publication["routerStack"]), outputs(publication["runtimeStack"])
    require(all(ro.get(key) == value for key, value in {
        "AliasArn": alias_arn, "CandidateLambdaVersion": candidate,
        "RuntimeArn": publication["runtimeArn"], "RuntimeVersion": runtime,
        "SourceRevision": source_revision, "ContainerDigestUri": publication["containerDigestUri"],
        "EndpointName": "pinned_v" + runtime}.items())
        and all(rt.get(key) == value for key, value in {
            "RuntimeArn": publication["runtimeArn"], "RuntimeVersion": runtime,
            "ContainerDigestUri": publication["containerDigestUri"]}.items()),
        "actual Router outputs must join the deployed Runtime/source/digest")
    publication_sha = digest(publication)
    reviewers = []
    for key in ("rootReview", "peerReview"):
        report = receipt[key]
        require(isinstance(report, dict) and report.get("status") == "PASS"
                and report.get("reviewKind") == "ACTUAL_RUNTIME_ROUTER_PUBLICATION"
                and report.get("publicationSha256") == publication_sha
                and isinstance(report.get("reviewer"), str) and report["reviewer"]
                and report.get("aliasResourceUnchanged") is True
                and report.get("endpoint14AndExistingInvokeGrantsPreserved") is True
                and report.get("fullNativePlanAndTemplatesReviewed") is True,
                "actual publication requires separate Root and peer full-scope reviews")
        reviewers.append(report["reviewer"])
    require(reviewers[0] == "Root" and reviewers[1] != "Root",
            "publication reviews must identify Root and a distinct peer")
    return publication


def verify_runtime_artifact(agentcore, publication):
    runtime_id = publication["runtimeArn"].rsplit("/", 1)[1]
    runtime = native(agentcore.get_agent_runtime(
        agentRuntimeId=runtime_id, agentRuntimeVersion=publication["runtimeVersion"]))
    require(runtime.get("agentRuntimeArn") == publication["runtimeArn"]
            and runtime.get("agentRuntimeId") == runtime_id
            and runtime.get("agentRuntimeVersion") == publication["runtimeVersion"]
            and runtime.get("status") == "READY"
            and runtime.get("agentRuntimeArtifact", {}).get("containerConfiguration", {}).get("containerUri")
            == publication["containerDigestUri"],
            "actual version-specific Runtime artifact differs from approved publication")

def load_publication(codepipeline, s3, agentcore, *, pipeline_name, execution_id,
                     approver_arn, bucket, prefix, bucket_owner, kms_key_arn,
                     alias_arn, baseline, baseline_runtime, source_revision,
                     router_stack_arn, runtime_stack_arn, minimum_runtime_exclusive,
                     source_version_id, source_bucket, source_key,
                     expected_pointer=None, expected_binding_sha256=None):
    pointer, approval_id = approved_pointer(
        codepipeline, pipeline_name=pipeline_name, execution_id=execution_id,
        approver_arn=approver_arn, bucket=bucket, prefix=prefix)
    pointer_encoded = base64.urlsafe_b64encode(canonical(pointer)).decode("ascii")
    require(expected_pointer is None or pointer_encoded == expected_pointer,
            "Soak approval pointer differs from Start")
    receipt = read_receipt(s3, pointer, bucket_owner=bucket_owner, kms_key_arn=kms_key_arn)
    publication = validate_receipt(
        receipt, pipeline_name=pipeline_name, execution_id=execution_id,
        alias_arn=alias_arn, baseline=baseline, baseline_runtime=baseline_runtime,
        source_revision=source_revision, router_stack_arn=router_stack_arn,
        runtime_stack_arn=runtime_stack_arn, minimum_runtime_exclusive=minimum_runtime_exclusive,
        source_version_id=source_version_id, source_bucket=source_bucket, source_key=source_key)
    execution = native(codepipeline.get_pipeline_execution(
        pipelineName=pipeline_name, pipelineExecutionId=execution_id)).get("pipelineExecution", {})
    require(execution.get("pipelineExecutionId") == execution_id
            and execution.get("status") == "InProgress"
            and source_revisions(execution.get("artifactRevisions")) ==
            source_revisions(publication["sourceArtifactRevisions"])
            and isinstance(publication["sourceArtifactRevisions"], list)
            and bool(publication["sourceArtifactRevisions"]),
            "reviewed source artifact revisions differ from the owned native execution")
    binding_sha = digest({"pointer": pointer, "approvalActionExecutionId": approval_id,
                          "publicationSha256": digest(publication)})
    require(expected_binding_sha256 is None or binding_sha == expected_binding_sha256,
            "Soak publication binding differs from Start")
    verify_runtime_artifact(agentcore, publication)
    return publication, {"approvedReceipt": pointer_encoded, "publicationBindingSha256": binding_sha}
