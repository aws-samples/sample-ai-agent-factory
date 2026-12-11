/*
 * Phase 23 conformance — opt-in pipeline-owned AgentCore Runtime + Memory.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { App, DefaultStackSynthesizer, PermissionsBoundary as StagePermissionsBoundary } from "aws-cdk-lib";
import { Template } from "aws-cdk-lib/assertions";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { resolve } from "node:path";

import type { GaRegistryConsumerContext } from "@agenticai/agent-registry";
import type { GatewayModelServiceTier } from "@agenticai/platform-baselines";
import { D03WorkstreamRegistryRolesStack } from "../../apps/workload-account/lib/d03-workstream-registry-roles-stack";
import { D03WorkstreamRuntimeMemoryStack } from "../../apps/workload-account/lib/d03-workstream-runtime-memory-stack";
import {
  WorkloadDeploymentStage,
  WorkloadPipelineStack,
  WorkstreamRegistryRolesStage,
} from "../../pipelines/workload-pipeline-stack";

const PLATFORM_ACCOUNT = "111111111111";
const NONPROD_ACCOUNT = "444444444444";
const PROD_ACCOUNT = "555555555555";
const REGION = "us-west-2";
const REQUIRED_TAGS = {
  "application-id": "demo",
  "agent-id": "primary",
  "tenant-id": "demo",
  "cost-centre": "engineering",
  environment: "nonprod",
};

function gaContext(environment: "nonprod" | "prod", region = REGION): GaRegistryConsumerContext {
  const registryId =
    environment === "nonprod" ? "ABCDEFGHIJKLMNOP" : "QRSTUVWXYZABCDEF";
  const registryArn = `arn:aws:agent-registry:${region}:${PLATFORM_ACCOUNT}:registry/${registryId}`;
  return {
    schemaVersion: "agenticai.ga-registry-consumer-context/1.0",
    environment,
    region,
    platformAccountId: PLATFORM_ACCOUNT,
    sourceRevision: "a".repeat(40),
    registryId,
    registryArn,
    readerRoleArn: `arn:aws:iam::${PLATFORM_ACCOUNT}:role/AgenticAI-RegistryReader-${environment}`,
    readerExternalId: `agenticai-registry-v1-${environment}-${PLATFORM_ACCOUNT}`,
    records: [
      {
        recordId: "ABCDEFGHIJKL",
        recordArn: `${registryArn}/record/ABCDEFGHIJKL`,
        descriptorSha256: "1".repeat(64),
        document: {
          schemaVersion: "agenticai.tool-governance/1.0",
          catalogueVersion: "2",
          toolId: "tool-echo",
          description: "Echo tool",
          desiredApprovalStatus: "approved",
          target: {
            type: "lambda",
            arn: `arn:aws:lambda:${region}:${PLATFORM_ACCOUNT}:function:agenticai-platform-${environment}-tool-echo:PROD`,
          },
          mcp: {
            toolName: "tool-echo",
            description: "Echo tool",
            inputSchema: { type: "object" },
          },
          authorization: {
            defaultDecision: "DENY",
            cedarPolicy:
              'permit(principal, action, resource == Tool::"tool-echo");',
            allowedSubjects: [],
            allowedGroups: [],
            combination: "AUTHENTICATED",
          },
          ownership: { ownerTeam: "platform-ai", costCentre: "platform" },
        },
      },
    ],
  };
}

// Synthetic numeric versions are used only by offline synthesis tests; they are not native bindings.
function brokerContext(region = REGION): Record<string, unknown> {
  return {
    "agenticai/bootstrapQualifier": "isolated1",
    "agenticai/workloadRoleBoundaryName": "Isolated-RoleBoundary",
    "agenticai/identityProvisionerBrokerByAllocation": Object.fromEntries(
      [[NONPROD_ACCOUNT, "nonprod"], [PROD_ACCOUNT, "prod"]].map(([account, stage]) => [
        `${account}:${region}:${stage}:demo:primary`, {
          versionArn: `arn:aws:lambda:${region}:${account}:function:AgenticAI-D03-${stage}-demo-primary-idbroker:17`,
          configSha256: "a".repeat(64),
        },
      ]),
    ),
  };
}

function tagsToRecord(
  tags: Array<{ Key: string; Value: string }> | Record<string, string>,
): Record<string, string> {
  return Array.isArray(tags)
    ? Object.fromEntries(tags.map(({ Key, Value }) => [Key, Value]))
    : tags;
}

function singleResource(template: Template, type: string): Record<string, any> {
  const resources = template.findResources(type);
  expect(Object.keys(resources)).toHaveLength(1);
  return Object.values(resources)[0] as Record<string, any>;
}

function runtimeMemoryTemplate(
  envName: "nonprod" | "prod" = "nonprod",
  agentImageVariant?: "compatibility" | "generated-agent",
  region: string = REGION,
  withEvaluationRole = false,
  serviceTier?: GatewayModelServiceTier,
): Template {
  const app = new App({ context: agentImageVariant === "generated-agent" ? brokerContext(region) : {} });
  const account = envName === "nonprod" ? NONPROD_ACCOUNT : PROD_ACCOUNT;
  return Template.fromStack(
    new D03WorkstreamRuntimeMemoryStack(app, `RuntimeMemory-${envName}`, {
      env: { account, region },
      envName,
      applicationId: "demo",
      agentId: "primary",
      tenantId: "demo",
      costCentre: "engineering",
      runtimeExecutionRoleArnOverride: `arn:aws:iam::${account}:role/AgenticAI-D03-${envName}-demo-primary-runtime`,
      agentImageVariant,
      identityProvisionerPermissionsBoundaryName: agentImageVariant === "generated-agent" ? "Isolated-IdentityProvisionerBoundary" : undefined,
      evaluationInvokerPrincipalArn: withEvaluationRole
        ? `arn:aws:iam::${PLATFORM_ACCOUNT}:role/AgenticAI-WLP-demo-primary-Evaluation`
        : undefined,
      generatedAgentRuntimeConfig:
        agentImageVariant === "generated-agent"
          ? {
              mcpGatewayUrl: `https://gw-${envName}.gateway.bedrock-agentcore.${region}.amazonaws.com/mcp`,
              inferenceGatewayUrl: `https://inf-${envName}.gateway.bedrock-agentcore.${region}.amazonaws.com/mcp`,
              modelId: `agenticai-inference-${envName}-bedrock/openai.gpt-oss-120b`,
              serviceTier,
              guardrailId: `arn:aws:bedrock:${region}:${PLATFORM_ACCOUNT}:guardrail/example`,
              subscribedTools: [
                "target-tool-echo___echo",
                "target-tool-ping___ping",
              ],
              inferenceScope: `agenticai-inference-${envName}-api/invoke`,
              m2mSecretArn: `arn:aws:secretsmanager:${region}:${PLATFORM_ACCOUNT}:secret:agenticai/inference-m2m/agenticai-inference-${envName}-abc`,
            }
          : undefined,
    }),
  );
}

function roleTemplate(enabled: boolean): Template {
  const app = new App();
  return Template.fromStack(
    new D03WorkstreamRegistryRolesStack(app, `Roles-${enabled}`, {
      env: { account: NONPROD_ACCOUNT, region: REGION },
      envName: "nonprod",
      tenantId: "demo",
      agentId: "primary",
      applicationId: "demo",
      costCentre: "engineering",
      registryContext: gaContext("nonprod"),
      enablePipelineRuntimeMemory: enabled,
    }),
  );
}

function roleTemplateWithGrants(): Template {
  const app = new App();
  return Template.fromStack(
    new D03WorkstreamRegistryRolesStack(app, "Roles-grants", {
      env: { account: NONPROD_ACCOUNT, region: REGION },
      envName: "nonprod",
      tenantId: "demo",
      agentId: "primary",
      applicationId: "demo",
      costCentre: "engineering",
      registryContext: gaContext("nonprod"),
      enablePipelineRuntimeMemory: true,
      generatedAgentGrants: {
        m2mSecretArn: `arn:aws:secretsmanager:${REGION}:${PLATFORM_ACCOUNT}:secret:agenticai/inference-m2m/agenticai-inference-nonprod-abc`,
        // Same underscore form the Workload pipeline computes and RuntimeMemory
        // mints from; the grant family must match the minted "<prefix>_<hex>".
        credentialProviderName: "AgenticAI_D03_nonprod_demo_primary_inference",
        workloadIdentityName: "AgenticAI_D03_nonprod_demo_primary",
      },
    }),
  );
}

function pipeline(
  enabled: boolean,
  generated = false,
  serviceTier?: GatewayModelServiceTier,
  region = REGION,
): {
  readonly stack: WorkloadPipelineStack;
  readonly template: Template;
} {
  const app = new App({ context: generated ? brokerContext(region) : {} });
  const stack = new WorkloadPipelineStack(app, `Pipeline-${enabled}`, {
    env: { account: PLATFORM_ACCOUNT, region },
    githubRepo: "aws-samples/sample-ai-agent-factory",
    githubConnectionArn: `arn:aws:codestar-connections:${region}:${PLATFORM_ACCOUNT}:connection/example`,
    tenantId: "demo",
    agentId: "primary",
    applicationId: "demo",
    costCentre: "engineering",
    workloadNonprodEnv: { account: NONPROD_ACCOUNT, region },
    workloadProdEnv: { account: PROD_ACCOUNT, region },
    workloadNonprodAvailabilityZones: [`${region}a`, `${region}b`],
    workloadProdAvailabilityZones: [`${region}a`, `${region}b`],
    gaRegistry: {
      nonprod: gaContext("nonprod", region),
      prod: gaContext("prod", region),
      gatewayRegion: region,
    },
    enablePipelineRuntimeMemory: enabled,
    identityProvisionerPermissionsBoundaryName: generated ? "Isolated-IdentityProvisionerBoundary" : undefined,
    agentImageVariant: generated ? "generated-agent" : undefined,
    generatedAgentInference: generated
      ? {
          nonprod: {
            inferenceGatewayUrl: `https://inf-nonprod.gateway.bedrock-agentcore.${region}.amazonaws.com/mcp`,
            inferenceScope: "agenticai-inference-nonprod-api/invoke",
            modelId: "agenticai-inference-nonprod-bedrock/openai.gpt-oss-120b",
            serviceTier,
            guardrailId: `arn:aws:bedrock:${region}:${PLATFORM_ACCOUNT}:guardrail/nonprod`,
            m2mSecretArn: `arn:aws:secretsmanager:${region}:${PLATFORM_ACCOUNT}:secret:agenticai/inference-m2m/nonprod`,
          },
          prod: {
            inferenceGatewayUrl: `https://inf-prod.gateway.bedrock-agentcore.${region}.amazonaws.com/mcp`,
            inferenceScope: "agenticai-inference-prod-api/invoke",
            modelId: "agenticai-inference-prod-bedrock/openai.gpt-oss-120b",
            guardrailId: `arn:aws:bedrock:${region}:${PLATFORM_ACCOUNT}:guardrail/prod`,
            m2mSecretArn: `arn:aws:secretsmanager:${region}:${PLATFORM_ACCOUNT}:secret:agenticai/inference-m2m/prod`,
          },
        }
      : undefined,
  });
  return { stack, template: Template.fromStack(stack) };
}

describe("Phase 23 — native Runtime and Memory resources", () => {
  it("emits digest-resolved native resources with only the inert Memory environment", () => {
    const template = runtimeMemoryTemplate();
    const memory = singleResource(template, "AWS::BedrockAgentCore::Memory");
    const runtime = singleResource(template, "AWS::BedrockAgentCore::Runtime");

    expect(memory.Properties).toMatchObject({
      Name: "AgenticAI_D03_nonprod_demo_primary_memory",
      EventExpiryDuration: 30,
      Tags: REQUIRED_TAGS,
    });
    expect(memory.Properties.EncryptionKeyArn).toEqual({
      "Fn::GetAtt": [expect.any(String), "Arn"],
    });
    expect(memory.DeletionPolicy).toBe("Delete");
    expect(memory.UpdateReplacePolicy).toBe("Delete");

    expect(runtime.Properties).toMatchObject({
      AgentRuntimeName: "AgenticAI_D03_nonprod_demo_primary_runtime",
      NetworkConfiguration: { NetworkMode: "PUBLIC" },
      RoleArn: `arn:aws:iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-demo-primary-runtime`,
      EnvironmentVariables: {
        AGENTCORE_MEMORY_ID: {
          "Fn::GetAtt": [expect.any(String), "MemoryId"],
        },
      },
      Tags: REQUIRED_TAGS,
    });
    expect(runtime.DeletionPolicy).toBe("Delete");
    expect(JSON.stringify(runtime.DependsOn)).toContain("Memory");

    const uri = JSON.stringify(
      runtime.Properties.AgentRuntimeArtifact.ContainerConfiguration
        .ContainerUri,
    );
    expect(uri).toContain("@");
    // The digest now arrives from the fail-closed scan gate, not from a bare
    // DescribeImages response field.
    expect(uri).toContain('"ImageDigest"');
    expect(uri).not.toContain("imageDetails.0.imageDigest");
    expect(uri).not.toContain('"imageTag"');
    template.resourceCountIs("AWS::BedrockAgentCore::RuntimeEndpoint", 0);

    const rendered = JSON.stringify(template.toJSON());
    expect(rendered).not.toContain("LLM_GATEWAY");
    expect(rendered).not.toContain("TOOL_GATEWAY");
    expect(rendered).not.toContain("ClientSecret");
  });

  it("agentImageVariant selects a distinct image asset and defaults to compatibility", () => {
    // The two variants build from different source directories, so their
    // DockerImageAsset hashes differ, which changes the Runtime ContainerUri /
    // asset references in the rendered template. The default and the explicit
    // 'compatibility' variant must render identically (back-compat, 442de00).
    const norm = (t: Template): string =>
      JSON.stringify(t.toJSON()).replace(/RuntimeMemory-nonprod/g, "S");

    const compat = norm(runtimeMemoryTemplate("nonprod", "compatibility"));
    const generated = norm(runtimeMemoryTemplate("nonprod", "generated-agent"));
    const defaulted = norm(runtimeMemoryTemplate("nonprod"));

    // Distinct image content => distinct rendered template.
    expect(generated).not.toEqual(compat);
    // Default must equal the compatibility variant.
    expect(defaulted).toEqual(compat);
  });

  it("compatibility variant sets only AGENTCORE_MEMORY_ID on the Runtime", () => {
    const template = runtimeMemoryTemplate("nonprod", "compatibility");
    const runtime = singleResource(template, "AWS::BedrockAgentCore::Runtime");
    const env = runtime.Properties.EnvironmentVariables as Record<
      string,
      unknown
    >;
    expect(Object.keys(env)).toEqual(["AGENTCORE_MEMORY_ID"]);
  });

  it("generated-agent variant wires the full LiteLLM/MCP/tenant env contract", () => {
    const template = runtimeMemoryTemplate("nonprod", "generated-agent");
    const runtime = singleResource(template, "AWS::BedrockAgentCore::Runtime");
    const env = runtime.Properties.EnvironmentVariables as Record<
      string,
      unknown
    >;
    // Every var the container entrypoint reads must be present.
    for (const key of [
      "AGENTCORE_MEMORY_ID",
      "AGENTCORE_TENANT_ID",
      "AGENTCORE_AGENT_ID",
      "AGENTCORE_ENV_NAME",
      "AGENTCORE_REGION",
      "AGENTCORE_GUARDRAIL_ID",
      "AGENTCORE_MODEL_ID",
      "AGENTCORE_INFERENCE_SERVICE_TIER",
      "AGENTCORE_GATEWAY_URL",
      "AGENTCORE_INFERENCE_GATEWAY_URL",
      "AGENTCORE_SUBSCRIBED_TOOLS",
      "AGENTCORE_WORKLOAD_IDENTITY_NAME",
    ]) {
      expect(env).toHaveProperty(key);
    }
    expect(env.AGENTCORE_TENANT_ID).toBe("demo");
    expect(env.AGENTCORE_AGENT_ID).toBe("primary");
    expect(env.AGENTCORE_ENV_NAME).toBe("nonprod");
    expect(env.AGENTCORE_REGION).toBe(REGION);
    expect(env.AGENTCORE_INFERENCE_SERVICE_TIER).toBe("standard");
    // MCP (tools) and inference URLs are distinct Gateways, not the same value.
    expect(env.AGENTCORE_GATEWAY_URL).not.toEqual(
      env.AGENTCORE_INFERENCE_GATEWAY_URL,
    );
    expect(String(env.AGENTCORE_GATEWAY_URL)).toMatch(/\/mcp$/);
    expect(env.AGENTCORE_SUBSCRIBED_TOOLS).toBe(
      "target-tool-echo___echo,target-tool-ping___ping",
    );
    // The identity name is minted per Create by the custom resource and read
    // back through its attribute -- never a synth-time constant (a fixed name
    // proved unsafe live: TagResource 500s and deleted names tombstone).
    expect(env.AGENTCORE_WORKLOAD_IDENTITY_NAME).toEqual({
      "Fn::GetAtt": ["InferenceCredProvider", "WorkloadName"],
    });
    const rendered = JSON.stringify(template.toJSON());
    expect(rendered).toContain("InvokeExactImmutableBroker");
    expect(rendered).toContain("brokerOwnsCreatorReceipts");
  });

  it("changes only the requested tier in the generated Runtime template", () => {
    const standard = runtimeMemoryTemplate(
      "nonprod", "generated-agent", "eu-west-1",
    ).toJSON();
    const priority = runtimeMemoryTemplate(
      "nonprod", "generated-agent", "eu-west-1", false, "priority",
    ).toJSON();
    const runtime = Object.values(standard.Resources).find(
      (resource: any) => resource.Type === "AWS::BedrockAgentCore::Runtime",
    ) as any;
    runtime.Properties.EnvironmentVariables.AGENTCORE_INFERENCE_SERVICE_TIER = "priority";
    expect(priority).toEqual(standard);
  });

  it.each(["economy", "PRIORITY", "", null])("rejects an invalid Runtime tier %s", (tier) => {
    expect(() => runtimeMemoryTemplate(
      "nonprod", "generated-agent", "eu-west-1", false,
      tier as GatewayModelServiceTier,
    )).toThrow(/serviceTier must be standard or priority/);
  });

  it("generated-agent Region follows the deploy Region, not the reference one", () => {
    // The agent has no Region default (it fails closed), so the stack must
    // hand it the Region it deploys into. A fixed value would sign tool calls
    // and reach Memory/Identity in the wrong Region outside us-west-2.
    const template = runtimeMemoryTemplate(
      "nonprod",
      "generated-agent",
      "eu-west-1",
    );
    const runtime = singleResource(template, "AWS::BedrockAgentCore::Runtime");
    const env = runtime.Properties.EnvironmentVariables as Record<
      string,
      unknown
    >;
    expect(env.AGENTCORE_REGION).toBe("eu-west-1");
    // The compatibility handler reads no Region and keeps its single var.
    const compat = singleResource(
      runtimeMemoryTemplate("nonprod", "compatibility", "eu-west-1"),
      "AWS::BedrockAgentCore::Runtime",
    );
    expect(
      Object.keys(
        compat.Properties.EnvironmentVariables as Record<string, unknown>,
      ),
    ).toEqual(["AGENTCORE_MEMORY_ID"]);
  });

  it("creates an exact-principal evaluation role scoped to this Runtime", () => {
    const template = runtimeMemoryTemplate(
      "nonprod",
      "generated-agent",
      REGION,
      true,
    );
    const role = Object.values(template.findResources("AWS::IAM::Role")).find(
      (resource: any) =>
        resource.Properties.RoleName ===
        "AgenticAI-D03-nonprod-demo-primary-evaluation",
    ) as any;
    expect(role).toBeDefined();
    expect(role.Properties.AssumeRolePolicyDocument.Statement).toContainEqual(
      expect.objectContaining({
        Principal: {
          AWS: `arn:aws:iam::${PLATFORM_ACCOUNT}:role/AgenticAI-WLP-demo-primary-Evaluation`,
        },
        Action: "sts:AssumeRole",
      }),
    );
    const statements = role.Properties.Policies.flatMap(
      (policy: any) => policy.PolicyDocument.Statement,
    );
    const invokeStatement = statements.find(
      (statement: any) =>
        statement.Action === "bedrock-agentcore:InvokeAgentRuntime",
    );
    expect(invokeStatement.Resource).toHaveLength(2);
    const invokeResources = JSON.stringify(invokeStatement.Resource);
    expect(invokeResources).toContain("AgentRuntimeArn");
    expect(invokeResources).toContain("/runtime-endpoint/DEFAULT");
    expect(invokeResources).not.toContain("*");
  });

  it("delegates identity lifecycle only to the exact immutable broker version", () => {
    const template = runtimeMemoryTemplate("nonprod", "generated-agent");
    const role = Object.values(template.findResources("AWS::IAM::Role")).find((r: any) =>
      r.Properties.RoleName === "AgenticAI-D03-nonprod-demo-primary-idprov") as any;
    const statements = role.Properties.Policies.flatMap((p: any) => p.PolicyDocument.Statement);
    expect(statements).toHaveLength(1);
    expect(statements[0].Action).toBe("lambda:InvokeFunction");
    expect(statements[0].Resource).toBe(`arn:aws:lambda:${REGION}:${NONPROD_ACCOUNT}:function:AgenticAI-D03-nonprod-demo-primary-idbroker:17`);
    expect(JSON.stringify(statements[0].Condition)).toContain("lambda:SourceFunctionArn");
    const custom = template.toJSON().Resources.InferenceCredProvider.Properties;
    expect(Object.keys(custom).sort()).toEqual(["ServiceToken", "Region", "BrokerVersionArn", "BrokerConfigSha256"].sort());
    expect(custom.BrokerConfigSha256).toBe("a".repeat(64));
    const rendered = JSON.stringify(template.toJSON());
    for (const forbidden of ["create_workload_identity", "tag_resource", "get_secret_value", "clientSecret", "oauth2ProviderConfigInput"])
      expect(rendered).not.toContain(forbidden);
    expect(rendered).toContain("ExecutedVersion");
    expect(rendered).toContain("brokerOwnsCreatorReceipts");
  });

  it("generated-agent variant fails closed when its runtime config is absent", () => {
    const app = new App();
    expect(
      () =>
        new D03WorkstreamRuntimeMemoryStack(app, "RuntimeMemory-missing-cfg", {
          env: { account: NONPROD_ACCOUNT, region: REGION },
          envName: "nonprod",
          applicationId: "demo",
          agentId: "primary",
          tenantId: "demo",
          costCentre: "engineering",
          runtimeExecutionRoleArnOverride: `arn:aws:iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-demo-primary-runtime`,
          agentImageVariant: "generated-agent",
          // generatedAgentRuntimeConfig deliberately omitted
        }),
    ).toThrow(/generatedAgentRuntimeConfig is required/);
  });

  it("generated-agent variant fails closed on empty subscribedTools", () => {
    const app = new App({ context: brokerContext() });
    expect(
      () =>
        new D03WorkstreamRuntimeMemoryStack(app, "RuntimeMemory-empty-tools", {
          env: { account: NONPROD_ACCOUNT, region: REGION },
          envName: "nonprod",
          applicationId: "demo",
          agentId: "primary",
          tenantId: "demo",
          costCentre: "engineering",
          runtimeExecutionRoleArnOverride: `arn:aws:iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-demo-primary-runtime`,
          agentImageVariant: "generated-agent",
          identityProvisionerPermissionsBoundaryName: "Isolated-IdentityProvisionerBoundary",
          generatedAgentRuntimeConfig: {
            mcpGatewayUrl: `https://gw.gateway.bedrock-agentcore.${REGION}.amazonaws.com/mcp`,
            inferenceGatewayUrl: `https://inf.gateway.bedrock-agentcore.${REGION}.amazonaws.com/mcp`,
            modelId: "agenticai-inference-nonprod-bedrock/openai.gpt-oss-120b",
            guardrailId: `arn:aws:bedrock:${REGION}:${PLATFORM_ACCOUNT}:guardrail/example`,
            subscribedTools: [],
            inferenceScope: "agenticai-inference-nonprod-api/invoke",
            m2mSecretArn: `arn:aws:secretsmanager:${REGION}:${PLATFORM_ACCOUNT}:secret:agenticai/inference-m2m/x`,
          },
        }),
    ).toThrow(/subscribedTools must list at least one/);
  });

  it("uses a rotating five-tagged key with live-observed grant-operation constraints", () => {
    const template = runtimeMemoryTemplate();
    const key = singleResource(template, "AWS::KMS::Key");
    expect(key.Properties).toMatchObject({
      EnableKeyRotation: true,
      PendingWindowInDays: 7,
    });
    expect(tagsToRecord(key.Properties.Tags)).toEqual(REQUIRED_TAGS);
    expect(key.DeletionPolicy).toBe("Delete");

    const statements = key.Properties.KeyPolicy.Statement as any[];
    const crypto = statements.find(
      (statement) => statement.Sid === "AllowAgentCoreMemoryCrypto",
    );
    expect(crypto).toMatchObject({
      Principal: { Service: "bedrock-agentcore.amazonaws.com" },
      Condition: {
        StringEquals: { "aws:SourceAccount": NONPROD_ACCOUNT },
        ArnLike: {
          "aws:SourceArn": expect.stringContaining(
            "memory/AgenticAI_D03_nonprod_demo_primary_memory-*",
          ),
        },
      },
    });
    const grant = statements.find(
      (statement) => statement.Sid === "AllowAgentCoreMemoryCreateGrant",
    );
    expect(grant.Condition.Bool).toEqual({
      "kms:GrantIsForAWSResource": "true",
    });
    expect(
      grant.Condition["ForAllValues:StringEquals"]["kms:GrantOperations"],
    ).toEqual([
      "CreateGrant",
      "Decrypt",
      "DescribeKey",
      "GenerateDataKey",
      "GenerateDataKeyWithoutPlaintext",
      "ReEncryptFrom",
      "ReEncryptTo",
    ]);
    // Live-proven (fourth generated-agent invoke): the Memory data plane does
    // KMS AS THE CALLER, so the key must trust exactly the prior-stage Runtime
    // role, only via the AgentCore service, with the documented action set.
    const caller = statements.find(
      (statement) => statement.Sid === "AllowRuntimeRoleMemoryDataPlaneCrypto",
    );
    expect(caller).toMatchObject({
      Effect: "Allow",
      Principal: {
        AWS: `arn:aws:iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-demo-primary-runtime`,
      },
      Action: [
        "kms:Decrypt",
        "kms:DescribeKey",
        "kms:GenerateDataKey",
        "kms:GenerateDataKeyWithoutPlaintext",
        "kms:ReEncryptFrom",
        "kms:ReEncryptTo",
      ],
      Condition: {
        StringEquals: {
          "kms:ViaService": `bedrock-agentcore.${REGION}.amazonaws.com`,
        },
      },
    });
    expect(JSON.stringify(caller.Action)).not.toContain("kms:CreateGrant");
    expect(JSON.stringify(caller.Action)).not.toContain("kms:*");
  });

  it("always deletes Runtime and Memory while retaining only the production key", () => {
    const template = runtimeMemoryTemplate("prod");
    const memory = singleResource(template, "AWS::BedrockAgentCore::Memory");
    const runtime = singleResource(template, "AWS::BedrockAgentCore::Runtime");
    const key = singleResource(template, "AWS::KMS::Key");
    expect(memory.DeletionPolicy).toBe("Delete");
    expect(memory.UpdateReplacePolicy).toBe("Retain");
    expect(runtime.DeletionPolicy).toBe("Delete");
    expect(key.DeletionPolicy).toBe("Retain");
    expect(key.Properties.PendingWindowInDays).toBe(30);
  });

  it("rejects a Runtime role outside the exact prior-stage contract", () => {
    const app = new App();
    expect(
      () =>
        new D03WorkstreamRuntimeMemoryStack(app, "WrongRole", {
          env: { account: NONPROD_ACCOUNT, region: REGION },
          envName: "nonprod",
          applicationId: "demo",
          agentId: "primary",
          tenantId: "demo",
          costCentre: "engineering",
          runtimeExecutionRoleArnOverride: `arn:aws:iam::${NONPROD_ACCOUNT}:role/OtherRole`,
        }),
    ).toThrow(/must match the exact prior-stage role ARN/);
  });

  it("rejects invalid Memory retention", () => {
    const app = new App();
    expect(
      () =>
        new D03WorkstreamRuntimeMemoryStack(app, "Invalid", {
          env: { account: NONPROD_ACCOUNT, region: REGION },
          envName: "nonprod",
          applicationId: "demo",
          agentId: "primary",
          tenantId: "demo",
          costCentre: "engineering",
          eventExpiryDays: 2,
        }),
    ).toThrow(/integer from 3 through 365/);
  });
});

describe("Phase 23 — fail-closed image scan preflight gate", () => {
  const GATE_TYPE = "Custom::AgenticAIAgentImageScanGate";
  const BOOTSTRAP_REPO = `cdk-hnb659fds-container-assets-${NONPROD_ACCOUNT}-${REGION}`;

  function gateHandlerSource(template: Template): string {
    const functions = Object.values(
      template.findResources("AWS::Lambda::Function"),
    ) as any[];
    const sources = functions
      .filter((fn) =>
        ["index.on_event", "index.is_complete"].includes(fn.Properties.Handler),
      )
      .map((fn) => fn.Properties.Code.ZipFile as string);
    // Both waiter halves are the SAME module; a divergence is itself a defect.
    expect(sources).toHaveLength(2);
    expect(sources[0]).toBe(sources[1]);
    return sources[0];
  }

  let executableGate: { source: string; environment: Record<string, string> };
  function runGate(scenario: Record<string, unknown>) {
    if (!executableGate) {
      const template = runtimeMemoryTemplate();
      const onEvent = Object.values(template.findResources("AWS::Lambda::Function"))
        .find((fn: any) => fn.Properties.Handler === "index.on_event") as any;
      executableGate = {
        source: gateHandlerSource(template),
        environment: onEvent.Properties.Environment.Variables,
      };
    }
    const result = spawnSync("python3", ["-c", `
import json, os, sys, types
from datetime import datetime, timedelta, timezone
payload = json.load(sys.stdin)
scenario = payload["scenario"]
calls, clients = [], []
registry, repository = "444444444444", "bootstrap-assets"
tag, digest = "a" * 64, "sha256:" + "b" * 64
class ClientError(Exception):
    def __init__(self, code):
        self.response = {"Error": {"Code": code}}
        super().__init__(code)
def response(status):
    value = {"registryId": registry, "repositoryName": repository,
             "imageId": {"imageDigest": digest}}
    if status is not None:
        value["imageScanStatus"] = {"status": status}
    return value
class Ecr:
    def describe_images(self, **kwargs):
        calls.append({"operation": "describe_images", "arguments": kwargs})
        detail = {"registryId": registry, "repositoryName": repository,
                  "imageTags": [tag], "imageDigest": digest}
        if scenario.get("metadataStatus") is not None:
            detail["imageScanStatus"] = {"status": scenario["metadataStatus"]}
        return {"imageDetails": [detail]}
    def describe_image_scan_findings(self, **kwargs):
        calls.append({"operation": "describe_image_scan_findings", "arguments": kwargs})
        if scenario.get("findingsError"):
            raise ClientError(scenario["findingsError"])
        value = response(scenario.get("findingsStatus"))
        counts = scenario.get("counts", {})
        rows = [{"findingArn": "arn:test:" + str(index) + ":" + severity, "severity": severity}
                for severity, count in counts.items() if type(count) is int and count > 0
                for index in range(count)]
        value["imageScanFindings"] = {
            "findingSeverityCounts": counts, "enhancedFindings": rows,
            "imageScanCompletedAt": datetime.now(timezone.utc) - timedelta(minutes=1)}
        if scenario.get("missingCounts"):
            value["imageScanFindings"].pop("findingSeverityCounts")
        if scenario.get("missingPayload"):
            value.pop("imageScanFindings")
        return value
    def get_paginator(self, name):
        assert name == "describe_image_scan_findings"
        owner = self
        class Paginator:
            def paginate(self, PaginationConfig, **kwargs):
                assert PaginationConfig == {"PageSize": 1000}
                value = owner.describe_image_scan_findings(maxResults=1000, **kwargs)
                if scenario.get("emptyTerminal"):
                    value["nextToken"] = "page-2"
                    yield value
                    calls.append({"operation": "describe_image_scan_findings",
                                  "arguments": dict(kwargs, maxResults=1000, nextToken="page-2")})
                    last = response(scenario.get("findingsStatus"))
                    last["imageScanFindings"] = {
                        "findings": [],
                        "imageScanCompletedAt": value["imageScanFindings"]["imageScanCompletedAt"]}
                    yield last
                else:
                    yield value
        return Paginator()
    def start_image_scan(self, **kwargs):
        calls.append({"operation": "start_image_scan", "arguments": kwargs})
        return response(scenario.get("startStatus", "IN_PROGRESS"))
def client(*args, **kwargs):
    clients.append(args[0])
    return Ecr()
boto3 = types.ModuleType("boto3")
boto3.client = client
config = types.ModuleType("botocore.config")
config.Config = lambda **kwargs: kwargs
errors = types.ModuleType("botocore.exceptions")
errors.ClientError = ClientError
sys.modules.update({"boto3": boto3, "botocore": types.ModuleType("botocore"),
                    "botocore.config": config, "botocore.exceptions": errors})
os.environ.update(payload["environment"])
module = {}
exec(compile(payload["source"], "synthesized_scan_gate.py", "exec"), module)
event = {"RequestType": scenario.get("requestType", "Create"),
         "PhysicalResourceId": "existing-gate",
         "ResourceProperties": {"RegistryId": registry, "RepositoryName": repository,
             "ImageTag": tag, "AssetHash": tag, "GateContractSha256": "c" * 64},
         "Data": {"RegistryId": registry, "RepositoryName": repository, "ImageDigest": digest}}
try:
    output = {"result": module[scenario.get("phase", "on_event")](event, None)}
except Exception as error:
    output = {"error": str(error)}
print(json.dumps(dict(output, calls=calls, clients=clients)))
`], {
      input: JSON.stringify({ ...executableGate, scenario }),
      encoding: "utf8",
      timeout: 10_000,
    });
    expect(result.error).toBeUndefined();
    expect(result.stderr).toBe("");
    expect(result.status).toBe(0);
    return JSON.parse(result.stdout);
  }

  it.each(["ACTIVE", "COMPLETE", "PENDING", "IN_PROGRESS"])(
    "uses existing %s findings when DescribeImages has no scan metadata",
    (findingsStatus) => {
      const observed = runGate({ findingsStatus });
      expect(observed.error).toBeUndefined();
      expect(observed.result.Data.ScanStatus).toBe(findingsStatus);
      expect(observed.calls.map((call: any) => call.operation))
        .toEqual(["describe_images", "describe_image_scan_findings"]);
      expect(observed.calls[1].arguments).toEqual({
        registryId: NONPROD_ACCOUNT,
        repositoryName: "bootstrap-assets",
        imageId: { imageDigest: `sha256:${"b".repeat(64)}` },
        maxResults: 1000,
      });
    },
  );

  it("starts one exact-digest basic scan only after typed ScanNotFound", () => {
    const observed = runGate({ findingsError: "ScanNotFoundException" });
    expect(observed.error).toBeUndefined();
    expect(observed.result.Data.ScanStatus).toBe("IN_PROGRESS");
    expect(observed.calls.map((call: any) => call.operation))
      .toEqual(["describe_images", "describe_image_scan_findings", "start_image_scan"]);
    expect(observed.calls[2].arguments).toEqual({
      registryId: NONPROD_ACCOUNT,
      repositoryName: "bootstrap-assets",
      imageId: { imageDigest: `sha256:${"b".repeat(64)}` },
    });
  });

  it.each(["", "UNRECOGNIZED_STATUS", "FINDINGS_UNAVAILABLE"])(
    "fails closed without starting when digest findings status is %j",
    (findingsStatus) => {
      const observed = runGate({ findingsStatus });
      expect(observed.error).toMatch(/refusing non-converging scan status/);
      expect(observed.calls.map((call: any) => call.operation))
        .toEqual(["describe_images", "describe_image_scan_findings"]);
    },
  );

  it.each(["AccessDeniedException", "ServerException"])(
    "propagates %s from findings without starting a scan",
    (findingsError) => {
      const observed = runGate({ findingsError });
      expect(observed.error).toBe(findingsError);
      expect(observed.calls.map((call: any) => call.operation))
        .toEqual(["describe_images", "describe_image_scan_findings"]);
    },
  );

  it.each([["ACTIVE", "HIGH"], ["COMPLETE", "CRITICAL"]])(
    "still blocks %s scans with one %s finding in is_complete",
    (findingsStatus, severity) => {
      const observed = runGate({ phase: "is_complete", findingsStatus, counts: { [severity]: 1 } });
      expect(observed.error).toMatch(/refusing Runtime creation.*blocking findings/);
      expect(observed.error).toContain(`"${severity}": 1`);
      expect(observed.result).toBeUndefined();
      expect(observed.calls.map((call: any) => call.operation))
        .toEqual(["describe_image_scan_findings"]);
    },
  );

  it("completes an ACTIVE scan with zero blocking findings", () => {
    const observed = runGate({
      phase: "is_complete", findingsStatus: "ACTIVE", counts: { HIGH: 0, CRITICAL: 0, MEDIUM: 2 },
    });
    expect(observed.error).toBeUndefined();
    expect(observed.result.IsComplete).toBe(true);
    expect(observed.result.Data.ScanStatus).toBe("ACTIVE");
    expect(observed.calls.map((call: any) => call.operation))
      .toEqual(["describe_image_scan_findings"]);
  });

  it.each(["missingCounts", "missingPayload"])(
    "refuses usable scans with %s", (missing) => {
      const observed = runGate({ phase: "is_complete", findingsStatus: "ACTIVE", [missing]: true });
      expect(observed.error).toMatch(/missing|invalid/);
      expect(observed.result).toBeUndefined();
    },
  );

  it.each([-1, true, "0"])("refuses malformed HIGH count %j", (count) => {
    const observed = runGate({ phase: "is_complete", findingsStatus: "COMPLETE", counts: { HIGH: count } });
    expect(observed.error).toMatch(/invalid scan severity counts/);
    expect(observed.result).toBeUndefined();
  });

  it("refuses an unknown severity even when its counter is zero", () => {
    const observed = runGate({ phase: "is_complete", findingsStatus: "ACTIVE", counts: { UNDEFINED: 0 } });
    expect(observed.error).toMatch(/invalid scan severity counts/);
  });

  it("accepts sparse zero-blocking counters after complete-list reconciliation", () => {
    const observed = runGate({ phase: "is_complete", findingsStatus: "ACTIVE", counts: { MEDIUM: 2 } });
    expect(observed.error).toBeUndefined();
    expect(observed.result.IsComplete).toBe(true);
  });

  it("accepts only an anchored empty final page after complete sparse counters", () => {
    const observed = runGate({
      phase: "is_complete", findingsStatus: "ACTIVE", counts: { MEDIUM: 2 }, emptyTerminal: true,
    });
    expect(observed.error).toBeUndefined();
    expect(observed.result.IsComplete).toBe(true);
    expect(observed.calls.map((call: any) => call.operation))
      .toEqual(["describe_image_scan_findings", "describe_image_scan_findings"]);
    expect(observed.calls[1].arguments.nextToken).toBe("page-2");
  });

  it.each(["on_event", "is_complete"])("Delete makes no client or API calls in %s", (phase) => {
    const observed = runGate({ phase, requestType: "Delete" });
    expect(observed.error).toBeUndefined();
    expect(observed.clients).toEqual([]);
    expect(observed.calls).toEqual([]);
    expect(observed.result).toEqual(phase === "on_event"
      ? { PhysicalResourceId: "existing-gate" } : { IsComplete: true });
  });

  it("synthesizes valid Python and hashes the full handler policy into the gate", () => {
    const template = runtimeMemoryTemplate();
    const handler = gateHandlerSource(template);
    const parsed = spawnSync(
      "python3",
      ["-c", "import ast,sys; ast.parse(sys.stdin.read())"],
      { input: handler, encoding: "utf8" },
    );
    expect(parsed.stderr).toBe("");
    expect(parsed.status).toBe(0);

    const onEvent = Object.values(
      template.findResources("AWS::Lambda::Function"),
    ).find((fn: any) => fn.Properties.Handler === "index.on_event") as any;
    const expectedContractHash = createHash("sha256")
      .update(handler)
      .update("\0")
      .update(JSON.stringify(onEvent.Properties.Environment.Variables))
      .digest("hex");
    const gate = singleResource(template, GATE_TYPE);
    expect(gate.Properties.GateContractSha256).toBe(expectedContractHash);
  });

  it("applies all five allocation tags to every taggable support resource", () => {
    const template = runtimeMemoryTemplate();
    for (const type of [
      "AWS::IAM::Role",
      "AWS::Lambda::Function",
      "AWS::StepFunctions::StateMachine",
    ]) {
      const resources = Object.values(template.findResources(type)) as any[];
      expect(resources.length).toBeGreaterThan(0);
      for (const resource of resources) {
        expect(tagsToRecord(resource.Properties.Tags)).toEqual(REQUIRED_TAGS);
      }
    }
  });

  it("feeds the Runtime only a digest resolved through the completed gate", () => {
    const template = runtimeMemoryTemplate();
    template.resourceCountIs(GATE_TYPE, 1);
    const gate = singleResource(template, GATE_TYPE);
    const gateLogicalId = Object.keys(template.findResources(GATE_TYPE))[0];
    const runtime = singleResource(template, "AWS::BedrockAgentCore::Runtime");

    // The gate resolves the exact immutable asset tag, not a floating one.
    expect(gate.Properties).toMatchObject({
      RegistryId: NONPROD_ACCOUNT,
      RepositoryName: BOOTSTRAP_REPO,
      ImageTag: expect.stringMatching(/^[0-9a-f]{64}$/),
      AssetHash: expect.stringMatching(/^[0-9a-f]{64}$/),
      GateContractSha256: expect.stringMatching(/^[0-9a-f]{64}$/),
    });
    expect(gate.Properties.ImageTag).toBe(gate.Properties.AssetHash);

    // Only `<repositoryUri>@<digest>` reaches CfnRuntime — never a tag.
    const containerUri =
      runtime.Properties.AgentRuntimeArtifact.ContainerConfiguration
        .ContainerUri;
    expect(containerUri["Fn::Join"][1]).toEqual([
      `${NONPROD_ACCOUNT}.dkr.ecr.${REGION}.`,
      { Ref: "AWS::URLSuffix" },
      `/${BOOTSTRAP_REPO}@`,
      { "Fn::GetAtt": [gateLogicalId, "ImageDigest"] },
    ]);
    const rendered = JSON.stringify(containerUri);
    expect(rendered).not.toContain("imageTag");
    expect(rendered).not.toContain(gate.Properties.ImageTag);

    // Runtime creation is explicitly ordered after the completed gate.
    expect(runtime.DependsOn).toContain(gateLogicalId);
  });

  it("scopes the gate role to exactly three ECR actions on the exact bootstrap repository", () => {
    const template = runtimeMemoryTemplate();
    const role = Object.values(template.findResources("AWS::IAM::Role")).find(
      (candidate: any) =>
        candidate.Properties.RoleName ===
        "AgenticAI-D03-nonprod-demo-primary-imgscan",
    ) as any;
    expect(role).toBeDefined();
    expect(tagsToRecord(role.Properties.Tags)).toEqual(REQUIRED_TAGS);
    expect(role.Properties.AssumeRolePolicyDocument.Statement[0]).toMatchObject(
      { Principal: { Service: "lambda.amazonaws.com" } },
    );
    expect(role.Properties.Policies).toEqual([
      {
        PolicyName: "ReadBootstrapImageScan",
        PolicyDocument: {
          Version: "2012-10-17",
          Statement: [
            {
              Sid: "PreflightAgentImageScan",
              Effect: "Allow",
              // Exact set — DescribeImages resolves the tag, StartImageScan
              // starts the basic scan, DescribeImageScanFindings polls it.
              Action: [
                "ecr:DescribeImageScanFindings",
                "ecr:DescribeImages",
                "ecr:StartImageScan",
              ],
              Resource: {
                "Fn::Join": [
                  "",
                  [
                    "arn:",
                    { Ref: "AWS::Partition" },
                    `:ecr:${REGION}:${NONPROD_ACCOUNT}:repository/${BOOTSTRAP_REPO}`,
                  ],
                ],
              },
            },
          ],
        },
      },
    ]);
  });

  it("never grants or performs destruction of the shared bootstrap assets", () => {
    const template = runtimeMemoryTemplate();
    // The bootstrap repository is imported, never templated — so stack delete
    // cannot take it or its images with it.
    template.resourceCountIs("AWS::ECR::Repository", 0);

    const rendered = JSON.stringify(template.toJSON());
    for (const forbidden of [
      "ecr:BatchDeleteImage",
      "ecr:DeleteRepository",
      "ecr:DeleteRepositoryPolicy",
      "ecr:PutImage",
      "ecr:PutImageScanningConfiguration",
      "ecr:BatchDeleteImageScanFindings",
    ]) {
      expect(rendered).not.toContain(forbidden);
    }

    // Delete is a pure no-op: it returns the inbound physical id and makes no
    // ECR call at all (no client is even constructed on that branch).
    const handler = gateHandlerSource(template);
    expect(handler).toContain(
      'if request_type == "Delete":\n        # Shared bootstrap repository and images are NEVER deleted here.\n        return {"PhysicalResourceId": event.get("PhysicalResourceId")}',
    );
    expect(handler).toContain(
      'if event.get("RequestType") == "Delete":\n        return {"IsComplete": True}',
    );
  });

  it("bounds the waiter to a fixed interval and a hard attempt ceiling", () => {
    const template = runtimeMemoryTemplate();
    const machine = singleResource(
      template,
      "AWS::StepFunctions::StateMachine",
    );
    const definition = JSON.stringify(machine.Properties.DefinitionString);
    // 15 s polls x 120 attempts == the declared 30 min ceiling, then the
    // framework's onTimeout catch reports FAILED to CloudFormation.
    expect(definition).toContain('\\"IntervalSeconds\\":15');
    expect(definition).toContain('\\"MaxAttempts\\":120');
    expect(definition).toContain('\\"BackoffRate\\":1');
    expect(definition).toContain("framework-onTimeout-task");

    // Each invocation is also individually bounded on the SDK side. The
    // onEvent handler can make three sequential ECR calls, while isComplete
    // makes one; both Lambda timeouts enclose those budgets.
    const gateFunctions = Object.values(
      template.findResources("AWS::Lambda::Function"),
    ) as any[];
    const onEvent = gateFunctions.find(
      (fn) => fn.Properties.Handler === "index.on_event",
    ) as any;
    const isComplete = gateFunctions.find(
      (fn) => fn.Properties.Handler === "index.is_complete",
    ) as any;
    expect(onEvent.Properties.Runtime).toBe("python3.13");
    expect(onEvent.Properties.Timeout).toBe(120);
    expect(isComplete.Properties.Timeout).toBe(60);
    expect(onEvent.Properties.Environment.Variables).toMatchObject({
      SDK_TOTAL_MAX_ATTEMPTS: "2",
      SDK_CONNECT_TIMEOUT_SECONDS: "3",
      SDK_READ_TIMEOUT_SECONDS: "10",
    });
    const handler = gateHandlerSource(template);
    expect(handler).toContain('"total_max_attempts": int(');
    expect(handler).not.toContain('"max_attempts": int(');
    expect(handler).toContain('"mode": "standard"');
    // No unbounded loop lives inside the handler; the waiter owns iteration.
    expect(handler).not.toMatch(/\bwhile\b/);
    expect(handler).not.toContain("time.sleep");
  });

  it("pins the exact ECR scan-status and severity vocabulary into both halves", () => {
    const template = runtimeMemoryTemplate();
    const gateFunctions = Object.values(
      template.findResources("AWS::Lambda::Function"),
    ).filter((fn: any) =>
      ["index.on_event", "index.is_complete"].includes(fn.Properties.Handler),
    ) as any[];
    expect(gateFunctions).toHaveLength(2);
    for (const fn of gateFunctions) {
      // Verbatim from the pinned botocore ecr/2015-09-21 `ScanStatus` and
      // `FindingSeverity` shapes.
      expect(fn.Properties.Environment.Variables).toMatchObject({
        USABLE_SCAN_STATUSES: "COMPLETE,ACTIVE",
        PENDING_SCAN_STATUSES: "IN_PROGRESS,PENDING",
        TERMINAL_SCAN_STATUSES:
          "FAILED,UNSUPPORTED_IMAGE,SCAN_ELIGIBILITY_EXPIRED,FINDINGS_UNAVAILABLE,LIMIT_EXCEEDED,IMAGE_ARCHIVED",
        BLOCKING_SCAN_SEVERITIES: "CRITICAL,HIGH",
      });
    }
  });

  it("refuses Runtime creation when CRITICAL or HIGH counts are nonzero", () => {
    const handler = gateHandlerSource(runtimeMemoryTemplate());
    // The count is read from the exact modeled response path.
    expect(handler).toContain(
      'counts = payload.get("findingSeverityCounts")',
    );
    expect(handler).toContain(
      'for severity in sorted(_status_set("BLOCKING_SCAN_SEVERITIES")):',
    );
    expect(handler).toContain("observed = counts.get(severity, 0)");
    expect(handler).toContain("if observed > 0:");
    // ...and any nonzero count raises BEFORE IsComplete can ever be returned.
    expect(handler).toContain(
      "    blocking = blocking_findings(response)\n    if blocking:\n        _deny(",
    );
    expect(handler).toContain('"refusing Runtime creation for digest "');
    const successIndex = handler.indexOf(
      'return {\n        "IsComplete": True',
    );
    expect(successIndex).toBeGreaterThan(handler.indexOf("if blocking:"));
  });

  it("fails closed on terminal, unknown, and non-usable scan statuses", () => {
    const handler = gateHandlerSource(runtimeMemoryTemplate());
    // Anything outside the three declared vocabularies is UNKNOWN, never
    // silently treated as pending or usable.
    expect(handler).toContain('    return "UNKNOWN"');
    expect(handler).toContain(
      '    if state == "TERMINAL":\n        _deny("refusing image with terminal scan status \'" + status + "\'.")',
    );
    expect(handler).toContain(
      '    if state == "UNKNOWN":\n        _deny("refusing image with unknown scan status \'" + status + "\'.")',
    );
    expect(handler).toContain(
      '    if state != "USABLE":\n        _deny("refusing non-usable scan status \'" + status + "\'.")',
    );
    // Only the two converging statuses keep the waiter running.
    expect(handler).toContain(
      '    if state == "PENDING":\n        return {"IsComplete": False}',
    );
  });

  it("starts at most one basic scan and then polls only that digest", () => {
    const handler = gateHandlerSource(runtimeMemoryTemplate());
    // Missing DescribeImages metadata first reads the exact digest findings.
    expect(handler).toContain(
      'status = _scan_status(describe_digest_findings(\n                client, registry_id, repository_name, digest\n            ))',
    );
    // Only a typed missing scan permits one basic scan start.
    expect(handler).toContain(
      'if error.response.get("Error", {}).get("Code", "") != "ScanNotFoundException":\n                raise\n            status = start_basic_scan(client, registry_id, repository_name, digest)',
    );
    expect(handler).toContain(
      '        response = client.start_image_scan(\n            registryId=registry_id,\n            repositoryName=repository_name,\n            imageId={"imageDigest": digest},\n        )',
    );
    // An already-existing scan (24 h basic-scan limit) is polled, not retried.
    expect(handler).toContain('if code == "LimitExceededException":');
    // Polling is digest-addressed only; the mutable tag is never re-used.
    expect(handler).toContain(
      'client.get_paginator("describe_image_scan_findings").paginate(\n        registryId=registry_id,\n        repositoryName=repository_name,\n        imageId={"imageDigest": digest},\n        PaginationConfig={"PageSize": 1000},',
    );
    expect(handler).not.toContain(
      'describe_image_scan_findings(\n        repositoryName=repository_name,\n        imageId={"imageTag"',
    );
  });

  it("fails closed on repository, tag, or digest identity drift", () => {
    const handler = gateHandlerSource(runtimeMemoryTemplate());
    for (const denial of [
      '_deny("registry identity drift in DescribeImages.")',
      '_deny("repository identity drift in DescribeImages.")',
      '_deny("image tag identity drift in DescribeImages.")',
      '_deny("registry identity drift in StartImageScan.")',
      '_deny("repository identity drift in StartImageScan.")',
      '_deny("digest identity drift in StartImageScan.")',
      '_deny("registry identity drift in DescribeImageScanFindings.")',
      '_deny("repository identity drift in DescribeImageScanFindings.")',
      '_deny("digest identity drift in DescribeImageScanFindings.")',
      '_deny("registry identity drift between waiter phases.")',
      '_deny("repository identity drift between waiter phases.")',
      '_deny("image tag does not equal the content-addressed asset hash.")',
    ]) {
      expect(handler).toContain(denial);
    }
    // Exactly one image may match the immutable asset tag.
    expect(handler).toContain("if len(details) != 1:");
    // Every digest that crosses a boundary is shape-checked.
    expect(handler).toContain(
      'DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")',
    );
    expect(handler).toContain(
      '    digest = _checked_digest(data.get("ImageDigest"))',
    );
  });

  it("keeps the identical gate in production and absent when the feature is off", () => {
    const prod = runtimeMemoryTemplate("prod");
    prod.resourceCountIs(GATE_TYPE, 1);
    const prodGate = singleResource(prod, GATE_TYPE);
    expect(prodGate.Properties.RepositoryName).toBe(
      `cdk-hnb659fds-container-assets-${PROD_ACCOUNT}-${REGION}`,
    );
    expect(
      Object.values(prod.findResources("AWS::IAM::Role")).some(
        (role: any) =>
          role.Properties.RoleName ===
          "AgenticAI-D03-prod-demo-primary-imgscan",
      ),
    ).toBe(true);

    // Default-off parity: no gate anywhere in the disabled pipeline graph.
    const { stack, template } = pipeline(false);
    expect(JSON.stringify(template.toJSON())).not.toContain(
      "AgenticAIAgentImageScanGate",
    );
    const stage = stack.node.findChild("Nonprod") as WorkloadDeploymentStage;
    expect(stage.runtimeMemoryStack).toBeUndefined();
  });
});

describe("Phase 23 — prior-stage Runtime role", () => {
  it("can pull the Runtime image from the selected isolated bootstrap repository", () => {
    const app = new App();
    const qualifier = "isolated26";
    const props = {
      env: { account: NONPROD_ACCOUNT, region: REGION },
      envName: "nonprod" as const,
      tenantId: "demo",
      agentId: "primary",
      applicationId: "demo",
      costCentre: "engineering",
    };
    const rolesStack =
      new D03WorkstreamRegistryRolesStack(app, "IsolatedRoles", {
        ...props,
        synthesizer: new DefaultStackSynthesizer({ qualifier }),
        registryContext: gaContext("nonprod"),
        enablePipelineRuntimeMemory: true,
      });
    const runtimeStack =
      new D03WorkstreamRuntimeMemoryStack(app, "IsolatedRuntime", {
        ...props,
        synthesizer: new DefaultStackSynthesizer({ qualifier }),
        runtimeExecutionRoleArnOverride: `arn:aws:iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-demo-primary-runtime`,
      });
    const roles = Template.fromStack(rolesStack);
    const runtime = Template.fromStack(runtimeStack);
    const repository = `cdk-${qualifier}-container-assets-${NONPROD_ACCOUNT}-${REGION}`;
    const statements = Object.values(roles.findResources("AWS::IAM::Policy"))
      .flatMap((policy: any) => policy.Properties.PolicyDocument.Statement);
    const pull = statements.find((statement: any) => statement.Sid === "PullAgentImage");
    expect(pull.Resource).toBe(`arn:aws:ecr:${REGION}:${NONPROD_ACCOUNT}:repository/${repository}`);
    expect(JSON.stringify(runtime.findResources("AWS::BedrockAgentCore::Runtime")))
      .toContain(repository);
    expect(pull.Resource).not.toContain("cdk-hnb659fds-");
  });

  it("preserves the exact three-role R2 template while disabled", () => {
    const template = roleTemplate(false);
    template.resourceCountIs("AWS::IAM::Role", 3);
    expect(JSON.stringify(template.toJSON())).not.toContain(
      "RuntimeExecutionRole",
    );
  });

  it("adds one tagged, source-bound, least-privilege Runtime role when enabled", () => {
    const template = roleTemplate(true);
    template.resourceCountIs("AWS::IAM::Role", 4);
    const roleEntries = Object.entries(
      template.findResources("AWS::IAM::Role"),
    ) as Array<[string, any]>;
    const [runtimeRoleLogicalId, role] = roleEntries.find(
      ([, candidate]) =>
        candidate.Properties.RoleName ===
        "AgenticAI-D03-nonprod-demo-primary-runtime",
    )!;
    expect(role).toBeDefined();
    expect(tagsToRecord(role.Properties.Tags)).toEqual(REQUIRED_TAGS);
    expect(role.Properties.AssumeRolePolicyDocument.Statement[0]).toMatchObject(
      {
        Principal: { Service: "bedrock-agentcore.amazonaws.com" },
        Condition: {
          StringEquals: { "aws:SourceAccount": NONPROD_ACCOUNT },
          ArnLike: {
            "aws:SourceArn": expect.stringContaining(
              "runtime/AgenticAI_D03_nonprod_demo_primary_runtime-*",
            ),
          },
        },
      },
    );

    const statements = Object.values(template.findResources("AWS::IAM::Policy"))
      .filter((policy: any) =>
        JSON.stringify(policy.Properties.Roles).includes(runtimeRoleLogicalId),
      )
      .flatMap((policy: any) => policy.Properties.PolicyDocument.Statement);
    expect(statements).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          Sid: "PullAgentImage",
          Effect: "Allow",
          Resource: expect.stringContaining(
            `repository/cdk-hnb659fds-container-assets-${NONPROD_ACCOUNT}-${REGION}`,
          ),
        }),
        expect.objectContaining({
          Sid: "RuntimeLogControl",
          Effect: "Allow",
          Action: ["logs:DescribeLogGroups", "logs:PutResourcePolicy"],
          Resource: "*",
        }),
        expect.objectContaining({
          Sid: "DenyDirectBedrockInvoke",
          Effect: "Deny",
          Action: [
            "bedrock:InvokeModel",
            "bedrock:InvokeModelWithResponseStream",
          ],
          Resource: "*",
        }),
      ]),
    );
    expect(
      statements.some(
        (statement: any) =>
          statement.Effect === "Allow" &&
          JSON.stringify(statement.Action).includes("bedrock:InvokeModel"),
      ),
    ).toBe(false);
    expect(JSON.stringify(statements)).not.toContain("bedrock:Converse");
    template.hasOutput("RuntimeExecutionRoleArn", {});
  });

  it("omits generated-agent grants when generatedAgentGrants is absent", () => {
    const template = roleTemplate(true);
    const json = JSON.stringify(template.toJSON());
    expect(json).not.toContain("bedrock-agentcore:InvokeGateway");
    expect(json).not.toContain("GetResourceOauth2Token");
    expect(json).not.toContain("ReadPlatformM2mSecret");
    expect(json).not.toContain("bedrock-agentcore:CreateEvent");
  });

  it("adds scoped generated-agent grants when generatedAgentGrants is set", () => {
    const template = roleTemplateWithGrants();
    const roleEntries = Object.entries(
      template.findResources("AWS::IAM::Role"),
    ) as Array<[string, any]>;
    const [runtimeRoleLogicalId] = roleEntries.find(
      ([, c]) =>
        c.Properties.RoleName === "AgenticAI-D03-nonprod-demo-primary-runtime",
    )!;
    const statements = Object.values(template.findResources("AWS::IAM::Policy"))
      .filter((policy: any) =>
        JSON.stringify(policy.Properties.Roles).includes(runtimeRoleLogicalId),
      )
      .flatMap((policy: any) => policy.Properties.PolicyDocument.Statement);
    expect(statements).toEqual(
      expect.arrayContaining([
        expect.objectContaining({
          Sid: "InvokeToolGateway",
          Effect: "Allow",
          Action: "bedrock-agentcore:InvokeGateway",
          Resource: expect.stringContaining(`:${NONPROD_ACCOUNT}:gateway/*`),
        }),
        expect.objectContaining({
          Sid: "AgentCoreIdentityInferenceToken",
          Effect: "Allow",
          Action: [
            "bedrock-agentcore:GetWorkloadAccessToken",
            "bedrock-agentcore:GetResourceOauth2Token",
          ],
        }),
        expect.objectContaining({
          // Live-proven: GetResourceOauth2Token reads the provider's MANAGED
          // client secret as the caller; grant exactly that secret (random
          // Secrets Manager suffix -> trailing "-*").
          Sid: "ReadManagedInferenceProviderSecret",
          Effect: "Allow",
          Action: "secretsmanager:GetSecretValue",
          Resource: `arn:aws:secretsmanager:${REGION}:${NONPROD_ACCOUNT}:secret:bedrock-agentcore-identity!default/oauth2/AgenticAI_D03_nonprod_demo_primary_inference-*`,
        }),
        expect.objectContaining({
          // Live-proven (third generated-agent invoke): the agent's per-turn
          // CreateEvent + GetEvent-by-id round trip had no Memory grant at all.
          // Scope to exactly this workstream's deterministic Memory name with
          // the service-minted id suffix; never a bare "memory/*".
          Sid: "ShortTermMemoryEvents",
          Effect: "Allow",
          Action: [
            "bedrock-agentcore:CreateEvent",
            "bedrock-agentcore:GetEvent",
          ],
          Resource: `arn:aws:bedrock-agentcore:${REGION}:${NONPROD_ACCOUNT}:memory/AgenticAI_D03_nonprod_demo_primary_memory-*`,
        }),
        expect.objectContaining({
          // Live-proven (fourth invoke): Memory does KMS as the caller. The
          // CMK id is minted in the later RuntimeMemory stage, so the identity
          // side is pinned by the exact alias plus ViaService (dual
          // authorization with the key policy) -- never unconditioned key/*.
          Sid: "MemoryCmkDataPlaneCrypto",
          Effect: "Allow",
          Action: [
            "kms:Decrypt",
            "kms:DescribeKey",
            "kms:GenerateDataKey",
            "kms:GenerateDataKeyWithoutPlaintext",
            "kms:ReEncryptFrom",
            "kms:ReEncryptTo",
          ],
          Resource: `arn:aws:kms:${REGION}:${NONPROD_ACCOUNT}:key/*`,
          Condition: {
            StringEquals: {
              "kms:ViaService": `bedrock-agentcore.${REGION}.amazonaws.com`,
            },
            "ForAnyValue:StringEquals": {
              "kms:ResourceAliases":
                "alias/agenticai/d03-runtime-memory-nonprod-demo-primary",
            },
          },
        }),
      ]),
    );
    expect(JSON.stringify(statements)).not.toContain(":memory/*");
    expect(JSON.stringify(statements)).not.toContain("kms:CreateGrant");
    // The Runtime never reads the Platform M2M secret and needs no KMS grant
    // for it: only the RuntimeMemory custom resource seeds the provider from
    // it. The ONLY KMS statement on this role is the Memory data-plane one
    // (ViaService bedrock-agentcore), never a Secrets Manager KMS path.
    const runtimeJson = JSON.stringify(statements);
    expect(runtimeJson).not.toContain("secret:agenticai/inference-m2m/");
    expect(runtimeJson).not.toContain("secretsmanager.us-west-2.amazonaws.com");
    const kmsStatements = statements.filter((statement: any) =>
      JSON.stringify(statement.Action).includes("kms:"),
    );
    expect(kmsStatements.map((statement: any) => statement.Sid)).toEqual([
      "MemoryCmkDataPlaneCrypto",
    ]);
    // The workload identity is minted per Create by RuntimeMemory, so the
    // runtime role scopes GetWorkloadAccessToken to the prefix family; the
    // provider stays exact; both parent containers are included because the
    // service authorizes the data-plane token calls against them too
    // (live-proven on the first generated-agent invoke). Never a bare wildcard.
    const identityStatement = statements.find(
      (statement: any) => statement.Sid === "AgentCoreIdentityInferenceToken",
    );
    expect(identityStatement.Resource).toEqual([
      `arn:aws:bedrock-agentcore:${REGION}:${NONPROD_ACCOUNT}:token-vault/default/oauth2credentialprovider/AgenticAI_D03_nonprod_demo_primary_inference`,
      `arn:aws:bedrock-agentcore:${REGION}:${NONPROD_ACCOUNT}:workload-identity-directory/default/workload-identity/AgenticAI_D03_nonprod_demo_primary_*`,
      `arn:aws:bedrock-agentcore:${REGION}:${NONPROD_ACCOUNT}:workload-identity-directory/default`,
      `arn:aws:bedrock-agentcore:${REGION}:${NONPROD_ACCOUNT}:token-vault/default`,
    ]);
    expect(JSON.stringify(identityStatement.Resource)).not.toContain(
      "workload-identity/*",
    );
  });
});

describe("Phase 23 — opt-in pipeline graph", () => {
  it("keeps native resources and ARM asset publishing absent by default", () => {
    const { stack, template } = pipeline(false);
    for (const stageName of ["Nonprod", "Prod"]) {
      const stage = stack.node.findChild(stageName) as WorkloadDeploymentStage;
      expect(stage.runtimeMemoryStack).toBeUndefined();
    }
    const rolesStage = stack.node.findChild(
      "RegistryRoles",
    ) as WorkstreamRegistryRolesStage;
    expect(
      Template.fromStack(rolesStage.nonprod).findResources(
        "AWS::BedrockAgentCore::Runtime",
      ),
    ).toEqual({});
    expect(JSON.stringify(template.toJSON())).not.toContain(
      "RuntimeRolePropagation",
    );
    expect(JSON.stringify(template.toJSON())).not.toContain(
      "amazonlinux-aarch64-standard:4.0",
    );
  });

  it("adds isolated RuntimeMemory stacks after ToolGateway and native ARM asset publishing", () => {
    const { stack, template } = pipeline(true);
    for (const stageName of ["Nonprod", "Prod"] as const) {
      const stage = stack.node.findChild(stageName) as WorkloadDeploymentStage;
      expect(stage.runtimeMemoryStack?.stackName).toBe(
        `AgenticAI-demo-primary-${stageName.toLowerCase()}-RuntimeMemory`,
      );
      expect(stage.runtimeMemoryStack?.dependencies).toContain(
        stage.gatewayStack,
      );
      Template.fromStack(stage.runtimeMemoryStack!).resourceCountIs(
        "AWS::BedrockAgentCore::Runtime",
        1,
      );
      Template.fromStack(stage.runtimeMemoryStack!).resourceCountIs(
        "AWS::BedrockAgentCore::Memory",
        1,
      );
    }

    const rolesStage = stack.node.findChild(
      "RegistryRoles",
    ) as WorkstreamRegistryRolesStage;
    Template.fromStack(rolesStage.nonprod).resourceCountIs("AWS::IAM::Role", 4);
    Template.fromStack(rolesStage.prod).resourceCountIs("AWS::IAM::Role", 4);

    const root = template.toJSON();
    const projects = Object.values(
      template.findResources("AWS::CodeBuild::Project"),
    ) as any[];
    const dockerAssets = projects.find((project) =>
      project.Properties.Description?.endsWith("Assets/DockerAssets"),
    );
    const fileAssets = projects.find((project) =>
      project.Properties.Description?.endsWith("Assets/FileAssets"),
    );
    for (const project of [dockerAssets, fileAssets]) {
      expect(project.Properties.Environment).toMatchObject({
        Type: "ARM_CONTAINER",
        Image: "aws/codebuild/amazonlinux-aarch64-standard:4.0",
      });
    }
    expect(dockerAssets.Properties.Environment.PrivilegedMode).toBe(true);
    expect(fileAssets.Properties.Environment.PrivilegedMode).toBe(false);
    expect(JSON.stringify(root)).toContain("RuntimeRolePropagation");
    expect(JSON.stringify(root)).toContain("sleep 360");
    expect(JSON.stringify(root)).toContain(
      "agenticai/enablePipelineRuntimeMemory",
    );

    const codePipeline = Object.values(
      template.findResources("AWS::CodePipeline::Pipeline"),
    )[0] as any;
    const rolesPipelineStage = codePipeline.Properties.Stages.find(
      (stage: any) => stage.Name === "RegistryRoles",
    );
    const permissionReady = rolesPipelineStage.Actions.find(
      (action: any) => action.Name === "GatewayPermissionReady",
    );
    const rolePropagation = rolesPipelineStage.Actions.find(
      (action: any) => action.Name === "RuntimeRolePropagation",
    );
    expect(rolePropagation.RunOrder).toBeGreaterThan(permissionReady.RunOrder);
  });

  it("persists generated-agent inference inputs through self-mutation", () => {
    const { template } = pipeline(true, true);
    const rendered = JSON.stringify(template.toJSON());
    expect(rendered).toContain("agenticai/generatedAgentInference");
    expect(rendered).toContain(
      "agenticai-inference-nonprod-bedrock/openai.gpt-oss-120b",
    );
    expect(rendered).toContain("agenticai/inference-m2m/nonprod");
    expect(rendered).toContain("agenticai/agentImageVariant");
  });

  it("evaluates only through the nonproduction generated-agent Runtime", () => {
    const { template } = pipeline(true, true);
    const rendered = JSON.stringify(template.toJSON());
    expect(rendered).toContain("AgenticAI-WLP-demo-primary-Evaluation");
    expect(rendered).toContain(
      `arn:aws:iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-demo-primary-evaluation`,
    );
    expect(rendered).toContain("EVAL_RUNTIME_ARN");
    expect(rendered).toContain("EVAL_INVOKER_ROLE_ARN");
    expect(rendered).toContain("EVAL_REGION");
    expect(rendered).toContain("EVAL_PRICE_IN_PER_1K");
    expect(rendered).toContain("0.00015");
    expect(rendered).toContain("EVAL_PRICE_OUT_PER_1K");
    expect(rendered).toContain("0.0006");
    expect(rendered).toContain("boto3==1.43.98");
    expect(rendered).toContain("python3 scripts/evaluation_gate.py");
    const evaluationProject = Object.values(
      template.findResources("AWS::CodeBuild::Project"),
    ).find((resource: any) =>
      String(resource.Properties.Source.BuildSpec).includes(
        "scripts/evaluation_gate.py",
      ),
    ) as any;
    const evaluationCommands = JSON.parse(
      evaluationProject.Properties.Source.BuildSpec,
    ).phases.build.commands as string[];
    expect(evaluationCommands[0]).toBe("set -eu");
    expect(evaluationCommands[1]).toContain(
      "enterprise-agentic-ai-platform-blueprint",
    );
    expect(
      evaluationCommands.indexOf("python3 scripts/evaluation_gate.py"),
    ).toBeGreaterThan(1);
    const pipelineResource = Object.values(
      template.findResources("AWS::CodePipeline::Pipeline"),
    )[0] as any;
    const prodStage = pipelineResource.Properties.Stages.find(
      (stage: any) => stage.Name === "Prod",
    );
    const evaluation = prodStage.Actions.find(
      (action: any) => action.Name === "EvaluationGate",
    );
    const approval = prodStage.Actions.find(
      (action: any) => action.Name === "ProdGatewayApproval",
    );
    expect(evaluation).toBeDefined();
    expect(approval).toBeDefined();
    expect(evaluation.RunOrder).toBeLessThan(approval.RunOrder);
  });

  it("keeps evaluation absent from the Gateway-only compatibility shape", () => {
    const { template } = pipeline(true, false);
    expect(JSON.stringify(template.toJSON())).not.toContain("EvaluationGate");
  });

  it("binds Priority evaluation pricing to the same nonproduction Runtime allocation", () => {
    const standard = pipeline(true, true, "standard", "eu-west-1");
    const priority = pipeline(true, true, "priority", "eu-west-1");
    const nonprod = priority.stack.node.findChild("Nonprod") as WorkloadDeploymentStage;
    const prod = priority.stack.node.findChild("Prod") as WorkloadDeploymentStage;
    expect(singleResource(
      Template.fromStack(nonprod.runtimeMemoryStack!), "AWS::BedrockAgentCore::Runtime",
    ).Properties.EnvironmentVariables.AGENTCORE_INFERENCE_SERVICE_TIER).toBe("priority");
    expect(singleResource(
      Template.fromStack(prod.runtimeMemoryStack!), "AWS::BedrockAgentCore::Runtime",
    ).Properties.EnvironmentVariables.AGENTCORE_INFERENCE_SERVICE_TIER).toBe("standard");
    const projects = Object.values(
      priority.template.findResources("AWS::CodeBuild::Project"),
    ) as any[];
    const evaluation = projects.find((project) =>
      String(project.Properties.Source.BuildSpec).includes("scripts/evaluation_gate.py"),
    );
    const buildSpec = JSON.parse(evaluation.Properties.Source.BuildSpec);
    expect(buildSpec.env.variables).toMatchObject({
      EVAL_REGION: "eu-west-1",
      EVAL_PRICE_IN_PER_1K: "0.000315",
      EVAL_PRICE_OUT_PER_1K: "0.001225",
      EVAL_REGRESSION_PASS_MIN_PCT: "95",
      EVAL_GUARDRAIL_VIOLATION_MAX_PCT: "1",
      EVAL_QUALITY_MIN_PCT: "85",
      EVAL_TOOL_SUCCESS_MIN_PCT: "98",
      EVAL_FIRST_TOKEN_P99_MAX_MS: "1500",
      EVAL_REFUSAL_RATE_MIN_PCT: "99",
      EVAL_COST_PER_PROMPT_MAX_USD: "0.05",
    });
    expect(projects.some((project) =>
      String(project.Properties.Source.BuildSpec).includes('\\"serviceTier\\":\\"priority\\"'),
    )).toBe(true);
    for (const type of ["AWS::IAM::Role", "AWS::IAM::Policy"]) {
      expect(priority.template.findResources(type)).toEqual(
        standard.template.findResources(type),
      );
    }
    const actions = (template: Template) => Object.values(
      template.findResources("AWS::CodePipeline::Pipeline"),
    ).flatMap((resource: any) => resource.Properties.Stages.map((stage: any) => ({
      Name: stage.Name,
      Actions: stage.Actions.map((action: any) => ({
        Name: action.Name,
        ActionTypeId: action.ActionTypeId,
        RunOrder: action.RunOrder,
        RoleArn: action.RoleArn,
        Region: action.Region,
      })),
    })));
    expect(actions(priority.template)).toEqual(actions(standard.template));
  });

  it("rejects Runtime/Memory pipeline configuration without GA Registry mode", () => {
    const app = new App();
    expect(
      () =>
        new WorkloadPipelineStack(app, "InvalidPipeline", {
          env: { account: PLATFORM_ACCOUNT, region: REGION },
          githubRepo: "aws-samples/sample-ai-agent-factory",
          githubConnectionArn: `arn:aws:codestar-connections:${REGION}:${PLATFORM_ACCOUNT}:connection/example`,
          tenantId: "demo",
          agentId: "primary",
          costCentre: "engineering",
          workloadNonprodEnv: { account: NONPROD_ACCOUNT, region: REGION },
          workloadProdEnv: { account: PROD_ACCOUNT, region: REGION },
          workloadNonprodAvailabilityZones: ["us-west-2a", "us-west-2b"],
          workloadProdAvailabilityZones: ["us-west-2a", "us-west-2b"],
          enablePipelineRuntimeMemory: true,
        }),
    ).toThrow(/requires GA Registry mode/);
  });
});


describe("isolated immutable identity-broker handoff", () => {
  test("holds scheduled secret cleanup on drift, deadline or native budget exhaustion", () => {
    const result = spawnSync(
      "python3",
      [
        "-m", "unittest", "discover",
        "-s", resolve(__dirname, "../../scripts/owned-identity-broker"),
        "-p", "test_scheduled_secret_wait.py", "-v",
      ],
      { encoding: "utf8", timeout: 30_000 },
    );
    expect(result.error).toBeUndefined();
    expect(result.status).toBe(0);
    expect(result.stderr).toMatch(/Ran 7 tests/);
    expect(result.stderr).toMatch(/\nOK\n/);
  });

  function templates(envName: "nonprod" | "prod", override: Record<string, unknown> = {},
                     boundary = "Isolated-IdentityProvisionerBoundary") {
    const account = envName === "nonprod" ? NONPROD_ACCOUNT : PROD_ACCOUNT;
    const app = new App({ context: { ...brokerContext(), ...override } });
    return Template.fromStack(new D03WorkstreamRuntimeMemoryStack(app, "BrokerHandoff", {
      env: { account, region: REGION }, envName, applicationId: "demo", tenantId: "demo", agentId: "primary",
      costCentre: "engineering", agentImageVariant: "generated-agent",
      identityProvisionerPermissionsBoundaryName: boundary,
      generatedAgentRuntimeConfig: {
        mcpGatewayUrl: `https://gw.gateway.bedrock-agentcore.${REGION}.amazonaws.com/mcp`,
        inferenceGatewayUrl: `https://inf.gateway.bedrock-agentcore.${REGION}.amazonaws.com/mcp`,
        inferenceScope: "scope/invoke", modelId: "model", guardrailId: `arn:aws:bedrock:${REGION}:${PLATFORM_ACCOUNT}:guardrail/example`,
        subscribedTools: ["target-tool-echo___echo"],
        m2mSecretArn: `arn:aws:secretsmanager:${REGION}:${PLATFORM_ACCOUNT}:secret:own-secret-abc`,
      },
    })).toJSON();
  }
  test.each(["nonprod", "prod"] as const)("retains exact published version and owned boundary in %s", (stage) => {
    const t = templates(stage);
    const account = stage === "nonprod" ? NONPROD_ACCOUNT : PROD_ACCOUNT;
    const role = Object.values(t.Resources).find((r: any) => r.Properties?.RoleName?.endsWith("-idprov")) as any;
    expect(JSON.stringify(role.Properties.PermissionsBoundary)).toContain(`:iam::${account}:policy/Isolated-IdentityProvisionerBoundary`);
    const handler = Object.values(t.Resources).find((r: any) => r.Properties?.Handler === "index.on_event" && r.Properties?.FunctionName?.endsWith("-idprov")) as any;
    expect(handler.Properties.FunctionName).toBe(`AgenticAI-D03-${stage}-demo-primary-idprov`);
    expect(t.Resources.InferenceCredProvider.Properties.BrokerVersionArn).toBe(`arn:aws:lambda:${REGION}:${account}:function:AgenticAI-D03-${stage}-demo-primary-idbroker:17`);
  });
  test.each([
    ["missing", undefined], ["alias", "PROD"], ["latest", "$LATEST"], ["zero", "0"],
    ["cross-account", "17"], ["foreign-name", "17"],
  ])("refuses %s broker bindings before native synthesis", (label, version) => {
    const map = (brokerContext()["agenticai/identityProvisionerBrokerByAllocation"] as any);
    const key = `${NONPROD_ACCOUNT}:${REGION}:nonprod:demo:primary`;
    if (version === undefined) delete map[key];
    else map[key].versionArn = `arn:aws:lambda:${REGION}:${label === "cross-account" ? PROD_ACCOUNT : NONPROD_ACCOUNT}:function:${label === "foreign-name" ? "Foreign" : "AgenticAI-D03-nonprod-demo-primary-idbroker"}:${version}`;
    expect(() => templates("nonprod", { "agenticai/identityProvisionerBrokerByAllocation": map })).toThrow(/exact reviewed published version/);
  });
  test.each([
    { "agenticai/bootstrapQualifier": "hnb659fds" },
    { "agenticai/bootstrapQualifier": undefined },
    { "agenticai/workloadRoleBoundaryName": "Foreign-RoleBoundary" },
  ])("refuses an unreviewed source boundary %j", (override) => {
    expect(() => templates("nonprod", override)).toThrow(/reviewed owned provisioner boundary/);
  });
  test("refuses a missing source boundary", () => {
    expect(() => templates("nonprod", {}, "")).toThrow(/reviewed owned provisioner boundary/);
  });
});


describe("Phase 23 — isolated GatewayAdmin boundary", () => {
  const sharedBoundary = "CodexTest-us-west-2-RoleBoundary";
  const feature = "agenticai/gatewayAdminBoundary";
  const boundaryName = "AgenticAI-demo-primary-nonprod-GatewayAdminBoundary";
  const context = {
    "agenticai/bootstrapQualifier": "isolated1",
    "@aws-cdk/core:bootstrapQualifier": "isolated1",
    "agenticai/workloadRoleBoundaryName": sharedBoundary,
    "@aws-cdk/core:permissionsBoundary": { name: sharedBoundary },
  };
  function render(
    extra: Record<string, unknown> = {}, isolated = true, stackBoundary = true,
    envName: "nonprod" | "prod" = "nonprod",
  ) {
    const app = new App({ context: { ...(isolated ? context : {}), ...extra } });
    const stack = new D03WorkstreamRegistryRolesStack(app, "BoundaryRoles", {
      env: { account: envName === "nonprod" ? NONPROD_ACCOUNT : PROD_ACCOUNT, region: REGION },
      envName, tenantId: "demo", agentId: "primary",
      applicationId: "demo", costCentre: "engineering",
      registryContext: gaContext(envName),
      permissionsBoundary: isolated && stackBoundary ? StagePermissionsBoundary.fromName(sharedBoundary) : undefined,
      enablePipelineRuntimeMemory: true,
    });
    return Template.fromStack(stack).toJSON();
  }
  function policy(template: any) {
    const entries = Object.entries(template.Resources).filter(
      ([, resource]: [string, any]) => resource.Type === "AWS::IAM::ManagedPolicy",
    );
    expect(entries).toHaveLength(1);
    return entries[0] as [string, any];
  }

  it("keeps ordinary and isolated callers unchanged unless explicitly enabled", () => {
    expect(JSON.stringify(render({}, false))).not.toContain("GatewayAdminBoundary");
    expect(render({ [feature]: false })).toEqual(render());
    expect(render({ [feature]: "true" })).toEqual(render({ [feature]: true }));
    expect(JSON.stringify(render())).not.toContain("GatewayAdminBoundary");
  });

  it("adds only the owned policy and changes only the existing admin boundary", () => {
    const before = render();
    const after = render({ [feature]: true });
    const [policyId, managedPolicy] = policy(after);
    expect(managedPolicy.Properties.ManagedPolicyName).toBe(boundaryName);
    const roles = Object.entries(after.Resources).filter(
      ([, resource]: [string, any]) => resource.Type === "AWS::IAM::Role",
    ) as Array<[string, any]>;
    expect(roles).toHaveLength(4);
    const [adminId, admin] = roles.find(([, role]) =>
      role.Properties.RoleName === "AgenticAI-D03-nonprod-GatewayAdmin")!;
    expect(admin.Properties.PermissionsBoundary).toEqual({ Ref: policyId });
    for (const [id, role] of roles.filter(([id]) => id !== adminId)) {
      expect(role).toEqual(before.Resources[id]);
      expect(JSON.stringify(role.Properties.PermissionsBoundary)).toContain(sharedBoundary);
    }
    // This also proves trust, inline/attached policies, names, logical IDs,
    // outputs and every peer resource are conserved by the opt-in feature.
    admin.Properties.PermissionsBoundary = before.Resources[adminId].Properties.PermissionsBoundary;
    delete after.Resources[policyId];
    expect(after).toEqual(before);
  });

  it("uses a cycle-free exact principal and one fully constrained tagging allow", () => {
    const [, managedPolicy] = policy(render({ [feature]: true }));
    const statements = managedPolicy.Properties.PolicyDocument.Statement;
    const tagging = statements.filter((statement: any) =>
      [statement.Action].flat().includes("bedrock-agentcore:TagResource"));
    expect(tagging).toHaveLength(1);
    const statement = tagging[0];
    expect(statement.Resource).not.toEqual("*");
    expect(JSON.stringify(statement.Resource)).toContain(`:${REGION}:${NONPROD_ACCOUNT}:gateway/*`);
    expect(JSON.stringify(statement.Condition.ArnEquals["aws:PrincipalArn"]))
      .toContain(`iam::${NONPROD_ACCOUNT}:role/AgenticAI-D03-nonprod-GatewayAdmin`);
    expect(JSON.stringify(statement.Condition.ArnEquals)).not.toContain("Fn::GetAtt");
    expect(statement.Condition.StringEquals).toEqual({
      "aws:RequestTag/deployment-scope": "fresh-security-remediation",
      "aws:RequestTag/deviation": "D-03",
      "aws:RequestTag/application-id": "demo",
      "aws:RequestTag/tenant-id": "demo",
      "aws:RequestTag/agent-id": "primary",
      "aws:RequestTag/cost-centre": "engineering",
      "aws:RequestTag/workload-account-id": NONPROD_ACCOUNT,
      "aws:RequestTag/environment": "nonprod",
    });
    expect(statement.Condition["ForAllValues:StringEquals"]["aws:TagKeys"])
      .toEqual(Object.keys(statement.Condition.StringEquals)
        .map(key => key.replace("aws:RequestTag/", "")).sort());
    expect(statement.Condition.Null).toEqual({ "aws:TagKeys": "false" });
    const lifecycle = statements.find((entry: any) => entry.Sid === "OwnedGatewayLifecycle");
    expect([lifecycle.Action].flat()).toEqual([
      "bedrock-agentcore:GetGateway", "bedrock-agentcore:UpdateGateway",
      "bedrock-agentcore:DeleteGateway", "bedrock-agentcore:CreateGatewayTarget",
      "bedrock-agentcore:GetGatewayTarget", "bedrock-agentcore:UpdateGatewayTarget",
      "bedrock-agentcore:DeleteGatewayTarget", "bedrock-agentcore:ListGatewayTargets",
    ]);
    expect(JSON.stringify(lifecycle.Resource)).toContain(`:${REGION}:${NONPROD_ACCOUNT}:gateway/*`);
    expect(lifecycle.Condition.StringEquals).toEqual(Object.fromEntries(
      Object.entries(statement.Condition.StringEquals).map(([key, value]) => [
        key.replace("aws:RequestTag/", "aws:ResourceTag/"), value,
      ]),
    ));
    const create = statements.find((entry: any) => entry.Sid === "DeploymentTaggedGatewayCreation");
    expect([create.Action].flat()).toEqual([
      "bedrock-agentcore:CreateGateway", "bedrock-agentcore:CreatePolicyEngine",
    ]);
    expect(create.Condition.StringEquals).toEqual({
      "aws:RequestTag/deployment-scope": "fresh-security-remediation",
    });
    // The new document fits independently; the existing shared policy is not
    // imported, extended, set as a default, attached or version-deleted here.
    expect(JSON.stringify(managedPolicy.Properties.PolicyDocument).length).toBeLessThan(6144);
    expect(managedPolicy.Properties.Roles).toBeUndefined();
  });

  it.each([
    ["nonprod", NONPROD_ACCOUNT],
    ["prod", PROD_ACCOUNT],
  ] as const)("scopes dependent synchronization to the exact %s admin and regional gateway family", (envName, account) => {
    const [, managedPolicy] = policy(render({ [feature]: true }, true, true, envName));
    const statements = managedPolicy.Properties.PolicyDocument.Statement;
    expect(statements).toHaveLength(8);
    const synchronize = statements.filter((statement: any) =>
      [statement.Action].flat().includes("bedrock-agentcore:SynchronizeGatewayTargets"));
    expect(synchronize).toHaveLength(1);
    const statement = synchronize[0];
    expect(statement.Sid).toBe("SynchronizeGatewayTargetsByOwnedAdmin");
    expect(statement.Effect).toBe("Allow");
    expect([statement.Action].flat()).toEqual(["bedrock-agentcore:SynchronizeGatewayTargets"]);
    const lifecycle = statements.find((entry: any) => entry.Sid === "OwnedGatewayLifecycle");
    const tagging = statements.find((entry: any) => entry.Sid === "AllowD03FreshGatewayTaggingByOwnedAdmin");
    expect(statement.Resource).toEqual(lifecycle.Resource);
    expect(statement.Resource).not.toEqual("*");
    expect(JSON.stringify(statement.Resource)).toContain(`:${REGION}:${account}:gateway/*`);
    const allocationResourceTags = Object.fromEntries(
      Object.entries(tagging.Condition.StringEquals).map(([key, value]) => [
        key.replace("aws:RequestTag/", "aws:ResourceTag/"), value,
      ]),
    );
    expect(statement.Condition).toEqual({
      ArnEquals: { "aws:PrincipalArn": tagging.Condition.ArnEquals["aws:PrincipalArn"] },
      StringEqualsIfExists: allocationResourceTags,
    });
    expect(Object.keys(statement.Condition.StringEqualsIfExists)).toHaveLength(8);
    expect(JSON.stringify(statement.Condition.ArnEquals["aws:PrincipalArn"]))
      .toContain(`iam::${account}:role/AgenticAI-D03-${envName}-GatewayAdmin`);
    expect(JSON.stringify(statement.Condition)).not.toContain("Fn::GetAtt");
    // IfExists permits absent keys during pre-create dependent authorization.
    // Every present allocation tag must match. Untagged or partially matching
    // gateways can still match, so this does not prove resource ownership.
    expect(lifecycle.Condition.StringEquals).toEqual(allocationResourceTags);
    expect(Object.keys(lifecycle.Condition.StringEquals)).toHaveLength(8);
    expect([lifecycle.Action].flat()).not.toContain("bedrock-agentcore:SynchronizeGatewayTargets");
    const actions = statements.flatMap((entry: any) => [entry.Action].flat());
    expect(actions).not.toContain("bedrock-agentcore:InvokeGateway");
    expect(actions.some((action: string) => action.includes("*"))).toBe(false);
    expect(JSON.stringify(managedPolicy.Properties.PolicyDocument).length).toBeLessThan(6144);
  });

  it.each([
    ["nonprod", NONPROD_ACCOUNT, "Create", "GatewayNamedWorkloadIdentityByOwnedAdmin"],
    ["prod", PROD_ACCOUNT, "Create", "GatewayNamedWorkloadIdentityByOwnedAdmin"],
    ["nonprod", NONPROD_ACCOUNT, "Delete", "GatewayNamedWorkloadIdentityDeletionByOwnedAdmin"],
    ["prod", PROD_ACCOUNT, "Delete", "GatewayNamedWorkloadIdentityDeletionByOwnedAdmin"],
  ] as const)("limits %s Gateway-linked identity %s/%s to the exact admin and named family", (envName, account, operation, sid) => {
    const [, managedPolicy] = policy(render({ [feature]: true }, true, true, envName));
    const statements = managedPolicy.Properties.PolicyDocument.Statement;
    expect(statements).toHaveLength(8);
    const creators = statements.filter((statement: any) =>
      [statement.Action].flat().includes(`bedrock-agentcore:${operation}WorkloadIdentity`));
    expect(creators).toHaveLength(1);
    const statement = creators[0];
    expect(statement.Sid).toBe(sid);
    expect(statement.Effect).toBe("Allow");
    expect([statement.Action].flat()).toEqual([`bedrock-agentcore:${operation}WorkloadIdentity`]);
    const resource = (suffix: string) => ({
      "Fn::Join": ["", ["arn:", { Ref: "AWS::Partition" },
        `:bedrock-agentcore:${REGION}:${account}:${suffix}`]],
    });
    expect([statement.Resource].flat()).toEqual([
      resource("workload-identity-directory/default"),
      resource(`workload-identity-directory/default/workload-identity/agenticai-d03-${envName}-demo-primary-gw-*`),
    ]);
    const tagging = statements.find((entry: any) => entry.Sid === "AllowD03FreshGatewayTaggingByOwnedAdmin");
    expect(statement.Condition).toEqual({
      ArnEquals: { "aws:PrincipalArn": tagging.Condition.ArnEquals["aws:PrincipalArn"] },
    });
    expect(JSON.stringify(statement.Condition.ArnEquals["aws:PrincipalArn"]))
      .toContain(`iam::${account}:role/AgenticAI-D03-${envName}-GatewayAdmin`);
    expect(JSON.stringify(statement.Condition)).not.toContain("Fn::GetAtt");
    // The service chooses the suffix. This is a named family, not ownership proof;
    // no request tags are invented for the untagged dependent identity request.
    const actions = statements.flatMap((entry: any) => [entry.Action].flat());
    expect(actions.filter((action: string) =>
      /WorkloadIdentity|Oauth2CredentialProvider|Token/.test(action)))
      .toEqual([
        "bedrock-agentcore:CreateWorkloadIdentity",
        "bedrock-agentcore:DeleteWorkloadIdentity",
      ]);
    expect(actions).not.toContain("bedrock-agentcore:InvokeGateway");
    expect(actions.some((action: string) => action.includes("*"))).toBe(false);
    expect(JSON.stringify(managedPolicy.Properties.PolicyDocument).length).toBeLessThan(6144);
  });

  it.each([
    { [feature]: "false" },
    { [feature]: "yes" },
    { [feature]: true, "agenticai/bootstrapQualifier": "hnb659fds" },
    { [feature]: true, "agenticai/bootstrapQualifier": undefined },
    { [feature]: true, "agenticai/bootstrapQualifier": "invalid!" },
    { [feature]: true, "agenticai/workloadRoleBoundaryName": undefined },
    { [feature]: true, "agenticai/workloadRoleBoundaryName": "Foreign" },
    { [feature]: true, "@aws-cdk/core:permissionsBoundary": { name: "Foreign-RoleBoundary" } },
    { [feature]: true, "@aws-cdk/core:permissionsBoundary": undefined },
  ])("rejects incomplete or foreign isolation contexts %j", extra => {
    expect(() => render(extra, true, false)).toThrow(/dedicated GatewayAdmin boundary requires/);
  });
});


describe("Phase 23 — persisted Assets-only qualification hold", () => {
  it("holds after both asset publishers and before every RegistryRoles action", () => {
    const { stack, template } = pipeline(true, true);
    const native = singleResource(template, "AWS::CodePipeline::Pipeline");
    const stages = native.Properties.Stages;
    const assetsIndex = stages.findIndex((stage: any) => stage.Name === "Assets");
    const rolesIndex = stages.findIndex((stage: any) => stage.Name === "RegistryRoles");
    const selfMutateIndex = stages.findIndex((stage: any) => stage.Name === "UpdatePipeline");
    expect(selfMutateIndex).toBeLessThan(assetsIndex);
    expect(rolesIndex).toBeGreaterThan(assetsIndex);
    const assets = stages[assetsIndex];
    const publishers = assets.Actions.filter((action: any) =>
      ["DockerAssets", "FileAssets"].includes(action.Name));
    expect(publishers.map((action: any) => action.Name).sort()).toEqual([
      "DockerAssets", "FileAssets",
    ]);
    expect(publishers.every((action: any) => action.RunOrder === 1)).toBe(true);
    const hold = assets.Actions.filter((action: any) =>
      action.Name === "AssetsQualifiedBeforeRegistryRoles");
    expect(hold).toHaveLength(1);
    expect(hold[0]).toMatchObject({
      ActionTypeId: { Category: "Approval", Owner: "AWS", Provider: "Manual", Version: "1" },
      RunOrder: 2,
    });
    expect(hold[0].InputArtifacts ?? []).toEqual([]);
    expect(hold[0].OutputArtifacts ?? []).toEqual([]);
    expect(hold[0].Configuration.CustomData).toContain("Do not approve in that phase");
    expect(stages[rolesIndex].Actions.some((action: any) =>
      action.Name === "GatewayPermissionReady" &&
      action.ActionTypeId.Provider === "Manual")).toBe(true);
    const prod = stages.find((stage: any) => stage.Name === "Prod");
    expect(prod.Actions.some((action: any) => action.Name === "ProdGatewayApproval" &&
      action.ActionTypeId.Provider === "Manual")).toBe(true);
    expect(native.Properties.RestartExecutionOnUpdate).toBe(true);
    // A second native rendering retains the source-owned action without any
    // imperative stage-disable call or new synth-context switch.
    const rerendered = singleResource(Template.fromStack(stack), "AWS::CodePipeline::Pipeline");
    expect(rerendered.Properties.Stages).toEqual(stages);
  });

  it.each([false, true])("does not add a generated-agent hold to compatibility Runtime=%s", (enabled) => {
    const { template } = pipeline(enabled);
    const native = singleResource(template, "AWS::CodePipeline::Pipeline");
    expect(JSON.stringify(native)).not.toContain("AssetsQualifiedBeforeRegistryRoles");
  });
});


describe("Phase 23 — production native change-set review holds", () => {
  it("holds each exact production native plan after Prepare and before Deploy", () => {
    const { template } = pipeline(true, true);
    const native = singleResource(template, "AWS::CodePipeline::Pipeline");
    for (const [stageName, stackName, reviewName] of [
      ["RegistryRoles", "AgenticAI-demo-primary-prod-RegistryRoles", "ProdRegistryRolesPlanReview"],
      ["Prod", "AgenticAI-demo-primary-prod-ToolGateway", "ProdToolGatewayPlanReview"],
      ["Prod", "AgenticAI-demo-primary-prod-RuntimeMemory", "ProdRuntimeMemoryPlanReview"],
    ]) {
      const stage = native.Properties.Stages.find((row: any) => row.Name === stageName);
      const prepare = stage.Actions.find((row: any) =>
        row.Configuration?.StackName === stackName && row.Configuration.ActionMode === "CHANGE_SET_REPLACE");
      const deploy = stage.Actions.find((row: any) =>
        row.Configuration?.StackName === stackName && row.Configuration.ActionMode === "CHANGE_SET_EXECUTE");
      const reviews = stage.Actions.filter((row: any) => row.Name.endsWith(reviewName));
      expect(prepare).toBeDefined();
      expect(deploy).toBeDefined();
      expect(reviews).toHaveLength(1);
      expect(reviews[0].ActionTypeId).toEqual({ Category: "Approval", Owner: "AWS", Provider: "Manual", Version: "1" });
      expect(reviews[0].RunOrder).toBeGreaterThan(prepare.RunOrder);
      expect(deploy.RunOrder).toBeGreaterThan(reviews[0].RunOrder);
      expect(reviews[0].Configuration.CustomData).toContain("Prior execution approvals do not transfer");
      expect(prepare.Configuration.ChangeSetName).toEqual(deploy.Configuration.ChangeSetName);
    }
  });

  it.each([false, true])("keeps compatibility Runtime=%s graphs free of generated-agent plan holds", (enabled) => {
    const { template } = pipeline(enabled);
    const rendered = JSON.stringify(singleResource(template, "AWS::CodePipeline::Pipeline"));
    for (const name of ["ProdRegistryRolesPlanReview", "ProdToolGatewayPlanReview", "ProdRuntimeMemoryPlanReview"]) {
      expect(rendered).not.toContain(name);
    }
  });
});
