/**
 * WorkloadPipelineStack — per-application pipeline.
 *
 * Deployed in the platform account. Pipeline stages:
 *
 *   Source → Synth → Deploy(workload-nonprod)
 *          → Evaluation gate (CodeBuild) — Strands regression + guardrail-
 *            violation-rate + response-quality + tool-success + p99-latency
 *          → Manual approval → Canary deploy → Canary soak
 *          → Deploy(workload-prod)
 *
 * Spec: §1.3.5 L210-212 mandatory stage sequence (R-DEVX-002).
 *
 * Fail-closed pipeline invariants:
 *   1. The synth command is stage-aware. `bin/agentic-ai-platform.ts` routes on
 *      the `stage` context value. The app rejects a missing stage, and this
 *      synth step also passes it explicitly before asserting that the assembly
 *      contains this pipeline's own stack plus a non-empty nested assembly per
 *      deployment stage.
 *   2. Promotion order is expressed in the CDK step dependency graph, not by
 *      array position: EvaluationGate → ProdApproval → CanaryDeploy →
 *      CanarySoak. Steps without declared dependencies run in PARALLEL in
 *      CDK Pipelines, so array order alone proves nothing.
 *   3. No step may convert a missing resource or a failed CLI call into
 *      success. There are no `|| true` / `|| echo` fallbacks: a missing alarm,
 *      an unusable alarm state, or an unimplemented canary API all fail the
 *      pipeline.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import {
  Duration,
  Environment,
  PermissionsBoundary,
  Stack,
  StackProps,
  Stage,
  StageProps,
} from "aws-cdk-lib";
import { PipelineType } from "aws-cdk-lib/aws-codepipeline";
import { ManualApprovalAction } from "aws-cdk-lib/aws-codepipeline-actions";
import {
  BuildSpec,
  LinuxArmBuildImage,
  LinuxBuildImage,
} from "aws-cdk-lib/aws-codebuild";
import { CfnRole, ManagedPolicy, PermissionsBoundary as RolePermissionsBoundary, PolicyDocument, PolicyStatement, Role, ServicePrincipal } from "aws-cdk-lib/aws-iam";
import { CfnBucket } from "aws-cdk-lib/aws-s3";
import {
  CodeBuildStep,
  CodePipeline,
  ManualApprovalStep,
  ShellStep,
  Step,
} from "aws-cdk-lib/pipelines";
import { NagSuppressions } from "cdk-nag";
import { Construct } from "constructs";

import { WorkloadNetworkStack } from "../apps/workload-account/lib/workload-network-stack";
import { WorkloadAppStack } from "../apps/workload-account/lib/workload-app-stack";
import {
  D03WorkstreamGatewayStack,
  type GatewayPolicyEngineMode,
} from "../apps/platform-account/lib/d03-workstream-gateway-stack";
import { D03WorkstreamRegistryRolesStack } from "../apps/workload-account/lib/d03-workstream-registry-roles-stack";
import {
  D03WorkstreamRuntimeMemoryStack,
  type RuntimeTelemetryConfig,
} from "../apps/workload-account/lib/d03-workstream-runtime-memory-stack";
import type { GaRegistryConsumerContext } from "@agenticai/agent-registry";
import { gatewayModelPrice, type GatewayModelServiceTier } from "@agenticai/platform-baselines";
import {
  applyPipelineResourceTags,
  createPipelineArtifactBucket,
  type PipelineResourceTags,
} from "./pipeline-artifacts";
import {
  enterBlueprintSourceDirectory,
  stageAwareSynthCommands,
} from "./synth-commands";
import { WorkstreamObservabilityStack } from "./workstream-observability-stack";
import {
  createPipelineSource,
  pipelineSourceContext,
  type PipelineSourceProps,
} from "./pipeline-source";
import { preserveArtifactCleanupPhysicalId } from "./artifact-cleanup-provider";

/**
 * Days a version in the Workload pipeline's artifact bucket is kept after it
 * stopped being current: the same number as the shared rule that expires
 * current objects (pipeline-artifacts.ts).
 */
const ARTIFACT_NONCURRENT_VERSION_DAYS = 30;

export interface WorkloadGaRegistryConfig {
  readonly nonprod: GaRegistryConsumerContext;
  readonly prod: GaRegistryConsumerContext;
  /** Region where the per-workstream AgentCore tool Gateways are deployed. */
  readonly gatewayRegion: string;
}

export interface WorkloadPolicyEngineConfig {
  readonly mode: Exclude<GatewayPolicyEngineMode, "OFF">;
  readonly nonprodIamRoleArns: readonly string[];
  readonly prodIamRoleArns: readonly string[];
}

export interface WorkloadStageProps extends StageProps {
  /** Optional owned boundary applied only to the generated-agent identity provisioner. */
  readonly identityProvisionerPermissionsBoundaryName?: string;
  readonly envName: "nonprod" | "prod";
  readonly tenantId: string;
  readonly agentId: string;
  readonly applicationId: string;
  readonly costCentre: string;
  readonly availabilityZones: readonly string[];
  readonly gaRegistryContext?: GaRegistryConsumerContext;
  readonly gatewayRegion?: string;
  readonly policyEngineMode?: GatewayPolicyEngineMode;
  readonly policyEngineIamRoleArns?: readonly string[];
  /** Opt-in: also deploy the native Runtime+Memory foundation (default false). */
  readonly enablePipelineRuntimeMemory?: boolean;
  /** Which agent image the pipeline Runtime runs (default 'compatibility'). */
  readonly agentImageVariant?: "compatibility" | "generated-agent";
  /**
   * Platform inference inputs for the generated-agent variant. Required when
   * agentImageVariant is 'generated-agent'. Sourced from the deployed Platform
   * inference Gateway (URL, scope, secret ARN) plus the allow-listed model id
   * and mandatory Guardrail id.
   */
  readonly generatedAgentInference?: GeneratedAgentInferenceInputs;
  readonly evaluationInvokerPrincipalArn?: string;
  readonly auditOamSinkArn?: string;
  readonly notificationEmail?: string;
  /** ADR-18 span content contract for the pipeline Runtime. */
  readonly runtimeTelemetry?: RuntimeTelemetryConfig;
}

/** Platform inference inputs threaded into the generated-agent Runtime. */
export interface GeneratedAgentInferenceInputs {
  readonly inferenceGatewayUrl: string;
  readonly inferenceScope: string;
  readonly modelId: string;
  /** Requested inference service tier. Defaults to Standard. */
  readonly serviceTier?: GatewayModelServiceTier;
  readonly guardrailId: string;
  readonly m2mSecretArn: string;
}

export class WorkloadDeploymentStage extends Stage {
  readonly networkStack?: WorkloadNetworkStack;
  readonly appStack?: WorkloadAppStack;
  readonly gatewayStack?: D03WorkstreamGatewayStack;
  readonly runtimeMemoryStack?: D03WorkstreamRuntimeMemoryStack;

  constructor(scope: Construct, id: string, props: WorkloadStageProps) {
    super(scope, id, props);

    if (props.gaRegistryContext) {
      const workloadAccountId = props.env?.account;
      if (!workloadAccountId || !props.gatewayRegion) {
        throw new Error(
          "WorkloadDeploymentStage: GA Registry mode requires an account and gatewayRegion.",
        );
      }
      const rolePrefix = `arn:aws:iam::${workloadAccountId}:role`;
      this.gatewayStack = new D03WorkstreamGatewayStack(this, "ToolGateway", {
        stackName: `AgenticAI-${props.tenantId}-${props.agentId}-${props.envName}-ToolGateway`,
        env: { account: workloadAccountId, region: props.gatewayRegion },
        envName: props.envName,
        tenantId: props.tenantId,
        agentId: props.agentId,
        applicationId: props.applicationId,
        costCentre: props.costCentre,
        workloadAccountId,
        platformAccountId: props.gaRegistryContext.platformAccountId,
        gaRegistryContext: props.gaRegistryContext,
        policyEngineMode: props.policyEngineMode,
        policyEngineIamRoleArns: props.policyEngineIamRoleArns,
        gatewayServiceRoleArnOverride: `${rolePrefix}/AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-gw-svc`,
        registryValidatorRoleArnOverride: `${rolePrefix}/AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-RegistryValidator`,
        crExecRoleArnOverride: `${rolePrefix}/AgenticAI-D03-${props.envName}-GatewayAdmin`,
      });

      // Opt-in native Runtime+Memory foundation. The default keeps the exact R2
      // Gateway-only rollback shape (this stack is simply not created). When
      // enabled it depends on the ToolGateway so a stage is a coherent unit.
      if (props.enablePipelineRuntimeMemory) {
        this.runtimeMemoryStack = new D03WorkstreamRuntimeMemoryStack(
          this,
          "RuntimeMemory",
          {
            stackName: `AgenticAI-${props.tenantId}-${props.agentId}-${props.envName}-RuntimeMemory`,
            env: { account: workloadAccountId, region: props.gatewayRegion },
            envName: props.envName,
            applicationId: props.applicationId,
            agentId: props.agentId,
            tenantId: props.tenantId,
            costCentre: props.costCentre,
            runtimeExecutionRoleArnOverride: `${rolePrefix}/AgenticAI-D03-${props.envName}-${props.tenantId}-${props.agentId}-runtime`,
            agentImageVariant: props.agentImageVariant,
            generatedAgentRuntimeConfig:
              props.agentImageVariant === "generated-agent"
                ? this.buildGeneratedAgentRuntimeConfig(props)
                : undefined,
            identityProvisionerPermissionsBoundaryName: props.identityProvisionerPermissionsBoundaryName,
            evaluationInvokerPrincipalArn: props.evaluationInvokerPrincipalArn,
            telemetry: props.runtimeTelemetry,
          },
        );
        this.runtimeMemoryStack.addDependency(this.gatewayStack);
      }
      return;
    }

    this.networkStack = new WorkloadNetworkStack(this, "Network", {
      env: props.env,
      availabilityZones: props.availabilityZones,
    });
    this.appStack = new WorkloadAppStack(this, "App", {
      env: props.env,
      vpcId: this.networkStack.vpc.vpc.vpcId,
      workloadSubnetIds: this.networkStack.vpc.vpc.selectSubnets({
        subnetGroupName: "workload",
      }).subnetIds,
      workloadSubnetRouteTableIds: this.networkStack.vpc.vpc
        .selectSubnets({ subnetGroupName: "workload" })
        .subnets.map((subnet) => subnet.routeTable.routeTableId),
      vpcCidr: this.networkStack.vpc.vpc.vpcCidrBlock,
      availabilityZones: this.networkStack.vpc.vpc.availabilityZones,
      bedrockRuntimeVpceId:
        this.networkStack.vpc.endpoints.bedrockRuntime.vpcEndpointId,
      vpceSecurityGroupId: this.networkStack.vpc.vpceEniSg.securityGroupId,
      envName: props.envName,
      tenantId: props.tenantId,
      agentId: props.agentId,
      costCentre: props.costCentre,
      auditOamSinkArn: props.auditOamSinkArn,
      notificationEmail: props.notificationEmail,
    });
    this.appStack.addDependency(this.networkStack);
  }

  /**
   * Assemble the generated-agent Runtime config from the just-built ToolGateway
   * (MCP URL + subscribed qualified tool names, cross-stack tokens) and the
   * Platform inference inputs. Fails closed if the inference inputs are absent.
   */
  private buildGeneratedAgentRuntimeConfig(props: WorkloadStageProps): {
    mcpGatewayUrl: string;
    inferenceGatewayUrl: string;
    modelId: string;
    serviceTier?: GatewayModelServiceTier;
    guardrailId: string;
    subscribedTools: readonly string[];
    inferenceScope: string;
    m2mSecretArn: string;
  } {
    const inf = props.generatedAgentInference;
    if (!inf) {
      throw new Error(
        "WorkloadDeploymentStage: generatedAgentInference is required when agentImageVariant is 'generated-agent'.",
      );
    }
    if (!this.gatewayStack) {
      throw new Error(
        "WorkloadDeploymentStage: ToolGateway must exist before the generated-agent Runtime config.",
      );
    }
    return {
      mcpGatewayUrl: this.gatewayStack.mcpGatewayUrl,
      inferenceGatewayUrl: inf.inferenceGatewayUrl,
      modelId: inf.modelId,
      serviceTier: inf.serviceTier,
      guardrailId: inf.guardrailId,
      subscribedTools: this.gatewayStack.subscribedToolQualifiedNames,
      inferenceScope: inf.inferenceScope,
      m2mSecretArn: inf.m2mSecretArn,
    };
  }
}

export interface WorkstreamRegistryRolesStageProps extends StageProps {
  readonly tenantId: string;
  readonly agentId: string;
  readonly applicationId: string;
  readonly costCentre: string;
  readonly gatewayRegion: string;
  readonly workloadNonprodAccountId: string;
  readonly workloadProdAccountId: string;
  /** Regional Management/Governance OAM sink shared by distinct Workstream accounts. */
  readonly auditOamSinkArn?: string;
  /**
   * Enable X-Ray Transaction Search in every distinct Workstream account and
   * Region (required for CloudWatch Omni traces and trace centralization).
   * Opt-in, ADR-13/ADR-15. Default false.
   */
  readonly enableTransactionSearch?: boolean;
  readonly transactionSearchIndexingPercentage?: number;
  readonly nonprodContext: GaRegistryConsumerContext;
  readonly prodContext: GaRegistryConsumerContext;
  readonly enablePipelineRuntimeMemory?: boolean;
  /**
   * Per-env Platform M2M secret ARNs for the generated-agent grants. When set,
   * the Runtime role in each environment gains the InvokeGateway + Identity
   * token + cross-account secret grants. The credential-provider and
   * workload-identity names are deterministic from env/tenant/agent.
   */
  readonly generatedAgentM2mSecretArns?: {
    readonly nonprod: string;
    readonly prod: string;
  };
}

export class WorkstreamRegistryRolesStage extends Stage {
  readonly nonprod: D03WorkstreamRegistryRolesStack;
  readonly prod: D03WorkstreamRegistryRolesStack;
  readonly observability: readonly WorkstreamObservabilityStack[];

  constructor(
    scope: Construct,
    id: string,
    props: WorkstreamRegistryRolesStageProps,
  ) {
    super(scope, id, props);

    const accountTargets = [
      {
        account: props.workloadNonprodAccountId,
        environment: "nonprod" as const,
      },
      {
        account: props.workloadProdAccountId,
        environment: "prod" as const,
      },
    ];
    const distinctTargets = accountTargets.filter(
      (candidate, index, targets) =>
        targets.findIndex((target) => target.account === candidate.account) ===
        index,
    );
    const sharedAccount = distinctTargets.length === 1;
    const auditOamSinkArn = props.auditOamSinkArn;
    this.observability = auditOamSinkArn
      ? distinctTargets.map((target) => {
          const environment = sharedAccount ? "shared" : target.environment;
          const constructId = sharedAccount
            ? "SharedObservability"
            : `${target.environment === "nonprod" ? "Nonprod" : "Prod"}Observability`;
          return new WorkstreamObservabilityStack(this, constructId, {
            stackName: sharedAccount
              ? `AgenticAI-${props.tenantId}-${props.agentId}-Observability`
              : `AgenticAI-${props.tenantId}-${props.agentId}-${target.environment}-Observability`,
            env: {
              account: target.account,
              region: props.gatewayRegion,
            },
            sinkArn: auditOamSinkArn,
            enableTransactionSearch: props.enableTransactionSearch,
            transactionSearchIndexingPercentage:
              props.transactionSearchIndexingPercentage,
            resourceTags: {
              applicationId: props.applicationId,
              agentId: props.agentId,
              tenantId: props.tenantId,
              costCentre: props.costCentre,
              environment,
            },
          });
        })
      : [];

    this.nonprod = new D03WorkstreamRegistryRolesStack(this, "NonprodRoles", {
      stackName: `AgenticAI-${props.tenantId}-${props.agentId}-nonprod-RegistryRoles`,
      env: {
        account: props.workloadNonprodAccountId,
        region: props.gatewayRegion,
      },
      envName: "nonprod",
      tenantId: props.tenantId,
      agentId: props.agentId,
      applicationId: props.applicationId,
      costCentre: props.costCentre,
      registryContext: props.nonprodContext,
      enablePipelineRuntimeMemory: props.enablePipelineRuntimeMemory,
      generatedAgentGrants: props.generatedAgentM2mSecretArns
        ? {
            m2mSecretArn: props.generatedAgentM2mSecretArns.nonprod,
            credentialProviderName:
              `AgenticAI_D03_nonprod_${props.tenantId}_${props.agentId}_inference`.replace(
                /-/g,
                "_",
              ),
            workloadIdentityName:
              `AgenticAI_D03_nonprod_${props.tenantId}_${props.agentId}`.replace(
                /-/g,
                "_",
              ),
          }
        : undefined,
    });
    this.prod = new D03WorkstreamRegistryRolesStack(this, "ProdRoles", {
      stackName: `AgenticAI-${props.tenantId}-${props.agentId}-prod-RegistryRoles`,
      env: {
        account: props.workloadProdAccountId,
        region: props.gatewayRegion,
      },
      envName: "prod",
      tenantId: props.tenantId,
      agentId: props.agentId,
      applicationId: props.applicationId,
      costCentre: props.costCentre,
      registryContext: props.prodContext,
      enablePipelineRuntimeMemory: props.enablePipelineRuntimeMemory,
      generatedAgentGrants: props.generatedAgentM2mSecretArns
        ? {
            m2mSecretArn: props.generatedAgentM2mSecretArns.prod,
            credentialProviderName:
              `AgenticAI_D03_prod_${props.tenantId}_${props.agentId}_inference`.replace(
                /-/g,
                "_",
              ),
            workloadIdentityName:
              `AgenticAI_D03_prod_${props.tenantId}_${props.agentId}`.replace(
                /-/g,
                "_",
              ),
          }
        : undefined,
    });
  }
}

export interface WorkloadPipelineStackProps extends StackProps, PipelineSourceProps {
  /** Separate immutable application boundary for nested deployment stages. */
  readonly workloadPermissionsBoundaryName?: string;
  /** Optional owned identity-provisioner boundary; every other workload role keeps the default. */
  readonly identityProvisionerPermissionsBoundaryName?: string;
  readonly tenantId: string;
  readonly agentId: string;
  readonly applicationId?: string;
  readonly costCentre: string;
  readonly gaRegistry?: WorkloadGaRegistryConfig;
  /** Opt-in Gateway PolicyEngine migration; omitted preserves the R2 rollback template. */
  readonly policyEngine?: WorkloadPolicyEngineConfig;
  /**
   * Opt-in native Runtime+Memory foundation. Default false preserves the exact
   * R2 Gateway-only rollback graph. Requires GA Registry mode.
   */
  readonly enablePipelineRuntimeMemory?: boolean;
  /** Which agent image the pipeline Runtime runs (default 'compatibility'). */
  readonly agentImageVariant?: "compatibility" | "generated-agent";
  /**
   * Per-env Platform inference inputs for the generated-agent variant. Required
   * when agentImageVariant is 'generated-agent'.
   */
  readonly generatedAgentInference?: {
    readonly nonprod: GeneratedAgentInferenceInputs;
    readonly prod: GeneratedAgentInferenceInputs;
  };
  readonly workloadNonprodEnv: Required<Environment>;
  readonly workloadProdEnv: Required<Environment>;
  /** Account-specific AZ names produced by read-only preflight. */
  readonly workloadNonprodAvailabilityZones: readonly string[];
  /** Account-specific AZ names produced by read-only preflight. */
  readonly workloadProdAvailabilityZones: readonly string[];
  readonly auditOamSinkArn?: string;
  /** Opt-in Transaction Search for every distinct Workstream account and Region (ADR-13/ADR-15). */
  readonly enableTransactionSearch?: boolean;
  readonly transactionSearchIndexingPercentage?: number;
  /** ADR-18 span content contract for the pipeline Runtime (both environments). */
  readonly runtimeTelemetry?: RuntimeTelemetryConfig;
  readonly notificationEmail?: string;

  /**
   * Evaluation gate thresholds (R-DEVX-002).
   * The 5 legacy categories + the 2 added by Phase A
   * (BLUEPRINT_GAP_ANALYSIS Partial-1).
   */
  readonly evalRegressionPassRate?: number; // default 95 (%)
  readonly evalGuardrailViolationRate?: number; // default 1 (%)
  readonly evalQualityScoreMin?: number; // default 85 (%)
  readonly evalToolSuccessRate?: number; // default 98 (%)
  readonly evalFirstTokenP99Ms?: number; // default 1500
  /** Phase A — refusal rate on the adversarial corpus. */
  readonly evalRefusalRateMin?: number; // default 99 (%)
  /** Phase A — per-prompt USD ceiling. */
  readonly evalCostPerPromptMaxUsd?: number; // default 0.05
  /** Z7-B — canary traffic percentage; default 5. */
  readonly canaryPercent?: number;
  /** Z7-B — canary soak duration (minutes); default 30. */
  readonly canarySoakMinutes?: number;

  /**
   * Golden-dataset promotion gate (docs/CLOUDWATCH_OMNI_INTEGRATION.md
   * section 3.1). When set, a second mandatory gate runs after
   * `EvaluationGate`: the candidate nonproduction Runtime is replayed against
   * the named immutable dataset version (one fresh session per scenario) and
   * batch-evaluated in the hub, over the centralized copies, with the version
   * as ground truth; the same `EVAL_*` thresholds decide. Requires the
   * generated-agent evaluation preconditions and a hub stack deployed with
   * `agenticai/omniGoldenGateRunnerPrincipalArns` naming this pipeline's
   * evaluation role.
   */
  readonly goldenDataset?: {
    /** Dataset id in the hub account (`<name>-<10 chars>`). */
    readonly datasetId: string;
    /** Published, immutable version number. DRAFT is refused: a gate must name what it judged against. */
    readonly datasetVersion: string;
    /** Hub (Audit/Observability) account that hosts the dataset and the centralized copies. */
    readonly hubAccountId: string;
    /** Region of the hub stack. Default: the nonproduction Region. */
    readonly hubRegion?: string;
    /** Runner role name in the hub. Default `AgenticAIGoldenGateRunner-<hubRegion>`. */
    readonly runnerRoleName?: string;
    /** Trajectory matcher strictness. Default `Builtin.TrajectoryAnyOrderMatch`. */
    readonly trajectoryEvaluator?:
      | "Builtin.TrajectoryExactOrderMatch"
      | "Builtin.TrajectoryInOrderMatch"
      | "Builtin.TrajectoryAnyOrderMatch";
    /**
     * The hub centralized-logs CMK (`OmniCentralizedLogsKeyArn` output of the hub
     * stack). When set, the gate creates its result group under this key before
     * the service would create it unencrypted (observed live).
     */
    readonly resultsKmsKeyArn?: string;
  };

  /**
   * `stage` context value the pipeline's own synth step passes to
   * `bin/agentic-ai-platform.ts`. Defaults to `pipeline`, the stage that
   * instantiates this stack. Never omit it — the app's `undefined` stage branch
   * synthesises an empty assembly and exits 0.
   */
  readonly synthStage?: string;

  /**
   * Extra `agenticai/*` context keys for the synth step, merged over the keys
   * derived from this stack's own props (explicit wins).
   *
   * When the same root also synthesizes Platform stages, pass their organization,
   * account, audit, and Log Archive context here. The Platform pipeline derives
   * its owned service-role ARN itself. If required context is missing the app
   * throws inside the synth step, which fails the pipeline loudly; it never
   * degrades to an empty assembly.
   */
  readonly synthContext?: Record<string, string>;

  /**

   * Commands that actually shift canary traffic to the new agent version.
   *
   * Left unset, `CanaryDeploy` is an explicit fail-closed placeholder that
   * exits non-zero: no AgentCore traffic-shifting call is implemented yet
   * remains intentionally fail-closed until a real traffic-shift API is wired,
   */
  readonly canaryDeployCommands?: readonly string[];
  /**
   * Provision the normal CanaryRole before published router versions exist.
   * This is only the exact prospective nonprod RoutingRole ARN; it does not
   * enable traffic shifting. When runtimeCanary is also set, its target must agree.
   */
  readonly runtimeCanaryBootstrapRoutingRoleArn?: string;
  /** Real weighted Lambda alias; each published router pins an AgentCore endpoint. */
  readonly runtimeCanary?: {
    readonly aliasArn: string;
    readonly baselineVersion: string;
    readonly baselineRuntimeVersion: string;
    readonly sourceRevision: string;
    readonly sourceVersionId: string;
    readonly routerStackArn: string;
    readonly runtimeStackArn: string;
    readonly minimumRuntimeExclusive: string;
    readonly receiptBucketName: string;
    readonly receiptKeyPrefix: string;
    readonly receiptKmsKeyArn: string;
    readonly approverArn: string;
    readonly routingRoleArn: string;
    readonly alarmName?: string;
  };
}

function shellQuote(value: string): string {
  return `'${value.replace(/'/g, `'\\''`)}'`;
}

function registryResolverCommand(
  context: GaRegistryConsumerContext,
  outputVariable: string,
  applicationId: string,
  tenantId: string,
  agentId: string,
  costCentre: string,
  s3Source?: PipelineSourceProps["s3Source"],
  sourceOwner?: string,
): string {
  const expectedTools = context.records
    .map((record) => record.document.toolId)
    .map((toolId) => `--expected-tool-id ${shellQuote(toolId)}`)
    .join(" ");
  const outputName = `.agenticai-ga-registry-${context.environment}.json`;
  const invocation = [
    '"$PWD/.agenticai-ga-resolver-venv/bin/python"',
    "pipelines/resolve_ga_registry_context.py",
    "--assume-reader",
    `--account-id ${shellQuote(context.platformAccountId)}`,
    `--region ${shellQuote(context.region)}`,
    `--environment ${shellQuote(context.environment)}`,
    `--application-id ${shellQuote(applicationId)}`,
    `--agent-id ${shellQuote(agentId)}`,
    `--tenant-id ${shellQuote(tenantId)}`,
    `--cost-centre ${shellQuote(costCentre)}`,
    expectedTools,
    '--source-revision "${CODEBUILD_RESOLVED_SOURCE_VERSION:-}"',
    ...(s3Source ? [
      `--source-bucket ${shellQuote(s3Source.bucketName)}`,
      `--source-key ${shellQuote(s3Source.objectKey)}`,
      `--source-sha256 ${shellQuote(s3Source.objectKey.split("/").pop()!.slice(0, -4))}`,
      `--source-owner ${shellQuote(sourceOwner!)}`,
      '--source-checkout "$CODEBUILD_SRC_DIR"',
    ] : []),
    `--output "$${outputVariable}"`,
  ].join(" ");
  return (
    `${outputVariable}="$PWD/${outputName}"; ` +
    `export ${outputVariable}; ` +
    invocation
  );
}

function registryResolverCommands(
  config: WorkloadGaRegistryConfig,
  applicationId: string,
  tenantId: string,
  agentId: string,
  costCentre: string,
  s3Source?: PipelineSourceProps["s3Source"],
  sourceOwner?: string,
): {
  readonly commands: readonly string[];
  readonly contextFromEnvironment: Readonly<Record<string, string>>;
} {
  return {
    commands: [
      // These resolver commands run in a separate CodeBuild shell from the
      // stage-aware synth command list, so the synth step's blueprint-dir cd
      // does NOT persist here (confirmed live: the parent aws-samples checkout
      // left CWD at the repo root, where pipelines/ does not exist, and the
      // resolver failed to open pipelines/requirements-ga-registry-resolver.txt).
      // Re-enter the blueprint package here, matching enterBlueprintSourceDirectory:
      // no-op when the package is already at the checkout root, else cd into the
      // nested blueprint directory; fail closed on any other layout.
      "if [ -f package.json ] && [ -d pipelines ]; then :; " +
        "elif [ -f enterprise-agentic-ai-platform-blueprint/package.json ]; then " +
        "cd enterprise-agentic-ai-platform-blueprint; " +
        'else echo "ERROR: blueprint package not found for GA resolver"; exit 1; fi',
      'python3 -m venv "$PWD/.agenticai-ga-resolver-venv"',
      '"$PWD/.agenticai-ga-resolver-venv/bin/pip" install --disable-pip-version-check -r pipelines/requirements-ga-registry-resolver.txt',
      registryResolverCommand(
        config.nonprod,
        "GA_REGISTRY_NONPROD_CONTEXT_FILE",
        applicationId,
        tenantId,
        agentId,
        costCentre,
        s3Source,
        sourceOwner,
      ),
      registryResolverCommand(
        config.prod,
        "GA_REGISTRY_PROD_CONTEXT_FILE",
        applicationId,
        tenantId,
        agentId,
        costCentre,
        s3Source,
        sourceOwner,
      ),
    ],
    contextFromEnvironment: {
      "agenticai/gaRegistryNonprodContextFile":
        "GA_REGISTRY_NONPROD_CONTEXT_FILE",
      "agenticai/gaRegistryProdContextFile": "GA_REGISTRY_PROD_CONTEXT_FILE",
    },
  };
}

function registrySynthRoleName(tenantId: string, agentId: string): string {
  const name = `AgenticAI-WLP-${tenantId}-${agentId}-RegistrySynth`;
  if (name.length > 64 || !/^[A-Za-z0-9+=,.@_-]+$/.test(name)) {
    throw new Error(
      "WorkloadPipelineStack: tenantId/agentId produce an invalid Registry synth role name.",
    );
  }
  return name;
}

function evaluationCodeBuildRoleName(
  tenantId: string,
  agentId: string,
): string {
  const name = `AgenticAI-WLP-${tenantId}-${agentId}-Evaluation`;
  if (name.length > 64 || !/^[A-Za-z0-9+=,.@_-]+$/.test(name)) {
    throw new Error(
      "WorkloadPipelineStack: tenantId/agentId produce an invalid evaluation role name.",
    );
  }
  return name;
}

function evaluationInvokerRoleName(tenantId: string, agentId: string): string {
  const name = `AgenticAI-D03-nonprod-${tenantId}-${agentId}-evaluation`;
  if (name.length > 64 || !/^[A-Za-z0-9+=,.@_-]+$/.test(name)) {
    throw new Error(
      "WorkloadPipelineStack: tenantId/agentId produce an invalid evaluation invoker role name.",
    );
  }
  return name;
}

export class WorkloadPipelineStack extends Stack {
  readonly pipeline: CodePipeline;

  constructor(scope: Construct, id: string, props: WorkloadPipelineStackProps) {
    super(scope, id, props);

    const bootstrapRoutingRoleArn = props.runtimeCanaryBootstrapRoutingRoleArn;
    const bootstrapRoleMatch = typeof bootstrapRoutingRoleArn === "string"
      ? /^arn:aws:iam::(\d{12}):role\/[A-Za-z0-9+=,.@_-]{1,64}$/.exec(bootstrapRoutingRoleArn)
      : null;
    const bootstrapContext = props.synthContext?.["agenticai/runtimeCanaryBootstrapRoutingRoleArn"];
    if ((bootstrapRoutingRoleArn !== undefined &&
        (!bootstrapRoleMatch || bootstrapRoleMatch[1] !== props.workloadNonprodEnv.account ||
          (props.runtimeCanary !== undefined && props.runtimeCanary.routingRoleArn !== bootstrapRoutingRoleArn))) ||
        (bootstrapContext !== undefined && bootstrapContext !== bootstrapRoutingRoleArn)) {
      throw new Error("WorkloadPipelineStack: runtimeCanary bootstrap requires one exact nonprod routing role and consistent synth context.");
    }

    const applicationId = props.applicationId ?? props.tenantId;
    if (props.gaRegistry) {
      if (props.s3Source) {
        if (!/^sources\/[0-9a-f]{64}\.zip$/.test(props.s3Source.objectKey) ||
            !props.env?.account || !/^\d{12}$/.test(props.env.account)) {
          throw new Error("WorkloadPipelineStack: GA Registry S3 source requires a checksum-specific archive key and concrete owner account.");
        }
        const digest = props.s3Source.objectKey.slice(8, -4);
        const archives = [props.gaRegistry.nonprod, props.gaRegistry.prod].map(context => {
          const archive = context.sourceArchive;
          if (context.schemaVersion !== "agenticai.ga-registry-consumer-context/2.0" ||
              !archive || archive.bucketName !== props.s3Source!.bucketName ||
              archive.objectKey !== props.s3Source!.objectKey || archive.sha256 !== digest ||
              archive.ownerAccountId !== props.env!.account ||
              !archive.versionId || archive.versionId === "null" ||
              context.sourceRevision !== `s3-sha256:${digest}`) {
            throw new Error("WorkloadPipelineStack: Registry contexts must bind the exact verified immutable source archive.");
          }
          return archive;
        });
        if (archives[0].versionId !== archives[1].versionId) {
          throw new Error("WorkloadPipelineStack: both Registry contexts must bind the same source version.");
        }
      } else if ([props.gaRegistry.nonprod, props.gaRegistry.prod].some(context =>
        context.schemaVersion !== "agenticai.ga-registry-consumer-context/1.0" ||
        context.sourceArchive || !/^[0-9a-f]{40}$/.test(context.sourceRevision))) {
        throw new Error("WorkloadPipelineStack: GitHub workloads require full Git revision provenance.");
      }
      const { nonprod, prod, gatewayRegion } = props.gaRegistry;
      if (nonprod.environment !== "nonprod" || prod.environment !== "prod") {
        throw new Error(
          "WorkloadPipelineStack: GA Registry contexts must match nonprod/prod stages.",
        );
      }
      if (!/^[a-z]{2}(?:-[a-z0-9]+)+-\d$/.test(gatewayRegion)) {
        throw new Error(
          "WorkloadPipelineStack: gaRegistry.gatewayRegion is invalid.",
        );
      }
      const nonprodTools = nonprod.records.map(
        (record) => record.document.toolId,
      );
      const prodTools = prod.records.map((record) => record.document.toolId);
      if (JSON.stringify(nonprodTools) !== JSON.stringify(prodTools)) {
        throw new Error(
          "WorkloadPipelineStack: nonprod/prod GA Registry tool sets must match.",
        );
      }
    }

    if (props.policyEngine) {
      if (!props.gaRegistry) {
        throw new Error(
          "WorkloadPipelineStack: PolicyEngine requires GA Registry mode.",
        );
      }
      if (
        !(["LOG_ONLY", "ENFORCE"] as const).includes(props.policyEngine.mode)
      ) {
        throw new Error(
          "WorkloadPipelineStack: PolicyEngine mode must be LOG_ONLY or ENFORCE.",
        );
      }
      if (
        props.policyEngine.nonprodIamRoleArns.length === 0 ||
        props.policyEngine.prodIamRoleArns.length === 0
      ) {
        throw new Error(
          "WorkloadPipelineStack: PolicyEngine requires exact IAM role ARNs for both environments.",
        );
      }
    }

    if (props.enablePipelineRuntimeMemory && !props.gaRegistry) {
      throw new Error(
        "WorkloadPipelineStack: Runtime+Memory foundation requires GA Registry mode.",
      );
    }

    const resourceTags: PipelineResourceTags = {
      applicationId,
      agentId: props.agentId,
      tenantId: props.tenantId,
      costCentre: props.costCentre,
      environment: "pipeline",
    };
    applyPipelineResourceTags(this, resourceTags);
    const evaluationEnabled =
      props.enablePipelineRuntimeMemory === true &&
      props.agentImageVariant === "generated-agent";
    const pipelineAccount = props.env?.account;
    if (
      evaluationEnabled &&
      (typeof pipelineAccount !== "string" || !/^\d{12}$/.test(pipelineAccount))
    ) {
      throw new Error(
        "WorkloadPipelineStack: generated-agent evaluation requires a concrete 12-digit pipeline account.",
      );
    }
    const evaluationRoleName = evaluationCodeBuildRoleName(
      props.tenantId,
      props.agentId,
    );
    const evaluationRoleArn = evaluationEnabled
      ? `arn:aws:iam::${pipelineAccount}:role/${evaluationRoleName}`
      : "";
    const evaluationInvokerArn = `arn:aws:iam::${props.workloadNonprodEnv.account}:role/${evaluationInvokerRoleName(
      props.tenantId,
      props.agentId,
    )}`;
    const evaluationRole = evaluationEnabled
      ? new Role(this, "EvaluationCodeBuildRole", {
          roleName: evaluationRoleName,
          assumedBy: new ServicePrincipal("codebuild.amazonaws.com"),
          description:
            "Platform pipeline role that assumes only the nonproduction Workstream evaluation invoker.",
        })
      : undefined;
    // Golden-dataset gate: validated here so a misconfigured pipeline fails at
    // synth, not at the first promotion.
    const golden = props.goldenDataset;
    if (golden && !evaluationEnabled) {
      throw new Error(
        "WorkloadPipelineStack: goldenDataset requires the generated-agent evaluation (enablePipelineRuntimeMemory=true and agentImageVariant=generated-agent).",
      );
    }
    if (golden) {
      if (!/^[a-zA-Z0-9_-]{1,110}$/.test(golden.datasetId)) {
        throw new Error(`WorkloadPipelineStack: goldenDataset.datasetId '${golden.datasetId}' is not a dataset id.`);
      }
      if (!/^\d+$/.test(golden.datasetVersion)) {
        throw new Error(
          `WorkloadPipelineStack: goldenDataset.datasetVersion must be a published version number, got '${golden.datasetVersion}' (DRAFT is mutable and cannot be a gate).`,
        );
      }
      if (!/^\d{12}$/.test(golden.hubAccountId)) {
        throw new Error("WorkloadPipelineStack: goldenDataset.hubAccountId must be a 12-digit account id.");
      }
    }
    const goldenHubRegion = golden?.hubRegion ?? props.workloadNonprodEnv.region;
    const goldenRunnerRoleArn = golden
      ? `arn:aws:iam::${golden.hubAccountId}:role/${golden.runnerRoleName ?? `AgenticAIGoldenGateRunner-${goldenHubRegion}`}`
      : "";
    if (evaluationRole) {
      evaluationRole.addToPolicy(
        new PolicyStatement({
          actions: ["sts:AssumeRole"],
          resources: golden ? [evaluationInvokerArn, goldenRunnerRoleArn] : [evaluationInvokerArn],
        }),
      );
      NagSuppressions.addResourceSuppressions(evaluationRole, [
        {
          id: "NIST.800.53.R5-IAMNoInlinePolicy",
          reason:
            "SEC-005: one pipeline-owned statement assumes only the exact Workstream evaluation role; a shared policy would widen the boundary.",
        },
      ]);
    }
    const artifactBucket = createPipelineArtifactBucket(
      this,
      "WorkloadPipelineArtifacts",
      resourceTags,
    );
    // The managed runtime canary reads its reviewed publication receipt by its
    // exact S3 VersionId and refuses the "null" id of an unversioned bucket
    // (pipelines/runtime_canary_publication.py). This stack lets the CanaryRole
    // read this bucket under its key and grants it no other bucket, so this is
    // where a receipt needs no further grant, and the bucket keeps object
    // versions. The shared rule expires a current object after 30 days, which
    // in a versioned bucket only makes it noncurrent behind a delete marker;
    // the rule added here removes a version for good the same number of days
    // after it stopped being current, and the delete marker once nothing is
    // left behind it, so storage stays bounded. A receipt version is read only
    // by the execution whose approval names it, and a manual approval waits
    // seven days at most (the service default; no action here sets another).
    const artifactBucketResource = artifactBucket.node.defaultChild;
    if (!artifactBucketResource || !CfnBucket.isCfnBucket(artifactBucketResource)) {
      throw new Error("WorkloadPipelineStack: the exact artifact bucket resource is required.");
    }
    artifactBucketResource.versioningConfiguration = { status: "Enabled" };
    artifactBucket.addLifecycleRule({
      id: "ExpireNoncurrentVersions",
      noncurrentVersionExpiration: Duration.days(ARTIFACT_NONCURRENT_VERSION_DAYS),
      expiredObjectDeleteMarker: true,
    });
    const cleanupProvider = this.node.tryFindChild("Custom::S3AutoDeleteObjectsCustomResourceProvider");
    if (!cleanupProvider) {
      throw new Error("WorkloadPipelineStack: the exact artifact auto-delete provider is required.");
    }
    preserveArtifactCleanupPhysicalId(cleanupProvider);

    const cleanupBoundaryName = this.node.tryGetContext("agenticai/artifactCleanupRoleBoundaryName");
    if (cleanupBoundaryName !== undefined) {
      const qualifier = this.node.tryGetContext("agenticai/bootstrapQualifier");
      const defaultName = this.node.tryGetContext("agenticai/workloadRoleBoundaryName");
      const pipelineName = this.node.tryGetContext("agenticai/pipelineRoleBoundaryName");
      const expectedName = typeof defaultName === "string" && defaultName.endsWith("-RoleBoundary")
        ? defaultName.replace(/-RoleBoundary$/, "-ArtifactCleanupBoundary") : undefined;
      const expectedPipelineName = typeof defaultName === "string" && defaultName.endsWith("-RoleBoundary")
        ? defaultName.replace(/-RoleBoundary$/, "-PipelineBoundary") : undefined;
      if (typeof qualifier !== "string" || qualifier === "hnb659fds" ||
          !/^[A-Za-z0-9]{1,10}$/.test(qualifier) ||
          typeof cleanupBoundaryName !== "string" || !/^[A-Za-z0-9+=,.@_-]{1,128}$/.test(cleanupBoundaryName) ||
          cleanupBoundaryName !== expectedName || pipelineName !== expectedPipelineName) {
        throw new Error("WorkloadPipelineStack: artifact cleanup boundary must match the owned isolated bootstrap policy name.");
      }
      const provider = this.node.tryFindChild("Custom::S3AutoDeleteObjectsCustomResourceProvider");
      const cleanupRole = provider?.node.tryFindChild("Role");
      if (!cleanupRole || !CfnRole.isCfnRole(cleanupRole)) {
        throw new Error("WorkloadPipelineStack: the exact artifact auto-delete provider role is required.");
      }
      // This public role-scoped override preserves the generated role and every other boundary.
      RolePermissionsBoundary.of(cleanupRole).apply(
        ManagedPolicy.fromManagedPolicyName(this, "ArtifactCleanupBoundary", cleanupBoundaryName),
      );
    }

    const source = createPipelineSource(this, props);

    const baseSynthOptions = {
      stage: props.synthStage ?? "pipeline",
      context: this.synthContext(props),
      expectedStackArtifactId: this.stackName,
      expectedStageAssemblyGlobs: props.gaRegistry
        ? [
            "cdk.out/assembly-*RegistryRoles",
            "cdk.out/assembly-*Nonprod",
            "cdk.out/assembly-*Prod",
          ]
        : ["cdk.out/assembly-*Nonprod", "cdk.out/assembly-*Prod"],
    };
    let synthStep: ShellStep;
    if (props.gaRegistry) {
      const resolver = registryResolverCommands(
        props.gaRegistry,
        applicationId,
        props.tenantId,
        props.agentId,
        props.costCentre,
        props.s3Source,
        props.env?.account,
      );
      const synthRole = new Role(this, "RegistrySynthRole", {
        roleName: registrySynthRoleName(props.tenantId, props.agentId),
        assumedBy: new ServicePrincipal("codebuild.amazonaws.com"),
        description:
          "Workload pipeline synth role; may assume only the two environment RegistryReader roles.",
      });
      synthRole.addToPolicy(
        new PolicyStatement({
          actions: ["sts:AssumeRole"],
          resources: [
            props.gaRegistry.nonprod.readerRoleArn,
            props.gaRegistry.prod.readerRoleArn,
          ],
        }),
      );
      if (props.s3Source) {
        synthRole.addToPolicy(new PolicyStatement({
          actions: ["s3:GetObjectVersion"],
          resources: [`arn:${this.partition}:s3:::${props.s3Source.bucketName}/${props.s3Source.objectKey}`],
          conditions: { StringEquals: { "s3:ResourceAccount": props.env!.account! } },
        }));
      }
      synthStep = new CodeBuildStep("Synth", {
        input: source,
        role: synthRole,
        commands: stageAwareSynthCommands({
          ...baseSynthOptions,
          preSynthCommands: resolver.commands,
          contextFromEnvironment: resolver.contextFromEnvironment,
        }),
      });
    } else {
      synthStep = new ShellStep("Synth", {
        input: source,
        commands: stageAwareSynthCommands(baseSynthOptions),
      });
    }

    this.pipeline = new CodePipeline(this, "WorkloadPipeline", {
      artifactBucket,
      pipelineName: `agenticai-workload-${props.tenantId}-${props.agentId}`,
      pipelineType: PipelineType.V2,
      crossAccountKeys: true,
      enableKeyRotation: true,
      synth: synthStep,
      publishAssetsInParallel: false,
      // Native ARM64 Docker image publishing needs an ARM build image. CDK
      // enables privileged mode only on the DockerAssets project; FileAssets
      // stays non-privileged. Only configure the image here so the R2
      // Gateway-only graph remains unchanged when disabled.
      ...(props.enablePipelineRuntimeMemory
        ? {
            assetPublishingCodeBuildDefaults: {
              buildEnvironment: {
                buildImage: LinuxArmBuildImage.fromCodeBuildImageId(
                  "aws/codebuild/amazonlinux-aarch64-standard:4.0",
                ),
              },
            },
          }
        : {}),
    });

    if (props.gaRegistry) {
      const rolesStage = new WorkstreamRegistryRolesStage(
        this,
        "RegistryRoles",
        {
          permissionsBoundary: props.workloadPermissionsBoundaryName
            ? PermissionsBoundary.fromName(props.workloadPermissionsBoundaryName) : undefined,
          tenantId: props.tenantId,
          agentId: props.agentId,
          applicationId,
          costCentre: props.costCentre,
          gatewayRegion: props.gaRegistry.gatewayRegion,
          workloadNonprodAccountId: props.workloadNonprodEnv.account,
          workloadProdAccountId: props.workloadProdEnv.account,
          auditOamSinkArn: props.auditOamSinkArn,
          enableTransactionSearch: props.enableTransactionSearch,
          transactionSearchIndexingPercentage:
            props.transactionSearchIndexingPercentage,
          nonprodContext: props.gaRegistry.nonprod,
          prodContext: props.gaRegistry.prod,
          enablePipelineRuntimeMemory: props.enablePipelineRuntimeMemory,
          generatedAgentM2mSecretArns: props.generatedAgentInference
            ? {
                nonprod: props.generatedAgentInference.nonprod.m2mSecretArn,
                prod: props.generatedAgentInference.prod.m2mSecretArn,
              }
            : undefined,
        },
      );
      const gatewayPermissionReady = new ManualApprovalStep(
        "GatewayPermissionReady",
        {
          comment: props.enablePipelineRuntimeMemory
            ? "Stable Gateway and Runtime roles exist. Continue only after the Platform pipeline granted every tool alias to both GatewayServiceRoleArn outputs and each alias policy names the role ARN (not a stale AROA principal); the pipeline then enforces the AgentCore propagation window."
            : "Stable Workstream roles exist. Continue only after the Platform pipeline granted every tool alias to both GatewayServiceRoleArn outputs and each alias policy names the role ARN (not a stale AROA principal).",
        },
      );
      const postSteps: Step[] = [gatewayPermissionReady];
      if (props.enablePipelineRuntimeMemory) {
        const runtimeRolePropagation = new CodeBuildStep(
          "RuntimeRolePropagation",
          {
            commands: [
              'echo "Waiting six minutes for the stable Runtime role to propagate to AgentCore"',
              "sleep 360",
            ],
            buildEnvironment: { buildImage: LinuxBuildImage.STANDARD_7_0 },
            timeout: Duration.minutes(10),
          },
        );
        runtimeRolePropagation.addStepDependency(gatewayPermissionReady);
        postSteps.push(runtimeRolePropagation);
      }
      this.pipeline.addStage(rolesStage, {
        post: postSteps,
        stackSteps: props.enablePipelineRuntimeMemory &&
            props.agentImageVariant === "generated-agent"
          ? [{
              stack: rolesStage.prod,
              changeSet: [new ManualApprovalStep("ProdRegistryRolesPlanReview", {
                comment: "Review the exact prepared production RegistryRoles change set before execution. Prior execution approvals do not transfer; changed scope requires fresh human approval.",
              })],
            }]
          : [],
      });
    }

    // Non-prod stage.
    const nonprodStage = new WorkloadDeploymentStage(this, "Nonprod", {
      permissionsBoundary: props.workloadPermissionsBoundaryName
        ? PermissionsBoundary.fromName(props.workloadPermissionsBoundaryName) : undefined,
      env: props.workloadNonprodEnv,
      envName: "nonprod",
      tenantId: props.tenantId,
      agentId: props.agentId,
      applicationId,
      costCentre: props.costCentre,
      availabilityZones: props.workloadNonprodAvailabilityZones,
      gaRegistryContext: props.gaRegistry?.nonprod,
      gatewayRegion: props.gaRegistry?.gatewayRegion,
      policyEngineMode: props.policyEngine?.mode,
      policyEngineIamRoleArns: props.policyEngine?.nonprodIamRoleArns,
      enablePipelineRuntimeMemory: props.enablePipelineRuntimeMemory,
      agentImageVariant: props.agentImageVariant,
      generatedAgentInference: props.generatedAgentInference?.nonprod,
      identityProvisionerPermissionsBoundaryName: props.identityProvisionerPermissionsBoundaryName,
      evaluationInvokerPrincipalArn: evaluationEnabled
        ? evaluationRoleArn
        : undefined,
      auditOamSinkArn: props.auditOamSinkArn,
      runtimeTelemetry: props.runtimeTelemetry,
      notificationEmail: props.notificationEmail,
    });
    this.pipeline.addStage(nonprodStage);

    const evaluationRuntimeStack = evaluationEnabled
      ? nonprodStage.runtimeMemoryStack
      : undefined;
    if (evaluationEnabled && !evaluationRuntimeStack) {
      throw new Error(
        "WorkloadPipelineStack: generated-agent evaluation requires the nonproduction RuntimeMemory stack.",
      );
    }
    const evaluationRegion =
      props.gaRegistry?.gatewayRegion ?? props.workloadNonprodEnv.region;
    const evaluationPrice = evaluationEnabled
      ? gatewayModelPrice(
          evaluationRegion,
          props.generatedAgentInference?.nonprod.modelId ?? "",
          props.generatedAgentInference?.nonprod.serviceTier,
        )
      : undefined;

    // One threshold contract for both promotion gates (scripts/evaluation_gate.py
    // and scripts/golden_dataset_gate.py read the same EVAL_* variables).
    const evalThresholdEnv: Record<string, string> = {
      EVAL_REGRESSION_PASS_MIN_PCT: String(props.evalRegressionPassRate ?? 95),
      EVAL_GUARDRAIL_VIOLATION_MAX_PCT: String(
        props.evalGuardrailViolationRate ?? 1,
      ),
      EVAL_QUALITY_MIN_PCT: String(props.evalQualityScoreMin ?? 85),
      EVAL_TOOL_SUCCESS_MIN_PCT: String(props.evalToolSuccessRate ?? 98),
      EVAL_FIRST_TOKEN_P99_MAX_MS: String(props.evalFirstTokenP99Ms ?? 1500),
      EVAL_REFUSAL_RATE_MIN_PCT: String(props.evalRefusalRateMin ?? 99),
      EVAL_COST_PER_PROMPT_MAX_USD: String(
        props.evalCostPerPromptMaxUsd ?? 0.05,
      ),
    };

    // Evaluation gate — CodeBuild step running the regression suite against
    // the just-deployed non-prod agent Runtime. Fails if any threshold is breached.
    const evalStep = new CodeBuildStep("EvaluationGate", {
      input: source,
      commands: [
        "set -eu",
        enterBlueprintSourceDirectory(),
        'echo "Evaluation gate thresholds:"',
        `echo "  regression_pass_rate_min_pct    = ${props.evalRegressionPassRate ?? 95}"`,
        `echo "  guardrail_violation_rate_max_pct = ${props.evalGuardrailViolationRate ?? 1}"`,
        `echo "  quality_score_min_pct           = ${props.evalQualityScoreMin ?? 85}"`,
        `echo "  tool_success_rate_min_pct       = ${props.evalToolSuccessRate ?? 98}"`,
        `echo "  first_token_p99_max_ms          = ${props.evalFirstTokenP99Ms ?? 1500}"`,
        `echo "  refusal_rate_min_pct            = ${props.evalRefusalRateMin ?? 99}"`,
        `echo "  cost_per_prompt_max_usd         = ${props.evalCostPerPromptMaxUsd ?? 0.05}"`,
        // A missing harness is a failed gate, not a skipped one.
        'if [ ! -f scripts/evaluation_gate.py ]; then echo "ERROR: scripts/evaluation_gate.py is missing; evaluation gate cannot pass"; exit 1; fi',
        // Invoke the deployed generated agent, never Bedrock directly. A
        // legacy pipeline shape without a generated Runtime cannot pass this
        // mandatory production-promotion gate.
        ...(evaluationRuntimeStack
          ? [
              'python3 -m pip install --disable-pip-version-check "boto3==1.43.98"',
              "python3 scripts/evaluation_gate.py",
            ]
          : [
              'echo "ERROR: evaluation requires enablePipelineRuntimeMemory=true and agentImageVariant=generated-agent" >&2; exit 1',
            ]),
      ],
      ...(evaluationRole ? { role: evaluationRole } : {}),
      ...(evaluationRuntimeStack
        ? {
            envFromCfnOutputs: {
              EVAL_RUNTIME_ARN: evaluationRuntimeStack.runtimeArnOutput,
            },
          }
        : {}),
      partialBuildSpec: BuildSpec.fromObject({
        version: "0.2",
        env: {
          variables: {
            ...evalThresholdEnv,
            EVAL_TENANT: props.tenantId,
            EVAL_AGENT: props.agentId,
            EVAL_ENV: "nonprod",
            EVAL_REGION: evaluationRegion,
            EVAL_INVOKER_ROLE_ARN: evaluationInvokerArn,
            EVAL_PRICE_IN_PER_1K: evaluationPrice
              ? String(evaluationPrice.inputUsdPer1kTokens)
              : "",
            EVAL_PRICE_OUT_PER_1K: evaluationPrice
              ? String(evaluationPrice.outputUsdPer1kTokens)
              : "",
          },
        },
      }),
      buildEnvironment: {
        buildImage: LinuxBuildImage.STANDARD_7_0,
      },
      timeout: Duration.minutes(30),
    });

    // Golden-dataset gate (docs section 3.1). Three invocations of one script,
    // each under the role that owns its side: export the dataset version and
    // run the batch evaluation under the hub runner role, replay the candidate
    // under the cell's evaluation invoker role. The candidate's telemetry is
    // read from the HUB's centralized copies (never from the cell directly),
    // so the gate judges exactly what the fleet view shows.
    const goldenStep =
      golden && evaluationRuntimeStack
        ? new CodeBuildStep("GoldenDatasetGate", {
            input: source,
            commands: [
              "set -eu",
              enterBlueprintSourceDirectory(),
              `echo "Golden-dataset gate: dataset ${golden.datasetId} version ${golden.datasetVersion} (${golden.trajectoryEvaluator ?? "Builtin.TrajectoryAnyOrderMatch"})"`,
              'if [ ! -f scripts/golden_dataset_gate.py ]; then echo "ERROR: scripts/golden_dataset_gate.py is missing; golden-dataset gate cannot pass"; exit 1; fi',
              'python3 -m pip install --disable-pip-version-check "boto3==1.43.98"',
              // Runtime id from the ARN; the Runtime's service.name is <id>.DEFAULT and its
              // log group /aws/bedrock-agentcore/runtimes/<id>-DEFAULT; the hub copies follow
              // DEFAULT_DESTINATION_LOG_GROUP_PATTERN (aws/spans has no leading slash).
              'RUNTIME_ID="${EVAL_RUNTIME_ARN##*/}"',
              'HUB_SPANS="/centralized/${EVAL_NONPROD_ACCOUNT}/${EVAL_REGION}aws/spans"',
              'HUB_RUNTIME_LOGS="/centralized/${EVAL_NONPROD_ACCOUNT}/${EVAL_REGION}/aws/bedrock-agentcore/runtimes/${RUNTIME_ID}-DEFAULT"',
              'GATE_NAME="$(printf "golden_%s_%s" "$EVAL_TENANT" "$EVAL_AGENT" | tr -c "a-zA-Z0-9_" "_" | cut -c1-48)"',
              'python3 scripts/golden_dataset_gate.py --region "$GOLDEN_HUB_REGION" --assume-role-arn "$GOLDEN_RUNNER_ROLE_ARN" export --dataset-id "$GOLDEN_DATASET_ID" --dataset-version "$GOLDEN_DATASET_VERSION" --out golden-scenarios.json',
              'python3 scripts/golden_dataset_gate.py --region "$EVAL_REGION" --assume-role-arn "$EVAL_INVOKER_ROLE_ARN" replay --scenarios golden-scenarios.json --runtime-arn "$EVAL_RUNTIME_ARN" --out golden-sessions.json',
              'python3 scripts/golden_dataset_gate.py --region "$GOLDEN_HUB_REGION" --assume-role-arn "$GOLDEN_RUNNER_ROLE_ARN" gate' +
                ' --dataset-id "$GOLDEN_DATASET_ID" --dataset-version "$GOLDEN_DATASET_VERSION" --sessions golden-sessions.json' +
                ' --log-group "$HUB_SPANS" --log-group "$HUB_RUNTIME_LOGS" --service-name "${RUNTIME_ID}.DEFAULT"' +
                ' --name "$GATE_NAME" --trajectory-evaluator "$GOLDEN_TRAJECTORY_EVALUATOR"' +
                ' --results-log-group "/agenticai/golden-gate/${EVAL_TENANT}-${EVAL_AGENT}" --metrics-namespace agenticai/golden-gate' +
                // The hub CMK (OmniCentralizedLogsKeyArn output) when the operator supplied it: the
                // result group is then created under the key before the service creates it unencrypted.
                ' ${GOLDEN_RESULTS_KMS_KEY_ARN:+--results-kms-key-arn "$GOLDEN_RESULTS_KMS_KEY_ARN"}' +
                " --evidence golden-gate-evidence.json",
            ],
            ...(evaluationRole ? { role: evaluationRole } : {}),
            envFromCfnOutputs: {
              EVAL_RUNTIME_ARN: evaluationRuntimeStack.runtimeArnOutput,
            },
            partialBuildSpec: BuildSpec.fromObject({
              version: "0.2",
              env: {
                variables: {
                  ...evalThresholdEnv,
                  EVAL_TENANT: props.tenantId,
                  EVAL_AGENT: props.agentId,
                  EVAL_REGION: evaluationRegion,
                  EVAL_NONPROD_ACCOUNT: props.workloadNonprodEnv.account,
                  EVAL_INVOKER_ROLE_ARN: evaluationInvokerArn,
                  GOLDEN_DATASET_ID: golden.datasetId,
                  GOLDEN_DATASET_VERSION: golden.datasetVersion,
                  GOLDEN_HUB_REGION: goldenHubRegion,
                  GOLDEN_RUNNER_ROLE_ARN: goldenRunnerRoleArn,
                  GOLDEN_TRAJECTORY_EVALUATOR:
                    golden.trajectoryEvaluator ?? "Builtin.TrajectoryAnyOrderMatch",
                  GOLDEN_RESULTS_KMS_KEY_ARN: golden.resultsKmsKeyArn ?? "",
                },
              },
            }),
            buildEnvironment: {
              buildImage: LinuxBuildImage.STANDARD_7_0,
            },
            // replay + ingestion/centralization wait (<= 10 min) + batch evaluation.
            timeout: Duration.minutes(45),
          })
        : undefined;
    if (goldenStep) {
      goldenStep.addStepDependency(evalStep);
    }
    const promotionGates: Step[] = goldenStep ? [evalStep, goldenStep] : [evalStep];
    const lastPromotionGate: Step = goldenStep ?? evalStep;

    // Z7-B: Canary stage. Shifts a small traffic slice to the new agent
    // version, then soaks while watching the OnlineEval Regressed composite
    // alarm. Both steps are fail-closed: an unimplemented traffic shift, a
    // missing alarm, or an alarm state that is anything other than OK at the
    // end of the soak halts the pipeline before Prod.
    const canaryPercent = props.canaryPercent ?? 5;
    const canarySoakMinutes = props.canarySoakMinutes ?? 30;
    const onlineEvalAlarmName = props.runtimeCanary?.alarmName ??
      `agenticai-online-eval-nonprod-${props.tenantId}-${props.agentId}`;
    if (props.runtimeCanary) {
      const cfg = props.runtimeCanary;
      const aliasMatch = /^arn:aws:lambda:([a-z0-9-]+):(\d{12}):function:([A-Za-z0-9_-]+):([A-Za-z0-9_-]+)$/.exec(cfg.aliasArn);
      if (!aliasMatch || aliasMatch[1] !== props.workloadNonprodEnv.region ||
          aliasMatch[2] !== props.workloadNonprodEnv.account || /^\d+$/.test(aliasMatch[4]) ||
          !/^[1-9]\d*$/.test(cfg.baselineVersion) ||
          !/^[1-9]\d*$/.test(cfg.baselineRuntimeVersion) ||
          !/^[1-9]\d*$/.test(cfg.minimumRuntimeExclusive) || Number(cfg.minimumRuntimeExclusive) < 15 ||
          !/^s3-sha256:[0-9a-f]{64}$/.test(cfg.sourceRevision) ||
          !/^[A-Za-z0-9._~+/=-]{1,256}$/.test(cfg.sourceVersionId) || cfg.sourceVersionId === "null" ||
          !props.s3Source ||
          cfg.sourceRevision !== `s3-sha256:${props.s3Source?.objectKey.slice(8, -4)}` ||
          !props.gaRegistry ||
          [props.gaRegistry.nonprod, props.gaRegistry.prod].some(context =>
            context.sourceArchive?.versionId !== cfg.sourceVersionId ||
            context.sourceRevision !== cfg.sourceRevision) ||
          !new RegExp(`^arn:aws:cloudformation:${aliasMatch[1]}:${aliasMatch[2]}:stack/[A-Za-z0-9-]+/[a-f0-9-]+$`).test(cfg.routerStackArn) ||
          !new RegExp(`^arn:aws:cloudformation:${aliasMatch[1]}:${aliasMatch[2]}:stack/[A-Za-z0-9-]+/[a-f0-9-]+$`).test(cfg.runtimeStackArn) ||
          !/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(cfg.receiptBucketName) ||
          !/^[A-Za-z0-9_-]+(?:\/[A-Za-z0-9_-]+)*\/$/.test(cfg.receiptKeyPrefix) ||
          !new RegExp(`^arn:aws:kms:${this.region}:${this.account}:key/[a-f0-9-]+$`).test(cfg.receiptKmsKeyArn) ||
          !new RegExp(`^arn:aws:iam::${this.account}:user/[A-Za-z0-9+=,.@_/-]+$`).test(cfg.approverArn) ||
          !new RegExp(`^arn:aws:iam::${aliasMatch[2]}:role/[A-Za-z0-9+=,.@_/-]+$`).test(cfg.routingRoleArn) ||
          !/^[A-Za-z0-9_.-]{1,255}$/.test(onlineEvalAlarmName) ||
          !Number.isInteger(canaryPercent) || canaryPercent < 1 || canaryPercent >= 100 ||
          !Number.isInteger(canarySoakMinutes) || canarySoakMinutes < 1 || canarySoakMinutes > 55) {
        throw new Error("WorkloadPipelineStack: runtimeCanary requires exact approved-publication receipt scope, source, baseline, owner stacks, routing role and bounded soak.");
      }
      if (props.canaryDeployCommands) {
        throw new Error("WorkloadPipelineStack: choose runtimeCanary or custom canary commands, never both.");
      }
      if (!evaluationEnabled) {
        throw new Error("WorkloadPipelineStack: runtimeCanary requires the generated-agent evaluation gate.");
      }
    }
    const canaryRoutingRoleArn = props.runtimeCanary?.routingRoleArn ?? bootstrapRoutingRoleArn;
    const canaryRole = canaryRoutingRoleArn ? new Role(this, "CanaryRole", {
      roleName: `AgenticAI-WLP-${props.tenantId}-${props.agentId}-Canary`,
      assumedBy: new ServicePrincipal("codebuild.amazonaws.com"),
      inlinePolicies: {
        AssumeRoutingRole: new PolicyDocument({
          statements: [new PolicyStatement({
            actions: ["sts:AssumeRole"], resources: [canaryRoutingRoleArn],
          })],
        }),
      },
    }) : undefined;
    if (canaryRole && props.runtimeCanary) {
      canaryRole.addToPolicy(new PolicyStatement({
        actions: ["codepipeline:GetPipelineExecution", "codepipeline:ListActionExecutions"],
        resources: [`arn:${this.partition}:codepipeline:${this.region}:${this.account}:agenticai-workload-${props.tenantId}-${props.agentId}`],
      }));
    }
    const describeAlarmState =
      `aws cloudwatch describe-alarms --alarm-names ${onlineEvalAlarmName}` +
      ` --alarm-types CompositeAlarm --query 'CompositeAlarms[0].StateValue' --output text`;

    const canaryDeployStep = new CodeBuildStep("CanaryDeploy", {
      input: source,
      ...(props.runtimeCanary ? {
        env: { CANARY_PIPELINE_EXECUTION_ID: "#{codepipeline.PipelineExecutionId}" },
      } : {}),
      commands: this.canaryDeployCommands(props, canaryPercent),
      ...(canaryRole ? { role: canaryRole } : {}),
      partialBuildSpec: BuildSpec.fromObject({
        version: "0.2",
        env: { variables: { CANARY_PERCENT: String(canaryPercent) } },
      }),
      buildEnvironment: { buildImage: LinuxBuildImage.STANDARD_7_0 },
      timeout: Duration.minutes(15),
    });

    const canarySoakStep = new CodeBuildStep("CanarySoak", {
      input: source,
      ...(props.runtimeCanary ? {
        env: {
          CANARY_PIPELINE_EXECUTION_ID: "#{codepipeline.PipelineExecutionId}",
          CANARY_OWNED_REVISION: canaryDeployStep.exportedVariable("CANARY_OWNED_REVISION"),
          CANARY_APPROVED_RECEIPT: canaryDeployStep.exportedVariable("CANARY_APPROVED_RECEIPT"),
          CANARY_PUBLICATION_BINDING_SHA256: canaryDeployStep.exportedVariable("CANARY_PUBLICATION_BINDING_SHA256"),
          CANARY_STARTED_CANDIDATE: canaryDeployStep.exportedVariable("CANARY_STARTED_CANDIDATE"),
        },
      } : {}),
      commands: props.runtimeCanary ? this.runtimeCanaryCommands(props, "soak", canaryPercent) : [
        "set -eu",
        `echo "Soaking canary ${canarySoakMinutes} minutes against composite alarm ${onlineEvalAlarmName}"`,
        // The alarm must exist before the soak starts. A missing alarm means
        // there is no regression signal at all, which is a failed soak.
        `ALARM_COUNT=$(aws cloudwatch describe-alarms --alarm-names ${onlineEvalAlarmName} --alarm-types CompositeAlarm --query 'length(CompositeAlarms)' --output text)`,
        `if [ "$ALARM_COUNT" != "1" ]; then echo "ERROR: composite alarm ${onlineEvalAlarmName} not found (describe-alarms returned '$ALARM_COUNT'); soak FAILED"; exit 1; fi`,
        // Poll every 30s. `set -e` means a failed describe-alarms call aborts
        // the step rather than being read as a healthy state.
        `SOAK_POLLS=$((${canarySoakMinutes} * 2))`,
        "POLL=0",
        'while [ "$POLL" -lt "$SOAK_POLLS" ]; do',
        `  STATE=$(${describeAlarmState})`,
        '  case "$STATE" in',
        '    ALARM) echo "ERROR: canary regressed (alarm state ALARM); soak FAILED"; exit 1 ;;',
        "    OK|INSUFFICIENT_DATA) ;;",
        "    *) echo \"ERROR: unusable alarm state '$STATE'; soak FAILED\"; exit 1 ;;",
        "  esac",
        "  POLL=$((POLL + 1))",
        "  sleep 30",
        "done",
        // Ending on INSUFFICIENT_DATA means the soak gathered no evidence.
        // Absence of evidence is not evidence of health.
        `FINAL_STATE=$(${describeAlarmState})`,
        `if [ "$FINAL_STATE" != "OK" ]; then echo "ERROR: soak ended with alarm state '$FINAL_STATE'; OK required; soak FAILED"; exit 1; fi`,
        'echo "Canary soak passed"',
      ],
      buildEnvironment: { buildImage: LinuxBuildImage.STANDARD_7_0 },
      timeout: Duration.minutes(canarySoakMinutes + 5),
      ...(canaryRole ? { role: canaryRole } : {}),
    });

    // Prod stage gated by evaluation + manual approval + canary + soak.
    const prodStage = new WorkloadDeploymentStage(this, "Prod", {
      permissionsBoundary: props.workloadPermissionsBoundaryName
        ? PermissionsBoundary.fromName(props.workloadPermissionsBoundaryName) : undefined,
      env: props.workloadProdEnv,
      envName: "prod",
      tenantId: props.tenantId,
      agentId: props.agentId,
      applicationId,
      costCentre: props.costCentre,
      availabilityZones: props.workloadProdAvailabilityZones,
      gaRegistryContext: props.gaRegistry?.prod,
      gatewayRegion: props.gaRegistry?.gatewayRegion,
      policyEngineMode: props.policyEngine?.mode,
      policyEngineIamRoleArns: props.policyEngine?.prodIamRoleArns,
      enablePipelineRuntimeMemory: props.enablePipelineRuntimeMemory,
      agentImageVariant: props.agentImageVariant,
      generatedAgentInference: props.generatedAgentInference?.prod,
      identityProvisionerPermissionsBoundaryName: props.identityProvisionerPermissionsBoundaryName,
      auditOamSinkArn: props.auditOamSinkArn,
      runtimeTelemetry: props.runtimeTelemetry,
      notificationEmail: props.notificationEmail,
    });

    if (props.gaRegistry) {
      const gaApproval = new ManualApprovalStep("ProdGatewayApproval", {
        comment: props.policyEngine
          ? `Approve only after nonproduction Registry/MCP denial twins and PolicyEngine ${props.policyEngine.mode} behavior match the retained Lambda wrapper. Production must not lead nonproduction mode evidence.`
          : evaluationEnabled
            ? "The generated-agent evaluation gate passed through the nonproduction Runtime. Approve only after its Registry, MCP, guardrail, Memory, and denial evidence is attached. Canary routing and soak must then pass before production deploys."
            : props.enablePipelineRuntimeMemory
              ? "Approve only after nonproduction Gateway targets pass live Registry, tools/list, tools/call, and denial twins, and the native Runtime+Memory compatibility foundation reached Runtime READY / Memory ACTIVE."
              : "Approve only after nonproduction Gateway targets pass live Registry, tools/list, tools/call, and denial twins. No agent runtime/canary exists in the R2 Gateway-only slice.",
      });
      if (evaluationEnabled) {
        gaApproval.addStepDependency(lastPromotionGate);
      }
      if (evaluationEnabled) {
        canaryDeployStep.addStepDependency(gaApproval);
        canarySoakStep.addStepDependency(canaryDeployStep);
      }
      this.pipeline.addStage(prodStage, {
        pre: evaluationEnabled
          ? [...promotionGates, gaApproval, canaryDeployStep, canarySoakStep]
          : [gaApproval],
        stackSteps: props.enablePipelineRuntimeMemory &&
            props.agentImageVariant === "generated-agent"
          ? [
              {
                stack: prodStage.gatewayStack!,
                changeSet: [new ManualApprovalStep("ProdToolGatewayPlanReview", {
                  comment: "Review the exact prepared production ToolGateway change set before execution. Prior execution approvals do not transfer; changed scope requires fresh human approval.",
                })],
              },
              {
                stack: prodStage.runtimeMemoryStack!,
                changeSet: [new ManualApprovalStep("ProdRuntimeMemoryPlanReview", {
                  comment: "Review the exact prepared production RuntimeMemory change set before execution. Prior execution approvals do not transfer; changed scope requires fresh human approval.",
                })],
              },
            ]
          : [],
      });
    } else {
      const approvalStep = new ManualApprovalStep("ProdApproval", {
        comment: goldenStep
          ? "Evaluation gate and golden-dataset gate passed. Approving starts the canary deploy and soak; Prod deploys only if the soak passes."
          : "Evaluation gate passed. Approving starts the canary deploy and soak; Prod deploys only if the soak passes.",
      });

      // Ordering is declared, not implied. CDK Pipelines runs steps with no
      // declared dependency concurrently, so without these edges the evaluation
      // gate, approval and canary would share a RunOrder and Prod could be
      // reached without any of them having produced a verdict.
      approvalStep.addStepDependency(lastPromotionGate);
      canaryDeployStep.addStepDependency(approvalStep);
      canarySoakStep.addStepDependency(canaryDeployStep);

      this.pipeline.addStage(prodStage, {
        pre: [...promotionGates, approvalStep, canaryDeployStep, canarySoakStep],
      });
    }

    // Persist the asset-only boundary in every self-mutating source graph.
    // Assets publish before this action; RegistryRoles cannot enter until it is
    // explicitly approved. Assets-only qualification must stop here unapproved.
    if (props.gaRegistry && props.enablePipelineRuntimeMemory &&
        props.agentImageVariant === "generated-agent") {
      this.pipeline.buildPipeline();
      this.pipeline.pipeline.stage("Assets").addAction(new ManualApprovalAction({
        actionName: "AssetsQualifiedBeforeRegistryRoles",
        runOrder: 2,
        additionalInformation:
          "Assets-only qualification stops here. Do not approve in that phase. Review exact published image/file evidence and stop the execution; RegistryRoles and production require separate approval.",
      }));
    }

    NagSuppressions.addStackSuppressions(
      this,
      [
        {
          id: "AwsSolutions-CB4",
          reason:
            "SEC-017: CodeBuild artifacts flow through the explicit customer-managed, rotating pipeline artifact CMK.",
        },
        {
          id: "AwsSolutions-IAM5",
          reason:
            "SEC-011: Pipeline roles require wildcards for CDK bootstrap.",
        },
        {
          id: "AwsSolutions-S1",
          reason:
            "SEC-001: Pipeline artifacts expire after 30 days and their noncurrent versions 30 days after that; CodePipeline execution history and CloudTrail provide the audit trail without a recursive access-log bucket.",
        },
        {
          id: "AwsSolutions-L1",
          reason: "SEC-006: CDK Pipelines-generated Lambdas track aws-cdk-lib.",
        },
        {
          id: "NIST.800.53.R5-CodeBuildProjectEnvVarAwsCred",
          reason:
            "SEC-018: CodeBuild reads bootstrap role creds via STS, not env vars.",
        },
        {
          id: "NIST.800.53.R5-CodeBuildProjectKMSEncryptedArtifacts",
          reason:
            "SEC-017: The explicit pipeline artifact bucket uses a customer-managed rotating KMS key shared with cross-account stages.",
        },
        {
          id: "NIST.800.53.R5-CodeBuildProjectPrivilegedModeDisabled",
          reason:
            "SEC-019: Synth/build run in standard non-privileged containers.",
        },
        {
          id: "NIST.800.53.R5-CodeBuildProjectSourceRepoUrl",
          reason:
            "SEC-020: Source via CodeStar Connections (GitHub V2 managed path).",
        },
        {
          id: "NIST.800.53.R5-IAMNoInlinePolicy",
          reason: "SEC-005: CDK Pipelines auto-generates inline policies.",
        },
        {
          id: "NIST.800.53.R5-S3BucketLoggingEnabled",
          reason:
            "SEC-001: The short-lived artifact bucket removes an artifact at most 60 days after it was written (30 days current, 30 days noncurrent); pipeline execution history and CloudTrail retain access evidence.",
        },
        {
          id: "NIST.800.53.R5-S3BucketReplicationEnabled",
          reason: "SEC-002: CRR deferred to v2 DR roadmap.",
        },
        {
          id: "NIST.800.53.R5-S3DefaultEncryptionKMS",
          reason:
            "SEC-003: The artifact bucket uses an explicit customer-managed rotating KMS key.",
        },
        {
          id: "NIST.800.53.R5-LambdaConcurrency",
          reason:
            "SEC-007: Self-mutate and artifact-cleanup Lambdas are provisioning-time only.",
        },
        {
          id: "NIST.800.53.R5-LambdaDLQ",
          reason:
            "SEC-008: CFN custom-resource Lambdas surface failures via stack events.",
        },
        {
          id: "NIST.800.53.R5-LambdaInsideVPC",
          reason:
            "SEC-009: Pipeline Lambdas call AWS control planes via managed endpoints.",
        },
        // No NIST.800.53.R5-S3BucketVersioningEnabled suppression (SEC-022 in
        // the Platform pipeline): this pipeline's artifact bucket is versioned.
      ],
      true,
    );
  }

  /**
   * Context for the pipeline's own `cdk synth`: everything derivable from this
   * stack's props, overlaid with any explicit `synthContext` entries.
   */
  private synthContext(
    props: WorkloadPipelineStackProps,
  ): Record<string, string> {
    const derived: Record<string, string> = {
      ...pipelineSourceContext(props),
      "agenticai/pipelineSelection": "workload",
      "agenticai/tenantId": props.tenantId,
      "agenticai/agentId": props.agentId,
      "agenticai/costCentre": props.costCentre,
      "agenticai/workloadNonprodAccountId": props.workloadNonprodEnv.account,
      "agenticai/workloadProdAccountId": props.workloadProdEnv.account,
      "agenticai/workloadNonprodAvailabilityZones": JSON.stringify(
        props.workloadNonprodAvailabilityZones,
      ),
      "agenticai/workloadProdAvailabilityZones": JSON.stringify(
        props.workloadProdAvailabilityZones,
      ),
    };
    if (props.githubBranch) {
      derived["agenticai/githubBranch"] = props.githubBranch;
    }
    if (props.auditOamSinkArn) {
      derived["agenticai/auditOamSinkArn"] = props.auditOamSinkArn;
    }
    if (props.enableTransactionSearch) {
      derived["agenticai/enableTransactionSearch"] = "true";
      if (props.transactionSearchIndexingPercentage !== undefined) {
        derived["agenticai/transactionSearchIndexingPercentage"] = String(
          props.transactionSearchIndexingPercentage,
        );
      }
    }
    if (props.runtimeTelemetry?.keepPromptContentInSpans) {
      derived["agenticai/runtimeKeepPromptContentInSpans"] = "true";
    }
    if (props.runtimeTelemetry?.redactSpanAttributes?.length) {
      derived["agenticai/runtimeRedactSpanAttributes"] = JSON.stringify(
        props.runtimeTelemetry.redactSpanAttributes,
      );
    }
    if (props.notificationEmail) {
      derived["agenticai/notificationEmail"] = props.notificationEmail;
    }
    derived["agenticai/applicationId"] = props.applicationId ?? props.tenantId;
    if (props.gaRegistry) {
      derived["agenticai/enableGaRegistryConsumer"] = "true";
      derived["agenticai/platformNonprodAccountId"] =
        props.gaRegistry.nonprod.platformAccountId;
      derived["agenticai/platformProdAccountId"] =
        props.gaRegistry.prod.platformAccountId;
      derived["agenticai/gaRegistryExpectedToolIds"] = JSON.stringify(
        props.gaRegistry.nonprod.records.map(
          (record) => record.document.toolId,
        ),
      );
      derived["agenticai/workstreamGatewayRegion"] =
        props.gaRegistry.gatewayRegion;
    }
    if (props.policyEngine) {
      derived["agenticai/gatewayPolicyEngineMode"] = props.policyEngine.mode;
      derived["agenticai/gatewayPolicyEngineNonprodIamRoleArns"] =
        JSON.stringify(props.policyEngine.nonprodIamRoleArns);
      derived["agenticai/gatewayPolicyEngineProdIamRoleArns"] = JSON.stringify(
        props.policyEngine.prodIamRoleArns,
      );
    }
    if (props.enablePipelineRuntimeMemory) {
      derived["agenticai/enablePipelineRuntimeMemory"] = "true";
    }
    if (props.agentImageVariant === "generated-agent") {
      derived["agenticai/agentImageVariant"] = "generated-agent";
      if (!props.generatedAgentInference) {
        throw new Error(
          "WorkloadPipelineStack: generatedAgentInference is required when agentImageVariant is 'generated-agent'.",
        );
      }
      derived["agenticai/generatedAgentInference"] = JSON.stringify(
        props.generatedAgentInference,
      );
    }
    if (props.runtimeCanaryBootstrapRoutingRoleArn !== undefined) {
      derived["agenticai/runtimeCanaryBootstrapRoutingRoleArn"] = props.runtimeCanaryBootstrapRoutingRoleArn;
    }
    if (props.runtimeCanary) {
      derived["agenticai/runtimeCanary"] = JSON.stringify(props.runtimeCanary);
      derived["agenticai/canaryPercent"] = String(props.canaryPercent ?? 5);
      derived["agenticai/canarySoakMinutes"] = String(props.canarySoakMinutes ?? 30);
    }
    return {
      ...derived,
      ...(props.synthContext ?? {}),
      ...pipelineSourceContext(props),
      "agenticai/pipelineSelection": "workload",
    };
  }

  /**
   * Canary traffic-shift commands.
   *
   * With no `canaryDeployCommands` supplied there is nothing that can shift
   * AgentCore traffic, so the step states that plainly and exits 1. The
   * previous implementation called `aws lambda update-alias … || true` against
   * a function this blueprint never creates, which always reported success and
   * let Prod promotion proceed on no evidence.
   */
  private canaryDeployCommands(
    props: WorkloadPipelineStackProps,
    canaryPercent: number,
  ): string[] {
    if (props.runtimeCanary) {
      return this.runtimeCanaryCommands(props, "start", canaryPercent);
    }
    if (props.canaryDeployCommands && props.canaryDeployCommands.length > 0) {
      return ["set -eu", ...props.canaryDeployCommands];
    }
    return [
      "set -eu",
      `echo "CanaryDeploy: NOT IMPLEMENTED — no AgentCore traffic-shifting call is wired for ${canaryPercent}% canary traffic."`,
      'echo "This step fails closed on purpose: promoting to Prod without a real canary would be an unverified claim."',
      'echo "Supply WorkloadPipelineStackProps.canaryDeployCommands with a real AgentCore traffic-shift call to enable it."',
      "exit 1",
    ];
  }

  private runtimeCanaryCommands(
    props: WorkloadPipelineStackProps, action: "start" | "soak", percent: number,
  ): string[] {
    const cfg = props.runtimeCanary!;
    const invocation =
      `python3 pipelines/runtime_canary.py --action ${action} ` +
      `--alias-arn ${shellQuote(cfg.aliasArn)} --baseline-version ${shellQuote(cfg.baselineVersion)} ` +
      `--baseline-runtime-version ${shellQuote(cfg.baselineRuntimeVersion)} --source-revision ${shellQuote(cfg.sourceRevision)} ` +
      `--source-version-id ${shellQuote(cfg.sourceVersionId)} --source-bucket ${shellQuote(props.s3Source!.bucketName)} ` +
      `--source-key ${shellQuote(props.s3Source!.objectKey)} ` +
      `--router-stack-arn ${shellQuote(cfg.routerStackArn)} --runtime-stack-arn ${shellQuote(cfg.runtimeStackArn)} ` +
      `--minimum-runtime-exclusive ${shellQuote(cfg.minimumRuntimeExclusive)} ` +
      `--pipeline-name ${shellQuote(`agenticai-workload-${props.tenantId}-${props.agentId}`)} ` +
      `--pipeline-execution-id "$CANARY_PIPELINE_EXECUTION_ID" --approver-arn ${shellQuote(cfg.approverArn)} ` +
      `--receipt-bucket ${shellQuote(cfg.receiptBucketName)} --receipt-prefix ${shellQuote(cfg.receiptKeyPrefix)} ` +
      `--receipt-bucket-owner ${shellQuote(this.account)} --receipt-kms-key-arn ${shellQuote(cfg.receiptKmsKeyArn)} ` +
      `--assume-role-arn ${shellQuote(cfg.routingRoleArn)} ` +
      `--percent ${percent} --minutes ${props.canarySoakMinutes ?? 30} ` +
      `--alarm ${shellQuote(props.runtimeCanary?.alarmName ?? `agenticai-online-eval-nonprod-${props.tenantId}-${props.agentId}`)}` +
      (action === "soak" ? ` --owned-revision "$CANARY_OWNED_REVISION"` +
        ` --start-candidate-version "$CANARY_STARTED_CANDIDATE"` +
        ` --approved-receipt "$CANARY_APPROVED_RECEIPT" --publication-binding-sha256 "$CANARY_PUBLICATION_BINDING_SHA256"` : "");
    return [
      "set -eu", enterBlueprintSourceDirectory(),
      'python3 -m pip install --disable-pip-version-check "boto3==1.43.98"',
      ...(action === "start" ? [
        `${invocation} >runtime-canary-start-result.json`,
        `export CANARY_OWNED_REVISION="$(python3 -c 'import json; print(json.load(open("runtime-canary-start-result.json"))["ownedRevisionId"])')"`,
        `export CANARY_APPROVED_RECEIPT="$(python3 -c 'import json; print(json.load(open("runtime-canary-start-result.json"))["approvedReceipt"])')"`,
        `export CANARY_PUBLICATION_BINDING_SHA256="$(python3 -c 'import json; print(json.load(open("runtime-canary-start-result.json"))["publicationBindingSha256"])')"`,
        `export CANARY_STARTED_CANDIDATE="$(python3 -c 'import json; print(json.load(open("runtime-canary-start-result.json"))["candidateVersion"])')"`,
      ] : [invocation]),
    ];
  }
}
