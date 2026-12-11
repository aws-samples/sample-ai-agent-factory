/*
 * D03WorkstreamRuntimeMemoryStack — opt-in, pipeline-owned native AgentCore
 * Runtime + Memory foundation for a workstream.
 *
 * This stack owns the native AgentCore Runtime and Memory resources exercised by
 * the compatibility and generated-agent live test suites:
 *
 *   - `AWS::BedrockAgentCore::Memory`  — short/long-term memory store, CMK-
 *     encrypted, event-expiry bounded.
 *   - `AWS::BedrockAgentCore::Runtime` — digest-bound ARM64 container with an
 *     environment-qualified execution role.
 *
 * The compatibility variant provides a deterministic API-contract handshake.
 * The generated-agent variant wires `LiteLLMModel`, `MCPClient`, AgentCore
 * Identity, and actor-scoped Memory through the Workload pipeline.
 *
 * Network posture: `networkMode = PUBLIC`, matching the live commit. A VPC
 * (`VPC` network mode) network configuration remains a documented next gate;
 * see the `networkMode` note below.
 *
 * The Runtime execution role is NOT created here. It is a stable, prior-stage
 * resource emitted by `D03WorkstreamRegistryRolesStack` (avoids the
 * fresh-IAM-role → AgentCore control-plane propagation race). This stack
 * imports it by its deterministic ARN (or an explicit override).
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import {
  CfnDeletionPolicy,
  CfnOutput,
  CustomResource,
  Duration,
  RemovalPolicy,
  Stack,
  StackProps,
  Tags,
} from "aws-cdk-lib";
import { CfnMemory, CfnRuntime } from "aws-cdk-lib/aws-bedrockagentcore";
import { Platform } from "aws-cdk-lib/aws-ecr-assets";
import { DockerImageAsset } from "aws-cdk-lib/aws-ecr-assets";
import type { GatewayModelServiceTier } from "@agenticai/platform-baselines";
import {
  ArnPrincipal,
  CfnManagedPolicy,
  Effect,
  ManagedPolicy,
  PolicyDocument,
  PermissionsBoundary as RolePermissionsBoundary,
  PolicyStatement,
  Role,
  ServicePrincipal,
} from "aws-cdk-lib/aws-iam";
import { Key } from "aws-cdk-lib/aws-kms";
import {
  Code,
  Function as LambdaFunction,
  Runtime as LambdaRuntime,
} from "aws-cdk-lib/aws-lambda";
import { Provider } from "aws-cdk-lib/custom-resources";
import { bindReviewedIdentityProviderFramework } from "./identity-provider-framework";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";
import { createHash } from "node:crypto";
import { join } from "node:path";

/** Environment-qualified allocation tags, applied to every emitted resource. */
export interface AllocationTagInputs {
  readonly applicationId: string;
  readonly agentId: string;
  readonly tenantId: string;
  readonly costCentre: string;
}

export interface D03WorkstreamRuntimeMemoryStackProps
  extends StackProps, AllocationTagInputs {
  readonly envName: "nonprod" | "prod";
  /** Optional owned isolated-bootstrap boundary for the generated-agent identity provisioner only. */
  readonly identityProvisionerPermissionsBoundaryName?: string;
  /**
   * Days short-term Memory events are retained. AgentCore requires 3–365.
   * Default 30.
   */
  readonly eventExpiryDays?: number;
  /**
   * Deterministic ARN of the stable, prior-stage Runtime execution role from
   * `D03WorkstreamRegistryRolesStack`. When omitted the ARN is derived from the
   * exact `AgenticAI-D03-<env>-<tenant>-<agent>-runtime` name family in this
   * stack's own account.
   */
  readonly runtimeExecutionRoleArnOverride?: string;
  /**
   * Production always retains its CMK. Nonproduction defaults to `DESTROY`
   * with a seven-day pending-deletion window; set true only for an explicit
   * state-retention test.
   */
  readonly retainMemoryKey?: boolean;
  /**
   * Which agent container image the Runtime runs. Defaults to
   * `"compatibility"` — the intentionally-inert handshake handler proven live
   * at commit `442de00`. Set to `"generated-agent"` to build the real Strands
   * reference agent (`scripts/live-agentcore-generated-agent-spike/agent`) that
   * wires `LiteLLMModel` + `MCPClient` + Memory. The image is still built,
   * scanned to zero HIGH findings, and consumed by digest exactly as before;
   * only the source directory changes. This is the offline bridge for the
   * generated-agent live `InvokeAgentRuntime` gate (roadmap Round 2.B).
   */
  readonly agentImageVariant?: "compatibility" | "generated-agent";
  /**
   * Container environment for the `"generated-agent"` variant. REQUIRED when
   * `agentImageVariant === "generated-agent"` and ignored otherwise — the inert
   * compatibility handler reads only `AGENTCORE_MEMORY_ID`. These values wire
   * the real agent's `LiteLLMModel` + `MCPClient`: the workstream tool Gateway
   * MCP URL, the (cross-account) Platform inference Gateway URL, the allow-listed
   * model id, the mandatory Guardrail id, and the exact subscribed qualified
   * tool names. `tenantId`/`agentId`/`envName` come from the props above.
   */
  readonly generatedAgentRuntimeConfig?: GeneratedAgentRuntimeConfig;
  /**
   * Exact Platform-account CodeBuild role ARN for the mandatory evaluation
   * step. When supplied with the generated-agent image, this stack creates a
   * Workstream-local invoker role trusted only by that principal and allowed
   * to invoke only this Runtime.
   */
  readonly evaluationInvokerPrincipalArn?: string;
  /**
   * Agent telemetry content and redaction contract for CloudWatch Omni and
   * AgentCore Evaluations (ADR-18). Applies to every image variant because the
   * AgentCore Runtime exports spans regardless of the container's code.
   */
  readonly telemetry?: RuntimeTelemetryConfig;
}

/**
 * Span content contract for a Runtime (ADR-18).
 *
 * AgentCore injects `AGENT_OBSERVABILITY_ENABLED` and the OTLP exporter
 * defaults itself; this blueprint never duplicates them. The only variables a
 * cell sets are the two below.
 */
export interface RuntimeTelemetryConfig {
  /**
   * Keep prompt and response content in spans (`AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT=true`).
   * Required for Agent traces and for every evaluator to score anything.
   * Default false: content stays out of telemetry unless the cell's data
   * classification allows it for this version.
   */
  readonly keepPromptContentInSpans?: boolean;
  /**
   * Span attributes to replace with `REDACTED` in-process before export
   * (`AWS_REDACT_SPAN_ATTRIBUTES`). Wildcards are accepted, for example
   * `llm.input_messages.*`. Redaction is irreversible and redacted traces
   * score blank.
   */
  readonly redactSpanAttributes?: readonly string[];
}

/** Runtime container environment for the generated-agent image variant. */
export interface GeneratedAgentRuntimeConfig {
  /** Workstream tool Gateway MCP endpoint URL (ends with `/mcp`). */
  readonly mcpGatewayUrl: string;
  /** Platform inference Gateway URL (OpenAI-compatible base derived from it). */
  readonly inferenceGatewayUrl: string;
  /** Allow-listed provider-qualified model id for inference. */
  readonly modelId: string;
  /** Requested inference service tier. Defaults to Standard. */
  readonly serviceTier?: GatewayModelServiceTier;
  /** Mandatory Bedrock Guardrail identifier applied on every inference call. */
  readonly guardrailId: string;
  /** Exact subscribed qualified tool names (`<TargetName>___<ToolName>`). */
  readonly subscribedTools: readonly string[];
  /** OAuth scope required by the inference Gateway JWT authorizer. */
  readonly inferenceScope: string;
  /**
   * Platform M2M secret ARN (Stage A) holding the inference Gateway's Cognito
   * client id + secret + issuer/token endpoints. Read once at deploy time by
   * the credential-provider custom resource to seed CognitoOauth2.
   */
  readonly m2mSecretArn: string;
}

/** Native AgentCore network modes modeled by CfnRuntime. */
const NETWORK_MODE_PUBLIC = "PUBLIC";

/**
 * Inline handler for the credential-provider custom resource. Reads the
 * Platform M2M secret, then creates (Create/Update) or deletes (Delete) the
 * WorkloadIdentity + CognitoOauth2 credential provider. The client secret is
 * read in-process only and never logged or returned.
 */
const CREDENTIAL_PROVIDER_HANDLER = `
"""Source-role custom-resource handler: exact-version Invoke only."""
if not __debug__:
    raise RuntimeError("Optimized Python is forbidden")
import json
import re
import time
import boto3
from botocore.config import Config


def require(value):
    if not value:
        raise RuntimeError("Exact immutable broker handoff differs")


def on_event(event, context):
    props = event["ResourceProperties"]
    require(set(props) == {"ServiceToken", "Region", "BrokerVersionArn", "BrokerConfigSha256"})
    arn = props["BrokerVersionArn"]
    account = event["StackId"].split(":")[4]
    require(re.fullmatch(
        "arn:aws:lambda:" + re.escape(props["Region"]) + ":" + re.escape(account)
        + r":function:AgenticAI-D03-(nonprod|prod)-[A-Za-z0-9_-]+-idbroker:[1-9][0-9]*", arn))
    require(re.fullmatch(r"[a-f0-9]{64}", props["BrokerConfigSha256"]))
    require(event["RequestType"] in {"Create", "Update", "Delete"})
    payload = {
        "schema": 1, "requestType": event["RequestType"], "stackId": event["StackId"],
        "logicalResourceId": event["LogicalResourceId"], "requestId": event["RequestId"],
        "physicalResourceId": event.get("PhysicalResourceId", "") if event["RequestType"] != "Create" else "",
        "notAfter": int(time.time() + min(570, context.get_remaining_time_in_millis() / 1000 - 15)),
    }
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    client = boto3.Session(region_name=props["Region"]).client("lambda", config=Config(
        retries={"total_max_attempts": 1, "mode": "standard"},
        connect_timeout=5, read_timeout=590, proxies={}))
    dispatch = client.invoke
    require(time.time() < payload["notAfter"])
    # One Invoke. SDK/CFN transport ambiguity never causes a handler-local retry.
    response = dispatch(FunctionName=arn, InvocationType="RequestResponse", Payload=body)
    require(response.get("StatusCode") == 200 and not response.get("FunctionError")
            and response.get("ExecutedVersion") == arn.rsplit(":", 1)[1])
    raw = response["Payload"].read(4097)
    require(len(raw) <= 4096)
    result = json.loads(raw)
    require(result.get("ok") is True and result.get("requestId") == payload["requestId"]
            and result.get("requestType") == payload["requestType"]
            and result.get("brokerConfigSha256") == props["BrokerConfigSha256"]
            and result.get("brokerOwnsCreatorReceipts") is True)
    require(isinstance(result.get("physicalResourceId"), str)
            and isinstance(result.get("workloadName"), str))
    return {"PhysicalResourceId": result["physicalResourceId"],
            "Data": {"WorkloadName": result["workloadName"]}}

`;

/*
 * ---------------------------------------------------------------------------
 * Live-preflight image scan gate
 * ---------------------------------------------------------------------------
 * LANDMINE (live-observed 2026-09-21, Workstream account/us-west-2): the CDK
 * bootstrap container-assets repository had `scanOnPush=false`, no registry
 * scanning configuration, and zero scanned images. A `DescribeImages`-only
 * digest lookup therefore resolved a digest for an image whose vulnerability
 * posture had never been assessed, and handed it straight to `CreateRuntime`.
 *
 * This gate closes that hole at deploy time. It never mutates or deletes the
 * shared bootstrap repository: it reads the exact immutable asset tag, starts
 * at most one ECR basic scan for exactly that digest when no scan exists,
 * polls only that digest, and refuses to yield a container URI unless the scan
 * reached a usable status with zero CRITICAL and zero HIGH findings.
 *
 * Every status string below is taken verbatim from the pinned ECR service
 * model (`botocore` `ecr/2015-09-21`, shape `ScanStatus`): IN_PROGRESS,
 * COMPLETE, FAILED, UNSUPPORTED_IMAGE, ACTIVE, PENDING,
 * SCAN_ELIGIBILITY_EXPIRED, FINDINGS_UNAVAILABLE, LIMIT_EXCEEDED, and
 * IMAGE_ARCHIVED. Severity names come from shape `FindingSeverity`.
 */

/**
 * Statuses that carry trustworthy `findingSeverityCounts`. `COMPLETE` is the
 * ECR basic-scanning terminal success this gate drives towards; `ACTIVE` is the
 * equivalent Inspector enhanced-scanning status, accepted so that an account
 * which later enables enhanced scanning still converges instead of timing out.
 * Both are gated by the identical zero-CRITICAL/zero-HIGH check below.
 */
const USABLE_SCAN_STATUSES = ["COMPLETE", "ACTIVE"] as const;
/** Statuses that are still converging — keep polling, bounded by the waiter. */
const PENDING_SCAN_STATUSES = ["IN_PROGRESS", "PENDING"] as const;
/** Statuses that can never become usable — fail closed immediately. */
const TERMINAL_SCAN_STATUSES = [
  "FAILED",
  "UNSUPPORTED_IMAGE",
  "SCAN_ELIGIBILITY_EXPIRED",
  "FINDINGS_UNAVAILABLE",
  "LIMIT_EXCEEDED",
  "IMAGE_ARCHIVED",
] as const;
/** Any nonzero count in these severities blocks Runtime creation outright. */
const BLOCKING_SCAN_SEVERITIES = ["CRITICAL", "HIGH"] as const;
/** Bounded waiter: fixed 15 s polls inside a hard 30 min ceiling. */
const SCAN_POLL_INTERVAL = Duration.seconds(15);
const SCAN_TOTAL_TIMEOUT = Duration.minutes(30);
/**
 * Bounded per-call SDK budget. `total_max_attempts` includes the initial call,
 * unlike Config's `max_attempts`; two total attempts fit the Lambda timeout
 * even after the standard retry mode's maximum backoff.
 */
const SCAN_SDK_TOTAL_MAX_ATTEMPTS = 2;
const SCAN_SDK_CONNECT_TIMEOUT_SECONDS = 3;
const SCAN_SDK_READ_TIMEOUT_SECONDS = 10;

/**
 * Inline `onEvent`/`isComplete` handler for the image scan gate. Deliberately
 * composed of small single-purpose wrappers so a failure names the exact step
 * that refused. Every ECR call is read-only apart from one `StartImageScan`,
 * and `Delete` performs no API call at all — the bootstrap repository and its
 * images are shared infrastructure that outlive this stack.
 */
const AGENT_IMAGE_SCAN_GATE_HANDLER = `
import json
import os
import re
import time
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

ACCOUNT_ID_PATTERN = re.compile(r"^[0-9]{12}$")
CONTENT_HASH_PATTERN = re.compile(r"^[0-9a-f]{64}$")
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


def _bounded_client():
    """One ECR client with an explicitly bounded retry/timeout budget."""
    return boto3.client(
        "ecr",
        config=Config(
            retries={
                "total_max_attempts": int(os.environ["SDK_TOTAL_MAX_ATTEMPTS"]),
                "mode": "standard",
            },
            connect_timeout=int(os.environ["SDK_CONNECT_TIMEOUT_SECONDS"]),
            read_timeout=int(os.environ["SDK_READ_TIMEOUT_SECONDS"]),
        ),
    )


def _status_set(name):
    """Parse one comma-separated status/severity allow-list from the template."""
    return {item.strip() for item in (os.environ.get(name) or "").split(",") if item.strip()}


def _deny(message):
    raise RuntimeError("AgentImageScanGate: " + message)


def _required_property(properties, key):
    value = properties.get(key)
    if not isinstance(value, str) or not value:
        _deny("missing required resource property '" + key + "'.")
    return value


def _checked_registry_id(registry_id):
    if not isinstance(registry_id, str) or not ACCOUNT_ID_PATTERN.match(registry_id):
        _deny("refusing a malformed registry id.")
    return registry_id


def _checked_content_hash(value, label):
    if not isinstance(value, str) or not CONTENT_HASH_PATTERN.match(value):
        _deny("refusing a malformed " + label + ".")
    return value


def _checked_digest(digest):
    """Refuse anything that is not an exact sha256 content address."""
    if not isinstance(digest, str) or not DIGEST_PATTERN.match(digest):
        _deny("refusing a malformed image digest.")
    return digest


def _scan_status(payload):
    return str(((payload.get("imageScanStatus") or {}).get("status") or "")).upper()


def _classify(status):
    """USABLE -> evaluate findings, PENDING -> poll, else fail closed."""
    if not status:
        return "ABSENT"
    if status in _status_set("USABLE_SCAN_STATUSES"):
        return "USABLE"
    if status in _status_set("PENDING_SCAN_STATUSES"):
        return "PENDING"
    if status in _status_set("TERMINAL_SCAN_STATUSES"):
        return "TERMINAL"
    return "UNKNOWN"


def _assert_image_identity(detail, registry_id, repository_name, image_tag):
    """Fail closed on any drift between what was asked for and what returned."""
    if detail.get("registryId") != registry_id:
        _deny("registry identity drift in DescribeImages.")
    if detail.get("repositoryName") != repository_name:
        _deny("repository identity drift in DescribeImages.")
    if image_tag not in (detail.get("imageTags") or []):
        _deny("image tag identity drift in DescribeImages.")
    return _checked_digest(detail.get("imageDigest"))


def resolve_tag_to_digest(client, registry_id, repository_name, image_tag):
    """Resolve the exact immutable asset tag to exactly one image detail."""
    response = client.describe_images(
        registryId=registry_id,
        repositoryName=repository_name,
        imageIds=[{"imageTag": image_tag}],
    )
    details = response.get("imageDetails") or []
    if len(details) != 1:
        _deny("expected exactly one image for the asset tag, observed " + str(len(details)) + ".")
    detail = details[0]
    return _assert_image_identity(detail, registry_id, repository_name, image_tag), detail


def start_basic_scan(client, registry_id, repository_name, digest):
    """Start at most one basic scan for exactly this digest."""
    try:
        response = client.start_image_scan(
            registryId=registry_id,
            repositoryName=repository_name,
            imageId={"imageDigest": digest},
        )
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code == "LimitExceededException":
            # ECR permits one basic scan per image per 24 h. If this limit is
            # account-wide instead, the bounded findings poll still fails
            # closed because no scan can materialize for this exact digest.
            return "IN_PROGRESS"
        raise
    if response.get("registryId") != registry_id:
        _deny("registry identity drift in StartImageScan.")
    if response.get("repositoryName") != repository_name:
        _deny("repository identity drift in StartImageScan.")
    if ((response.get("imageId") or {}).get("imageDigest")) != digest:
        _deny("digest identity drift in StartImageScan.")
    return _scan_status(response) or "IN_PROGRESS"


def _scan_page_identity(response, registry_id, repository_name, digest):
    if not isinstance(response, dict):
        _deny("missing scan response.")
    if response.get("registryId") != registry_id:
        _deny("registry identity drift in DescribeImageScanFindings.")
    if response.get("repositoryName") != repository_name:
        _deny("repository identity drift in DescribeImageScanFindings.")
    if ((response.get("imageId") or {}).get("imageDigest")) != digest:
        _deny("digest identity drift in DescribeImageScanFindings.")


def _scan_counts(payload):
    severities = {"INFORMATIONAL", "LOW", "MEDIUM", "HIGH", "CRITICAL"}
    counts = payload.get("findingSeverityCounts")
    if (not isinstance(counts, dict) or not set(counts) <= severities
            or any(type(value) is not int or value < 0 for value in counts.values())):
        _deny("missing or invalid scan severity counts.")
    return counts


def _scan_page_header(response):
    payload = response.get("imageScanFindings")
    if not isinstance(payload, dict):
        _deny("missing scan findings payload.")
    _scan_counts(payload)
    completed = payload.get("imageScanCompletedAt")
    if (not isinstance(completed, datetime) or completed.tzinfo is None
            or completed > datetime.now(timezone.utc)):
        _deny("missing or invalid scan completion timestamp.")
    source_updated = payload.get("vulnerabilitySourceUpdatedAt")
    if source_updated is not None and (
            not isinstance(source_updated, datetime) or source_updated.tzinfo is None
            or source_updated > datetime.now(timezone.utc)):
        _deny("invalid vulnerability source timestamp.")
    return {
        "imageScanStatus": response.get("imageScanStatus"),
        "imageId": response.get("imageId"),
        "metadata": {key: value for key, value in payload.items()
                     if key not in {"findings", "enhancedFindings"}},
    }


def describe_digest_findings(client, registry_id, repository_name, digest):
    """Read every bounded findings page for ONLY this exact digest."""
    iterator = iter(client.get_paginator("describe_image_scan_findings").paginate(
        registryId=registry_id,
        repositoryName=repository_name,
        imageId={"imageDigest": digest},
        PaginationConfig={"PageSize": 1000},
    ))
    deadline = time.monotonic() + 20
    first = header = None
    seen_tokens, seen_rows = set(), set()
    rows = {"findings": [], "enhancedFindings": []}
    for page_index in range(8):
        if time.monotonic() >= deadline:
            _deny("scan pagination deadline exceeded.")
        response = next(iterator)
        _scan_page_identity(response, registry_id, repository_name, digest)
        if first is None:
            first = response
            # Pending/terminal/unknown states are handled by the existing
            # waiter. Only a usable scan may supply qualification evidence.
            if _classify(_scan_status(response)) != "USABLE":
                return response
            header = _scan_page_header(response)
        payload = response.get("imageScanFindings")
        token = response.get("nextToken")
        if token is not None and not isinstance(token, str):
            _deny("invalid scan pagination token.")
        # Observed ECR enhanced-scanning terminal response: the continuation
        # is empty and omits global counters/source time. It is admissible
        # only after a fully validated first page; never as a first page.
        empty_terminal = (
            page_index > 0 and not token
            and isinstance(payload, dict)
            and payload == {
                "findings": [],
                "imageScanCompletedAt": header["metadata"]["imageScanCompletedAt"],
            }
            and response.get("imageScanStatus") == header["imageScanStatus"]
            and response.get("imageId") == header["imageId"]
        )
        if not empty_terminal:
            if _scan_page_header(response) != header:
                _deny("scan status, counts or timestamps changed during pagination.")
            names = [name for name in rows if name in payload]
            if not names or any(not isinstance(payload[name], list) for name in names):
                _deny("missing or invalid scan findings lists.")
            if sum(len(payload[name]) for name in names) > 1000:
                _deny("scan page exceeds the bounded finding count.")
            for name in names:
                for row in payload[name]:
                    if not isinstance(row, dict) or row.get("severity") not in {
                            "INFORMATIONAL", "LOW", "MEDIUM", "HIGH", "CRITICAL"}:
                        _deny("unknown or invalid finding severity.")
                    if name == "enhancedFindings":
                        key = row.get("findingArn")
                        if not isinstance(key, str) or not key:
                            _deny("missing enhanced finding identity.")
                    else:
                        key = json.dumps(row, sort_keys=True, separators=(",", ":"))
                    identity = (name, key)
                    if identity in seen_rows:
                        _deny("duplicate finding during pagination.")
                    seen_rows.add(identity)
                    rows[name].append(row)
        if not token:
            counts = header["metadata"]["findingSeverityCounts"]
            all_rows = rows["findings"] + rows["enhancedFindings"]
            observed = {severity: sum(row["severity"] == severity for row in all_rows)
                        for severity in {"INFORMATIONAL", "LOW", "MEDIUM", "HIGH", "CRITICAL"}}
            # A missing severity key is zero only after explicit typed global
            # counts, complete pagination and exact full-list reconciliation.
            if any(observed[severity] != counts.get(severity, 0) for severity in observed):
                _deny("complete findings disagree with global severity counts.")
            combined = dict(first)
            combined.pop("nextToken", None)
            combined["imageScanFindings"] = dict(header["metadata"])
            combined["imageScanFindings"].update(rows)
            combined["_scanPaginationComplete"] = True
            return combined
        if token in seen_tokens:
            _deny("repeated scan pagination token.")
        seen_tokens.add(token)
    _deny("scan pagination exceeds eight pages.")


def blocking_findings(response):
    """Require complete validated evidence before the unchanged zero gate."""
    if response.get("_scanPaginationComplete") is not True:
        _deny("scan findings pagination is incomplete.")
    payload = response.get("imageScanFindings")
    if not isinstance(payload, dict):
        _deny("missing scan findings payload.")
    counts = _scan_counts(payload)
    blocking = {}
    for severity in sorted(_status_set("BLOCKING_SCAN_SEVERITIES")):
        observed = counts.get(severity, 0)
        if observed > 0:
            blocking[severity] = observed
    return blocking


def on_event(event, _context):
    """Resolve the digest and ensure a scan is running. No Delete-time calls."""
    request_type = event.get("RequestType")
    properties = event.get("ResourceProperties") or {}
    if request_type == "Delete":
        # Shared bootstrap repository and images are NEVER deleted here.
        return {"PhysicalResourceId": event.get("PhysicalResourceId")}
    if request_type not in ("Create", "Update"):
        _deny("unsupported request type '" + str(request_type) + "'.")
    registry_id = _checked_registry_id(_required_property(properties, "RegistryId"))
    repository_name = _required_property(properties, "RepositoryName")
    image_tag = _checked_content_hash(_required_property(properties, "ImageTag"), "image tag")
    asset_hash = _checked_content_hash(_required_property(properties, "AssetHash"), "asset hash")
    contract_hash = _checked_content_hash(
        _required_property(properties, "GateContractSha256"), "gate contract hash"
    )
    if image_tag != asset_hash:
        _deny("image tag does not equal the content-addressed asset hash.")
    client = _bounded_client()
    digest, detail = resolve_tag_to_digest(client, registry_id, repository_name, image_tag)
    status = _scan_status(detail)
    state = _classify(status)
    if state == "TERMINAL":
        _deny("refusing image with terminal scan status '" + status + "'.")
    if state == "UNKNOWN":
        _deny("refusing image with unknown scan status '" + status + "'.")
    if state == "ABSENT":
        # Enhanced and newer basic scans omit status from DescribeImages.
        # Only an explicit absence of digest findings permits a basic start.
        try:
            status = _scan_status(describe_digest_findings(
                client, registry_id, repository_name, digest
            ))
        except ClientError as error:
            if error.response.get("Error", {}).get("Code", "") != "ScanNotFoundException":
                raise
            status = start_basic_scan(client, registry_id, repository_name, digest)
        resolved_state = _classify(status)
        if resolved_state in ("ABSENT", "TERMINAL", "UNKNOWN"):
            _deny("refusing non-converging scan status '" + status + "'.")
    return {
        "PhysicalResourceId": "agent-image-scan-" + asset_hash + "-" + contract_hash[:12],
        "Data": {
            "ImageDigest": digest,
            "RegistryId": registry_id,
            "RepositoryName": repository_name,
            "ScanStatus": status,
        },
    }


def is_complete(event, _context):
    """Poll only the resolved digest; refuse on findings, terminal or unknown."""
    if event.get("RequestType") == "Delete":
        return {"IsComplete": True}
    properties = event.get("ResourceProperties") or {}
    registry_id = _checked_registry_id(_required_property(properties, "RegistryId"))
    repository_name = _required_property(properties, "RepositoryName")
    data = event.get("Data") or {}
    if data.get("RegistryId") != registry_id:
        _deny("registry identity drift between waiter phases.")
    if data.get("RepositoryName") != repository_name:
        _deny("repository identity drift between waiter phases.")
    digest = _checked_digest(data.get("ImageDigest"))
    try:
        response = describe_digest_findings(
            _bounded_client(), registry_id, repository_name, digest
        )
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code == "ScanNotFoundException":
            # The started scan is not yet registered. Bounded by the waiter.
            return {"IsComplete": False}
        raise
    status = _scan_status(response)
    state = _classify(status)
    if state == "PENDING":
        return {"IsComplete": False}
    if state != "USABLE":
        _deny("refusing non-usable scan status '" + status + "'.")
    blocking = blocking_findings(response)
    if blocking:
        _deny(
            "refusing Runtime creation for digest "
            + digest
            + " with blocking findings "
            + json.dumps(blocking, sort_keys=True)
            + "."
        )
    return {
        "IsComplete": True,
        "Data": {
            "ImageDigest": digest,
            "RegistryId": registry_id,
            "RepositoryName": repository_name,
            "ScanStatus": status,
        },
    }
`;

/** Runtime is usable at this status; Memory at ACTIVE. */
export class D03WorkstreamRuntimeMemoryStack extends Stack {
  readonly memory: CfnMemory;
  readonly runtime: CfnRuntime;
  readonly runtimeArnOutput: CfnOutput;
  readonly memoryKey: Key;
  /**
   * Deploy-time preflight gate. Completes only when the exact asset digest has
   * a usable ECR scan with zero CRITICAL and zero HIGH findings.
   */
  readonly imageScanGate: CustomResource;
  /** Exact digest-pinned image URI (`<repositoryUri>@sha256:<digest>`). */
  readonly containerDigestUri: string;

  constructor(
    scope: Construct,
    id: string,
    props: D03WorkstreamRuntimeMemoryStackProps,
  ) {
    super(scope, id, props);
    if (props.identityProvisionerPermissionsBoundaryName !== undefined && props.agentImageVariant !== "generated-agent") {
      throw new Error("D03WorkstreamRuntimeMemoryStack: identity provisioner boundary requires the generated-agent variant.");
    }

    // The scan gate adds Lambda, IAM, and Step Functions support resources.
    // Apply the mandatory five-tag contract at stack scope so every taggable
    // descendant receives the same allocation identity as Runtime and Memory.
    for (const [key, value] of Object.entries(
      this.allocationTagRecord(props),
    )) {
      Tags.of(this).add(key, value);
    }

    const eventExpiryDays = props.eventExpiryDays ?? 30;
    if (
      !Number.isSafeInteger(eventExpiryDays) ||
      eventExpiryDays < 3 ||
      eventExpiryDays > 365
    ) {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: eventExpiryDays must be an integer from 3 through 365.",
      );
    }

    const base = `${props.envName}-${props.tenantId}-${props.agentId}`;
    // AgentCore Runtime/Memory names use the [A-Za-z][A-Za-z0-9_]* charset —
    // hyphens are invalid — so the hyphenated base is translated to underscores.
    const underscoreBase = base.replace(/-/g, "_");
    const runtimeName = `AgenticAI_D03_${underscoreBase}_runtime`;
    const memoryName = `AgenticAI_D03_${underscoreBase}_memory`;
    for (const [kind, name] of Object.entries({
      runtime: runtimeName,
      memory: memoryName,
    })) {
      if (name.length > 48 || !/^[A-Za-z][A-Za-z0-9_]*$/.test(name)) {
        throw new Error(
          `D03WorkstreamRuntimeMemoryStack: ${kind} name '${name}' is invalid for AgentCore.`,
        );
      }
    }

    // Production is never reversible; nonprod may opt into DESTROY + 7d.
    const retainKey =
      props.envName === "prod" ? true : (props.retainMemoryKey ?? false);
    const keyRemovalPolicy = retainKey
      ? RemovalPolicy.RETAIN
      : RemovalPolicy.DESTROY;
    const keyPendingWindow = retainKey ? Duration.days(30) : Duration.days(7);

    // ---- Memory CMK (rotating, service-scoped) ----
    this.memoryKey = this.buildMemoryKey(
      base,
      memoryName,
      keyRemovalPolicy,
      keyPendingWindow,
      this.runtimeExecutionRoleArn(props),
    );
    for (const [key, value] of Object.entries(
      this.allocationTagRecord(props),
    )) {
      Tags.of(this.memoryKey).add(key, value);
    }

    // ---- Memory ----
    this.memory = new CfnMemory(this, "Memory", {
      name: memoryName,
      description: `AgentCore Memory for ${props.tenantId}/${props.agentId} (${props.envName}).`,
      eventExpiryDuration: eventExpiryDays,
      encryptionKeyArn: this.memoryKey.keyArn,
      tags: this.allocationTagRecord(props),
    });
    this.memory.applyRemovalPolicy(RemovalPolicy.DESTROY);
    if (props.envName === "prod") {
      this.memory.cfnOptions.updateReplacePolicy = CfnDeletionPolicy.RETAIN;
    }

    // ---- Container image (ARM64) resolved to an exact SCANNED digest ----
    const scanned = this.resolveScannedContainerDigestUri(props);
    this.imageScanGate = scanned.gate;
    this.containerDigestUri = scanned.uri;

    // ---- AgentCore Identity (generated-agent only) ----
    // WorkloadIdentity + CognitoOauth2 credential provider seeded from the
    // Platform M2M secret, so the Runtime can exchange its workload-identity
    // token for an inference-Gateway bearer via GetResourceOauth2Token.
    const identityProvider =
      props.agentImageVariant === "generated-agent"
        ? this.buildInferenceCredentialProvider(props)
        : undefined;

    // ---- Runtime ----
    const runtimeRoleArn = this.runtimeExecutionRoleArn(props);
    this.runtime = new CfnRuntime(this, "Runtime", {
      agentRuntimeName: runtimeName,
      description: `AgentCore Runtime for ${props.tenantId}/${props.agentId} (${props.envName}). ${
        props.agentImageVariant === "generated-agent"
          ? "Generated Strands agent; LiteLLMModel + MCPClient + Memory wired."
          : "Inert compatibility handler; LLM/MCP unwired."
      }`,
      agentRuntimeArtifact: {
        containerConfiguration: {
          containerUri: this.containerDigestUri,
        },
      },
      networkConfiguration: {
        // PUBLIC matches live commit 88d5381. VPC network mode is a documented
        // next gate: it requires AgentCore-compatible subnets/SG plumbed
        // through networkModeConfig and independent live proof.
        networkMode: NETWORK_MODE_PUBLIC,
      },
      roleArn: runtimeRoleArn,
      // Compatibility variant reads ONLY AGENTCORE_MEMORY_ID. The generated
      // agent additionally needs its LLM/MCP/tenant wiring (validated below).
      environmentVariables: this.buildRuntimeEnvironment(
        props,
        identityProvider,
      ),
      tags: this.allocationTagRecord(props),
    });
    this.runtime.applyRemovalPolicy(RemovalPolicy.DESTROY);
    // Runtime depends on Memory: the memory id is injected into its env.
    this.runtime.addDependency(this.memory);
    // Runtime depends on the COMPLETED scan gate. The container URI already
    // references the gate's digest attribute, but the dependency is made
    // explicit so the ordering survives any future URI refactor.
    this.runtime.node.addDependency(this.imageScanGate);
    // Runtime depends on the credential provider so the inference bearer is
    // available on first invocation.
    if (identityProvider) {
      this.runtime.node.addDependency(identityProvider);
    }
    if (props.evaluationInvokerPrincipalArn) {
      this.buildEvaluationInvokerRole(
        props,
        props.evaluationInvokerPrincipalArn,
      );
    }

    this.runtimeArnOutput = this.emitOutputs(runtimeRoleArn);
  }

  /**
   * Runtime container environment, variant-aware. The compatibility handler
   * reads only `AGENTCORE_MEMORY_ID`. The generated agent also needs its
   * tenant/agent/env identity, the mandatory Guardrail id, the allow-listed
   * model id, the workstream MCP tool Gateway URL, the Platform inference
   * Gateway URL, and the exact subscribed qualified tool names. Missing config
   * for the generated-agent variant fails closed at synth.
   */
  private buildRuntimeEnvironment(
    props: D03WorkstreamRuntimeMemoryStackProps,
    identityProvider?: CustomResource,
  ): Record<string, string> {
    const env: Record<string, string> = {
      AGENTCORE_MEMORY_ID: this.memory.attrMemoryId,
      ...this.telemetryEnvironment(props.telemetry),
    };
    if (props.agentImageVariant !== "generated-agent") {
      return env;
    }
    const cfg = props.generatedAgentRuntimeConfig;
    if (!cfg) {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: generatedAgentRuntimeConfig is required when agentImageVariant is 'generated-agent'.",
      );
    }
    const missing = (
      [
        ["mcpGatewayUrl", cfg.mcpGatewayUrl],
        ["inferenceGatewayUrl", cfg.inferenceGatewayUrl],
        ["modelId", cfg.modelId],
        ["guardrailId", cfg.guardrailId],
        ["inferenceScope", cfg.inferenceScope],
        ["m2mSecretArn", cfg.m2mSecretArn],
      ] as const
    )
      .filter(([, v]) => !v || v.trim().length === 0)
      .map(([k]) => k);
    if (missing.length > 0) {
      throw new Error(
        `D03WorkstreamRuntimeMemoryStack: generatedAgentRuntimeConfig is missing required value(s): ${missing.join(", ")}.`,
      );
    }
    if (cfg.subscribedTools.length === 0) {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: generatedAgentRuntimeConfig.subscribedTools must list at least one qualified tool name.",
      );
    }
    const serviceTier = cfg.serviceTier === undefined ? "standard" : cfg.serviceTier;
    if (serviceTier !== "standard" && serviceTier !== "priority") {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: generatedAgentRuntimeConfig.serviceTier must be standard or priority.",
      );
    }
    if (!identityProvider) {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: the generated-agent variant requires the inference credential-provider custom resource to supply the workload identity name.",
      );
    }
    return {
      ...env,
      AGENTCORE_TENANT_ID: props.tenantId,
      AGENTCORE_AGENT_ID: props.agentId,
      AGENTCORE_ENV_NAME: props.envName,
      // The agent signs tool calls and reaches Memory and Identity in this
      // Region and has no default, so the deploy Region is passed explicitly
      // instead of relying on the Runtime to inject AWS_REGION.
      AGENTCORE_REGION: this.region,
      AGENTCORE_GUARDRAIL_ID: cfg.guardrailId,
      AGENTCORE_MODEL_ID: cfg.modelId,
      AGENTCORE_INFERENCE_SERVICE_TIER: serviceTier,
      AGENTCORE_GATEWAY_URL: cfg.mcpGatewayUrl,
      AGENTCORE_INFERENCE_GATEWAY_URL: cfg.inferenceGatewayUrl,
      AGENTCORE_SUBSCRIBED_TOOLS: cfg.subscribedTools.join(","),
      AGENTCORE_INFERENCE_SCOPE: cfg.inferenceScope,
      AGENTCORE_INFERENCE_CREDENTIAL_PROVIDER:
        this.credentialProviderName(props),
      // Minted per Create by the custom resource; never a synth-time constant.
      AGENTCORE_WORKLOAD_IDENTITY_NAME:
        identityProvider.getAttString("WorkloadName"),
    };
  }

  /**
   * ADR-18 span content contract. Only the two documented variables are set;
   * the managed OTLP defaults (`OTEL_TRACES_EXPORTER`, protocol, endpoint,
   * `AGENT_OBSERVABILITY_ENABLED`) belong to the AgentCore Runtime.
   */
  private telemetryEnvironment(
    telemetry: RuntimeTelemetryConfig | undefined,
  ): Record<string, string> {
    const env: Record<string, string> = {};
    if (!telemetry) {
      return env;
    }
    if (telemetry.keepPromptContentInSpans) {
      env.AWS_GENAI_CONTENT_EXTRACTION_OPT_OUT = "true";
    }
    if (telemetry.redactSpanAttributes && telemetry.redactSpanAttributes.length > 0) {
      for (const attribute of telemetry.redactSpanAttributes) {
        if (!/^[A-Za-z0-9_.*-]+$/.test(attribute)) {
          throw new Error(
            `D03WorkstreamRuntimeMemoryStack: telemetry.redactSpanAttributes entry '${attribute}' is not a valid span attribute pattern.`,
          );
        }
      }
      env.AWS_REDACT_SPAN_ATTRIBUTES = telemetry.redactSpanAttributes.join(",");
    }
    return env;
  }

  /**
   * WorkloadIdentity + CognitoOauth2 credential provider, created by a
   * Lambda-backed custom resource. On create/update it reads the Platform M2M
   * secret (cross-account, scoped) and calls CreateWorkloadIdentity +
   * CreateOauth2CredentialProvider (vendor CognitoOauth2). On delete it removes
   * both. The client secret is read in-process only and never logged or output.
   */
  private buildInferenceCredentialProvider(
    props: D03WorkstreamRuntimeMemoryStackProps,
  ): CustomResource {
    if (!props.generatedAgentRuntimeConfig) {
      throw new Error("generatedAgentRuntimeConfig is required when using the generated-agent.");
    }
    const boundaryName = props.identityProvisionerPermissionsBoundaryName;
    const qualifier = this.node.tryGetContext("agenticai/bootstrapQualifier");
    const defaultName = this.node.tryGetContext("agenticai/workloadRoleBoundaryName");
    const expectedName = typeof defaultName === "string" && defaultName.endsWith("-RoleBoundary")
      ? defaultName.replace(/-RoleBoundary$/, "-IdentityProvisionerBoundary") : undefined;
    if (typeof qualifier !== "string" || qualifier === "hnb659fds" ||
        !/^[A-Za-z0-9]{1,10}$/.test(qualifier) || boundaryName !== expectedName ||
        typeof boundaryName !== "string") {
      throw new Error("Identity broker delegation requires the reviewed owned provisioner boundary.");
    }
    const roleName = `AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-idprov`;
    if (roleName.length > 64) {
      throw new Error("Identity provisioner name exceeds 64 characters.");
    }
    const rawBindings = this.node.tryGetContext("agenticai/identityProvisionerBrokerByAllocation");
    // CDK CLI supplies context as strings; retain the original per-allocation checks.
    let bindings = rawBindings;
    if (typeof bindings === "string") {
      try {
        bindings = JSON.parse(bindings);
      } catch {
        throw new Error("Identity broker requires an exact reviewed published version/config binding for this allocation.");
      }
    }
    const key = `${this.account}:${this.region}:${props.envName}:${props.tenantId}:${props.agentId}`;
    const binding = bindings?.[key];
    const brokerName = `AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-idbroker`;
    const expectedPrefix = `arn:aws:lambda:${this.region}:${this.account}:function:${brokerName}:`;
    if (typeof binding !== "object" || binding === null ||
        Object.keys(binding).sort().join(",") !== "configSha256,versionArn" ||
        typeof binding.versionArn !== "string" || !binding.versionArn.startsWith(expectedPrefix) ||
        !/^[1-9][0-9]*$/.test(binding.versionArn.slice(expectedPrefix.length)) ||
        typeof binding.configSha256 !== "string" || !/^[a-f0-9]{64}$/.test(binding.configSha256)) {
      throw new Error("Identity broker requires an exact reviewed published version/config binding for this allocation.");
    }
    const sourceFunctionArn = `arn:${this.partition}:lambda:${this.region}:${this.account}:function:${roleName}`;
    const role = new Role(this, "InferenceCredProviderRole", {
      roleName,
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
      description: "Delegates this allocation's identity lifecycle to the exact immutable owned broker version.",
      inlinePolicies: {
        InvokeOwnedIdentityBroker: new PolicyDocument({ statements: [new PolicyStatement({
          sid: "InvokeExactImmutableBroker",
          effect: Effect.ALLOW,
          actions: ["lambda:InvokeFunction"],
          resources: [binding.versionArn],
          conditions: { ArnEquals: { "lambda:SourceFunctionArn": sourceFunctionArn } },
        })] }),
      },
      managedPolicies: [ManagedPolicy.fromAwsManagedPolicyName("service-role/AWSLambdaBasicExecutionRole")],
    });
    RolePermissionsBoundary.of(role).apply(
      ManagedPolicy.fromManagedPolicyName(this, "InferenceCredProviderBoundary", boundaryName),
    );
    const handler = new LambdaFunction(this, "InferenceCredProviderFn", {
      functionName: roleName,
      runtime: LambdaRuntime.PYTHON_3_13,
      handler: "index.on_event",
      timeout: Duration.minutes(10),
      role,
      code: Code.fromInline(CREDENTIAL_PROVIDER_HANDLER),
    });
    const provider = new Provider(this, "InferenceCredProviderProvider", { onEventHandler: handler });
    bindReviewedIdentityProviderFramework(provider);
    const resource = new CustomResource(this, "InferenceCredProvider", {
      serviceToken: provider.serviceToken,
      properties: {
        Region: this.region,
        BrokerVersionArn: binding.versionArn,
        BrokerConfigSha256: binding.configSha256,
      },
    });
    NagSuppressions.addResourceSuppressions(role, [{
      id: "AwsSolutions-IAM4",
      reason: "The existing basic log-write attachment is additionally limited by the reviewed purpose boundary to this source handler's log group.",
    }], true);
    return resource;
  }

  /** Deterministic CognitoOauth2 credential-provider name for this workstream. */
  private credentialProviderName(
    props: D03WorkstreamRuntimeMemoryStackProps,
  ): string {
    // Underscore charset + bounded length, matching AgentCore name rules.
    return `AgenticAI_D03_${props.envName}_${props.tenantId}_${props.agentId}_inference`.replace(
      /-/g,
      "_",
    );
  }

  /**
   * Deterministic workload-identity NAME PREFIX for this workstream. The
   * handler appends "_<12 hex>" per Create so a tombstoned or retained name
   * can never block a deploy; IAM scopes to "<prefix>_*".
   */
  private workloadIdentityNamePrefix(
    props: D03WorkstreamRuntimeMemoryStackProps,
  ): string {
    return `AgenticAI_D03_${props.envName}_${props.tenantId}_${props.agentId}`.replace(
      /-/g,
      "_",
    );
  }

  /** The five allocation tags, as a plain record for the native tags prop. */
  private allocationTagRecord(
    props: D03WorkstreamRuntimeMemoryStackProps,
  ): Record<string, string> {
    return {
      ...(this.node.tryGetContext("agenticai/workloadRoleBoundaryName")
        ? { "deployment-scope": "fresh-security-remediation" } : {}),
      "application-id": props.applicationId,
      "agent-id": props.agentId,
      "tenant-id": props.tenantId,
      "cost-centre": props.costCentre,
      environment: props.envName,
    };
  }

  private buildMemoryKey(
    base: string,
    memoryName: string,
    removalPolicy: RemovalPolicy,
    pendingWindow: Duration,
    runtimeRoleArn: string,
  ): Key {
    const key = new Key(this, "MemoryKey", {
      alias: `alias/agenticai/d03-runtime-memory-${base}`,
      description: `Workstream-local AgentCore Memory CMK for ${base}.`,
      enableKeyRotation: true,
      pendingWindow,
      removalPolicy,
    });
    // Exact Memory name family + SourceAccount close the confused-deputy gap.
    const memoryArnLike = `arn:aws:bedrock-agentcore:${this.region}:${this.account}:memory/${memoryName}-*`;
    // Live-proven (2026-09-23, fourth generated-agent invoke): the Memory data
    // plane encrypts/decrypts events AS THE CALLING IDENTITY -- CreateEvent from
    // the Runtime failed closed with "AccessDeniedException: Unable to perform
    // KMS operations" although its IAM grant on the Memory was allowed. The
    // official Memory encryption guide requires the caller to hold the KMS
    // actions below via `kms:ViaService=bedrock-agentcore.<region>`. Trust
    // exactly the prior-stage Runtime execution role (deterministic ARN); the
    // service-principal grant statement stays for the service's own grants.
    key.addToResourcePolicy(
      new PolicyStatement({
        sid: "AllowRuntimeRoleMemoryDataPlaneCrypto",
        effect: Effect.ALLOW,
        principals: [new ArnPrincipal(runtimeRoleArn)],
        actions: [
          "kms:Decrypt",
          "kms:DescribeKey",
          "kms:GenerateDataKey",
          "kms:GenerateDataKeyWithoutPlaintext",
          "kms:ReEncryptFrom",
          "kms:ReEncryptTo",
        ],
        resources: ["*"],
        conditions: {
          StringEquals: {
            "kms:ViaService": `bedrock-agentcore.${this.region}.amazonaws.com`,
          },
        },
      }),
    );
    key.addToResourcePolicy(
      new PolicyStatement({
        sid: "AllowAgentCoreMemoryCrypto",
        effect: Effect.ALLOW,
        principals: [new ServicePrincipal("bedrock-agentcore.amazonaws.com")],
        actions: [
          "kms:Encrypt",
          "kms:Decrypt",
          "kms:ReEncrypt*",
          "kms:GenerateDataKey*",
          "kms:DescribeKey",
        ],
        resources: ["*"],
        conditions: {
          StringEquals: { "aws:SourceAccount": this.account },
          ArnLike: { "aws:SourceArn": memoryArnLike },
        },
      }),
    );
    key.addToResourcePolicy(
      new PolicyStatement({
        sid: "AllowAgentCoreMemoryCreateGrant",
        effect: Effect.ALLOW,
        principals: [new ServicePrincipal("bedrock-agentcore.amazonaws.com")],
        actions: ["kms:CreateGrant"],
        resources: ["*"],
        conditions: {
          StringEquals: { "aws:SourceAccount": this.account },
          ArnLike: { "aws:SourceArn": memoryArnLike },
          Bool: { "kms:GrantIsForAWSResource": "true" },
          "ForAllValues:StringEquals": {
            "kms:GrantOperations": [
              "CreateGrant",
              "Decrypt",
              "DescribeKey",
              "GenerateDataKey",
              "GenerateDataKeyWithoutPlaintext",
              "ReEncryptFrom",
              "ReEncryptTo",
            ],
          },
        },
      }),
    );
    return key;
  }

  /**
   * Build the ARM64 image from the spike agent, resolve its content-addressed
   * ECR tag to an exact `@sha256` digest, and refuse to emit that digest unless
   * a scan for that exact digest reached a usable status with zero CRITICAL and
   * zero HIGH findings. Only `<repositoryUri>@sha256:<digest>` is passed into
   * the Runtime — never a mutable tag. Asset publishing is pipeline-owned.
   */
  private resolveScannedContainerDigestUri(
    props: D03WorkstreamRuntimeMemoryStackProps,
  ): { readonly uri: string; readonly gate: CustomResource } {
    const imageSpikeDir =
      props.agentImageVariant === "generated-agent"
        ? "live-agentcore-generated-agent-spike"
        : "live-agentcore-runtime-memory-spike";
    const asset = new DockerImageAsset(this, "AgentImage", {
      directory: join(
        __dirname,
        "..",
        "..",
        "..",
        "scripts",
        imageSpikeDir,
        "agent",
      ),
      platform: Platform.LINUX_ARM64,
    });

    const role = this.buildImageScanGateRole(props, asset);
    const gate = this.buildImageScanGate(props, asset, role);
    // repositoryUri has no tag/digest; append the gated digest by reference.
    return {
      uri: `${asset.repository.repositoryUri}@${gate.getAttString("ImageDigest")}`,
      gate,
    };
  }

  /**
   * Scan gate role: exact repository-scoped ECR actions, plus enhanced finding
   * reads for isolated production under a stack-owned purpose boundary. No image, tag, or
   * repository deletion action is granted — the shared bootstrap assets must
   * survive this stack's deletion.
   */
  private buildImageScanGateRole(
    props: D03WorkstreamRuntimeMemoryStackProps,
    asset: DockerImageAsset,
  ): Role {
    const roleName = `AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-imgscan`;
    if (roleName.length > 64) {
      throw new Error(
        `D03WorkstreamRuntimeMemoryStack: generated image scan gate role name '${roleName}' exceeds 64 characters.`,
      );
    }
    // The isolated production scan role has a purpose boundary owned by this
    // stack. Other roles and nonproduction keep their existing boundaries.
    const scanBoundaryQualifier = this.node.tryGetContext("agenticai/bootstrapQualifier");
    const scanDefaultBoundary = this.node.tryGetContext("agenticai/workloadRoleBoundaryName");
    let imageScanBoundary: ManagedPolicy | undefined;
    if (props.envName === "prod" && scanBoundaryQualifier !== undefined) {
      if (typeof scanBoundaryQualifier !== "string" || scanBoundaryQualifier === "hnb659fds" ||
          !/^[A-Za-z0-9]{1,10}$/.test(scanBoundaryQualifier) ||
          typeof scanDefaultBoundary !== "string" || !scanDefaultBoundary.endsWith("-RoleBoundary") ||
          !/^[A-Za-z0-9+=,.@_-]{1,128}$/.test(scanDefaultBoundary)) {
        throw new Error("Production image scan boundary requires the matching owned isolated workload boundary.");
      }
      const scanRoleArn = `arn:${this.partition}:iam::${this.account}:role/${roleName}`;
      const scanFunctionPrefix = `agenticai-d03-${props.envName}-${props.tenantId}-${props.agentId}-imgscan`;
      const scanFunctionName = scanFunctionPrefix.length <= 61 ? scanFunctionPrefix
        : `${scanFunctionPrefix.slice(0, 52)}-${createHash("sha256").update(scanFunctionPrefix).digest("hex").slice(0, 8)}`;
      const scanConditions = { StringEquals: {
        "aws:PrincipalArn": scanRoleArn, "aws:RequestedRegion": this.region,
      } };
      imageScanBoundary = new ManagedPolicy(this, "AgentImageScanPermissionsBoundary", {
        managedPolicyName: `AgenticAI-${props.tenantId}-${props.agentId}-${props.envName}-ImageScanBoundary`,
        description: "Purpose boundary for the production image scan role: exact ECR scan, enhanced finding reads, and its two function logs.",
        statements: [
          new PolicyStatement({ sid: "OwnedScanFunctionLogs", effect: Effect.ALLOW,
            actions: ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
            resources: ["oe", "ic"].map(suffix =>
              `arn:${this.partition}:logs:${this.region}:${this.account}:log-group:/aws/lambda/${scanFunctionName}-${suffix}:*`),
            conditions: scanConditions }),
          new PolicyStatement({ sid: "ExactBootstrapRepositoryScan", effect: Effect.ALLOW,
            actions: ["ecr:DescribeImageScanFindings", "ecr:DescribeImages", "ecr:StartImageScan"],
            resources: [asset.repository.repositoryArn], conditions: scanConditions }),
          new PolicyStatement({ sid: "ReadEnhancedScanMetadata", effect: Effect.ALLOW,
            actions: ["inspector2:ListCoverage", "inspector2:ListFindings"],
            resources: ["*"], conditions: scanConditions }),
        ],
      });
      (imageScanBoundary.node.defaultChild as CfnManagedPolicy).overrideLogicalId("AgentImageScanPermissionsBoundary");
      NagSuppressions.addResourceSuppressions(imageScanBoundary, [{
        id: "AwsSolutions-IAM5", appliesTo: ["Resource::*"],
        reason: "Inspector ListCoverage and ListFindings have no resource-level authorization; this boundary limits them to the exact scan role and deployment region.",
      }], true);
    }
    const role = new Role(this, "AgentImageScanGateRole", {
      roleName,
      assumedBy: new ServicePrincipal("lambda.amazonaws.com"),
      description:
        "Pipeline-owned Workstream role that preflights the agent image scan before Runtime creation.",
      inlinePolicies: {
        ReadBootstrapImageScan: new PolicyDocument({
          statements: [
            new PolicyStatement({
              sid: "PreflightAgentImageScan",
              effect: Effect.ALLOW,
              actions: [
                "ecr:DescribeImageScanFindings",
                "ecr:DescribeImages",
                "ecr:StartImageScan",
              ],
              resources: [asset.repository.repositoryArn],
            }),
            ...(imageScanBoundary ? [new PolicyStatement({
              sid: "ReadEnhancedImageScanMetadata", effect: Effect.ALLOW,
              actions: ["inspector2:ListCoverage", "inspector2:ListFindings"],
              resources: ["*"],
              conditions: { StringEquals: { "aws:RequestedRegion": this.region } },
            })] : []),
          ],
        }),
      },
      managedPolicies: [
        ManagedPolicy.fromAwsManagedPolicyName(
          "service-role/AWSLambdaBasicExecutionRole",
        ),
      ],
    });
    if (imageScanBoundary) {
      RolePermissionsBoundary.of(role).apply(imageScanBoundary);
      NagSuppressions.addResourceSuppressions(role, [{
        id: "AwsSolutions-IAM5", appliesTo: ["Resource::*"],
        reason: "Read-only enhanced scan metadata has no resource ARN; the purpose boundary enforces the exact principal and region.",
      }], true);
    }
    NagSuppressions.addResourceSuppressions(
      role,
      [
        {
          id: "AwsSolutions-IAM4",
          appliesTo: [
            "Policy::arn:<AWS::Partition>:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
          ],
          reason:
            "SEC-010: AWSLambdaBasicExecutionRole is the documented logging policy for the pipeline-owned image scan gate Lambda.",
        },
      ],
      true,
    );
    return role;
  }

  /** The bounded `onEvent` + `isComplete` waiter that gates Runtime creation. */
  private buildImageScanGate(
    props: D03WorkstreamRuntimeMemoryStackProps,
    asset: DockerImageAsset,
    role: Role,
  ): CustomResource {
    const fullNamePrefix = `agenticai-d03-${props.envName}-${props.tenantId}-${props.agentId}-imgscan`;
    const namePrefix =
      fullNamePrefix.length <= 61
        ? fullNamePrefix
        : `${fullNamePrefix.slice(0, 52)}-${createHash("sha256")
            .update(fullNamePrefix)
            .digest("hex")
            .slice(0, 8)}`;
    const environment: Record<string, string> = {
      USABLE_SCAN_STATUSES: USABLE_SCAN_STATUSES.join(","),
      PENDING_SCAN_STATUSES: PENDING_SCAN_STATUSES.join(","),
      TERMINAL_SCAN_STATUSES: TERMINAL_SCAN_STATUSES.join(","),
      BLOCKING_SCAN_SEVERITIES: BLOCKING_SCAN_SEVERITIES.join(","),
      SDK_TOTAL_MAX_ATTEMPTS: String(SCAN_SDK_TOTAL_MAX_ATTEMPTS),
      SDK_CONNECT_TIMEOUT_SECONDS: String(SCAN_SDK_CONNECT_TIMEOUT_SECONDS),
      SDK_READ_TIMEOUT_SECONDS: String(SCAN_SDK_READ_TIMEOUT_SECONDS),
    };
    // ServiceToken does not change when inline handler code or environment
    // changes. Carry their digest as a resource property so every scan-policy
    // revision forces CloudFormation to invoke and re-evaluate this gate.
    const gateContractSha256 = createHash("sha256")
      .update(AGENT_IMAGE_SCAN_GATE_HANDLER)
      .update("\0")
      .update(JSON.stringify(environment))
      .digest("hex");
    const onEvent = new LambdaFunction(this, "AgentImageScanGateOnEvent", {
      functionName: `${namePrefix}-oe`,
      runtime: LambdaRuntime.PYTHON_3_13,
      handler: "index.on_event",
      timeout: Duration.minutes(2),
      memorySize: 256,
      description:
        "Resolves the exact agent image digest and ensures an ECR scan exists — onEvent.",
      code: Code.fromInline(AGENT_IMAGE_SCAN_GATE_HANDLER),
      environment,
      role,
    });
    const isComplete = new LambdaFunction(
      this,
      "AgentImageScanGateIsComplete",
      {
        functionName: `${namePrefix}-ic`,
        runtime: LambdaRuntime.PYTHON_3_13,
        handler: "index.is_complete",
        timeout: Duration.minutes(1),
        memorySize: 256,
        description:
          "Polls only the resolved digest and refuses CRITICAL/HIGH findings — isComplete.",
        code: Code.fromInline(AGENT_IMAGE_SCAN_GATE_HANDLER),
        environment,
        role,
      },
    );
    const provider = new Provider(this, "AgentImageScanGateProvider", {
      onEventHandler: onEvent,
      isCompleteHandler: isComplete,
      queryInterval: SCAN_POLL_INTERVAL,
      totalTimeout: SCAN_TOTAL_TIMEOUT,
    });
    const gate = new CustomResource(this, "AgentImageScanGate", {
      resourceType: "Custom::AgenticAIAgentImageScanGate",
      serviceToken: provider.serviceToken,
      properties: {
        RegistryId: this.account,
        RepositoryName: asset.repository.repositoryName,
        ImageTag: asset.imageTag,
        AssetHash: asset.assetHash,
        GateContractSha256: gateContractSha256,
      },
    });
    this.suppressImageScanGateNag(onEvent, isComplete, provider);
    return gate;
  }

  private suppressImageScanGateNag(
    onEvent: LambdaFunction,
    isComplete: LambdaFunction,
    provider: Provider,
  ): void {
    for (const fn of [onEvent, isComplete]) {
      NagSuppressions.addResourceSuppressions(
        fn,
        [
          {
            id: "AwsSolutions-L1",
            reason:
              "SEC-006: pinned to the latest Lambda Python runtime carrying the bundled boto3 whose ECR scan contracts this handler targets.",
          },
          {
            id: "NIST.800.53.R5-LambdaConcurrency",
            reason: "SEC-007: CloudFormation-only invocation.",
          },
          {
            id: "NIST.800.53.R5-LambdaDLQ",
            reason: "SEC-008: CFN surfaces failures via stack events.",
          },
          {
            id: "NIST.800.53.R5-LambdaInsideVPC",
            reason: "SEC-009: ECR control-plane public IAM-auth endpoint.",
          },
        ],
        true,
      );
    }
    NagSuppressions.addResourceSuppressions(
      provider,
      [
        {
          id: "AwsSolutions-IAM4",
          reason:
            "SEC-010: AWSLambdaBasicExecutionRole is the documented logging policy for CDK provider framework Lambdas.",
        },
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-029: the Provider framework invokes versions/aliases of the two scan gate Lambdas created in this stack.",
        },
        {
          id: "AwsSolutions-L1",
          reason:
            "SEC-006: Provider framework Lambda runtime is managed by aws-cdk-lib.",
        },
        {
          id: "AwsSolutions-SF1",
          reason:
            "SEC-029: CDK Provider framework waiter Step Function; logging config is framework-owned.",
        },
        {
          id: "AwsSolutions-SF2",
          reason:
            "SEC-029: CDK Provider framework waiter Step Function; X-Ray config is framework-owned.",
        },
        {
          id: "NIST.800.53.R5-LambdaConcurrency",
          reason: "SEC-007: provisioning-time only.",
        },
        {
          id: "NIST.800.53.R5-LambdaDLQ",
          reason: "SEC-008: CloudFormation surfaces failures.",
        },
        {
          id: "NIST.800.53.R5-LambdaInsideVPC",
          reason: "SEC-009: control-plane only.",
        },
      ],
      true,
    );
  }

  /**
   * The stable, prior-stage Runtime execution role ARN. Derived from the exact
   * name family unless an override is supplied.
   */
  private buildEvaluationInvokerRole(
    props: D03WorkstreamRuntimeMemoryStackProps,
    principalArn: string,
  ): Role {
    const principalMatch =
      /^arn:(?:aws|aws-cn|aws-us-gov):iam::\d{12}:role\/[A-Za-z0-9+=,.@_/-]+$/.exec(
        principalArn,
      );
    if (!principalMatch) {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: evaluationInvokerPrincipalArn must be an IAM role ARN.",
      );
    }
    const roleName = `AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-evaluation`;
    if (roleName.length > 64) {
      throw new Error(
        "D03WorkstreamRuntimeMemoryStack: evaluation invoker role name exceeds 64 characters.",
      );
    }
    const role = new Role(this, "EvaluationInvokerRole", {
      roleName,
      assumedBy: new ArnPrincipal(principalArn),
      description:
        "Workstream-local role used only by the Platform pipeline evaluation gate.",
      inlinePolicies: {
        InvokeThisRuntime: new PolicyDocument({
          statements: [
            new PolicyStatement({
              actions: ["bedrock-agentcore:InvokeAgentRuntime"],
              resources: [
                this.runtime.attrAgentRuntimeArn,
                `${this.runtime.attrAgentRuntimeArn}/runtime-endpoint/DEFAULT`,
              ],
            }),
          ],
        }),
      },
    });
    NagSuppressions.addResourceSuppressions(role, [
      {
        id: "NIST.800.53.R5-IAMNoInlinePolicy",
        reason:
          "SEC-005: one stack-owned statement invokes only this Runtime; a shared managed policy would widen the evaluation boundary.",
      },
    ]);
    return role;
  }

  private runtimeExecutionRoleArn(
    props: D03WorkstreamRuntimeMemoryStackProps,
  ): string {
    const roleName = `AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-runtime`;
    if (props.runtimeExecutionRoleArnOverride) {
      const match =
        /^arn:(?:aws|aws-cn|aws-us-gov):iam::(\d{12}):role\/(.+)$/.exec(
          props.runtimeExecutionRoleArnOverride,
        );
      if (!match || match[1] !== this.account || match[2] !== roleName) {
        throw new Error(
          "D03WorkstreamRuntimeMemoryStack: Runtime execution role override must match the exact prior-stage role ARN.",
        );
      }
      return props.runtimeExecutionRoleArnOverride;
    }
    return `arn:${this.partition}:iam::${this.account}:role/${roleName}`;
  }

  private emitOutputs(runtimeRoleArn: string): CfnOutput {
    // Non-secret identity/status outputs only — never a secret.
    const runtimeArnOutput = new CfnOutput(this, "RuntimeArn", {
      description: "AgentCore Runtime ARN (non-secret).",
      value: this.runtime.attrAgentRuntimeArn,
    });
    new CfnOutput(this, "RuntimeId", {
      description: "AgentCore Runtime id (non-secret).",
      value: this.runtime.attrAgentRuntimeId,
    });
    new CfnOutput(this, "RuntimeVersion", {
      description: "Actual deployed AgentCore Runtime version; never a predicted number.",
      value: this.runtime.attrAgentRuntimeVersion,
    });
    new CfnOutput(this, "RuntimeStatus", {
      description: "AgentCore Runtime status (non-secret).",
      value: this.runtime.attrStatus,
    });
    new CfnOutput(this, "MemoryId", {
      description: "AgentCore Memory id (non-secret).",
      value: this.memory.attrMemoryId,
    });
    new CfnOutput(this, "MemoryStatus", {
      description: "AgentCore Memory status (non-secret).",
      value: this.memory.attrStatus,
    });
    new CfnOutput(this, "ContainerDigestUri", {
      description: "Exact digest-pinned Runtime container image URI.",
      value: this.containerDigestUri,
    });
    new CfnOutput(this, "RuntimeExecutionRoleArn", {
      description: "Imported stable Runtime execution role ARN.",
      value: runtimeRoleArn,
    });
    return runtimeArnOutput;
  }
}
