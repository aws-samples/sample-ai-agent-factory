#!/usr/bin/env node
/**
 * CDK App entry for the Enterprise Agentic AI Platform Blueprint.
 *
 * Stage routing:
 *   - `management` : Organization, OUs, SCPs. Deploy to the AWS Organization
 *                    management account. First phase to land.
 *   - `platform`   : Guardrail Admin, baseline guardrail template, Registry,
 *                    base images, CDK Pipelines. Deploys to
 *                    agenticai-platform-{nonprod,prod}.
 *   - `workload`   : Per-application Agentic VPC + 9 VPCEs, LiteLLM,
 *                    AgentCore Runtime/Gateway/Identity/Memory, application
 *                    inference profile. Deploys to agenticai-<app>-{nonprod,prod}.
 *   - `sandbox`    : SCP soak account.
 *
 * Stages and stacks are instantiated lazily based on the `stage` context value
 * so a single `cdk synth` matches a single concern at a time.
 *
 * cdk-nag Aspects:
 *   - `AwsSolutionsChecks` is always applied.
 *   - `NIST80053R5Checks` is applied when the `agenticai/regulated` context
 *     flag is true (default true).
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { readFileSync } from "node:fs";

import {
  App,
  Aspects,
  CliCredentialsStackSynthesizer,
  DefaultStackSynthesizer,
  PermissionsBoundary,
  RemovalPolicy,
  Tags,
  type IStackSynthesizer,
} from "aws-cdk-lib";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";
import "source-map-support/register";

import { OrgStack } from "../apps/management-account/lib/org-stack";
import { OmniDomainStack } from "../apps/management-account/lib/omni-domain-stack";
import {
  OmniHubStack,
  type OmniHubExistingKeyArns,
  type OmniHubStackProps,
} from "../apps/platform-account/lib/omni-hub-stack";
import { OmniHubKeysStack } from "../apps/platform-account/lib/omni-hub-keys-stack";
import { addAgentFactoryPortalStage } from "../apps/platform-account/lib/agent-factory-portal-stages";
import { LogArchiveStack } from "../apps/platform-account/lib/log-archive-stack";
import { AuditStack } from "../apps/platform-account/lib/audit-stack";
import { GuardrailStack } from "../apps/platform-account/lib/guardrail-stack";
import { RegistryStack } from "../apps/platform-account/lib/registry-stack";
import { InferenceGatewayStack } from "../apps/platform-account/lib/inference-gateway-stack";
import { WorkloadNetworkStack } from "../apps/workload-account/lib/workload-network-stack";
import { WorkloadAppStack } from "../apps/workload-account/lib/workload-app-stack";
import { PlatformPipelineStack } from "../pipelines/platform-pipeline-stack";
import { WorkloadPipelineStack } from "../pipelines/workload-pipeline-stack";
import type { GeneratedAgentInferenceInputs } from "../pipelines/workload-pipeline-stack";
import { RuntimeRouterStack } from "../pipelines/runtime-router-stack";
import { D03PlatformCoreStack } from "../apps/platform-account/lib/d03-platform-core-stack";
import { parseGaRegistryConsumerContext } from "@agenticai/agent-registry";
import { D03WorkloadAgentStack } from "../apps/workload-account/lib/d03-workload-agent-stack";
import {
  D03WorkstreamGatewayStack,
  type GatewayPolicyEngineMode,
} from "../apps/platform-account/lib/d03-workstream-gateway-stack";
import { GapClosureStack } from "../apps/workload-account/lib/gap-closure-stack";
import type { InferenceModelRateLimit } from "@agenticai/platform-inference-gateway";
import { resolveDeploymentRegion } from "@agenticai/platform-baselines";
import {
  validateProtectedAuthorityManifest,
  type OrganizationalUnitKey,
} from "@agenticai/organizations";

const app = new App();
const isolatedBootstrapQualifier = app.node.tryGetContext("agenticai/bootstrapQualifier");
const isolatedRoleBoundaryName = app.node.tryGetContext("agenticai/workloadRoleBoundaryName");
const isolatedPipelineBoundaryName = app.node.tryGetContext("agenticai/pipelineRoleBoundaryName");
const identityProvisionerBoundaryName = app.node.tryGetContext("agenticai/identityProvisionerRoleBoundaryName");
const artifactCleanupBoundaryName = app.node.tryGetContext("agenticai/artifactCleanupRoleBoundaryName");
const gatewayAdminBoundary = app.node.tryGetContext("agenticai/gatewayAdminBoundary");
if (gatewayAdminBoundary !== undefined && gatewayAdminBoundary !== false &&
    gatewayAdminBoundary !== true && gatewayAdminBoundary !== "true") {
  throw new Error("agenticai/gatewayAdminBoundary must be true, 'true', false or omitted.");
}
if (isolatedBootstrapQualifier !== undefined) {
  if (typeof isolatedBootstrapQualifier !== "string" ||
      !/^[A-Za-z0-9]{1,10}$/.test(isolatedBootstrapQualifier)) {
    throw new Error("agenticai/bootstrapQualifier must contain 1–10 letters or digits.");
  }
  app.node.setContext("@aws-cdk/core:bootstrapQualifier", isolatedBootstrapQualifier);
  if (isolatedBootstrapQualifier !== "hnb659fds") {
    if (typeof isolatedRoleBoundaryName !== "string" ||
      !/^[A-Za-z0-9+=,.@_-]{1,128}$/.test(isolatedRoleBoundaryName)) {
      throw new Error("An isolated bootstrap requires an explicit workloadRoleBoundaryName.");
    }
    if (typeof isolatedPipelineBoundaryName !== "string" ||
      !/^[A-Za-z0-9+=,.@_-]{1,128}$/.test(isolatedPipelineBoundaryName)) {
      throw new Error("An isolated bootstrap requires an explicit pipelineRoleBoundaryName.");
    }
    app.node.setContext("@aws-cdk/core:permissionsBoundary", { name: isolatedRoleBoundaryName });
    Tags.of(app).add("deployment-scope", "fresh-security-remediation");
  }
}

if ((gatewayAdminBoundary === true || gatewayAdminBoundary === "true") &&
    (typeof isolatedBootstrapQualifier !== "string" || isolatedBootstrapQualifier === "hnb659fds" ||
     !/^[A-Za-z0-9]{1,10}$/.test(isolatedBootstrapQualifier) ||
     typeof isolatedRoleBoundaryName !== "string" || !isolatedRoleBoundaryName.endsWith("-RoleBoundary"))) {
  throw new Error("agenticai/gatewayAdminBoundary requires an isolated bootstrap and owned workload boundary.");
}

if (identityProvisionerBoundaryName !== undefined) {
  const expectedName = typeof isolatedRoleBoundaryName === "string" &&
    isolatedRoleBoundaryName.endsWith("-RoleBoundary")
    ? isolatedRoleBoundaryName.replace(/-RoleBoundary$/, "-IdentityProvisionerBoundary")
    : undefined;
  if (typeof isolatedBootstrapQualifier !== "string" || isolatedBootstrapQualifier === "hnb659fds" ||
      typeof identityProvisionerBoundaryName !== "string" ||
      !/^[A-Za-z0-9+=,.@_-]{1,128}$/.test(identityProvisionerBoundaryName) ||
      identityProvisionerBoundaryName !== expectedName) {
    throw new Error("identityProvisionerRoleBoundaryName requires the exact owned isolated bootstrap identity-provisioner policy name.");
  }
}

if (artifactCleanupBoundaryName !== undefined) {
  const expectedName = typeof isolatedRoleBoundaryName === "string" &&
    isolatedRoleBoundaryName.endsWith("-RoleBoundary")
    ? isolatedRoleBoundaryName.replace(/-RoleBoundary$/, "-ArtifactCleanupBoundary")
    : undefined;
  const expectedPipelineName = typeof isolatedRoleBoundaryName === "string" &&
    isolatedRoleBoundaryName.endsWith("-RoleBoundary")
    ? isolatedRoleBoundaryName.replace(/-RoleBoundary$/, "-PipelineBoundary")
    : undefined;
  if (typeof isolatedBootstrapQualifier !== "string" || isolatedBootstrapQualifier === "hnb659fds" ||
      !/^[A-Za-z0-9]{1,10}$/.test(isolatedBootstrapQualifier) ||
      typeof artifactCleanupBoundaryName !== "string" ||
      !/^[A-Za-z0-9+=,.@_-]{1,128}$/.test(artifactCleanupBoundaryName) ||
      artifactCleanupBoundaryName !== expectedName || isolatedPipelineBoundaryName !== expectedPipelineName) {
    throw new Error("artifactCleanupRoleBoundaryName requires the exact owned isolated bootstrap artifact-cleanup policy name.");
  }
}

const stage: string | undefined = app.node.tryGetContext("stage");
const regulated: boolean =
  app.node.tryGetContext("agenticai/regulated") === undefined ||
  booleanContext("agenticai/regulated");

function deploymentRegion(): string {
  return resolveDeploymentRegion(
    process.env.CDK_DEFAULT_REGION,
    app.node.tryGetContext("agenticai/defaultRegion"),
  );
}

/**
 * Read the platform Guardrail Admin role ARN. Until Phase 3 stands up the
 * real role, we default to a clearly-marked deploy-time placeholder. A real
 * deployment supplies the value via `-c agenticai/guardrailAdminRoleArn=...`
 * or via `cdk.context.json`.
 */
function guardrailAdminRoleArn(): string {
  const configured = app.node.tryGetContext("agenticai/guardrailAdminRoleArn");
  if (
    typeof configured === "string" &&
    configured.startsWith("arn:aws:iam::")
  ) {
    return configured;
  }
  // Deploy-time placeholder. Using 000000000000 makes it obvious if this
  // leaks into a real environment; SCP-05 will deny everyone until replaced.
  return "arn:aws:iam::000000000000:role/AgenticAI-PlaceholderUntilPhase3";
}

function stringArrayContext(key: string): readonly string[] {
  const raw = app.node.tryGetContext(key);
  if (raw === undefined) return [];

  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      throw new Error(`Context '${key}' must be a JSON array of strings.`, {
        cause: error,
      });
    }
  }
  if (
    !Array.isArray(parsed) ||
    parsed.some((value) => typeof value !== "string" || value.length === 0)
  ) {
    throw new Error(
      `Context '${key}' must be a JSON array of non-empty strings.`,
    );
  }
  return parsed;
}

function booleanContext(key: string): boolean {
  const raw: unknown = app.node.tryGetContext(key);
  if (raw === undefined || raw === false || raw === "false") return false;
  if (raw === true || raw === "true") return true;
  throw new Error(`Context '${key}' must be true or false.`);
}

/**
 * Parse `agenticai/organizationalUnitNames`: a JSON object (or the JSON string a
 * `-c` flag carries) mapping OU keys to names, for a root that already holds an
 * OU of a default name. OrganizationConstruct validates keys and values.
 */
function organizationalUnitNamesContext():
  | Partial<Record<OrganizationalUnitKey, string>>
  | undefined {
  const key = "agenticai/organizationalUnitNames";
  const raw = app.node.tryGetContext(key);
  if (raw === undefined) return undefined;

  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      throw new Error(`Context '${key}' must be a JSON object mapping OU keys to names.`, {
        cause: error,
      });
    }
  }
  if (
    parsed === null ||
    typeof parsed !== "object" ||
    Array.isArray(parsed) ||
    Object.values(parsed).some((value) => typeof value !== "string")
  ) {
    throw new Error(`Context '${key}' must be a JSON object mapping OU keys to names.`);
  }
  return parsed as Partial<Record<OrganizationalUnitKey, string>>;
}

/**
 * Parse `agenticai/generatedAgentInference` — per-env Platform inference inputs
 * for the generated-agent Runtime. Required (and validated) only when the
 * variant is 'generated-agent'; ignored otherwise.
 */
function parseGeneratedAgentInferenceContext(
  app: App,
  variant: "compatibility" | "generated-agent",
):
  | {
      readonly nonprod: GeneratedAgentInferenceInputs;
      readonly prod: GeneratedAgentInferenceInputs;
    }
  | undefined {
  const raw = app.node.tryGetContext("agenticai/generatedAgentInference");
  if (raw === undefined) {
    if (variant === "generated-agent") {
      throw new Error(
        "agenticai/generatedAgentInference is required when agenticai/agentImageVariant=generated-agent.",
      );
    }
    return undefined;
  }
  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      throw new Error(
        "Context 'agenticai/generatedAgentInference' must be JSON.",
        { cause: error },
      );
    }
  }
  const requireEnv = (
    envName: "nonprod" | "prod",
  ): GeneratedAgentInferenceInputs => {
    const obj = (parsed as Record<string, unknown>)?.[envName] as
      | Record<string, unknown>
      | undefined;
    if (!obj) {
      throw new Error(
        `agenticai/generatedAgentInference.${envName} is required.`,
      );
    }
    const field = (name: string): string => {
      const v = obj[name];
      if (typeof v !== "string" || v.length === 0) {
        throw new Error(
          `agenticai/generatedAgentInference.${envName}.${name} must be a non-empty string.`,
        );
      }
      return v;
    };
    const serviceTier = obj.serviceTier === undefined ? "standard" : obj.serviceTier;
    if (serviceTier !== "standard" && serviceTier !== "priority") {
      throw new Error(
        `agenticai/generatedAgentInference.${envName}.serviceTier must be standard or priority.`,
      );
    }
    return {
      inferenceGatewayUrl: field("inferenceGatewayUrl"),
      inferenceScope: field("inferenceScope"),
      modelId: field("modelId"),
      serviceTier,
      guardrailId: field("guardrailId"),
      m2mSecretArn: field("m2mSecretArn"),
    };
  };
  return { nonprod: requireEnv("nonprod"), prod: requireEnv("prod") };
}

function gatewayPolicyEngineModeContext(key: string): GatewayPolicyEngineMode {
  const raw = app.node.tryGetContext(key);
  if (raw === undefined) return "OFF";
  if (raw !== "OFF" && raw !== "LOG_ONLY" && raw !== "ENFORCE") {
    throw new Error(`Context '${key}' must be OFF, LOG_ONLY, or ENFORCE.`);
  }
  return raw;
}

type GaRegistryRecordGenerationsByEnvironment = Readonly<
  Partial<Record<"nonprod" | "prod", Readonly<Record<string, number>>>>
>;

function gaRegistryRecordGenerationsContext(
  key: string,
): GaRegistryRecordGenerationsByEnvironment {
  const raw = app.node.tryGetContext(key);
  if (raw === undefined) return {};

  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      throw new Error(
        `Context '${key}' must be a JSON object keyed by nonprod/prod.`,
        { cause: error },
      );
    }
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(
      `Context '${key}' must be a JSON object keyed by nonprod/prod.`,
    );
  }

  const result: Partial<
    Record<"nonprod" | "prod", Readonly<Record<string, number>>>
  > = {};
  for (const [environment, configured] of Object.entries(parsed)) {
    if (environment !== "nonprod" && environment !== "prod") {
      throw new Error(
        `Context '${key}' has unsupported environment '${environment}'.`,
      );
    }
    if (
      typeof configured !== "object" ||
      configured === null ||
      Array.isArray(configured)
    ) {
      throw new Error(`Context '${key}.${environment}' must be an object.`);
    }
    const generations: Record<string, number> = {};
    for (const [toolId, generation] of Object.entries(configured)) {
      if (!/^[a-z][a-z0-9-]{1,62}[a-z0-9]$/.test(toolId)) {
        throw new Error(
          `Context '${key}.${environment}' has invalid tool id '${toolId}'.`,
        );
      }
      if (
        typeof generation !== "number" ||
        !Number.isSafeInteger(generation) ||
        generation < 2 ||
        generation > 999
      ) {
        throw new Error(
          `Context '${key}.${environment}.${toolId}' must be an integer from 2 through 999.`,
        );
      }
      generations[toolId] = generation;
    }
    result[environment] = generations;
  }
  return result;
}

function gaRegistryContextFromFile(
  key: string,
  expectation: {
    readonly environment: "nonprod" | "prod";
    readonly platformAccountId: string;
    readonly expectedToolIds: readonly string[];
  },
): ReturnType<typeof parseGaRegistryConsumerContext> | undefined {
  const configured = app.node.tryGetContext(key);
  if (configured === undefined) return undefined;
  if (typeof configured !== "string" || configured.length === 0) {
    throw new Error(`Context '${key}' must be a non-empty file path.`);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(readFileSync(configured, "utf8")) as unknown;
  } catch (error) {
    throw new Error(`Context '${key}' could not be read as JSON.`, {
      cause: error,
    });
  }
  return parseGaRegistryConsumerContext(parsed, expectation);
}

function inferenceModelRateLimitsContext(
  key: string,
): readonly InferenceModelRateLimit[] {
  const raw = app.node.tryGetContext(key);
  if (raw === undefined) return [];

  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch (error) {
      throw new Error(`Context '${key}' must be a JSON array.`, {
        cause: error,
      });
    }
  }
  if (!Array.isArray(parsed)) {
    throw new Error(`Context '${key}' must be an array of model rate limits.`);
  }

  return parsed.map((value, index) => {
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      throw new Error(`Context '${key}[${index}]' must be an object.`);
    }
    const entry = value as Record<string, unknown>;
    if (
      typeof entry.qualifiedModelId !== "string" ||
      typeof entry.requestsPerMinute !== "number" ||
      typeof entry.tokensPerMinute !== "number"
    ) {
      throw new Error(
        `Context '${key}[${index}]' requires qualifiedModelId, requestsPerMinute, and tokensPerMinute.`,
      );
    }
    return {
      qualifiedModelId: entry.qualifiedModelId,
      requestsPerMinute: entry.requestsPerMinute,
      tokensPerMinute: entry.tokensPerMinute,
    };
  });
}

function seedAvailabilityZoneContext(
  account: unknown,
  region: string,
  availabilityZones: readonly string[],
): void {
  if (typeof account !== "string" || availabilityZones.length < 2) {
    throw new Error(
      "Cannot seed Availability Zone context without an account and two zones.",
    );
  }
  const key = `availability-zones:account=${account}:region=${region}`;
  const existing = app.node.tryGetContext(key);
  if (
    existing !== undefined &&
    JSON.stringify(existing) !== JSON.stringify(availabilityZones)
  ) {
    throw new Error(
      `Conflicting Availability Zone context for ${account} in ${region}.`,
    );
  }
  if (existing === undefined) {
    app.node.setContext(key, [...availabilityZones]);
  }
}

/**
 * Synthesizer for the one-time organization-level Omni stages. The default is
 * the bootstrap path (scoped CloudFormation execution role) used by every
 * pipeline. Context `agenticai/omniSynthesizer=cli-credentials` deploys with
 * the operator's own credentials instead: a documented break-glass for the
 * management-account setup while the scoped bootstrap policy has not yet been
 * re-rendered with the Omni role families
 * (pipelines/bootstrap/render-cfn-execution-policy.py).
 */
function omniSynthesizer(): IStackSynthesizer {
  const mode = app.node.tryGetContext("agenticai/omniSynthesizer");
  if (mode === "cli-credentials") {
    return new CliCredentialsStackSynthesizer();
  }
  if (mode !== undefined && mode !== "bootstrap") {
    throw new Error(
      "Context agenticai/omniSynthesizer must be 'bootstrap' (default) or 'cli-credentials'.",
    );
  }
  return new DefaultStackSynthesizer();
}

/** The five mandatory allocation tags for shared Omni resources. */
function omniAllocationTags(): Record<string, string> {
  return {
    "application-id": String(
      app.node.tryGetContext("agenticai/applicationId") ?? "platform-observability",
    ),
    "agent-id": String(app.node.tryGetContext("agenticai/agentId") ?? "shared"),
    "tenant-id": String(app.node.tryGetContext("agenticai/tenantId") ?? "shared"),
    "cost-centre": String(app.node.tryGetContext("agenticai/costCentre") ?? "platform"),
    environment: String(app.node.tryGetContext("agenticai/envName") ?? "shared"),
  };
}

/**
 * Operator-provisioned hub keys for the `omni-hub` stage:
 * `agenticai/omniHubKeyArns={"space":"arn:aws:kms:...","centralizedLogs":"arn:aws:kms:..."}`
 * (the two OmniHubKeysStack outputs; a JSON object, or the JSON string a `-c`
 * flag carries). Required when the hub deploys through the Audit account's
 * scoped CloudFormation execution policy, which creates or changes no key.
 */
function omniHubKeyArnsContext(): OmniHubExistingKeyArns | undefined {
  const key = "agenticai/omniHubKeyArns";
  const raw: unknown = app.node.tryGetContext(key);
  if (raw === undefined) {
    return undefined;
  }
  const shape = `Context ${key} must be a JSON object with the KMS key ARNs 'space' and 'centralizedLogs' (OmniHubKeysStack outputs).`;
  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch {
      throw new Error(shape);
    }
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(shape);
  }
  const entries = parsed as Record<string, unknown>;
  const allowed = ["space", "centralizedLogs"];
  for (const name of Object.keys(entries)) {
    if (!allowed.includes(name)) {
      throw new Error(`Context ${key} has an unknown key '${name}'; allowed keys: ${allowed.join(", ")}.`);
    }
  }
  const keyArn = /^arn:aws[a-z-]*:kms:[a-z0-9-]+:\d{12}:key\/[0-9a-f-]{36}$/;
  for (const [name, value] of Object.entries(entries)) {
    if (typeof value !== "string" || !keyArn.test(value)) {
      throw new Error(
        `Context ${key}.${name} must be a KMS key ARN (arn:aws:kms:<region>:<account>:key/<uuid>).`,
      );
    }
  }
  if (typeof entries.centralizedLogs !== "string") {
    throw new Error(`Context ${key} must include 'centralizedLogs'.`);
  }
  return {
    space: typeof entries.space === "string" ? entries.space : undefined,
    centralizedLogs: entries.centralizedLogs,
  };
}

/** Optional 0-100 percentage context value; undefined when absent. */
function readOptionalPercentage(key: string): number | undefined {
  const raw = app.node.tryGetContext(key);
  if (raw === undefined || raw === null || raw === "") {
    return undefined;
  }
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || value > 100) {
    throw new Error(`Context ${key} must be a number between 0 and 100.`);
  }
  return value;
}

/**
 * ADR-18 Runtime span content contract from context:
 *   agenticai/runtimeKeepPromptContentInSpans  "true" to keep prompts/responses in spans
 *   agenticai/runtimeRedactSpanAttributes      JSON list of span attribute patterns to redact
 */
function readRuntimeTelemetryContext():
  | { keepPromptContentInSpans?: boolean; redactSpanAttributes?: readonly string[] }
  | undefined {
  const keepRaw = app.node.tryGetContext("agenticai/runtimeKeepPromptContentInSpans");
  const redactRaw = app.node.tryGetContext("agenticai/runtimeRedactSpanAttributes");
  const keepPromptContentInSpans = keepRaw === true || keepRaw === "true";
  let redactSpanAttributes: readonly string[] | undefined;
  if (typeof redactRaw === "string" && redactRaw.trim().length > 0) {
    const parsed: unknown = JSON.parse(redactRaw);
    if (!Array.isArray(parsed) || !parsed.every((v) => typeof v === "string")) {
      throw new Error(
        "Context agenticai/runtimeRedactSpanAttributes must be a JSON array of strings.",
      );
    }
    redactSpanAttributes = parsed;
  } else if (Array.isArray(redactRaw)) {
    redactSpanAttributes = redactRaw.map(String);
  }
  if (!keepPromptContentInSpans && !redactSpanAttributes) {
    return undefined;
  }
  return { keepPromptContentInSpans, redactSpanAttributes };
}

switch (stage) {
  case "management": {
    const attachToWorkloadsOu = booleanContext(
      "agenticai/attachScpsToWorkloadsOu",
    );
    const breakGlassRaw = app.node.tryGetContext(
      "agenticai/omniBreakGlassRoleNames",
    );
    const authorityRaw = app.node.tryGetContext(
      "agenticai/protectedAuthorityManifest",
    );
    const authorityPath = app.node.tryGetContext(
      "agenticai/protectedAuthorityManifestPath",
    );
    if (authorityRaw !== undefined && authorityPath !== undefined) {
      throw new Error(
        "Supply only one of agenticai/protectedAuthorityManifest or agenticai/protectedAuthorityManifestPath.",
      );
    }
    if (
      authorityPath !== undefined &&
      (typeof authorityPath !== "string" || authorityPath.trim().length === 0)
    ) {
      throw new Error(
        "agenticai/protectedAuthorityManifestPath must name the approved manifest file.",
      );
    }
    const protectedAuthorityManifest =
      authorityRaw === undefined && authorityPath === undefined
        ? undefined
        : validateProtectedAuthorityManifest(
            authorityPath !== undefined
              ? JSON.parse(readFileSync(authorityPath as string, "utf8"))
              : typeof authorityRaw === "string"
                ? JSON.parse(authorityRaw)
                : authorityRaw,
          );
    // Adopt an existing AWS Organization (Control Tower or a hand-made org):
    // skip the AWS::Organizations::Organization resource and parent the OUs
    // under the supplied root. Both OrgStack props already exist; this wires
    // them to context so the stage can land in a pre-existing organization.
    const importExistingOrganization: boolean =
      app.node.tryGetContext("agenticai/importExistingOrganization") === true ||
      app.node.tryGetContext("agenticai/importExistingOrganization") === "true";
    const existingRootIdRaw = app.node.tryGetContext(
      "agenticai/existingRootId",
    );
    if (
      importExistingOrganization &&
      (typeof existingRootIdRaw !== "string" ||
        !/^r-[0-9a-z]{4,32}$/.test(existingRootIdRaw))
    ) {
      throw new Error(
        "management stage: agenticai/importExistingOrganization=true requires context 'agenticai/existingRootId' (r-xxxx).",
      );
    }
    const orgStack = new OrgStack(app, "AgenticAI-Management-OrgStack", {
      env: {
        account: process.env.CDK_DEFAULT_ACCOUNT,
        region: deploymentRegion(),
      },
      platformGuardrailAdminRoleArn: guardrailAdminRoleArn(),
      attachToWorkloadsOu,
      gatewayAdminWorkloadAccountIds: stringArrayContext(
        "agenticai/gatewayAdminWorkloadAccountIds",
      ),
      protectedAuthorityManifest,
      importExistingOrganization,
      existingRootId: importExistingOrganization
        ? (existingRootIdRaw as string)
        : undefined,
      organizationalUnitNames: organizationalUnitNamesContext(),
      // ADR-15: SCP-13 keeps cells from switching off the telemetry the Omni hub depends on.
      enableOmniTelemetryLockdown:
        app.node.tryGetContext("agenticai/enableOmniTelemetryLockdown") ===
          true ||
        app.node.tryGetContext("agenticai/enableOmniTelemetryLockdown") ===
          "true",
      omniBreakGlassRoleNames: Array.isArray(breakGlassRaw)
        ? breakGlassRaw.map(String)
        : typeof breakGlassRaw === "string" && breakGlassRaw.trim().length > 0
          ? breakGlassRaw
              .split(",")
              .map((r) => r.trim())
              .filter(Boolean)
          : undefined,
    });
    // SCP-14, the tenant-tag guard (opt-in): a JSON array of the member
    // accounts that several tenants share. It is attached directly to those
    // accounts and to no OU; in an account with one tenant no principal
    // carries a tenant tag, and nobody could change the tenant tag that a
    // Runtime or Tool Gateway carries. When the stage is deployed
    // through the scoped execution role, render the management document with
    // one --scp-account-id for each account named here.
    // agenticai/tenantTagGuardProtectPrincipalTag=false leaves out the three
    // statements about a principal's own tenant tag (default: they are in).
    const tenantTagGuardAccountIds = stringArrayContext(
      "agenticai/tenantTagGuardAccountIds",
    );
    const protectPrincipalTagKey = "agenticai/tenantTagGuardProtectPrincipalTag";
    const protectPrincipalTenantTag =
      app.node.tryGetContext(protectPrincipalTagKey) === undefined ||
      booleanContext(protectPrincipalTagKey);
    if (tenantTagGuardAccountIds.length > 0) {
      orgStack.organization.attachTenantTagGuard(tenantTagGuardAccountIds, {
        protectPrincipalTenantTag,
      });
    } else if (!protectPrincipalTenantTag) {
      throw new Error(
        `Context '${protectPrincipalTagKey}' needs 'agenticai/tenantTagGuardAccountIds': without an account there is no tenant-tag guard to change.`,
      );
    }
    break;
  }
  case "omni-domain": {
    // ADR-15 — CloudWatch Omni organization domain. Management account only, and
    // in the Identity Center instance's PRIMARY Region (the service refuses any
    // other Region); set CDK_DEFAULT_REGION / agenticai/defaultRegion accordingly.
    const domainName = app.node.tryGetContext("agenticai/omniDomainName");
    const identityCenterInstanceArn = app.node.tryGetContext(
      "agenticai/identityCenterInstanceArn",
    );
    if (typeof domainName !== "string" || typeof identityCenterInstanceArn !== "string") {
      throw new Error(
        "omni-domain stage requires context 'agenticai/omniDomainName' and 'agenticai/identityCenterInstanceArn'.",
      );
    }
    new OmniDomainStack(app, "AgenticAI-Management-OmniDomainStack", {
      env: {
        account: process.env.CDK_DEFAULT_ACCOUNT,
        region: deploymentRegion(),
      },
      synthesizer: omniSynthesizer(),
      domainName,
      identityCenterInstanceArn,
      allowIamSignIn: app.node.tryGetContext("agenticai/omniAllowIamSignIn") === true,
      tags: omniAllocationTags(),
    });
    break;
  }
  case "omni-hub-keys": {
    // ADR-15 — the hub's two customer managed keys, deployed by operators ahead
    // of the hub: the Audit account's scoped CloudFormation execution policy
    // uses keys tagged agenticai:omni-hub=true but never creates or changes one.
    const keysAccount = app.node.tryGetContext("agenticai/omniHubAccountId");
    if (typeof keysAccount !== "string" || !/^\d{12}$/.test(keysAccount)) {
      throw new Error("omni-hub-keys stage requires context 'agenticai/omniHubAccountId' (12 digits).");
    }
    const retainHubKeys = app.node.tryGetContext("agenticai/omniRetainKeys");
    new OmniHubKeysStack(app, `AgenticAI-Omni-HubKeysStack-${deploymentRegion()}`, {
      env: { account: keysAccount, region: deploymentRegion() },
      synthesizer: omniSynthesizer(),
      keyRemovalPolicy:
        retainHubKeys === false || retainHubKeys === "false"
          ? RemovalPolicy.DESTROY
          : RemovalPolicy.RETAIN,
      tags: omniAllocationTags(),
    });
    break;
  }
  case "omni-hub": {
    // ADR-15 — CloudWatch Omni fleet space in the Audit/Observability account,
    // plus the organization centralization rule when this account is the
    // CloudWatch delegated administrator and a source scope is supplied.
    const hubAccount = app.node.tryGetContext("agenticai/omniHubAccountId");
    const domainId = app.node.tryGetContext("agenticai/omniDomainId");
    if (typeof hubAccount !== "string" || !/^\d{12}$/.test(hubAccount)) {
      throw new Error("omni-hub stage requires context 'agenticai/omniHubAccountId' (12 digits).");
    }
    if (typeof domainId !== "string" || !/^d-[0-9a-z]{1,25}$/.test(domainId)) {
      throw new Error("omni-hub stage requires context 'agenticai/omniDomainId' (d-...).");
    }
    const sourceScope = app.node.tryGetContext("agenticai/omniSourceScope");
    const orgId = app.node.tryGetContext("agenticai/organizationId");
    const sourceRegionsRaw = app.node.tryGetContext("agenticai/omniSourceRegions");
    let centralization: OmniHubStackProps["centralization"];
    if (typeof sourceScope === "string") {
      if (typeof orgId !== "string" || !orgId.startsWith("o-")) {
        throw new Error(
          "omni-hub centralization requires context 'agenticai/organizationId' (o-...).",
        );
      }
      const sourceRegions: string[] = Array.isArray(sourceRegionsRaw)
        ? sourceRegionsRaw.map(String)
        : typeof sourceRegionsRaw === "string" && sourceRegionsRaw.trim().startsWith("[")
          ? (JSON.parse(sourceRegionsRaw) as string[])
          : typeof sourceRegionsRaw === "string"
            ? sourceRegionsRaw.split(",").map((r) => r.trim()).filter(Boolean)
            : [deploymentRegion()];
      const backupRegion = app.node.tryGetContext("agenticai/omniBackupRegion");
      centralization = {
        organizationId: orgId,
        sourceScope,
        sourceRegions,
        backupRegion: typeof backupRegion === "string" ? backupRegion : undefined,
      };
    }
    const judgeRaw = app.node.tryGetContext("agenticai/omniJudgeModelArns");
    const judgeModelArns: string[] | undefined = Array.isArray(judgeRaw)
      ? judgeRaw.map(String)
      : typeof judgeRaw === "string" && judgeRaw.trim().length > 0
        ? (JSON.parse(judgeRaw) as string[])
        : undefined;
    const retainKeys = app.node.tryGetContext("agenticai/omniRetainKeys");
    // Adopt mode: the hub account already hosts a space created outside the
    // blueprint; deploy only the centralized-logs key and the rule around it.
    const existingSpaceId = app.node.tryGetContext("agenticai/omniExistingSpaceId");
    if (existingSpaceId !== undefined && typeof existingSpaceId !== "string") {
      throw new Error("Context agenticai/omniExistingSpaceId must be the space id (UUID) as a string.");
    }
    // Golden-dataset gate (docs section 3.1): the workload pipeline evaluation
    // role ARN(s) allowed to assume the hub runner role, and the cell accounts
    // whose centralized copies it may read. Comma-separated strings.
    const readList = (key: string): string[] | undefined => {
      const raw = app.node.tryGetContext(key);
      if (raw === undefined) return undefined;
      const values = Array.isArray(raw)
        ? raw.map(String)
        : String(raw).split(",").map((v) => v.trim()).filter(Boolean);
      if (values.length === 0) {
        throw new Error(`Context ${key} must be a non-empty comma-separated list.`);
      }
      return values;
    };
    const goldenGateRunnerPrincipalArns = readList("agenticai/omniGoldenGateRunnerPrincipalArns");
    const goldenGateSourceAccountIds = readList("agenticai/omniGoldenGateSourceAccountIds");
    if (goldenGateSourceAccountIds && !goldenGateRunnerPrincipalArns) {
      throw new Error(
        "Context agenticai/omniGoldenGateSourceAccountIds needs agenticai/omniGoldenGateRunnerPrincipalArns (the pipeline roles allowed to assume the runner).",
      );
    }
    // Permissions boundary every hub role carries (render-cfn-execution-policy.py
    // hub-role-boundary); the Audit account's scoped execution policy requires it.
    const hubRoleBoundary = app.node.tryGetContext("agenticai/omniHubRoleBoundary");
    if (
      hubRoleBoundary !== undefined &&
      (typeof hubRoleBoundary !== "string" || !/^[\w+=,.@-]{1,128}$/.test(hubRoleBoundary))
    ) {
      throw new Error(
        "Context agenticai/omniHubRoleBoundary must be the name of an IAM managed policy in the hub account.",
      );
    }
    new OmniHubStack(app, `AgenticAI-Omni-HubStack-${deploymentRegion()}`, {
      env: { account: hubAccount, region: deploymentRegion() },
      synthesizer: omniSynthesizer(),
      domainId,
      existingSpaceId,
      spaceName: app.node.tryGetContext("agenticai/omniSpaceName"),
      allowModelInference:
        app.node.tryGetContext("agenticai/omniAllowModelInference") === true ||
        app.node.tryGetContext("agenticai/omniAllowModelInference") === "true",
      judgeModelArns,
      enableAwsIntegrationDiscovery:
        app.node.tryGetContext("agenticai/omniEnableAwsIntegrationDiscovery") === true,
      centralization,
      transactionSearchIndexingPercentage: readOptionalPercentage(
        "agenticai/transactionSearchIndexingPercentage",
      ),
      enableTransactionSearch:
        app.node.tryGetContext("agenticai/omniEnableTransactionSearch") !== false &&
        app.node.tryGetContext("agenticai/omniEnableTransactionSearch") !== "false",
      keyRemovalPolicy:
        retainKeys === false || retainKeys === "false"
          ? RemovalPolicy.DESTROY
          : RemovalPolicy.RETAIN,
      existingKeyArns: omniHubKeyArnsContext(),
      goldenGate: goldenGateRunnerPrincipalArns
        ? {
            runnerPrincipalArns: goldenGateRunnerPrincipalArns,
            sourceAccountIds: goldenGateSourceAccountIds,
          }
        : undefined,
      roleBoundaryPolicyName: hubRoleBoundary,
      tags: omniAllocationTags(),
    });
    break;
  }
  case "platform": {
    // Phase 2 — LogArchive + Audit stacks (deployed into the respective
    // Control-Tower-provisioned accounts).
    const orgId = app.node.tryGetContext("agenticai/organizationId");
    const rawWorkloadIds = app.node.tryGetContext(
      "agenticai/workloadAccountIds",
    );
    const workloadAccountIds: readonly string[] = Array.isArray(rawWorkloadIds)
      ? rawWorkloadIds
      : typeof rawWorkloadIds === "string"
        ? (JSON.parse(rawWorkloadIds) as string[])
        : [];
    const logArchiveAccount = app.node.tryGetContext(
      "agenticai/logArchiveAccountId",
    );
    const auditAccount = app.node.tryGetContext("agenticai/auditAccountId");
    const region = deploymentRegion();

    if (typeof orgId !== "string" || !orgId.startsWith("o-")) {
      throw new Error(
        "Platform stage requires context 'agenticai/organizationId' (e.g. 'o-xxxxxxxxxx').",
      );
    }

    if (logArchiveAccount) {
      new LogArchiveStack(app, "AgenticAI-Platform-LogArchiveStack", {
        env: { account: logArchiveAccount, region },
        organizationId: orgId,
        workloadAccountIds,
      });
    }

    if (auditAccount) {
      new AuditStack(app, "AgenticAI-Platform-AuditStack", {
        env: { account: auditAccount, region },
        organizationId: orgId,
      });
    }

    // Platform control-plane stacks deployed into platform-{nonprod,prod}.
    const platformAccount = app.node.tryGetContext(
      "agenticai/platformAccountId",
    );
    const registrySynthAccount =
      app.node.tryGetContext("agenticai/registrySynthAccountId") ??
      platformAccount;
    const pipelineRoleArn = app.node.tryGetContext("agenticai/pipelineRoleArn");
    const platformEnvName =
      app.node.tryGetContext("agenticai/envName") ?? "nonprod";
    const inferenceModelRateLimits = inferenceModelRateLimitsContext(
      "agenticai/inferenceModelRateLimits",
    );
    const applicationId =
      app.node.tryGetContext("agenticai/applicationId") ?? "platform-inference";
    const tenantId = app.node.tryGetContext("agenticai/tenantId") ?? "shared";
    const agentId = app.node.tryGetContext("agenticai/agentId") ?? "shared";
    const costCentre =
      app.node.tryGetContext("agenticai/costCentre") ?? "platform";
    const gaRegistryRecordGenerations = gaRegistryRecordGenerationsContext(
      "agenticai/gaRegistryRecordGenerations",
    );
    if (platformAccount && typeof pipelineRoleArn === "string") {
      if (inferenceModelRateLimits.length === 0) {
        throw new Error(
          "Platform stage requires context 'agenticai/inferenceModelRateLimits'.",
        );
      }
      if (platformEnvName !== "nonprod" && platformEnvName !== "prod") {
        throw new Error(
          "Platform stage context 'agenticai/envName' must be 'nonprod' or 'prod'.",
        );
      }
      if (workloadAccountIds.length === 0) {
        throw new Error(
          "Platform stage requires non-empty context 'agenticai/workloadAccountIds' for the GA Registry reader trust.",
        );
      }
      const guardrailStack = new GuardrailStack(
        app,
        "AgenticAI-Platform-GuardrailStack",
        {
          env: { account: platformAccount, region },
          pipelineRoleArn,
        },
      );
      new RegistryStack(app, "AgenticAI-Platform-RegistryStack", {
        env: { account: platformAccount, region },
        envName: platformEnvName,
        workloadAccountIds,
        registrySynthAccountId: String(registrySynthAccount),
        grantGatewayInvokePermissions:
          app.node.tryGetContext(
            "agenticai/enableGaGatewayInvokePermissions",
          ) === true ||
          app.node.tryGetContext(
            "agenticai/enableGaGatewayInvokePermissions",
          ) === "true",
        gatewayServiceRoleArns: stringArrayContext(
          "agenticai/gaGatewayServiceRoleArns",
        ),
        gatewayWorkloadAccountId: String(
          app.node.tryGetContext(
            platformEnvName === "nonprod"
              ? "agenticai/workloadNonprodAccountId"
              : "agenticai/workloadProdAccountId",
          ) ?? "",
        ),
        gaRegistryRecordGenerations:
          platformEnvName === "nonprod"
            ? gaRegistryRecordGenerations.nonprod
            : gaRegistryRecordGenerations.prod,
        applicationId: String(applicationId),
        agentId: String(agentId),
        tenantId: String(tenantId),
        costCentre: String(costCentre),
      });
      const inferenceGatewayAuthorizerType =
        app.node.tryGetContext("agenticai/inferenceGatewayAuthorizerType") ??
        "CUSTOM_JWT";
      if (
        inferenceGatewayAuthorizerType !== "AWS_IAM" &&
        inferenceGatewayAuthorizerType !== "CUSTOM_JWT"
      ) {
        throw new Error(
          "Context 'agenticai/inferenceGatewayAuthorizerType' must be AWS_IAM or CUSTOM_JWT.",
        );
      }
      const inferenceGatewayStack = new InferenceGatewayStack(
        app,
        "AgenticAI-Platform-InferenceGatewayStack",
        {
          env: { account: platformAccount, region },
          envName: String(platformEnvName),
          applicationId: String(applicationId),
          tenantId: String(tenantId),
          agentId: String(agentId),
          costCentre: String(costCentre),
          modelRateLimits: inferenceModelRateLimits,
          authorizerType: inferenceGatewayAuthorizerType,
          trustedSystemPromptHashes: stringArrayContext("agenticai/trustedSystemPromptHashes"),
          inputGuardrail: {
            guardrailIdentifier:
              guardrailStack.baseline.guardrail.attrGuardrailId,
            guardrailVersion: guardrailStack.baseline.guardrail.attrVersion,
            guardrailArn: guardrailStack.baseline.guardrail.attrGuardrailArn,
          },
        },
      );
      inferenceGatewayStack.addDependency(guardrailStack);
    }
    break;
  }
  case "workload": {
    // Phase 4 workload-account stack: Agentic VPC + 9 VPCEs + Bedrock
    // Model Invocation Logging.
    const workloadAccount = app.node.tryGetContext(
      "agenticai/workloadAccountId",
    );
    const vpcCidr = app.node.tryGetContext("agenticai/vpcCidr");
    const availabilityZones = stringArrayContext("agenticai/availabilityZones");
    const region = deploymentRegion();

    const missing: string[] = [];
    if (!workloadAccount) missing.push("agenticai/workloadAccountId");
    if (availabilityZones.length < 2)
      missing.push("agenticai/availabilityZones");
    if (missing.length > 0) {
      throw new Error(
        `Workload stage requires context keys: ${missing.join(", ")}. Availability Zones must be preflight-derived for the target account.`,
      );
    }

    seedAvailabilityZoneContext(workloadAccount, region, availabilityZones);

    const networkStack = new WorkloadNetworkStack(
      app,
      "AgenticAI-Workload-NetworkStack",
      {
        env: { account: workloadAccount, region },
        vpcCidr,
        availabilityZones,
      },
    );

    // Phase 5 — WorkloadAppStack composes LiteLLM + AgentCore + RAG + AgenticApp.
    // Gated on an explicit context flag so a customer can split the deploys.
    const deployApp = app.node.tryGetContext("agenticai/deployWorkloadApp");
    if (deployApp === true || deployApp === "true") {
      const tenantId = app.node.tryGetContext("agenticai/tenantId") ?? "demo";
      const agentId = app.node.tryGetContext("agenticai/agentId") ?? "primary";
      const costCentre =
        app.node.tryGetContext("agenticai/costCentre") ?? "platform";
      const envName = app.node.tryGetContext("agenticai/envName") ?? "nonprod";

      const auditOamSinkArn = app.node.tryGetContext(
        "agenticai/auditOamSinkArn",
      );
      const notificationEmail = app.node.tryGetContext(
        "agenticai/notificationEmail",
      );
      const monthlyBudgetUsd = app.node.tryGetContext(
        "agenticai/monthlyBudgetUsd",
      );
      const appStack = new WorkloadAppStack(
        app,
        "AgenticAI-Workload-AppStack",
        {
          env: { account: workloadAccount, region },
          vpcId: networkStack.vpc.vpc.vpcId,
          workloadSubnetIds: networkStack.vpc.vpc.selectSubnets({
            subnetGroupName: "workload",
          }).subnetIds,
          workloadSubnetRouteTableIds: networkStack.vpc.vpc
            .selectSubnets({ subnetGroupName: "workload" })
            .subnets.map((subnet) => subnet.routeTable.routeTableId),
          vpcCidr: networkStack.vpc.vpc.vpcCidrBlock,
          availabilityZones: networkStack.vpc.vpc.availabilityZones,
          bedrockRuntimeVpceId:
            networkStack.vpc.endpoints.bedrockRuntime.vpcEndpointId,
          vpceSecurityGroupId: networkStack.vpc.vpceEniSg.securityGroupId,
          envName,
          tenantId,
          agentId,
          costCentre,
          auditOamSinkArn:
            typeof auditOamSinkArn === "string" ? auditOamSinkArn : undefined,
          notificationEmail:
            typeof notificationEmail === "string"
              ? notificationEmail
              : undefined,
          monthlyBudgetUsd:
            typeof monthlyBudgetUsd === "number" ? monthlyBudgetUsd : undefined,
        },
      );
      appStack.addDependency(networkStack);
    }
    break;
  }
  case "sandbox":
    // Phase 1 SCP sandbox stack lands here.
    break;
  case "d03-platform": {
    // D-03 centralised-platform deployment (see README §3.3).
    const region = deploymentRegion();
    const account = process.env.CDK_DEFAULT_ACCOUNT;
    const rawIds = app.node.tryGetContext("agenticai/d03WorkloadAccountIds");
    const workloadAccountIds: readonly string[] = Array.isArray(rawIds)
      ? rawIds
      : typeof rawIds === "string"
        ? (JSON.parse(rawIds) as string[])
        : [];
    const externalId = app.node.tryGetContext("agenticai/d03ExternalId");
    if (!workloadAccountIds.length || typeof externalId !== "string") {
      throw new Error(
        "d03-platform stage requires context 'agenticai/d03WorkloadAccountIds' (array) and 'agenticai/d03ExternalId' (string).",
      );
    }
    // Per-tenant allocations drive the platform-owned application inference
    // profiles (D-03 CUR-attribution control). Accept either an array or a
    // JSON string (CI flows pass `-c agenticai/d03TenantAllocations='[...]'`).
    // Falls back to `undefined` — stack default emits a single demo/primary
    // allocation for the first workload account.
    const rawAllocations = app.node.tryGetContext(
      "agenticai/d03TenantAllocations",
    );
    const tenantAllocations = Array.isArray(rawAllocations)
      ? rawAllocations
      : typeof rawAllocations === "string"
        ? (JSON.parse(rawAllocations) as unknown[])
        : undefined;
    new D03PlatformCoreStack(app, "AgenticAI-D03-PlatformCoreStack", {
      env: { account, region },
      workloadAccountIds,
      externalId,
      tenantAllocations: tenantAllocations as
        | import("../apps/platform-account/lib/d03-platform-core-stack").D03TenantAllocation[]
        | undefined,
    });
    // Note: the D-03 PrivateLink primitive (PlatformInferenceGatewayConstruct
    // in packages/platform-inference-gateway) is consumed by a platform
    // inference-stack that will be added when LiteLLM is stood up in the
    // platform account. Example wiring:
    //
    //   import { PlatformInferenceGatewayConstruct } from '@agenticai/platform-inference-gateway';
    //   const gw = new PlatformInferenceGatewayConstruct(stack, 'InferenceGw', {
    //     vpc: platformVpc,
    //     workloadAccountIds,
    //     targetAlb: litellm.alb,     // once litellm is deployed
    //   });
    //   // Propagate `gw.endpointServiceName` to each workload stack via SSM/context
    //   // and set `agenticai/d03PlatformInferenceServiceName` on the d03-workload stage.
    break;
  }
  case "d03-workload": {
    const region = deploymentRegion();
    const account = process.env.CDK_DEFAULT_ACCOUNT;
    const platformAccountId = app.node.tryGetContext(
      "agenticai/d03PlatformAccountId",
    );
    const externalId = app.node.tryGetContext("agenticai/d03ExternalId");
    const tenantId = app.node.tryGetContext("agenticai/tenantId") ?? "demo";
    const agentId = app.node.tryGetContext("agenticai/agentId") ?? "primary";
    const vpcCidr = app.node.tryGetContext("agenticai/vpcCidr");
    const platformInferenceServiceName = app.node.tryGetContext(
      "agenticai/d03PlatformInferenceServiceName",
    );
    const envName = app.node.tryGetContext("agenticai/envName") ?? "nonprod";
    // allowLocalRootAssume: OPT-IN ONLY, for D-03 integration tests run from
    // the workload IAM user (the Strands agent path uses the AgentCore service
    // principal and does NOT need this). Hard-denied when envName === 'prod'.
    const allowLocalRootAssumeRaw = app.node.tryGetContext(
      "agenticai/d03AllowLocalRootAssume",
    );
    const allowLocalRootAssume =
      allowLocalRootAssumeRaw === true || allowLocalRootAssumeRaw === "true";
    // retainDataKeys: default true (RETAIN + 30-day pending window on all CMKs
    // per the production posture). Flip to false for ephemeral dev/test loops.
    const retainDataKeysRaw = app.node.tryGetContext(
      "agenticai/d03RetainDataKeys",
    );
    const retainDataKeys = !(
      retainDataKeysRaw === false || retainDataKeysRaw === "false"
    );
    if (!platformAccountId || typeof externalId !== "string") {
      throw new Error(
        "d03-workload stage requires context 'agenticai/d03PlatformAccountId' and 'agenticai/d03ExternalId'.",
      );
    }
    new D03WorkloadAgentStack(app, "AgenticAI-D03-WorkloadAgentStack", {
      env: { account, region },
      platformAccountId,
      externalId,
      tenantId,
      agentId,
      vpcCidr,
      envName,
      allowLocalRootAssume,
      retainDataKeys,
      platformInferenceServiceName:
        typeof platformInferenceServiceName === "string"
          ? platformInferenceServiceName
          : undefined,
    });
    break;
  }
  case "d03-workstream-gateway": {
    // D-03 v3 per-workstream AgentCore Gateway + Targets. Runs AFTER
    // `d03-platform` (catalogue SSOT) and `d03-workload` (runtime role) —
    // the workload account must already carry the runtime role the Gateway
    // resource policy references. Deployed INTO the workload account via
    // the platform pipeline's cross-account CDK deploy role.
    const region = deploymentRegion();
    const account = process.env.CDK_DEFAULT_ACCOUNT; // must be the workload account at deploy time
    const tenantId = app.node.tryGetContext("agenticai/tenantId");
    const agentId = app.node.tryGetContext("agenticai/agentId");
    const envName = app.node.tryGetContext("agenticai/envName") ?? "nonprod";
    const platformAccountId = app.node.tryGetContext(
      "agenticai/d03PlatformAccountId",
    );
    const workloadAccountId =
      account ?? app.node.tryGetContext("agenticai/d03WorkloadAccountId");
    // GA Registry path (the only subscription mode; the legacy
    // `agenticai/d03AllowedToolIds` catalogue path was retired on 2026-09-25).
    // The Platform-side resolver writes a strict context file;
    // the parser below revalidates it before any stack is synthesized.
    const expectedRegistryToolIds = stringArrayContext(
      "agenticai/gaRegistryExpectedToolIds",
    );
    const gaRegistryContextFile = app.node.tryGetContext(
      "agenticai/gaRegistryContextFile",
    );
    const usingRegistryPath =
      typeof gaRegistryContextFile === "string" &&
      gaRegistryContextFile.length > 0;
    if (envName !== "nonprod" && envName !== "prod") {
      throw new Error(
        "d03-workstream-gateway requires agenticai/envName=nonprod|prod",
      );
    }
    const gaRegistryContext = usingRegistryPath
      ? gaRegistryContextFromFile("agenticai/gaRegistryContextFile", {
          environment: envName,
          platformAccountId: String(platformAccountId),
          expectedToolIds: expectedRegistryToolIds,
        })
      : undefined;
    const cognitoDiscoveryUrl = app.node.tryGetContext(
      "agenticai/cognitoDiscoveryUrl",
    );
    const cognitoAudience = app.node.tryGetContext("agenticai/cognitoAudience");
    const gatewayPolicyEngineMode = gatewayPolicyEngineModeContext(
      "agenticai/gatewayPolicyEngineMode",
    );
    const gatewayPolicyEngineIamRoleArns = stringArrayContext(
      "agenticai/gatewayPolicyEngineIamRoleArns",
    );

    const missing: string[] = [];
    if (!tenantId) missing.push("agenticai/tenantId");
    if (!agentId) missing.push("agenticai/agentId");
    if (!platformAccountId) missing.push("agenticai/d03PlatformAccountId");
    if (!workloadAccountId) missing.push("agenticai/d03WorkloadAccountId");
    if (!usingRegistryPath) {
      missing.push(
        "agenticai/gaRegistryContextFile (the legacy agenticai/d03AllowedToolIds path was retired)",
      );
    }
    if (usingRegistryPath && expectedRegistryToolIds.length === 0) {
      missing.push("agenticai/gaRegistryExpectedToolIds");
    }
    if (missing.length) {
      throw new Error(
        `d03-workstream-gateway stage requires: ${missing.join(", ")}`,
      );
    }
    if (gaRegistryContext === undefined) {
      throw new Error(
        "d03-workstream-gateway stage: agenticai/gaRegistryContextFile produced no GA Registry context",
      );
    }

    new D03WorkstreamGatewayStack(
      app,
      `AgenticAI-D03-WorkstreamGateway-${tenantId}-${agentId}`,
      {
        env: { account: workloadAccountId, region },
        tenantId,
        agentId,
        envName,
        workloadAccountId,
        platformAccountId,
        gaRegistryContext,
        applicationId: String(
          app.node.tryGetContext("agenticai/applicationId") ?? tenantId,
        ),
        costCentre: String(
          app.node.tryGetContext("agenticai/costCentre") ?? "engineering",
        ),
        cognitoDiscoveryUrl:
          typeof cognitoDiscoveryUrl === "string"
            ? cognitoDiscoveryUrl
            : undefined,
        cognitoAudience: Array.isArray(cognitoAudience)
          ? cognitoAudience
          : typeof cognitoAudience === "string"
            ? (JSON.parse(cognitoAudience) as string[])
            : undefined,
        policyEngineMode: gatewayPolicyEngineMode,
        policyEngineIamRoleArns: gatewayPolicyEngineIamRoleArns,
      },
    );
    break;
  }
  case "pipeline": {
    // Root CDK Pipelines. Each deployed pipeline self-synthesizes only its own
    // root stack; this prevents the Platform pipeline from needing Workload
    // Registry context and lets the Workload synth resolve it just in time.
    const region = deploymentRegion();
    const selectionRaw =
      app.node.tryGetContext("agenticai/pipelineSelection") ?? "both";
    if (!["platform", "workload", "both"].includes(String(selectionRaw))) {
      throw new Error(
        "agenticai/pipelineSelection must be 'platform', 'workload', or 'both'.",
      );
    }
    const pipelineSelection = String(selectionRaw) as
      | "platform"
      | "workload"
      | "both";
    const includePlatform = pipelineSelection !== "workload";
    const includeWorkload = pipelineSelection !== "platform";

    const githubRepo = app.node.tryGetContext("agenticai/githubRepo");
    const githubBranch = app.node.tryGetContext("agenticai/githubBranch");
    const githubConnectionArn = app.node.tryGetContext(
      "agenticai/githubConnectionArn",
    );
    const sourceBucketName = app.node.tryGetContext("agenticai/sourceBucketName");
    const sourceObjectKey = app.node.tryGetContext("agenticai/sourceObjectKey");
    if ((sourceBucketName === undefined) !== (sourceObjectKey === undefined)) {
      throw new Error("Pipeline sourceBucketName and sourceObjectKey must be set together.");
    }
    const s3Source =
      sourceBucketName !== undefined
        ? { bucketName: String(sourceBucketName), objectKey: String(sourceObjectKey) }
        : undefined;
    const organizationId = app.node.tryGetContext("agenticai/organizationId");
    const platformNonprodAccount = app.node.tryGetContext(
      "agenticai/platformNonprodAccountId",
    );
    const platformProdAccount = app.node.tryGetContext(
      "agenticai/platformProdAccountId",
    );
    const auditAccount = app.node.tryGetContext("agenticai/auditAccountId");
    const logArchiveAccount = app.node.tryGetContext(
      "agenticai/logArchiveAccountId",
    );
    const workloadNonprodAccount = app.node.tryGetContext(
      "agenticai/workloadNonprodAccountId",
    );
    const workloadProdAccount = app.node.tryGetContext(
      "agenticai/workloadProdAccountId",
    );
    const configuredWorkloadAccountIds = stringArrayContext(
      "agenticai/workloadAccountIds",
    );
    const workloadNonprodAvailabilityZones = stringArrayContext(
      "agenticai/workloadNonprodAvailabilityZones",
    );
    const workloadProdAvailabilityZones = stringArrayContext(
      "agenticai/workloadProdAvailabilityZones",
    );
    const tenantId = app.node.tryGetContext("agenticai/tenantId") ?? "demo";
    const agentId = app.node.tryGetContext("agenticai/agentId") ?? "primary";
    const applicationId =
      app.node.tryGetContext("agenticai/applicationId") ?? tenantId;
    const costCentre =
      app.node.tryGetContext("agenticai/costCentre") ?? "engineering";
    const inferenceModelRateLimits = inferenceModelRateLimitsContext(
      "agenticai/inferenceModelRateLimits",
    );
    const inferenceGatewayAuthorizerType =
      app.node.tryGetContext("agenticai/inferenceGatewayAuthorizerType") ?? "CUSTOM_JWT";
    if (
      inferenceGatewayAuthorizerType !== "AWS_IAM" &&
      inferenceGatewayAuthorizerType !== "CUSTOM_JWT"
    ) {
      throw new Error("Context 'agenticai/inferenceGatewayAuthorizerType' must be AWS_IAM or CUSTOM_JWT.");
    }
    const trustedSystemPromptHashes = stringArrayContext("agenticai/trustedSystemPromptHashes");
    const auditOamSinkArn = app.node.tryGetContext("agenticai/auditOamSinkArn");
    const notificationEmail = app.node.tryGetContext(
      "agenticai/notificationEmail",
    );
    // ADR-13/ADR-15/ADR-18: Transaction Search and the Runtime span content
    // contract are explicit opt-ins carried as pipeline context.
    const enableTransactionSearch =
      app.node.tryGetContext("agenticai/enableTransactionSearch") === true ||
      app.node.tryGetContext("agenticai/enableTransactionSearch") === "true";
    const transactionSearchIndexingPercentage = readOptionalPercentage(
      "agenticai/transactionSearchIndexingPercentage",
    );
    const runtimeTelemetry = readRuntimeTelemetryContext();
    const enableGaRegistryConsumer =
      app.node.tryGetContext("agenticai/enableGaRegistryConsumer") === true ||
      app.node.tryGetContext("agenticai/enableGaRegistryConsumer") === "true";
    const enableGaGatewayInvokePermissions =
      app.node.tryGetContext("agenticai/enableGaGatewayInvokePermissions") ===
        true ||
      app.node.tryGetContext("agenticai/enableGaGatewayInvokePermissions") ===
        "true";
    const enablePipelineRuntimeMemory =
      app.node.tryGetContext("agenticai/enablePipelineRuntimeMemory") ===
        true ||
      app.node.tryGetContext("agenticai/enablePipelineRuntimeMemory") ===
        "true";
    const agentImageVariantRaw = app.node.tryGetContext(
      "agenticai/agentImageVariant",
    );
    if (
      agentImageVariantRaw !== undefined &&
      agentImageVariantRaw !== "compatibility" &&
      agentImageVariantRaw !== "generated-agent"
    ) {
      throw new Error(
        "agenticai/agentImageVariant must be 'compatibility' or 'generated-agent'",
      );
    }
    const agentImageVariant: "compatibility" | "generated-agent" =
      agentImageVariantRaw === "generated-agent"
        ? "generated-agent"
        : "compatibility";
    // Per-env Platform inference inputs for the generated-agent variant.
    const generatedAgentInference = parseGeneratedAgentInferenceContext(
      app,
      agentImageVariant,
    );
    const gatewayPolicyEngineMode = gatewayPolicyEngineModeContext(
      "agenticai/gatewayPolicyEngineMode",
    );
    const gatewayPolicyEngineNonprodIamRoleArns = stringArrayContext(
      "agenticai/gatewayPolicyEngineNonprodIamRoleArns",
    );
    const gatewayPolicyEngineProdIamRoleArns = stringArrayContext(
      "agenticai/gatewayPolicyEngineProdIamRoleArns",
    );
    const gaGatewayServiceRoleArns = stringArrayContext(
      "agenticai/gaGatewayServiceRoleArns",
    );
    const gaRegistryRecordGenerations = gaRegistryRecordGenerationsContext(
      "agenticai/gaRegistryRecordGenerations",
    );
    const gaRegistryExpectedToolIds = stringArrayContext(
      "agenticai/gaRegistryExpectedToolIds",
    );
    const workstreamGatewayRegion =
      app.node.tryGetContext("agenticai/workstreamGatewayRegion") ?? region;

    const missing: string[] = [];
    if (!s3Source && typeof githubRepo !== "string") missing.push("agenticai/githubRepo");
    if (!s3Source && typeof githubConnectionArn !== "string") {
      missing.push("agenticai/githubConnectionArn");
    }
    if (!platformNonprodAccount) {
      missing.push("agenticai/platformNonprodAccountId");
    }
    if (includePlatform) {
      if (typeof organizationId !== "string") {
        missing.push("agenticai/organizationId");
      }
      if (!platformProdAccount) missing.push("agenticai/platformProdAccountId");
      if (!auditAccount) missing.push("agenticai/auditAccountId");
      if (!logArchiveAccount) missing.push("agenticai/logArchiveAccountId");
      if (inferenceModelRateLimits.length === 0) {
        missing.push("agenticai/inferenceModelRateLimits");
      }
      if (
        enableGaGatewayInvokePermissions &&
        gaGatewayServiceRoleArns.length === 0
      ) {
        missing.push("agenticai/gaGatewayServiceRoleArns");
      }
    }
    if (includeWorkload || includePlatform) {
      if (!workloadNonprodAccount) {
        missing.push("agenticai/workloadNonprodAccountId");
      }
      if (!workloadProdAccount) {
        missing.push("agenticai/workloadProdAccountId");
      }
    }
    if (includeWorkload) {
      if (workloadNonprodAvailabilityZones.length < 2) {
        missing.push("agenticai/workloadNonprodAvailabilityZones");
      }
      if (workloadProdAvailabilityZones.length < 2) {
        missing.push("agenticai/workloadProdAvailabilityZones");
      }
      if (enableGaRegistryConsumer) {
        if (!platformProdAccount) {
          missing.push("agenticai/platformProdAccountId");
        }
        if (gaRegistryExpectedToolIds.length === 0) {
          missing.push("agenticai/gaRegistryExpectedToolIds");
        }
        if (
          typeof app.node.tryGetContext(
            "agenticai/gaRegistryNonprodContextFile",
          ) !== "string"
        ) {
          missing.push("agenticai/gaRegistryNonprodContextFile");
        }
        if (
          typeof app.node.tryGetContext(
            "agenticai/gaRegistryProdContextFile",
          ) !== "string"
        ) {
          missing.push("agenticai/gaRegistryProdContextFile");
        }
      }
      if (gatewayPolicyEngineMode !== "OFF") {
        if (!enableGaRegistryConsumer) {
          missing.push("agenticai/enableGaRegistryConsumer=true");
        }
        if (gatewayPolicyEngineNonprodIamRoleArns.length === 0) {
          missing.push("agenticai/gatewayPolicyEngineNonprodIamRoleArns");
        }
        if (gatewayPolicyEngineProdIamRoleArns.length === 0) {
          missing.push("agenticai/gatewayPolicyEngineProdIamRoleArns");
        }
      }
      if (enablePipelineRuntimeMemory && !enableGaRegistryConsumer) {
        missing.push(
          "agenticai/enableGaRegistryConsumer=true (required by agenticai/enablePipelineRuntimeMemory)",
        );
      }
    }
    if (missing.length > 0) {
      throw new Error(
        `Pipeline stage requires context keys: ${missing.join(", ")}. ` +
          "Populate cdk.context.json or pass via -c.",
      );
    }

    if (includeWorkload) {
      seedAvailabilityZoneContext(
        workloadNonprodAccount,
        region,
        workloadNonprodAvailabilityZones,
      );
      seedAvailabilityZoneContext(
        workloadProdAccount,
        region,
        workloadProdAvailabilityZones,
      );
    }

    const workloadAccountIds =
      configuredWorkloadAccountIds.length > 0
        ? configuredWorkloadAccountIds
        : [
            ...new Set([
              String(workloadNonprodAccount),
              String(workloadProdAccount),
            ]),
          ];

    const gaRegistry =
      includeWorkload && enableGaRegistryConsumer
        ? {
            nonprod: gaRegistryContextFromFile(
              "agenticai/gaRegistryNonprodContextFile",
              {
                environment: "nonprod",
                platformAccountId: String(platformNonprodAccount),
                expectedToolIds: gaRegistryExpectedToolIds,
              },
            )!,
            prod: gaRegistryContextFromFile(
              "agenticai/gaRegistryProdContextFile",
              {
                environment: "prod",
                platformAccountId: String(platformProdAccount),
                expectedToolIds: gaRegistryExpectedToolIds,
              },
            )!,
            gatewayRegion: String(workstreamGatewayRegion),
          }
        : undefined;

    const policyEngine =
      includeWorkload && gatewayPolicyEngineMode !== "OFF"
        ? {
            mode: gatewayPolicyEngineMode,
            nonprodIamRoleArns: gatewayPolicyEngineNonprodIamRoleArns,
            prodIamRoleArns: gatewayPolicyEngineProdIamRoleArns,
          }
        : undefined;

    const sharedSynthContext: Record<string, string> = {
      "agenticai/regulated": String(regulated),
      "agenticai/githubRepo": githubRepo as string,
      "agenticai/githubConnectionArn": githubConnectionArn as string,
      "agenticai/pipelineSelection": pipelineSelection,
      "agenticai/platformNonprodAccountId": String(platformNonprodAccount),
      "agenticai/workloadNonprodAccountId": String(workloadNonprodAccount),
      "agenticai/workloadProdAccountId": String(workloadProdAccount),
      "agenticai/tenantId": String(tenantId),
      "agenticai/agentId": String(agentId),
      "agenticai/applicationId": String(applicationId),
      "agenticai/costCentre": String(costCentre),
    };
    if (typeof isolatedBootstrapQualifier === "string") {
      sharedSynthContext["agenticai/bootstrapQualifier"] = isolatedBootstrapQualifier;
      if (typeof isolatedRoleBoundaryName === "string") {
        sharedSynthContext["agenticai/workloadRoleBoundaryName"] = isolatedRoleBoundaryName;
        if (gatewayAdminBoundary === true || gatewayAdminBoundary === "true") {
          sharedSynthContext["agenticai/gatewayAdminBoundary"] = "true";
        }
        if (typeof artifactCleanupBoundaryName === "string") {
          sharedSynthContext["agenticai/artifactCleanupRoleBoundaryName"] = artifactCleanupBoundaryName;
        }
        if (typeof identityProvisionerBoundaryName === "string") {
          sharedSynthContext["agenticai/identityProvisionerRoleBoundaryName"] = identityProvisionerBoundaryName;
        }
      }
      if (typeof isolatedPipelineBoundaryName === "string") {
        sharedSynthContext["agenticai/pipelineRoleBoundaryName"] = isolatedPipelineBoundaryName;
      }
    }
    if (typeof githubBranch === "string") {
      sharedSynthContext["agenticai/githubBranch"] = githubBranch;
    }
    if (s3Source) {
      sharedSynthContext["agenticai/sourceBucketName"] = s3Source.bucketName;
      sharedSynthContext["agenticai/sourceObjectKey"] = s3Source.objectKey;
      delete sharedSynthContext["agenticai/githubRepo"];
      delete sharedSynthContext["agenticai/githubConnectionArn"];
    }
    sharedSynthContext["agenticai/inferenceGatewayAuthorizerType"] = inferenceGatewayAuthorizerType;
    sharedSynthContext["agenticai/trustedSystemPromptHashes"] = JSON.stringify(trustedSystemPromptHashes);
    if (platformProdAccount) {
      sharedSynthContext["agenticai/platformProdAccountId"] =
        String(platformProdAccount);
    }
    if (includePlatform) {
      sharedSynthContext["agenticai/organizationId"] = organizationId as string;
      sharedSynthContext["agenticai/auditAccountId"] = String(auditAccount);
      sharedSynthContext["agenticai/logArchiveAccountId"] =
        String(logArchiveAccount);
      sharedSynthContext["agenticai/workloadAccountIds"] =
        JSON.stringify(workloadAccountIds);
      sharedSynthContext["agenticai/inferenceModelRateLimits"] = JSON.stringify(
        inferenceModelRateLimits,
      );
    }
    if (includeWorkload) {
      sharedSynthContext["agenticai/workloadNonprodAvailabilityZones"] =
        JSON.stringify(workloadNonprodAvailabilityZones);
      sharedSynthContext["agenticai/workloadProdAvailabilityZones"] =
        JSON.stringify(workloadProdAvailabilityZones);
    }
    if (gaRegistry) {
      sharedSynthContext["agenticai/enableGaRegistryConsumer"] = "true";
      sharedSynthContext["agenticai/gaRegistryExpectedToolIds"] =
        JSON.stringify(gaRegistryExpectedToolIds);
      sharedSynthContext["agenticai/workstreamGatewayRegion"] = String(
        workstreamGatewayRegion,
      );
    }
    if (policyEngine) {
      sharedSynthContext["agenticai/gatewayPolicyEngineMode"] =
        policyEngine.mode;
      sharedSynthContext["agenticai/gatewayPolicyEngineNonprodIamRoleArns"] =
        JSON.stringify(policyEngine.nonprodIamRoleArns);
      sharedSynthContext["agenticai/gatewayPolicyEngineProdIamRoleArns"] =
        JSON.stringify(policyEngine.prodIamRoleArns);
    }
    if (enableGaGatewayInvokePermissions) {
      sharedSynthContext["agenticai/enableGaGatewayInvokePermissions"] = "true";
      sharedSynthContext["agenticai/gaGatewayServiceRoleArns"] = JSON.stringify(
        gaGatewayServiceRoleArns,
      );
    }
    if (includeWorkload && enablePipelineRuntimeMemory) {
      sharedSynthContext["agenticai/enablePipelineRuntimeMemory"] = "true";
      // Carry immutable broker inputs into the pipeline's own synth.
      const identityBrokerBindings = app.node.tryGetContext(
        "agenticai/identityProvisionerBrokerByAllocation",
      );
      if (identityBrokerBindings !== undefined) {
        sharedSynthContext["agenticai/identityProvisionerBrokerByAllocation"] =
          typeof identityBrokerBindings === "string"
            ? identityBrokerBindings
            : JSON.stringify(identityBrokerBindings);
      }
      if (agentImageVariant === "generated-agent") {
        sharedSynthContext["agenticai/agentImageVariant"] = "generated-agent";
        sharedSynthContext["agenticai/generatedAgentInference"] =
          JSON.stringify(generatedAgentInference);
      }
    }
    if (Object.keys(gaRegistryRecordGenerations).length > 0) {
      sharedSynthContext["agenticai/gaRegistryRecordGenerations"] =
        JSON.stringify(gaRegistryRecordGenerations);
    }
    if (typeof auditOamSinkArn === "string") {
      sharedSynthContext["agenticai/auditOamSinkArn"] = auditOamSinkArn;
    }
    if (typeof notificationEmail === "string") {
      sharedSynthContext["agenticai/notificationEmail"] = notificationEmail;
    }
    if (enableTransactionSearch) {
      sharedSynthContext["agenticai/enableTransactionSearch"] = "true";
      if (transactionSearchIndexingPercentage !== undefined) {
        sharedSynthContext["agenticai/transactionSearchIndexingPercentage"] =
          String(transactionSearchIndexingPercentage);
      }
    }
    if (runtimeTelemetry?.keepPromptContentInSpans) {
      sharedSynthContext["agenticai/runtimeKeepPromptContentInSpans"] = "true";
    }
    if (runtimeTelemetry?.redactSpanAttributes?.length) {
      sharedSynthContext["agenticai/runtimeRedactSpanAttributes"] =
        JSON.stringify(runtimeTelemetry.redactSpanAttributes);
    }

    if (includePlatform) {
      new PlatformPipelineStack(app, "AgenticAI-PlatformPipelineStack", {
        env: { account: platformNonprodAccount, region },
        githubRepo: githubRepo as string,
        githubBranch:
          typeof githubBranch === "string" ? githubBranch : undefined,
        githubConnectionArn: githubConnectionArn as string,
        s3Source,
        organizationId: organizationId as string,
        logArchive: {
          env: { account: logArchiveAccount, region },
          envName: "nonprod",
        },
        audit: {
          env: { account: auditAccount, region },
          envName: "nonprod",
        },
        platformNonprod: {
          env: { account: platformNonprodAccount, region },
          envName: "nonprod",
        },
        platformProd: {
          env: { account: platformProdAccount, region },
          envName: "prod",
        },
        workloadAccountIds,
        applicationId: String(applicationId),
        tenantId: String(tenantId),
        agentId: String(agentId),
        costCentre: String(costCentre),
        auditOamSinkArn:
          typeof auditOamSinkArn === "string" ? auditOamSinkArn : undefined,
        inferenceModelRateLimits,
        inferenceGatewayAuthorizerType,
        trustedSystemPromptHashes,
        grantGatewayInvokePermissions: enableGaGatewayInvokePermissions,
        gatewayServiceRoleArns: gaGatewayServiceRoleArns,
        gatewayWorkloadAccountIds: {
          nonprod: String(workloadNonprodAccount),
          prod: String(workloadProdAccount),
        },
        gaRegistryRecordGenerations,
        synthContext: sharedSynthContext,
      });
    }

    if (includeWorkload) {
      // Golden-dataset promotion gate (docs/CLOUDWATCH_OMNI_INTEGRATION.md 3.1):
      // naming a dataset version makes GoldenDatasetGate a mandatory Prod gate.
      // The hub defaults to the Audit account in the deploy Region, where the
      // omni-hub stage deployed the runner role for this pipeline's evaluation role.
      const goldenDatasetId = app.node.tryGetContext("agenticai/goldenDatasetId");
      const runtimeCanaryRaw = app.node.tryGetContext("agenticai/runtimeCanary");
      let runtimeCanary: {
        aliasArn: string; baselineVersion: string; baselineRuntimeVersion: string; routingRoleArn: string;
        sourceRevision: string; sourceVersionId: string; routerStackArn: string; runtimeStackArn: string; minimumRuntimeExclusive: string;
        receiptBucketName: string; receiptKeyPrefix: string; receiptKmsKeyArn: string; approverArn: string;
        alarmName?: string;
      } | undefined;
      if (runtimeCanaryRaw !== undefined) {
        let parsed: unknown;
        try { parsed = typeof runtimeCanaryRaw === "string" ? JSON.parse(runtimeCanaryRaw) : runtimeCanaryRaw; }
        catch { throw new Error("agenticai/runtimeCanary must be JSON."); }
        const keys = ["aliasArn", "baselineVersion", "baselineRuntimeVersion", "routingRoleArn",
          "sourceRevision", "sourceVersionId", "routerStackArn", "runtimeStackArn", "minimumRuntimeExclusive",
          "receiptBucketName", "receiptKeyPrefix", "receiptKmsKeyArn", "approverArn"];
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed) ||
            Object.keys(parsed).some(k => ![...keys, "alarmName"].includes(k)) ||
            !keys.every(k => typeof (parsed as Record<string, unknown>)[k] === "string") ||
            ("alarmName" in parsed && typeof (parsed as Record<string, unknown>).alarmName !== "string")) {
          throw new Error("agenticai/runtimeCanary requires the exact approved-publication receipt configuration and baseline; candidateVersion is resolved only from the approved actual receipt.");
        }
        runtimeCanary = parsed as typeof runtimeCanary;
      }
      const runtimeCanaryBootstrapRoutingRoleArn = app.node.tryGetContext("agenticai/runtimeCanaryBootstrapRoutingRoleArn");
      if (runtimeCanaryBootstrapRoutingRoleArn !== undefined &&
          (typeof runtimeCanaryBootstrapRoutingRoleArn !== "string" ||
            !runtimeCanaryBootstrapRoutingRoleArn.trim() ||
            runtimeCanaryBootstrapRoutingRoleArn !== runtimeCanaryBootstrapRoutingRoleArn.trim())) {
        throw new Error("agenticai/runtimeCanaryBootstrapRoutingRoleArn must be a trimmed nonempty string.");
      }
      const goldenDatasetVersion = app.node.tryGetContext("agenticai/goldenDatasetVersion");
      if ((goldenDatasetId === undefined) !== (goldenDatasetVersion === undefined)) {
        throw new Error(
          "Context agenticai/goldenDatasetId and agenticai/goldenDatasetVersion must be set together.",
        );
      }
      const goldenTrajectory = app.node.tryGetContext("agenticai/goldenTrajectoryEvaluator");
      if (
        goldenTrajectory !== undefined &&
        !["Builtin.TrajectoryExactOrderMatch", "Builtin.TrajectoryInOrderMatch", "Builtin.TrajectoryAnyOrderMatch"].includes(String(goldenTrajectory))
      ) {
        throw new Error(
          "Context agenticai/goldenTrajectoryEvaluator must be Builtin.TrajectoryExactOrderMatch, Builtin.TrajectoryInOrderMatch or Builtin.TrajectoryAnyOrderMatch.",
        );
      }
      const goldenDataset =
        goldenDatasetId !== undefined
          ? {
              datasetId: String(goldenDatasetId),
              datasetVersion: String(goldenDatasetVersion),
              hubAccountId: String(app.node.tryGetContext("agenticai/goldenHubAccountId") ?? auditAccount),
              hubRegion: app.node.tryGetContext("agenticai/goldenHubRegion") as string | undefined,
              runnerRoleName: app.node.tryGetContext("agenticai/goldenRunnerRoleName") as string | undefined,
              resultsKmsKeyArn: app.node.tryGetContext("agenticai/goldenResultsKmsKeyArn") as string | undefined,
              trajectoryEvaluator: goldenTrajectory as
                | "Builtin.TrajectoryExactOrderMatch"
                | "Builtin.TrajectoryInOrderMatch"
                | "Builtin.TrajectoryAnyOrderMatch"
                | undefined,
            }
          : undefined;
      new WorkloadPipelineStack(app, "AgenticAI-WorkloadPipelineStack", {
        permissionsBoundary: typeof isolatedPipelineBoundaryName === "string"
          ? PermissionsBoundary.fromName(isolatedPipelineBoundaryName) : undefined,
        workloadPermissionsBoundaryName: typeof isolatedRoleBoundaryName === "string"
          ? isolatedRoleBoundaryName : undefined,
        identityProvisionerPermissionsBoundaryName: typeof identityProvisionerBoundaryName === "string"
          ? identityProvisionerBoundaryName : undefined,
        goldenDataset,
        runtimeCanary,
        runtimeCanaryBootstrapRoutingRoleArn,
        canaryPercent: runtimeCanary ? Number(app.node.tryGetContext("agenticai/canaryPercent") ?? 5) : undefined,
        canarySoakMinutes: runtimeCanary ? Number(app.node.tryGetContext("agenticai/canarySoakMinutes") ?? 30) : undefined,
        env: { account: platformNonprodAccount, region },
        githubRepo: githubRepo as string,
        githubBranch:
          typeof githubBranch === "string" ? githubBranch : undefined,
        githubConnectionArn: githubConnectionArn as string,
        s3Source,
        tenantId: String(tenantId),
        agentId: String(agentId),
        applicationId: String(applicationId),
        costCentre: String(costCentre),
        workloadNonprodEnv: {
          account: String(workloadNonprodAccount),
          region,
        },
        workloadProdEnv: {
          account: String(workloadProdAccount),
          region,
        },
        workloadNonprodAvailabilityZones,
        workloadProdAvailabilityZones,
        auditOamSinkArn:
          typeof auditOamSinkArn === "string" ? auditOamSinkArn : undefined,
        enableTransactionSearch,
        transactionSearchIndexingPercentage,
        runtimeTelemetry,
        notificationEmail:
          typeof notificationEmail === "string" ? notificationEmail : undefined,
        gaRegistry,
        policyEngine,
        enablePipelineRuntimeMemory,
        agentImageVariant,
        generatedAgentInference,
        synthContext: sharedSynthContext,
      });
    }
    break;
  }
  case "workload-inference": {
    const required = (key: string): string => {
      const value = app.node.tryGetContext(`agenticai/${key}`);
      if (typeof value !== "string" || !value.trim() || value !== value.trim()) {
        throw new Error(`workload-inference requires agenticai/${key}.`);
      }
      return value;
    };
    const envName = required("envName");
    if (envName !== "nonprod" && envName !== "prod") {
      throw new Error("workload-inference envName must be nonprod or prod.");
    }
    const readers = stringArrayContext("agenticai/m2mSecretReaderAccountIds");
    if (readers.length === 0) {
      throw new Error("workload-inference requires explicit M2M secret reader accounts.");
    }
    const tenantId = required("tenantId");
    const agentId = required("agentId");
    if (tenantId !== "shared" || agentId !== "shared") {
      throw new Error("workload-inference requires the shared/shared namespace.");
    }
    const readerRoles = stringArrayContext("agenticai/m2mSecretReaderRoleArns");
    const expectedRoles = [...new Set(readers)].map(account =>
      `arn:aws:iam::${account}:role/AgenticAI-D03-${envName}-shared-shared-idprov`);
    if (readerRoles.length !== expectedRoles.length ||
        new Set(readerRoles).size !== readerRoles.length ||
        readerRoles.some(role => !expectedRoles.includes(role))) {
      throw new Error("workload-inference requires exactly the fresh credential-provider reader roles for its environment and reader accounts.");
    }
    new InferenceGatewayStack(app, "AgenticAI-WorkloadInferenceStack", {
      stackName: required("stackName"),
      env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: deploymentRegion() },
      envName: `workload-${envName}`,
      gatewayName: required("gatewayName"),
      applicationId: required("applicationId"), tenantId,
      agentId, costCentre: required("costCentre"),
      authorizerType: "CUSTOM_JWT",
      modelRateLimits: inferenceModelRateLimitsContext("agenticai/inferenceModelRateLimits"),
      inputGuardrail: {
        guardrailIdentifier: required("guardrailIdentifier"),
        guardrailVersion: required("guardrailVersion"),
        guardrailArn: required("guardrailArn"),
      },
      m2mSecretReaderAccountIds: readers,
      m2mSecretReaderRoleArns: readerRoles,
      trustedSystemPromptHashes: stringArrayContext("agenticai/trustedSystemPromptHashes"),
    });
    break;
  }
  case "runtime-router": {
    const required = (key: string): string => {
      const value = app.node.tryGetContext(`agenticai/${key}`);
      if (typeof value !== "string" || !value.trim() || value !== value.trim()) {
        throw new Error(`runtime-router requires agenticai/${key}.`);
      }
      return value;
    };
    new RuntimeRouterStack(app, "AgenticAI-RuntimeRouterStack", {
      env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: deploymentRegion() },
      runtimeId: required("routerRuntimeId"), runtimeVersion: required("routerRuntimeVersion"),
      sourceRevision: required("routerSourceRevision"), functionName: required("routerFunctionName"),
      routingRoleName: required("routerRoutingRoleName"), pipelineCanaryRoleArn: required("routerPipelineCanaryRoleArn"),
      healthAlarmName: required("routerHealthAlarmName"),
      baselineLambdaVersion: app.node.tryGetContext("agenticai/routerBaselineLambdaVersion"),
      baselineRuntimeVersion: app.node.tryGetContext("agenticai/routerBaselineRuntimeVersion"),
      runtimeContainerDigestUri: required("routerRuntimeContainerDigestUri"),
      retainedManagedEndpointVersions: stringArrayContext("agenticai/routerRetainedManagedEndpointVersions"),
      retainedInvokeRuntimeVersions: stringArrayContext("agenticai/routerRetainedInvokeRuntimeVersions"),
    });
    break;
  }
  case "gap-closure": {
    const region = deploymentRegion();
    const account = process.env.CDK_DEFAULT_ACCOUNT;
    const tenantId = app.node.tryGetContext("agenticai/tenantId") ?? "demo";
    const agentId = app.node.tryGetContext("agenticai/agentId") ?? "primary";
    const envName = app.node.tryGetContext("agenticai/envName") ?? "nonprod";
    const blueprintId =
      app.node.tryGetContext("agenticai/blueprintId") ?? "multi-agent";
    const providerName =
      app.node.tryGetContext("agenticai/providerName") ?? "AWS Solutions";
    const contactEmail =
      app.node.tryGetContext("agenticai/contactEmail") ??
      "compliance@example.com";
    const humanOversightContact =
      app.node.tryGetContext("agenticai/humanOversightContact") ??
      "oversight@example.com";
    const approverRoleArn = app.node.tryGetContext("agenticai/approverRoleArn");
    const chargebackEmail =
      app.node.tryGetContext("agenticai/chargebackEmail") ??
      "finops@example.com";
    const mcpGatewayUrl =
      app.node.tryGetContext("agenticai/mcpGatewayUrl") ??
      "https://gateway.example.com/a2a";
    const cognitoUserPoolId =
      app.node.tryGetContext("agenticai/cognitoUserPoolId") ??
      "us-east-1_AAAAAAAAA";
    const cognitoUserPoolClientId =
      app.node.tryGetContext("agenticai/cognitoUserPoolClientId") ??
      "placeholderClientId";
    const workloadIdentityName =
      app.node.tryGetContext("agenticai/workloadIdentityName") ??
      `${tenantId}-${agentId}-wi`;
    const gatewayTargetId =
      app.node.tryGetContext("agenticai/gatewayTargetId") ?? "placeholdr1";
    const inferenceProfileArn =
      app.node.tryGetContext("agenticai/inferenceProfileArn") ??
      `arn:aws:bedrock:${region}:${account ?? "111111111111"}:application-inference-profile/${tenantId}-${agentId}`;
    if (
      typeof approverRoleArn !== "string" ||
      !approverRoleArn.startsWith("arn:aws:iam::")
    ) {
      throw new Error(
        "gap-closure stage requires context 'agenticai/approverRoleArn' to be a valid IAM role ARN.",
      );
    }
    new GapClosureStack(app, "AgenticAI-GapClosureStack", {
      env: { account, region },
      envName,
      tenantId,
      agentId,
      blueprintId,
      providerName,
      contactEmail,
      humanOversightContact,
      approverRoleArn,
      chargebackEmail,
      mcpGatewayUrl,
      cognitoUserPoolId,
      cognitoUserPoolClientId,
      workloadIdentityName,
      gatewayTargetId,
      inferenceProfileArn,
    });
    break;
  }
  case "agent-factory-portal-agent-registry":
  case "agent-factory-portal-discovery-registry":
  case "agent-factory-portal-edge":
  case "agent-factory-portal":
  case "agent-factory-portal-fleet-reader":
  case "agent-factory-portal-containment":
  case "agent-factory-portal-external-reader":
  case "agent-factory-portal-cost-reader":
  case "agent-factory-portal-billing-reader": {
    // Agent Factory Portal (opt-in): edge web ACL, portal, the read-only
    // fleet reader role of a Workstream cell, and the roles an account deploys
    // to grant the portal more (containment, an external reader, billed cost).
    // See docs/AGENT_FACTORY_PORTAL.md.
    addAgentFactoryPortalStage(app, stage, deploymentRegion());
    break;
  }
  case undefined:
    throw new Error(
      "Missing required CDK context 'stage'. Pass --context stage=<management|omni-domain|omni-hub-keys|omni-hub|platform|workload|sandbox|d03-platform|d03-workload|d03-workstream-gateway|pipeline|workload-inference|runtime-router|gap-closure|agent-factory-portal-agent-registry|agent-factory-portal-discovery-registry|agent-factory-portal-edge|agent-factory-portal|agent-factory-portal-fleet-reader|agent-factory-portal-containment|agent-factory-portal-external-reader|agent-factory-portal-cost-reader|agent-factory-portal-billing-reader>.",
    );
  default:
    throw new Error(
      `Unknown stage '${stage}'. Valid stages: management | omni-domain | omni-hub-keys | omni-hub | platform | workload | sandbox | d03-platform | d03-workload | d03-workstream-gateway | pipeline | workload-inference | runtime-router | gap-closure | agent-factory-portal-agent-registry | agent-factory-portal-discovery-registry | agent-factory-portal-edge | agent-factory-portal | agent-factory-portal-fleet-reader | agent-factory-portal-containment | agent-factory-portal-external-reader | agent-factory-portal-cost-reader | agent-factory-portal-billing-reader.`,
    );
}

Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
if (regulated) {
  Aspects.of(app).add(new NIST80053R5Checks({ verbose: true }));
}

app.synth();
