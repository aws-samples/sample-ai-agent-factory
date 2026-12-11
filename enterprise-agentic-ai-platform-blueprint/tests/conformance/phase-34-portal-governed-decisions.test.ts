/**
 * Phase 34 conformance — Agent Factory Portal: release approval and change
 * proposals (two opt-ins of the governed actions).
 *
 * A Workload pipeline stops before production at a manual approval. With
 * `agenticai/portalReleaseApproval=true` a function of the portal hands the
 * pipeline a person's decision on it. Whoever controls that function controls
 * promotion, so this suite pins what the function's role can reach:
 *   - the release approval function: a role of its own that may read the
 *     state of the pipelines the cells name, answer the production approval
 *     of each by exact name, and write its own partition of the audit trail;
 *     no other approval, no other pipeline action, no Registry action, no
 *     role of a cell;
 *   - no other role of the stack can answer an approval, with or without the
 *     opt-in;
 *   - its two routes: the caller authorizer, a budget of their own each, and
 *     the function whose role holds the authority;
 *   - the read API: one more read while the opt-in is on (the state of those
 *     pipelines) and still no write;
 *   - the opt-in: without it the stack has no such role, function, route or
 *     statement, and the template is what it was;
 *   - a pipeline name that is a pattern stops synthesis, because it is
 *     written into the ARN of a statement;
 *   - the scoped CloudFormation execution policies: `portal` unchanged, the
 *     roles of the governed decisions by name in `portal-extension`;
 *   - SCP-11 and the protected authority manifest: which of the portal's
 *     roles needs an entry, and why;
 *   - cdk-nag AwsSolutions and NIST 800-53 R5 report nothing.
 *
 * With `agenticai/portalChangeProposals=true` one person proposes a change to
 * what a Workstream's pipeline deploys and a second person decides on it. An
 * approval yields a change descriptor and nothing else, so the decision is
 * an entry of the audit trail and the two-person rule has to hold there:
 *   - two functions with a role each: the proposer writes a proposal and
 *     cannot write a decision, the change approver writes a decision and
 *     cannot write a proposal, because each writes a partition of its own;
 *   - both read the tool records of the Platform Registry and may assume a
 *     cell's fleet reader, and neither holds a write in a Registry, a cell or
 *     a pipeline, or a credential of any repository;
 *   - a cell's fleet reader trusts the two functions only where the cell
 *     said so (`agenticai/portalProposalChecks=true`), by exact role ARN, and
 *     gains no read with it;
 *   - their four routes, the opt-in, the stage and the execution policies, as
 *     for release approval.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { spawnSync } from "node:child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App as CdkApp, Aspects, Stack } from "aws-cdk-lib";
import { Annotations, Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";

import {
  PORTAL_API_CALLER_RATE_LIMIT,
  PORTAL_API_PIPELINE_ACTIONS,
  PORTAL_API_RATE_WINDOW_SECONDS,
  PORTAL_API_RELEASE_STATE_ACTIONS,
  PORTAL_API_SOURCE_RATE_LIMIT,
  PORTAL_APPROVER_AUDIT_KEYS,
  PORTAL_APPROVER_REGISTRY_ACTIONS,
  PORTAL_CHANGE_APPROVER_ACTION_ROLE,
  PORTAL_CHANGE_APPROVER_AUDIT_KEYS,
  PORTAL_CHANGE_APPROVER_FILE,
  PORTAL_CHANGE_APPROVER_HANDLER,
  PORTAL_CHANGE_APPROVER_ROUTES,
  PORTAL_CHANGE_PROPOSALS_VARIABLE,
  PORTAL_CONTAINMENT_AUDIT_KEYS,
  PORTAL_COST_COLLECTOR_FILE,
  PORTAL_COST_SNAPSHOT_KEYS,
  PORTAL_DEFAULT_ROUTE_THROTTLE,
  PORTAL_FEATURE_ON,
  PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
  PORTAL_PIPELINE_NAME_PATTERN,
  PORTAL_PROFILE_ROUTE_THROTTLE,
  PORTAL_PROPOSAL_AUDIT_READ_KEYS,
  PORTAL_PROPOSAL_FUNCTION_CONCURRENCY,
  PORTAL_PROPOSAL_REGISTRY_ACTIONS,
  PORTAL_PROPOSAL_ROUTE_THROTTLE,
  PORTAL_PROPOSER_ACTION_ROLE,
  PORTAL_PROPOSER_AUDIT_KEYS,
  PORTAL_PROPOSER_FILE,
  PORTAL_PROPOSER_HANDLER,
  PORTAL_PROPOSER_ROUTES,
  PORTAL_REGISTRAR_AUDIT_KEYS,
  PORTAL_REGISTRAR_REGISTRY_ACTIONS,
  PORTAL_RELEASE_APPROVAL_ACTIONS,
  PORTAL_RELEASE_APPROVAL_STAGE,
  PORTAL_RELEASE_APPROVAL_VARIABLE,
  PORTAL_RELEASE_APPROVER_ACTION_ROLE,
  PORTAL_RELEASE_APPROVER_AUDIT_KEYS,
  PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS,
  PORTAL_RELEASE_APPROVER_CONCURRENCY,
  PORTAL_RELEASE_APPROVER_DECISION_ACTIONS,
  PORTAL_RELEASE_APPROVER_FILE,
  PORTAL_RELEASE_APPROVER_HANDLER,
  PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS,
  PORTAL_RELEASE_ROUTE_THROTTLE,
  PORTAL_SWEEPER_AUDIT_KEYS,
  PortalActions,
  PortalApi,
  PortalAuditTrail,
  PortalCell,
  PortalOriginSecrets,
  assertPortalApiRateLimits,
  assertPortalPipelineName,
  portalChangeApproverRoleName,
  portalFleetReaderCallerArns,
  portalFleetReaderStackName,
  portalPipelineNames,
  portalProposalCheckAccountIds,
  portalProposerRoleName,
  portalReleaseApprovalTargets,
  portalReleaseApproverRoleName,
  portalStackName,
} from "@agenticai/agent-factory-portal";
import {
  SCP11_REGISTRY_ACTIONS,
  SCP11_REGISTRY_CREATE_ACTIONS,
} from "../../packages/organizations/src/scps/scp-11-registry-mutation-lockdown";
import {
  AgentFactoryPortalStack,
  PORTAL_CHANGE_PROPOSALS_NEED_ACTIONS,
  PORTAL_CHANGE_PROPOSALS_REQUIRED,
  PORTAL_RELEASE_APPROVAL_NEEDS_ACTIONS,
  PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE,
  type AgentFactoryPortalStackProps,
} from "../../apps/platform-account/lib/agent-factory-portal-stack";
import { addAgentFactoryPortalStage } from "../../apps/platform-account/lib/agent-factory-portal-stages";
import {
  AgentFactoryPortalFleetReaderStack,
  type AgentFactoryPortalFleetReaderStackProps,
} from "../../apps/workload-account/lib/agent-factory-portal-fleet-reader-stack";
import { appWritingUnder } from "./fixtures/scratch-app";
import { dependencyCycle } from "./fixtures/template-graph";

const PLATFORM = "222222222222";
const CELL = "444444444444";
const OTHER_CELL = "555555555555";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-fleet-reader-0123456789";
const AGENT_REGISTRY = { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` };
/** The Platform Registry, which holds the tool records. */
const TOOL_REGISTRY = { id: "abcdEFGH1234ijkl", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/abcdEFGH1234ijkl` };
const TENANT_MAP = { "product-teams": ["ws1", "ws2"] };
const BLUEPRINT = path.join(__dirname, "..", "..");
const PORTAL_API = path.join(BLUEPRINT, "apps", "agent-factory-portal", "api");

const TRAVEL_PIPELINE = "agenticai-workload-ws1-travel-agent";
const CLAIMS_PIPELINE = "agenticai-workload-ws2-claims-agent";
const RELEASE_ROLE = "AgenticAI-PortalReleaseApprover-nonprod";
const PROPOSER_ROLE = "AgenticAI-PortalProposer-nonprod";
const CHANGE_APPROVER_ROLE = "AgenticAI-PortalChangeApprover-nonprod";
const READ_ROLE = "AgenticAI-PortalApi-nonprod";
const readerOf = (account: string): string => `arn:aws:iam::${account}:role/AgenticAI-PortalFleetReader-nonprod`;
const pipelineArn = (name: string, region = REGION, account = PLATFORM): string => `arn:aws:codepipeline:${region}:${account}:${name}`;

const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-decisions-conformance-"));
// Every App of this suite writes its cloud assembly under `assets`, which is removed when the
// suite ends (see fixtures/scratch-app.ts for why).
const App = appWritingUnder(assets);
type App = CdkApp;
const apiCode = path.join(assets, "api");
const webDist = path.join(assets, "web");
fs.mkdirSync(apiCode);
fs.mkdirSync(webDist);
const ENTRY_POINT = "def handler(event, context):\n    return {}\n";
for (const name of [
  "handler.py",
  "authorizer_handler.py",
  "registrar_handler.py",
  "approver_handler.py",
  "containment_handler.py",
  "sweep_handler.py",
  PORTAL_COST_COLLECTOR_FILE,
  PORTAL_RELEASE_APPROVER_FILE,
  PORTAL_PROPOSER_FILE,
  PORTAL_CHANGE_APPROVER_FILE,
]) {
  fs.writeFileSync(path.join(apiCode, name), ENTRY_POINT);
}
fs.writeFileSync(path.join(webDist, "index.html"), "<!doctype html><title>portal</title>\n");
afterAll(() => fs.rmSync(assets, { recursive: true, force: true }));

function withNag(app: App): App {
  Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
  Aspects.of(app).add(new NIST80053R5Checks({ verbose: true }));
  return app;
}

function nagErrors(stack: Stack): string[] {
  return Annotations.fromStack(stack)
    .findError("*", Match.stringLikeRegexp("(AwsSolutions|NIST\\.800\\.53\\.R5)-.*"))
    .map((entry) => `${entry.id}: ${String(entry.entry.data).split("\n")[0]}`);
}

type Statement = {
  Sid: string;
  Effect: string;
  Action: string | string[];
  Resource: unknown;
  Condition?: Record<string, Record<string, unknown>>;
};
type Policy = {
  Properties: { Roles: unknown[]; ManagedPolicyName?: string; PolicyDocument: { Statement: Statement[] } };
  Metadata?: { cdk_nag?: { rules_to_suppress?: Array<{ id: string; reason: string }> } };
};
type Resource = {
  Type: string;
  Properties: Record<string, unknown>;
  DependsOn?: string[];
  Metadata?: { cdk_nag?: { rules_to_suppress?: Array<{ id: string; reason: string }> } };
};

/**
 * A template value as text. The stacks of this suite name their account and Region, so the
 * partition is the only pseudo parameter; a reference to a resource of the stack is written
 * `<Ref logical id>` or `<logical id.attribute>`, so that two values can be compared as text.
 */
function text(value: unknown): string {
  if (typeof value === "string") return value;
  const object = value as Record<string, unknown>;
  if (object && object.Ref === "AWS::Partition") return "aws";
  if (object && typeof object.Ref === "string") return `<Ref ${object.Ref}>`;
  if (object && Array.isArray(object["Fn::GetAtt"])) return `<${(object["Fn::GetAtt"] as string[]).join(".")}>`;
  if (object && Array.isArray(object["Fn::Join"])) {
    const [separator, parts] = object["Fn::Join"] as [string, unknown[]];
    return parts.map(text).join(separator);
  }
  throw new Error(`Not a literal value: ${JSON.stringify(value)}`);
}

const resourcesIn = (template: Template): Record<string, Resource> => template.toJSON().Resources as Record<string, Resource>;
const ofType = (template: Template, type: string): Array<[string, Resource]> =>
  Object.entries(resourcesIn(template)).filter(([, resource]) => resource.Type === type);
const policiesOf = (template: Template): Record<string, Policy> =>
  template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>;
const actionsOf = (statements: Statement[]): string[] => statements.flatMap((s) => [s.Action].flat());
const sorted = (values: readonly string[]): string[] => [...values].sort();

type Allowed = { actions: string[]; resources: string[]; condition: unknown };

/** A statement as what it allows: its actions, its resources as text, and its condition. */
function allows(statement: Statement): Allowed {
  expect(statement.Effect).toBe("Allow");
  return {
    actions: [statement.Action].flat().sort(),
    resources: [statement.Resource].flat().map(text).sort(),
    condition: statement.Condition ?? null,
  };
}

/** The logical id of the one role with this name, the policies attached to it, and their statements. */
function roleNamed(template: Template, roleName: string): { id: string; role: Resource; policies: Policy[]; statements: Statement[] } {
  const found = ofType(template, "AWS::IAM::Role").filter(([, role]) => role.Properties.RoleName === roleName);
  expect(found).toHaveLength(1);
  const [id, role] = found[0];
  const policies = Object.values(policiesOf(template)).filter((policy) => JSON.stringify(policy.Properties.Roles).includes(`"${id}"`));
  return { id, role, policies, statements: policies.flatMap((policy) => policy.Properties.PolicyDocument.Statement) };
}

/** The statements of a role, by Sid, as what each allows. */
const grantOf = (statements: Statement[]): Record<string, Allowed> => Object.fromEntries(statements.map((s) => [s.Sid, allows(s)]));

/** Every role of a template with a name of its own, with the statements of its policies. */
function namedRoles(template: Template): Record<string, Statement[]> {
  return Object.fromEntries(
    ofType(template, "AWS::IAM::Role")
      .filter(([, role]) => typeof role.Properties.RoleName === "string")
      .map(([, role]) => [String(role.Properties.RoleName), roleNamed(template, String(role.Properties.RoleName)).statements]),
  );
}

type LambdaFunction = {
  Handler: string;
  Role: unknown;
  Runtime: string;
  Architectures: string[];
  Timeout: number;
  MemorySize: number;
  ReservedConcurrentExecutions: number;
  Environment?: { Variables: Record<string, unknown> };
};

/** The one function with this handler, with its logical id. */
function functionWith(template: Template, handler: string): [string, LambdaFunction, Resource] {
  const found = ofType(template, "AWS::Lambda::Function").filter(([, fn]) => fn.Properties.Handler === handler);
  expect(found).toHaveLength(1);
  return [found[0][0], found[0][1].Properties as unknown as LambdaFunction, found[0][1]];
}
const environmentOf = (template: Template, handler: string): Record<string, unknown> =>
  functionWith(template, handler)[1].Environment!.Variables;

/** The handler of the function a route is served by, and the route itself. */
function served(template: Template, routeKey: string): { handler: string; route: Resource } {
  const resources = resourcesIn(template);
  const routes = ofType(template, "AWS::ApiGatewayV2::Route").filter(([, route]) => route.Properties.RouteKey === routeKey);
  expect(routes).toHaveLength(1);
  const route = routes[0][1];
  const integrationId = JSON.stringify(route.Properties.Target).match(/"Ref":"([^"]+)"/)![1];
  const functionId = JSON.stringify(resources[integrationId].Properties.IntegrationUri).match(/"Fn::GetAtt":\["([^"]+)"/)![1];
  return { handler: String(resources[functionId].Properties.Handler), route };
}
const routeKeys = (template: Template): string[] =>
  ofType(template, "AWS::ApiGatewayV2::Route").map(([, route]) => String(route.Properties.RouteKey)).sort();

/** The request budget the stage gives each route that has one of its own. */
function routeBudgets(template: Template): Record<string, { rate: number; burst: number }> {
  const [[, stage]] = ofType(template, "AWS::ApiGatewayV2::Stage");
  const settings = (stage.Properties.RouteSettings ?? {}) as Record<string, { ThrottlingRateLimit: number; ThrottlingBurstLimit: number }>;
  return Object.fromEntries(
    Object.entries(settings).map(([key, value]) => [key, { rate: value.ThrottlingRateLimit, burst: value.ThrottlingBurstLimit }]),
  );
}

/** IAM's resource matching for these patterns: `*` is any run of characters, nothing else is special. */
const covers = (patterns: readonly string[], arn: string): boolean =>
  patterns.some((pattern) =>
    new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn),
  );

function cell(overrides: Partial<PortalCell> = {}): PortalCell {
  return {
    tenantId: "ws1",
    agentId: "travel-agent",
    environment: "nonprod",
    accountId: CELL,
    region: REGION,
    externalId: EXTERNAL_ID,
    ...overrides,
  };
}

function portal(cells: PortalCell[], overrides: Partial<AgentFactoryPortalStackProps> = {}): AgentFactoryPortalStack {
  return new AgentFactoryPortalStack(withNag(new App()), "Portal", {
    env: { account: PLATFORM, region: REGION },
    environment: "nonprod",
    identityProvider: "cognito",
    webAclArn: WEB_ACL,
    cells,
    apiCodePath: apiCode,
    webDistPath: webDist,
    groupTenantMap: TENANT_MAP,
    governedActions: {},
    registry: TOOL_REGISTRY,
    agentRegistry: AGENT_REGISTRY,
    // A deployment always says which generation of the origin secret it means; this is a first one.
    originSecretGeneration: 1,
    ...overrides,
  });
}

/**
 * Four cells: the nonproduction and the production cell of one Workstream share a pipeline, a
 * second Workstream has its own, and a third cell names none.
 */
const CELLS: PortalCell[] = [
  cell({ pipelineName: TRAVEL_PIPELINE, containment: true }),
  cell({ environment: "prod", accountId: OTHER_CELL, pipelineName: TRAVEL_PIPELINE }),
  cell({ tenantId: "ws2", agentId: "claims-agent", pipelineName: CLAIMS_PIPELINE }),
  cell({ tenantId: "ws2", agentId: "billing-agent" }),
];

/**
 * The same four cells, where the account of the first says that its fleet reader trusts the two
 * proposal functions. The production cell of that Workstream is in another account, which did not.
 */
const PROPOSAL_CELLS: PortalCell[] = CELLS.map((entry, index) => (index === 0 ? { ...entry, proposalChecks: true } : entry));

const PORTAL_CONTEXT = {
  "agenticai/portalEnvironment": "nonprod",
  "agenticai/portalAccountId": PLATFORM,
  "agenticai/portalWebAclArn": WEB_ACL,
  "agenticai/portalOriginSecretGeneration": 1,
  "agenticai/portalApiCodePath": apiCode,
  "agenticai/portalWebDistPath": webDist,
  "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
  "agenticai/portalGovernedActions": "true",
  "agenticai/portalRegistryId": TOOL_REGISTRY.id,
  "agenticai/portalRegistryArn": TOOL_REGISTRY.arn,
  "agenticai/portalAgentRegistryId": AGENT_REGISTRY.id,
  "agenticai/portalAgentRegistryArn": AGENT_REGISTRY.arn,
};
const CELL_CONTEXT = { tenantId: "ws1", agentId: "travel-agent", accountId: CELL, region: REGION, externalId: EXTERNAL_ID };
const PIPELINE_CELL_CONTEXT = { ...CELL_CONTEXT, pipelineName: TRAVEL_PIPELINE };
const RELEASE_ON = { "agenticai/portalReleaseApproval": "true" };
const PROPOSALS_ON = { "agenticai/portalChangeProposals": "true" };

/** The portal stack as the stage builds it from context, with these cells. */
function portalStage(cells: unknown[], extra: Record<string, unknown> = {}): AgentFactoryPortalStack {
  const app = new App({ context: { ...PORTAL_CONTEXT, "agenticai/portalCells": JSON.stringify(cells), ...extra } });
  expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
  return app.node.findChild(portalStackName("nonprod")) as AgentFactoryPortalStack;
}

const OWN_TELEMETRY = ["logs:CreateLogStream", "logs:PutLogEvents", "xray:PutTelemetryRecords", "xray:PutTraceSegments"];
const leadingKeys = (...keys: string[]): unknown => ({ "ForAllValues:StringLike": { "dynamodb:LeadingKeys": keys } });
/** Every action of AWS CodePipeline that changes a pipeline or one of its executions (Service Authorization Reference, read 2026-11-30). */
const PIPELINE_WRITES = [
  "codepipeline:AcknowledgeJob",
  "codepipeline:CreatePipeline",
  "codepipeline:DeletePipeline",
  "codepipeline:DisableStageTransition",
  "codepipeline:EnableStageTransition",
  "codepipeline:OverrideStageCondition",
  "codepipeline:PutActionRevision",
  "codepipeline:PutApprovalResult",
  "codepipeline:PutJobFailureResult",
  "codepipeline:PutJobSuccessResult",
  "codepipeline:PutWebhook",
  "codepipeline:RetryStageExecution",
  "codepipeline:RollbackStage",
  "codepipeline:StartPipelineExecution",
  "codepipeline:StopPipelineExecution",
  "codepipeline:TagResource",
  "codepipeline:UntagResource",
  "codepipeline:UpdatePipeline",
];

describe("Phase 34 — the release approval function (Platform account, with agenticai/portalReleaseApproval)", () => {
  const stack = portal(CELLS, { releaseApproval: true });
  const template = Template.fromStack(stack);
  const [functionId, fn] = functionWith(template, PORTAL_RELEASE_APPROVER_HANDLER);
  const { id: roleId, role, policies, statements } = roleNamed(template, RELEASE_ROLE);
  const [[tableId]] = ofType(template, "AWS::DynamoDB::Table");

  it("is one function with a role of its own, which only AWS Lambda assumes", () => {
    expect(PORTAL_RELEASE_APPROVER_HANDLER).toBe("release_approver_handler.handler");
    expect(PORTAL_RELEASE_APPROVER_FILE).toBe("release_approver_handler.py");
    expect(portalReleaseApproverRoleName("nonprod")).toBe(RELEASE_ROLE);
    expect(portalReleaseApproverRoleName("prod")).toBe("AgenticAI-PortalReleaseApprover-prod");
    expect(fn.Role).toEqual({ "Fn::GetAtt": [roleId, "Arn"] });
    expect(role.Properties.AssumeRolePolicyDocument).toEqual({
      Version: "2012-10-17",
      Statement: [{ Action: "sts:AssumeRole", Effect: "Allow", Principal: { Service: "lambda.amazonaws.com" } }],
    });
    // No other function runs under it. It has one managed policy, no inline policy and no AWS managed policy.
    const underIt = ofType(template, "AWS::Lambda::Function").filter(([, other]) => JSON.stringify(other.Properties.Role).includes(roleId));
    expect(underIt.map(([id]) => id)).toEqual([functionId]);
    expect(policies).toHaveLength(1);
    expect(role.Properties.Policies).toBeUndefined();
    expect(role.Properties.ManagedPolicyArns).toBeUndefined();
    expect(ofType(template, "AWS::IAM::Policy").filter(([, inline]) => JSON.stringify(inline.Properties.Roles).includes(roleId))).toEqual([]);
    // The live module finds the function by this part of its logical id.
    expect(functionId).toContain("ReleaseApprover");
  });

  it("may read the pipelines the cells name, answer their production approval, and write its own partition of the audit trail; nothing else", () => {
    const [[logsId]] = ofType(template, "AWS::Logs::LogGroup").filter(([id]) => id.includes("ReleaseApproverLogs"));
    expect(grantOf(statements)).toEqual({
      WriteOwnLogs: {
        actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
        resources: [`<${logsId}.Arn>`, `<${logsId}.Arn>:*`],
        condition: null,
      },
      Tracing: { actions: ["xray:PutTelemetryRecords", "xray:PutTraceSegments"], resources: ["*"], condition: null },
      // Each pipeline once, however many cells name it; the cell without a pipeline adds nothing.
      // The state, the declaration (whether the pipeline takes its production approval only
      // with a release receipt) and the actions of an execution.
      ReadReleasePipelines: {
        actions: ["codepipeline:GetPipeline", "codepipeline:GetPipelineState", "codepipeline:ListActionExecutions"],
        resources: [pipelineArn(TRAVEL_PIPELINE), pipelineArn(CLAIMS_PIPELINE)].sort(),
        condition: null,
      },
      // One resource for each approval action of each pipeline, by exact name.
      AnswerProductionApproval: {
        actions: ["codepipeline:PutApprovalResult"],
        resources: [
          `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdApproval`,
          `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdGatewayApproval`,
          `${pipelineArn(CLAIMS_PIPELINE)}/Prod/ProdApproval`,
          `${pipelineArn(CLAIMS_PIPELINE)}/Prod/ProdGatewayApproval`,
        ].sort(),
        condition: null,
      },
      // It reads the decisions on a Workstream's proposals, and nothing else: not its own partition.
      AuditTrailRead: { actions: ["dynamodb:Query"], resources: [`<${tableId}.Arn>`], condition: leadingKeys("PROPOSALS#*") },
      AuditTrailWrite: { actions: ["dynamodb:PutItem"], resources: [`<${tableId}.Arn>`], condition: leadingKeys("RELEASE#*") },
    });
    expect(sorted(actionsOf(statements))).toEqual(
      sorted([
        ...OWN_TELEMETRY,
        ...PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS,
        ...PORTAL_RELEASE_APPROVER_DECISION_ACTIONS,
        "dynamodb:PutItem",
        "dynamodb:Query",
      ]),
    );
    expect([...PORTAL_RELEASE_APPROVER_DECISION_ACTIONS]).toEqual(["codepipeline:PutApprovalResult"]);
    expect(sorted(PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS)).toEqual([
      "codepipeline:GetPipeline",
      "codepipeline:GetPipelineState",
      "codepipeline:ListActionExecutions",
    ]);
    expect([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS]).toEqual(["RELEASE#*"]);
    expect([...PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS]).toEqual(["PROPOSALS#*"]);
  });

  it("answers the two production approvals of a named pipeline and no other approval", () => {
    const answer = statements.find((statement) => statement.Sid === "AnswerProductionApproval")!;
    const resources = [answer.Resource].flat().map(text);
    // No pattern in any of them: IAM compares each as it is written.
    expect(resources.join(" ")).not.toMatch(/[*?]/);
    expect(resources).toHaveLength(4);
    expect(PORTAL_RELEASE_APPROVAL_STAGE).toBe("Prod");
    expect([...PORTAL_RELEASE_APPROVAL_ACTIONS]).toEqual(["ProdGatewayApproval", "ProdApproval"]);
    expect(portalReleaseApprovalTargets(CELLS)).toEqual([
      `${TRAVEL_PIPELINE}/Prod/ProdGatewayApproval`,
      `${TRAVEL_PIPELINE}/Prod/ProdApproval`,
      `${CLAIMS_PIPELINE}/Prod/ProdGatewayApproval`,
      `${CLAIMS_PIPELINE}/Prod/ProdApproval`,
    ]);
    // The names are the ones the Workload pipeline gives its production approval.
    const pipeline = fs.readFileSync(path.join(BLUEPRINT, "pipelines", "workload-pipeline-stack.ts"), "utf8");
    for (const action of PORTAL_RELEASE_APPROVAL_ACTIONS) expect(pipeline).toContain(`new ManualApprovalStep("${action}", {`);
    expect(pipeline).toContain(`new WorkloadDeploymentStage(this, "${PORTAL_RELEASE_APPROVAL_STAGE}", {`);
    for (const allowed of [
      `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdApproval`,
      `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdGatewayApproval`,
      `${pipelineArn(CLAIMS_PIPELINE)}/Prod/ProdApproval`,
    ]) {
      expect(covers(resources, allowed)).toBe(true);
    }
    // Twins: the hand-off approval of the same pipeline, an approval in another stage, the
    // Platform pipeline's security review, a pipeline no cell names, a longer action name, the
    // whole stage, the pipeline itself, and the same approval in another Region or account.
    for (const refused of [
      `${pipelineArn(TRAVEL_PIPELINE)}/RegistryRoles/GatewayPermissionReady`,
      `${pipelineArn(TRAVEL_PIPELINE)}/Prod/GatewayPermissionReady`,
      `${pipelineArn(TRAVEL_PIPELINE)}/Nonprod/ProdApproval`,
      `${pipelineArn("agenticai-platform")}/Prod/SecurityReview`,
      `${pipelineArn("agenticai-platform")}/Prod/ProdApproval`,
      `${pipelineArn("agenticai-workload-ws3-other-agent")}/Prod/ProdApproval`,
      `${pipelineArn(`${TRAVEL_PIPELINE}-copy`)}/Prod/ProdApproval`,
      `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdApprovalTwo`,
      `${pipelineArn(TRAVEL_PIPELINE)}/Prod`,
      pipelineArn(TRAVEL_PIPELINE),
      `${pipelineArn(TRAVEL_PIPELINE, "us-east-1")}/Prod/ProdApproval`,
      `${pipelineArn(TRAVEL_PIPELINE, REGION, CELL)}/Prod/ProdApproval`,
    ]) {
      expect(covers(resources, refused)).toBe(false);
    }
    // What it reads is the named pipelines, and no pattern either.
    const read = statements.find((statement) => statement.Sid === "ReadReleasePipelines")!;
    expect([read.Resource].flat().map(text).join(" ")).not.toMatch(/[*?]/);
  });

  it("cannot answer any other manual approval the Workload pipeline declares, under whatever name the pipeline shows it", () => {
    const answer = statements.find((statement) => statement.Sid === "AnswerProductionApproval")!;
    const resources = [answer.Resource].flat().map(text);
    // Every manual approval the pipeline source declares, in the two ways it declares one.
    const pipeline = fs.readFileSync(path.join(BLUEPRINT, "pipelines", "workload-pipeline-stack.ts"), "utf8");
    const declared = [
      ...[...pipeline.matchAll(/new ManualApprovalStep\(\s*"([^"]+)"/g)].map((match) => match[1]),
      ...[...pipeline.matchAll(/new ManualApprovalAction\(\{\s*actionName: "([^"]+)"/g)].map((match) => match[1]),
    ];
    // Each declaration was read with its name: one that names its action another way is not passed over.
    expect(declared).toHaveLength(pipeline.match(/new ManualApproval(?:Step|Action)\(/g)!.length);
    for (const action of PORTAL_RELEASE_APPROVAL_ACTIONS) expect(declared).toContain(action);
    const others = sorted(declared.filter((name) => !PORTAL_RELEASE_APPROVAL_ACTIONS.includes(name)));
    // The portal says when a pipeline is paused at one of these, from the pipeline's state and
    // without a list of them. The list is here so that the documents that name them follow the
    // pipeline: the hand-off, the hold at the end of the assets, and the review of each
    // production change set.
    expect(others).toEqual([
      "AssetsQualifiedBeforeRegistryRoles",
      "GatewayPermissionReady",
      "ProdRegistryRolesPlanReview",
      "ProdRuntimeMemoryPlanReview",
      "ProdToolGatewayPlanReview",
    ]);
    // None of them is among what the role may answer: not under its own name, not with a
    // stack's name in front (as the pipeline shows the review of a change set), in no stage.
    const stacks = ["RegistryRoles", "ToolGateway", "RuntimeMemory"].map((stack) => `AgenticAI-ws1-travel-agent-prod-${stack}`);
    for (const name of others) {
      for (const stage of ["Assets", "RegistryRoles", "Nonprod", "Prod"]) {
        for (const shown of [name, ...stacks.map((stack) => `${stack}.${name}`)]) {
          expect(covers(resources, `${pipelineArn(TRAVEL_PIPELINE)}/${stage}/${shown}`)).toBe(false);
        }
      }
    }
    // Twin: the same loop finds the production approval, so it can tell an action the role answers.
    expect(covers(resources, `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdGatewayApproval`)).toBe(true);
    // No other statement of the role answers an approval, and no role of the portal but this one does.
    const answering = statements.filter((statement) => [statement.Action].flat().includes("codepipeline:PutApprovalResult"));
    expect(answering.map((statement) => statement.Sid)).toEqual(["AnswerProductionApproval"]);
    expect(actionsOf(roleNamed(template, READ_ROLE).statements)).not.toContain("codepipeline:PutApprovalResult");
  });

  it("cannot start, stop, retry or change a pipeline, and holds no Registry action, no role of a cell and no secret", () => {
    const actions = actionsOf(statements);
    expect(actions.filter((action) => PIPELINE_WRITES.includes(action))).toEqual(["codepipeline:PutApprovalResult"]);
    // Of a pipeline it reads three things and no fourth: the state, the declaration (REL-05:
    // whether the pipeline takes its production approval only with a release receipt) and the
    // actions of an execution. All three in one statement, on the pipelines the cells name.
    const reads = actions.filter((action) => action.startsWith("codepipeline:") && !PIPELINE_WRITES.includes(action));
    expect(sorted(reads)).toEqual(["codepipeline:GetPipeline", "codepipeline:GetPipelineState", "codepipeline:ListActionExecutions"]);
    expect(statements.filter((statement) => [statement.Action].flat().includes("codepipeline:GetPipeline")).map((statement) => statement.Sid)).toEqual([
      "ReadReleasePipelines",
    ]);
    for (const read of ["codepipeline:GetPipelineExecution", "codepipeline:ListPipelines", "codepipeline:ListPipelineExecutions"]) {
      expect(actions).not.toContain(read);
    }
    for (const prefix of ["agent-registry:", "bedrock", "sts:", "iam:", "secretsmanager:", "sqs:", "kms:", "lambda:", "cloudwatch:", "ce:", "organizations:", "s3:"]) {
      expect(actions.filter((action) => action.startsWith(prefix))).toEqual([]);
    }
    // It appends and reads. It cannot rewrite, delete or scan the audit trail.
    expect(sorted(actions.filter((action) => action.startsWith("dynamodb:")))).toEqual(["dynamodb:PutItem", "dynamodb:Query"]);
    // Every statement names its resources, apart from the trace writes, which have no resource type.
    expect(statements.filter((statement) => JSON.stringify(statement.Resource) === '"*"').map((statement) => statement.Sid)).toEqual(["Tracing"]);
  });

  it("is the only role of the stack that can answer an approval, and the only one that writes a release decision", () => {
    const roles = namedRoles(template);
    expect(Object.keys(roles)).toContain(RELEASE_ROLE);
    for (const [name, held] of Object.entries(roles)) {
      if (name === RELEASE_ROLE) continue;
      const actions = actionsOf(held);
      // No other role holds a CodePipeline write, an approval included.
      expect(actions.filter((action) => PIPELINE_WRITES.includes(action))).toEqual([]);
      // And no other role writes under the release partition.
      for (const statement of held.filter((entry) => [entry.Action].flat().includes("dynamodb:PutItem"))) {
        const keys = (statement.Condition?.["ForAllValues:StringLike"]?.["dynamodb:LeadingKeys"] ?? []) as string[];
        expect(keys.length).toBeGreaterThan(0);
        expect(keys.some((key) => key.startsWith("RELEASE") || key === "*")).toBe(false);
      }
    }
    // The roles with a generated name (the authorizer's, the custom resources') hold none either.
    const every = Object.values(policiesOf(template)).flatMap((policy) => policy.Properties.PolicyDocument.Statement);
    expect(every.filter((statement) => [statement.Action].flat().includes("codepipeline:PutApprovalResult")).map((statement) => statement.Sid)).toEqual([
      "AnswerProductionApproval",
    ]);
    expect(JSON.stringify(ofType(template, "AWS::IAM::Policy"))).not.toContain("codepipeline:");
    // Each function writes its own kind of entry: the partitions do not overlap.
    const partitions = [PORTAL_REGISTRAR_AUDIT_KEYS, PORTAL_APPROVER_AUDIT_KEYS, PORTAL_CONTAINMENT_AUDIT_KEYS, PORTAL_SWEEPER_AUDIT_KEYS].flat();
    for (const key of partitions) expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS], key.replaceAll("*", "x"))).toBe(false);
    for (const key of ["RELEASE#ws1/travel-agent", "RELEASE#x"]) {
      expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS], key)).toBe(true);
      expect(covers(partitions, key)).toBe(false);
    }
    // Twin: it reads the decisions on a Workstream's proposals (an approval names who proposed), and cannot write one.
    expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS], "PROPOSALS#ws1/travel-agent")).toBe(true);
    expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS], "PROPOSALS#ws1/travel-agent")).toBe(false);
    expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS], "PROPOSAL-REQUESTS#ws1/travel-agent")).toBe(false);
    // It reads nothing else of the trail: not a proposal as it was made, and not its own partition,
    // which it never reads back.
    for (const other of ["RECORD#abc", "REVIEWS", "CONTAINMENT#arn", "SWEEP#arn", "COST#RUN", "RELEASE#ws1/travel-agent", "PROPOSAL-REQUESTS#ws1/travel-agent"]) {
      expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS], other)).toBe(false);
    }
  });

  it("runs on Python 3.13 on arm64 with two execution environments, and is told its part, the cells and how to verify a token", () => {
    expect(fn.Runtime).toBe("python3.13");
    expect(fn.Architectures).toEqual(["arm64"]);
    expect(fn.Timeout).toBe(29);
    expect(fn.ReservedConcurrentExecutions).toBe(2);
    expect(PORTAL_RELEASE_APPROVER_CONCURRENCY).toBe(2);
    const variables = environmentOf(template, PORTAL_RELEASE_APPROVER_HANDLER);
    // The same variables as the registration functions, with its own part.
    expect(Object.keys(variables).sort()).toEqual(Object.keys(environmentOf(template, "approver_handler.handler")).sort());
    expect(variables.PORTAL_ACTION_ROLE).toBe("release-approver");
    expect(PORTAL_RELEASE_APPROVER_ACTION_ROLE).toBe("release-approver");
    expect(variables.PORTAL_ENV).toBe("nonprod");
    expect(variables.PORTAL_AUDIT_TABLE).toEqual({ Ref: tableId });
    // It verifies the caller's token itself: the issuer and the audience the authorizer checks.
    expect(variables.PORTAL_JWT_ISSUER).toEqual(environmentOf(template, "authorizer_handler.handler").PORTAL_JWT_ISSUER);
    expect(variables.PORTAL_JWT_AUDIENCE).toEqual(environmentOf(template, "authorizer_handler.handler").PORTAL_JWT_AUDIENCE);
    expect(variables.PORTAL_GROUP_TENANT_MAP).toBe(JSON.stringify(TENANT_MAP));
    // The cells name each agent's pipeline: the function takes the pipeline from there, never from a request.
    const cells = JSON.parse(text(variables.PORTAL_CELLS)) as Array<Record<string, unknown>>;
    expect(cells.map((configured) => configured.pipelineName)).toEqual([TRAVEL_PIPELINE, TRAVEL_PIPELINE, CLAIMS_PIPELINE, undefined]);
    // It is told of no queue, no cost table and no secret.
    for (const name of Object.keys(variables)) expect(name).not.toMatch(/QUEUE|COST|SECRET/);
  });

  it("is reached by two routes, each behind the caller authorizer and each with a budget of its own", () => {
    const [[callerId]] = ofType(template, "AWS::ApiGatewayV2::Authorizer").filter(([, authorizer]) => authorizer.Properties.Name === "PortalCaller");
    const budgets = routeBudgets(template);
    for (const decision of ["approve", "reject"]) {
      const key = `POST /api/v1/agents/{agent_id}/release/${decision}`;
      const { handler, route } = served(template, key);
      expect(handler).toBe(PORTAL_RELEASE_APPROVER_HANDLER);
      expect(route.Properties.AuthorizationType).toBe("CUSTOM");
      // Origin secret, token and caller key: never the authorizer of the liveness or the profile route.
      expect(route.Properties.AuthorizerId).toEqual({ Ref: callerId });
      expect(budgets[key]).toEqual({ rate: 25, burst: 50 });
    }
    expect(PORTAL_RELEASE_ROUTE_THROTTLE).toEqual({ rateLimit: 25, burstLimit: 50 });
    // No other route reaches the function, and it serves no read.
    const reaching = routeKeys(template).filter((key) => served(template, key).handler === PORTAL_RELEASE_APPROVER_HANDLER);
    expect(reaching).toEqual(["POST /api/v1/agents/{agent_id}/release/approve", "POST /api/v1/agents/{agent_id}/release/reject"]);
    // The budgets of the routes that were there are what they were.
    expect(budgets["POST /api/v1/agents/{agent_id}/containment/contain"]).toEqual({ rate: 100, burst: 200 });
    expect(budgets["GET /api/v1/health"]).toEqual({ rate: 5, burst: 10 });
    expect(budgets["GET /api/v1/users/me"]).toEqual({ rate: 30, burst: 60 });
    expect(Object.keys(budgets).sort()).toEqual([
      "GET /api/v1/health",
      "GET /api/v1/users/me",
      "POST /api/v1/agents/{agent_id}/containment/contain",
      "POST /api/v1/agents/{agent_id}/containment/release",
      "POST /api/v1/agents/{agent_id}/release/approve",
      "POST /api/v1/agents/{agent_id}/release/reject",
    ]);
    // A stage that names a route must be created after it, and nothing depends in a circle.
    const [[, stage]] = ofType(template, "AWS::ApiGatewayV2::Stage");
    const releaseRoutes = ofType(template, "AWS::ApiGatewayV2::Route").filter(([, route]) => String(route.Properties.RouteKey).includes("/release/"));
    for (const [id] of releaseRoutes) expect(stage.DependsOn).toContain(id);
    expect(dependencyCycle(template.toJSON())).toBeUndefined();
  });

  it("publishes the role for the operator, and says how to treat it", () => {
    const outputs = template.findOutputs("*") as Record<string, { Value: unknown; Description?: string }>;
    expect(outputs.PortalReleaseApproverRoleArn.Value).toEqual({ "Fn::GetAtt": [roleId, "Arn"] });
    expect(outputs.PortalReleaseApproverRoleArn.Description).toContain("protected authority");
  });

  it("passes cdk-nag without a warning, with its reasons written down", () => {
    expect(nagErrors(stack)).toEqual([]);
    const suppressed = policies[0].Metadata?.cdk_nag?.rules_to_suppress ?? [];
    expect(suppressed.map((entry) => entry.id)).toEqual(["AwsSolutions-IAM5"]);
    // The reason describes this policy: the pipelines and the approvals by name, and no Registry.
    expect(suppressed[0].reason).toMatch(/^SEC-049: /);
    expect(suppressed[0].reason).toContain("the production approval actions of each by exact name");
    expect(suppressed[0].reason).not.toContain("Registry");
    const [, , functionResource] = functionWith(template, PORTAL_RELEASE_APPROVER_HANDLER);
    const reasons = Object.fromEntries((functionResource.Metadata?.cdk_nag?.rules_to_suppress ?? []).map((entry) => [entry.id, entry.reason]));
    expect(reasons["NIST.800.53.R5-LambdaInsideVPC"]).toBe(
      "SEC-009: calls AWS service endpoints only (AWS CodePipeline, DynamoDB) and reaches no VPC resource.",
    );
    // Twin: the reasons of the registration functions are what they were.
    const [, , approver] = functionWith(template, "approver_handler.handler");
    const approverReasons = Object.fromEntries((approver.Metadata?.cdk_nag?.rules_to_suppress ?? []).map((entry) => [entry.id, entry.reason]));
    expect(approverReasons["NIST.800.53.R5-LambdaInsideVPC"]).toBe(
      "SEC-009: calls AWS service endpoints only (Registry, DynamoDB) and reaches no VPC resource.",
    );
  });
});

describe("Phase 34 — a pipeline name is a name, because it is written into the ARN of a statement", () => {
  it("stops synthesis for a name that is a pattern or could not be a pipeline's, with or without release approval", () => {
    for (const name of ["*", "agenticai-workload-*", "agenticai-workload-ws1-?", "ws1/travel", "ws1 travel", "ws1:travel", "a".repeat(101), "${Pipeline}"]) {
      expect(() => portal([cell({ pipelineName: name })], { releaseApproval: true })).toThrow(/is not a pipeline name/);
      // The read role's statement names the pipeline too, so the name is refused without the opt-in as well.
      expect(() => portal([cell({ pipelineName: name })])).toThrow(/is not a pipeline name/);
      expect(() => assertPortalPipelineName(name, "test")).toThrow(/no wildcard/);
      expect(PORTAL_PIPELINE_NAME_PATTERN.test(name)).toBe(false);
    }
    // The message names the cell, and the stage refuses the same.
    expect(() => portal([cell({ pipelineName: "*" })])).toThrow("Portal API: cell ws1/travel-agent pipelineName: '*' is not a pipeline name.");
    expect(() => portalStage([{ ...CELL_CONTEXT, pipelineName: "agenticai-*" }], RELEASE_ON)).toThrow(/is not a pipeline name/);
    // Twins: names AWS CodePipeline accepts.
    for (const name of [TRAVEL_PIPELINE, "Fixture.Pipeline_1@portal", "a", "a".repeat(100)]) {
      expect(() => portal([cell({ pipelineName: name })], { releaseApproval: true })).not.toThrow();
      expect(() => assertPortalPipelineName(name, "test")).not.toThrow();
    }
  });

  it("holds the same rule as the portal's functions, which refuse such a name when they start", () => {
    const config = path.join(PORTAL_API, "portal_api", "config.py");
    if (!fs.existsSync(config)) return;
    // `_PIPELINE_NAME` of the API's settings loader, applied with fullmatch.
    const found = /^_PIPELINE_NAME = re\.compile\(r"([^"]+)", re\.ASCII\)$/m.exec(fs.readFileSync(config, "utf8"));
    expect(found).not.toBeNull();
    expect(`^${found![1]}$`).toBe(PORTAL_PIPELINE_NAME_PATTERN.source);
  });

  it("names each pipeline once, in order, whichever cells name it", () => {
    expect(portalPipelineNames(CELLS)).toEqual([TRAVEL_PIPELINE, CLAIMS_PIPELINE]);
    expect(portalPipelineNames([...CELLS].reverse())).toEqual([TRAVEL_PIPELINE, CLAIMS_PIPELINE]);
    expect(portalPipelineNames([cell(), cell({ agentId: "other" })])).toEqual([]);
    expect(portalReleaseApprovalTargets([cell()])).toEqual([]);
  });
});

describe("Phase 34 — the read API with release approval", () => {
  const off = Template.fromStack(portal(CELLS));
  const on = Template.fromStack(portal(CELLS, { releaseApproval: true }));

  it("gains two reads of the pipelines the cells name, their state and their declaration, and still holds no write", () => {
    const before = roleNamed(off, READ_ROLE).statements;
    const after = roleNamed(on, READ_ROLE).statements;
    const added = after.filter((statement) => !before.some((other) => other.Sid === statement.Sid));
    expect(added.map((statement) => statement.Sid)).toEqual(["PortalReadReleaseApprovalState"]);
    expect(after.filter((statement) => statement.Sid !== "PortalReadReleaseApprovalState")).toEqual(before);
    expect(allows(added[0])).toEqual({
      actions: ["codepipeline:GetPipeline", "codepipeline:GetPipelineState"],
      resources: [pipelineArn(TRAVEL_PIPELINE), pipelineArn(CLAIMS_PIPELINE)].sort(),
      condition: null,
    });
    expect([...PORTAL_API_RELEASE_STATE_ACTIONS]).toEqual(["codepipeline:GetPipelineState", "codepipeline:GetPipeline"]);
    // The same pipelines as the release evidence it already reads, and no pattern.
    const evidence = after.find((statement) => statement.Sid === "PortalReadReleaseEvidence")!;
    expect(allows(evidence).resources).toEqual(allows(added[0]).resources);
    expect(sorted([evidence.Action].flat())).toEqual(sorted(PORTAL_API_PIPELINE_ACTIONS));
    // It reads which approval waits, and whether the pipeline takes it only with a release
    // receipt. It cannot answer one, and holds no other pipeline action.
    const pipelineActions = actionsOf(after).filter((action) => action.startsWith("codepipeline:"));
    expect(sorted(pipelineActions)).toEqual([
      "codepipeline:GetPipeline",
      "codepipeline:GetPipelineState",
      "codepipeline:ListActionExecutions",
      "codepipeline:ListPipelineExecutions",
    ]);
    expect(actionsOf(after).filter((action) => PIPELINE_WRITES.includes(action))).toEqual([]);
    // Twin: without the opt-in the read role holds no action that returns an approval token,
    // and none that returns the declaration of a pipeline.
    expect(actionsOf(before)).not.toContain("codepipeline:GetPipelineState");
    expect(actionsOf(before)).not.toContain("codepipeline:GetPipeline");
  });

  it("can read when a waiting approval began: the actions of an execution, on the pipelines the cells name and on no other", () => {
    // The state of a pipeline holds no time for a manual approval that still waits (measured
    // live 2026-11-30: status InProgress and no lastStatusChange). The time is the start of
    // the approval's action execution, which ListActionExecutions returns and which AWS
    // CodePipeline authorizes against the pipeline (Service Authorization Reference, read
    // 2026-11-30). The read role holds that action for the release evidence it has always
    // read, on the same pipelines, so the reading of the time needs no further grant.
    const action = "codepipeline:ListActionExecutions";
    const pipelines = [pipelineArn(TRAVEL_PIPELINE), pipelineArn(CLAIMS_PIPELINE)].sort();
    for (const template of [on, off]) {
      const holding = roleNamed(template, READ_ROLE).statements.filter((statement) => [statement.Action].flat().includes(action));
      expect(holding.map((statement) => statement.Sid)).toEqual(["PortalReadReleaseEvidence"]);
      expect(allows(holding[0])).toEqual({ actions: sorted(PORTAL_API_PIPELINE_ACTIONS), resources: pipelines, condition: null });
    }
    expect(PORTAL_API_PIPELINE_ACTIONS).toContain(action);
    // The pipelines are those whose approval state it reads, and those the release approval
    // function reads the same action on: one list, by exact ARN.
    const granted = grantOf(roleNamed(on, READ_ROLE).statements);
    expect(granted.PortalReadReleaseApprovalState.resources).toEqual(pipelines);
    const approver = grantOf(roleNamed(on, RELEASE_ROLE).statements).ReadReleasePipelines;
    expect(approver.actions).toContain(action);
    expect(approver.resources).toEqual(pipelines);
    // No pattern, so a pipeline no cell names is not read: another pipeline of the account, a
    // name that begins like a named one, the same name in another Region or account.
    for (const arn of pipelines) {
      expect(arn).not.toMatch(/[*?]/);
      expect(covers(pipelines, arn)).toBe(true);
    }
    for (const other of [
      pipelineArn("AgenticAI-Platform-Pipeline"),
      pipelineArn(`${TRAVEL_PIPELINE}-2`),
      pipelineArn(TRAVEL_PIPELINE, "us-east-1"),
      pipelineArn(TRAVEL_PIPELINE, REGION, CELL),
    ]) {
      expect(covers(pipelines, other)).toBe(false);
    }
    // Twin: a portal whose cells name no pipeline holds no action of AWS CodePipeline at all.
    const unnamed = roleNamed(Template.fromStack(portal([cell(), cell({ tenantId: "ws2", agentId: "claims-agent" })])), READ_ROLE);
    expect(actionsOf(unnamed.statements).filter((held) => held.startsWith("codepipeline:"))).toEqual([]);
  });

  it("is told that release approval is on, and no other function is told anything new", () => {
    expect(PORTAL_RELEASE_APPROVAL_VARIABLE).toBe("PORTAL_RELEASE_APPROVAL");
    expect(PORTAL_FEATURE_ON).toBe("true");
    expect(environmentOf(on, "handler.handler").PORTAL_RELEASE_APPROVAL).toBe("true");
    expect(environmentOf(off, "handler.handler").PORTAL_RELEASE_APPROVAL).toBeUndefined();
    const { PORTAL_RELEASE_APPROVAL: _told, ...others } = environmentOf(on, "handler.handler");
    expect(others).toEqual(environmentOf(off, "handler.handler"));
    for (const handler of ["registrar_handler.handler", "approver_handler.handler", "containment_handler.handler", "sweep_handler.handler", "authorizer_handler.handler"]) {
      expect(environmentOf(on, handler)).toEqual(environmentOf(off, handler));
    }
  });

  it("tells the web application that a release decision can be taken only when a route takes one", () => {
    expect(portal(CELLS, { releaseApproval: true }).webConfig.features).toEqual({ readOnly: false, governedActions: true, releaseApproval: true });
    // Twin: without the opt-in the key is not written at all, so no value can be read as on.
    expect(portal(CELLS).webConfig.features).toEqual({ readOnly: false, governedActions: true });
    expect(portal(CELLS, { releaseApproval: false }).webConfig.features).toEqual({ readOnly: false, governedActions: true });
  });
});

describe("Phase 34 — the opt-in: without agenticai/portalReleaseApproval the stack has none of it", () => {
  const off = portal(CELLS);
  const offTemplate = Template.fromStack(off);
  const on = portal(CELLS, { releaseApproval: true });
  const onTemplate = Template.fromStack(on);

  it("has no release approval function, role, route or statement, and nothing can answer an approval", () => {
    expect(ofType(offTemplate, "AWS::Lambda::Function").map(([, fn]) => fn.Properties.Handler)).not.toContain(PORTAL_RELEASE_APPROVER_HANDLER);
    expect(ofType(offTemplate, "AWS::IAM::Role").map(([, role]) => role.Properties.RoleName)).not.toContain(RELEASE_ROLE);
    expect(routeKeys(offTemplate).filter((key) => key.includes("/release/"))).toEqual([]);
    const written = JSON.stringify(offTemplate.toJSON());
    for (const trace of [
      "PutApprovalResult",
      "GetPipelineState",
      // The declaration of a pipeline is read by nothing either (the word is also the beginning of the one above).
      "codepipeline:GetPipeline",
      "AnswerProductionApproval",
      "ReadReleasePipelines",
      "PortalReadReleaseApprovalState",
      "PortalReleaseApprover",
      "release_approver_handler",
      "release-approver",
      "PORTAL_RELEASE_APPROVAL",
      "RELEASE#",
      "PROPOSALS#",
      "/release/",
      "ProdGatewayApproval",
    ]) {
      expect(written).not.toContain(trace);
    }
    expect(Object.keys(offTemplate.findOutputs("*")).filter((name) => name.includes("Release"))).toEqual([]);
    expect(nagErrors(off)).toEqual([]);
  });

  it("adds, when it is switched on, exactly the function's nine resources and changes four that were there", () => {
    const before = resourcesIn(offTemplate);
    const after = resourcesIn(onTemplate);
    const added = Object.keys(after).filter((id) => !(id in before));
    expect(added.map((id) => after[id].Type).sort()).toEqual([
      "AWS::ApiGatewayV2::Integration",
      "AWS::ApiGatewayV2::Route",
      "AWS::ApiGatewayV2::Route",
      "AWS::IAM::ManagedPolicy",
      "AWS::IAM::Role",
      "AWS::Lambda::Function",
      "AWS::Lambda::Permission",
      "AWS::Lambda::Permission",
      "AWS::Logs::LogGroup",
    ]);
    expect(Object.keys(before).filter((id) => !(id in after))).toEqual([]);
    // What changes among the resources that were there: the read role's policy (one statement),
    // the read function (one variable), the stage (two route budgets) and the resource that
    // publishes config.json.
    const changed = Object.keys(before).filter((id) => JSON.stringify(before[id]) !== JSON.stringify(after[id]));
    expect(changed.map((id) => after[id].Type).sort()).toEqual([
      "AWS::ApiGatewayV2::Stage",
      "AWS::IAM::ManagedPolicy",
      "AWS::Lambda::Function",
      "Custom::CDKBucketDeployment",
    ]);
    const [changedFunction] = changed.filter((id) => after[id].Type === "AWS::Lambda::Function");
    expect(after[changedFunction].Properties.Handler).toBe("handler.handler");
    const [changedPolicy] = changed.filter((id) => after[id].Type === "AWS::IAM::ManagedPolicy");
    expect(JSON.stringify(after[changedPolicy].Properties.PolicyDocument)).toContain("PortalReadReleaseApprovalState");
    // One more output, and none taken away.
    const names = (template: Template): string[] => Object.keys(template.findOutputs("*")).sort();
    expect(names(onTemplate).filter((name) => !names(offTemplate).includes(name))).toEqual(["PortalReleaseApproverRoleArn"]);
    expect(names(offTemplate).filter((name) => !names(onTemplate).includes(name))).toEqual([]);
  });

  it("stops synthesis without governed actions, and without a cell that names a pipeline", () => {
    const ungoverned = { governedActions: undefined, agentRegistry: undefined };
    // Without containment, which asks for governed actions itself.
    const plain = CELLS.map((entry) => ({ ...entry, containment: false }));
    expect(() => portal(plain, { ...ungoverned, releaseApproval: true })).toThrow(`AgentFactoryPortalStack: ${PORTAL_RELEASE_APPROVAL_NEEDS_ACTIONS}.`);
    expect(PORTAL_RELEASE_APPROVAL_NEEDS_ACTIONS).toContain("agenticai/portalGovernedActions=true");
    const withoutPipeline = [cell(), cell({ tenantId: "ws2", agentId: "claims-agent" })];
    expect(() => portal(withoutPipeline, { releaseApproval: true })).toThrow(`AgentFactoryPortalStack: ${PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE}.`);
    expect(() => portal([], { releaseApproval: true })).toThrow(PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE);
    expect(PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE).toContain("pipelineName");
    // Twins: the same stacks without the opt-in, and one cell with a pipeline is enough with it.
    expect(() => portal(plain, ungoverned)).not.toThrow();
    expect(() => portal(plain, { releaseApproval: true })).not.toThrow();
    expect(() => portal(withoutPipeline)).not.toThrow();
    expect(() => portal([...withoutPipeline, cell({ agentId: "third", pipelineName: TRAVEL_PIPELINE })], { releaseApproval: true })).not.toThrow();
  });
});

describe("Phase 34 — a decision route's budget cannot be used up by one signed-in person", () => {
  it("is the size of the budget the reads share, which synthesis holds above what the edge lets one address send", () => {
    for (const budget of [PORTAL_RELEASE_ROUTE_THROTTLE, PORTAL_PROPOSAL_ROUTE_THROTTLE]) {
      expect(budget).toEqual(PORTAL_DEFAULT_ROUTE_THROTTLE);
      // Per window of the web ACL: more than one person may send, and more than one address may.
      expect(budget.rateLimit * PORTAL_API_RATE_WINDOW_SECONDS).toBeGreaterThan(PORTAL_API_CALLER_RATE_LIMIT);
      expect(budget.rateLimit * PORTAL_API_RATE_WINDOW_SECONDS).toBeGreaterThan(PORTAL_API_SOURCE_RATE_LIMIT);
      // The check the edge stack makes for the read budget holds for a decision route's too.
      expect(() =>
        assertPortalApiRateLimits(PORTAL_API_CALLER_RATE_LIMIT, PORTAL_API_SOURCE_RATE_LIMIT, { read: budget, profile: PORTAL_PROFILE_ROUTE_THROTTLE }),
      ).not.toThrow();
    }
    // Twin: a budget of 5 a second, the size of what one person may send, is one that check refuses.
    expect(() =>
      assertPortalApiRateLimits(PORTAL_API_CALLER_RATE_LIMIT, PORTAL_API_SOURCE_RATE_LIMIT, {
        read: { rateLimit: 5, burstLimit: 10 },
        profile: PORTAL_PROFILE_ROUTE_THROTTLE,
      }),
    ).toThrow(/one address could use all of it/);
    expect(5 * PORTAL_API_RATE_WINDOW_SECONDS).toBe(PORTAL_API_CALLER_RATE_LIMIT);
  });

  it("leaves the cost of a flood to the function's two execution environments", () => {
    const template = Template.fromStack(portal(CELLS, { releaseApproval: true, changeProposals: true }));
    for (const handler of [PORTAL_RELEASE_APPROVER_HANDLER, PORTAL_PROPOSER_HANDLER, PORTAL_CHANGE_APPROVER_HANDLER]) {
      expect(functionWith(template, handler)[1].ReservedConcurrentExecutions).toBe(2);
    }
    // Twin: the functions that were there keep theirs.
    expect(functionWith(template, "approver_handler.handler")[1].ReservedConcurrentExecutions).toBe(5);
    expect(functionWith(template, "containment_handler.handler")[1].ReservedConcurrentExecutions).toBe(20);
    // Every route of the six has a budget of its own: none draws on the budget the reads share.
    const budgets = routeBudgets(template);
    const decisions = routeKeys(template).filter((key) => key.includes("/release/") || key.includes("/proposals"));
    expect(decisions).toHaveLength(6);
    for (const key of decisions) expect(budgets[key]).toEqual({ rate: 25, burst: 50 });
  });
});

describe("Phase 34 — the construct on its own holds the same rule as the stack", () => {
  /** The governed actions built without the portal stack, as another stack could build them. */
  function actionsAlone(
    cells: PortalCell[],
    options: { releaseApproval?: boolean; changeProposals?: boolean; readApiChangeProposals?: boolean },
  ): Stack {
    const stack = new Stack(new App(), "Alone", { env: { account: PLATFORM, region: REGION } });
    const issuer = "https://login.microsoftonline.com/11111111-2222-4333-8444-555555555555/v2.0";
    const identity = {
      identityProvider: "entra" as const,
      jwtIssuer: issuer,
      jwtAudience: ["api://portal"],
      jwksUrl: "https://login.microsoftonline.com/11111111-2222-4333-8444-555555555555/discovery/v2.0/keys",
      groupRoleMap: { "human-approvers": "approver" as const },
      allowedOrigins: ["https://portal.example"],
    };
    const api = new PortalApi(stack, "Api", {
      environment: "nonprod",
      codePath: apiCode,
      registryId: TOOL_REGISTRY.id,
      registryArn: TOOL_REGISTRY.arn,
      cells,
      originSecrets: new PortalOriginSecrets(stack, "OriginSecrets", { environment: "nonprod", generation: 1 }).accepted,
      changeProposals: options.readApiChangeProposals,
      ...identity,
    });
    new PortalActions(stack, "Actions", {
      environment: "nonprod",
      codePath: apiCode,
      httpApi: api.httpApi,
      authorizer: api.authorizer,
      registryId: AGENT_REGISTRY.id,
      registryArn: AGENT_REGISTRY.arn,
      auditTable: new PortalAuditTrail(stack, "Audit", { environment: "nonprod" }).table,
      groupTenantMap: TENANT_MAP,
      cells,
      releaseApproval: options.releaseApproval,
      changeProposals: options.changeProposals ? { toolRegistry: TOOL_REGISTRY } : undefined,
      ...identity,
    });
    return stack;
  }

  it("refuses release approval without a cell that names a pipeline, and builds the function with one", () => {
    expect(() => actionsAlone([cell()], { releaseApproval: true })).toThrow(
      "Portal actions: release approval needs at least one cell with pipelineName.",
    );
    expect(() => actionsAlone([], { releaseApproval: true })).toThrow(/release approval needs at least one cell with pipelineName/);
    // Twins: the same cells without the opt-in, and a cell with a pipeline with it.
    expect(() => actionsAlone([cell()], {})).not.toThrow();
    const built = Template.fromStack(actionsAlone([cell({ pipelineName: TRAVEL_PIPELINE })], { releaseApproval: true }));
    const answer = roleNamed(built, RELEASE_ROLE).statements.find((statement) => statement.Sid === "AnswerProductionApproval")!;
    expect(allows(answer).resources).toEqual([`${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdApproval`, `${pipelineArn(TRAVEL_PIPELINE)}/Prod/ProdGatewayApproval`]);
    // Without either opt-in the construct builds the two registration functions and nothing of the three new ones.
    const plain = Object.keys(namedRoles(Template.fromStack(actionsAlone([cell()], {}))));
    for (const name of [RELEASE_ROLE, PROPOSER_ROLE, CHANGE_APPROVER_ROLE]) expect(plain).not.toContain(name);
  });

  it("builds the two proposal functions on the Registry it is handed for the tool records, and not on the agent Registry", () => {
    const built = Template.fromStack(actionsAlone([cell()], { changeProposals: true }));
    for (const name of [PROPOSER_ROLE, CHANGE_APPROVER_ROLE]) {
      const registry = roleNamed(built, name).statements.find((statement) => statement.Sid === "RegistryRecords")!;
      expect(allows(registry).resources).toEqual([TOOL_REGISTRY.arn, `${TOOL_REGISTRY.arn}/record/*`]);
    }
    // Twin: the registration functions of the same construct stay on the agent Registry.
    for (const name of ["AgenticAI-RegistryRegistrar-nonprod", "AgenticAI-RegistryApprover-nonprod"]) {
      const registry = roleNamed(built, name).statements.find((statement) => statement.Sid === "RegistryRecords")!;
      expect(allows(registry).resources).toEqual([AGENT_REGISTRY.arn, `${AGENT_REGISTRY.arn}/record/*`]);
    }
  });

  it("tells the read function of a cell's proposal checks only while change proposals are on, with or without the stack's refusal", () => {
    // The stack refuses a cell with proposalChecks while change proposals are off. The read API
    // construct, used without the stack, is handed the same cells and says nothing of the grant:
    // no function checks a proposal, so the read function has nothing to say about where one
    // can be checked.
    const granted = [cell({ proposalChecks: true })];
    const cellsOfReadFunction = (stack: Stack): Array<Record<string, unknown>> =>
      JSON.parse(text(environmentOf(Template.fromStack(stack), "handler.handler").PORTAL_CELLS)) as Array<Record<string, unknown>>;
    const off = cellsOfReadFunction(actionsAlone(granted, {}));
    expect(off).toHaveLength(1);
    expect(off[0]).not.toHaveProperty("proposalChecks");
    expect(environmentOf(Template.fromStack(actionsAlone(granted, {})), "handler.handler")).not.toHaveProperty("PORTAL_CHANGE_PROPOSALS");
    // Twin: the same cells with change proposals on.
    const on = cellsOfReadFunction(actionsAlone(granted, { changeProposals: true, readApiChangeProposals: true }));
    expect(on).toHaveLength(1);
    expect(on[0].proposalChecks).toBe(true);
    expect(environmentOf(Template.fromStack(actionsAlone(granted, { changeProposals: true, readApiChangeProposals: true })), "handler.handler").PORTAL_CHANGE_PROPOSALS).toBe("true");
  });
});

describe("Phase 34 — the portal stage takes release approval from context", () => {
  const cells = [PIPELINE_CELL_CONTEXT];
  const releaseRole = (stack: AgentFactoryPortalStack): string[] =>
    ofType(Template.fromStack(stack), "AWS::IAM::Role")
      .map(([, role]) => String(role.Properties.RoleName))
      .filter((name) => name === RELEASE_ROLE);

  it("is off unless the deployment says true, and a value that only looks like true stops synthesis", () => {
    expect(releaseRole(portalStage(cells))).toEqual([]);
    expect(releaseRole(portalStage(cells, { "agenticai/portalReleaseApproval": "false" }))).toEqual([]);
    expect(releaseRole(portalStage(cells, { "agenticai/portalReleaseApproval": false }))).toEqual([]);
    expect(releaseRole(portalStage(cells, RELEASE_ON))).toEqual([RELEASE_ROLE]);
    expect(releaseRole(portalStage(cells, { "agenticai/portalReleaseApproval": true }))).toEqual([RELEASE_ROLE]);
    for (const value of ["yes", "1", "TRUE", "True", "on", "enabled", 1, "", ["true"], { on: true }]) {
      expect(() => portalStage(cells, { "agenticai/portalReleaseApproval": value })).toThrow(
        "Context agenticai/portalReleaseApproval must be true or false.",
      );
    }
  });

  it("refuses the opt-in without governed actions or without a pipeline, and names what is missing", () => {
    expect(() => portalStage(cells, { ...RELEASE_ON, "agenticai/portalGovernedActions": "false" })).toThrow(PORTAL_RELEASE_APPROVAL_NEEDS_ACTIONS);
    expect(() => portalStage([CELL_CONTEXT], RELEASE_ON)).toThrow(PORTAL_RELEASE_APPROVAL_NEEDS_PIPELINE);
    // Twins.
    expect(() => portalStage([CELL_CONTEXT])).not.toThrow();
    expect(() => portalStage(cells, RELEASE_ON)).not.toThrow();
  });

  it("refuses an API bundle built before the release approval function existed, only when the function is deployed", () => {
    const older = fs.mkdtempSync(path.join(assets, "older-api-"));
    for (const name of fs.readdirSync(apiCode)) {
      if (name !== PORTAL_RELEASE_APPROVER_FILE) fs.copyFileSync(path.join(apiCode, name), path.join(older, name));
    }
    const olderBundle = { "agenticai/portalApiCodePath": older };
    expect(() => portalStage(cells, { ...RELEASE_ON, ...olderBundle })).toThrow(
      new RegExp(`has no ${PORTAL_RELEASE_APPROVER_FILE.replace(".", "\\.")}, which this stack deploys`),
    );
    // Twins: the same bundle without the opt-in, and the current bundle with it.
    expect(() => portalStage(cells, olderBundle)).not.toThrow();
    expect(() => portalStage(cells, RELEASE_ON)).not.toThrow();
  });

  it("tags what it adds like every resource of the stack", () => {
    const template = Template.fromStack(portalStage(cells, RELEASE_ON));
    const { role } = roleNamed(template, RELEASE_ROLE);
    expect(role.Properties.Tags).toEqual(expect.arrayContaining([{ Key: "application-id", Value: "agent-factory-portal" }]));
  });
});

describe("Phase 34 — the two proposal functions (Platform account, with agenticai/portalChangeProposals)", () => {
  const stack = portal(PROPOSAL_CELLS, { changeProposals: true });
  const template = Template.fromStack(stack);
  const [proposerId, proposerFn] = functionWith(template, PORTAL_PROPOSER_HANDLER);
  const [approverId, approverFn] = functionWith(template, PORTAL_CHANGE_APPROVER_HANDLER);
  const proposer = roleNamed(template, PROPOSER_ROLE);
  const changeApprover = roleNamed(template, CHANGE_APPROVER_ROLE);
  const [[tableId]] = ofType(template, "AWS::DynamoDB::Table");
  const logsOf = (part: string): string => ofType(template, "AWS::Logs::LogGroup").filter(([id]) => id.includes(`${part}Logs`))[0][0];

  it("are two functions with a role each, which only AWS Lambda assumes", () => {
    expect(PORTAL_PROPOSER_HANDLER).toBe("proposer_handler.handler");
    expect(PORTAL_PROPOSER_FILE).toBe("proposer_handler.py");
    expect(PORTAL_CHANGE_APPROVER_HANDLER).toBe("change_approver_handler.handler");
    expect(PORTAL_CHANGE_APPROVER_FILE).toBe("change_approver_handler.py");
    expect(portalProposerRoleName("nonprod")).toBe(PROPOSER_ROLE);
    expect(portalChangeApproverRoleName("nonprod")).toBe(CHANGE_APPROVER_ROLE);
    expect(portalProposerRoleName("prod")).toBe("AgenticAI-PortalProposer-prod");
    expect(portalChangeApproverRoleName("prod")).toBe("AgenticAI-PortalChangeApprover-prod");
    expect(proposer.id).not.toBe(changeApprover.id);
    expect(proposerFn.Role).toEqual({ "Fn::GetAtt": [proposer.id, "Arn"] });
    expect(approverFn.Role).toEqual({ "Fn::GetAtt": [changeApprover.id, "Arn"] });
    for (const [found, functionId] of [
      [proposer, proposerId],
      [changeApprover, approverId],
    ] as const) {
      expect(found.role.Properties.AssumeRolePolicyDocument).toEqual({
        Version: "2012-10-17",
        Statement: [{ Action: "sts:AssumeRole", Effect: "Allow", Principal: { Service: "lambda.amazonaws.com" } }],
      });
      // One function runs under it. One managed policy, no inline policy and no AWS managed policy.
      const underIt = ofType(template, "AWS::Lambda::Function").filter(([, other]) => JSON.stringify(other.Properties.Role).includes(found.id));
      expect(underIt.map(([id]) => id)).toEqual([functionId]);
      expect(found.policies).toHaveLength(1);
      expect(found.role.Properties.Policies).toBeUndefined();
      expect(found.role.Properties.ManagedPolicyArns).toBeUndefined();
      expect(ofType(template, "AWS::IAM::Policy").filter(([, inline]) => JSON.stringify(inline.Properties.Roles).includes(found.id))).toEqual([]);
    }
  });

  it("read the same things and differ in the one partition each may write: a proposal, or a decision on one", () => {
    const shared = (part: string): Record<string, Allowed> => ({
      WriteOwnLogs: {
        actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
        resources: [`<${logsOf(part)}.Arn>`, `<${logsOf(part)}.Arn>:*`],
        condition: null,
      },
      Tracing: { actions: ["xray:PutTelemetryRecords", "xray:PutTraceSegments"], resources: ["*"], condition: null },
      // The tool records of the Platform Registry, and nothing of the agent Registry.
      RegistryRecords: {
        actions: ["agent-registry:GetRegistryRecord", "agent-registry:ListRegistryRecords"],
        resources: [TOOL_REGISTRY.arn, `${TOOL_REGISTRY.arn}/record/*`],
        condition: null,
      },
      // The fleet reader of the one account that said its reader trusts the two functions, by
      // exact ARN. The other account has cells too, and its reader is not named.
      AssumeCellFleetReader: { actions: ["sts:AssumeRole"], resources: [readerOf(CELL)], condition: null },
      // Both read what was proposed and what was decided.
      AuditTrailRead: {
        actions: ["dynamodb:Query"],
        resources: [`<${tableId}.Arn>`],
        condition: leadingKeys("PROPOSAL-REQUESTS#*", "PROPOSALS#*"),
      },
    });
    // The proposer writes a proposal as it was made, and its withdrawal.
    expect(grantOf(proposer.statements)).toEqual({
      ...shared("Proposer"),
      AuditTrailWrite: { actions: ["dynamodb:PutItem"], resources: [`<${tableId}.Arn>`], condition: leadingKeys("PROPOSAL-REQUESTS#*") },
    });
    // The change approver writes the decision on one, in the partition release approval reads.
    expect(grantOf(changeApprover.statements)).toEqual({
      ...shared("ChangeApprover"),
      AuditTrailWrite: { actions: ["dynamodb:PutItem"], resources: [`<${tableId}.Arn>`], condition: leadingKeys("PROPOSALS#*") },
    });
    expect([...PORTAL_PROPOSER_AUDIT_KEYS]).toEqual(["PROPOSAL-REQUESTS#*"]);
    expect([...PORTAL_CHANGE_APPROVER_AUDIT_KEYS]).toEqual(["PROPOSALS#*"]);
    expect([...PORTAL_PROPOSAL_AUDIT_READ_KEYS]).toEqual(["PROPOSAL-REQUESTS#*", "PROPOSALS#*"]);
    // The decisions are where the release approval function looks for the approval of a proposal.
    expect([...PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS]).toEqual([...PORTAL_CHANGE_APPROVER_AUDIT_KEYS]);
    expect(sorted(PORTAL_PROPOSAL_REGISTRY_ACTIONS)).toEqual(["agent-registry:GetRegistryRecord", "agent-registry:ListRegistryRecords"]);
    // The two roles hold the same actions; what differs is one leading key.
    expect(sorted(actionsOf(proposer.statements))).toEqual(sorted(actionsOf(changeApprover.statements)));
    expect(sorted(actionsOf(proposer.statements))).toEqual(
      sorted([...OWN_TELEMETRY, ...PORTAL_PROPOSAL_REGISTRY_ACTIONS, "sts:AssumeRole", "dynamodb:PutItem", "dynamodb:Query"]),
    );
  });

  it("keeps the two-person rule in IAM: the proposer function cannot write a decision, and the change approver function cannot write a proposal", () => {
    const requests = [...PORTAL_PROPOSER_AUDIT_KEYS];
    const decisions = [...PORTAL_CHANGE_APPROVER_AUDIT_KEYS];
    for (const workstream of ["ws1/travel-agent", "ws2/claims-agent", "x"]) {
      // A proposal as it was made is under the proposer's partition, and not under the change approver's.
      expect(covers(requests, `PROPOSAL-REQUESTS#${workstream}`)).toBe(true);
      expect(covers(decisions, `PROPOSAL-REQUESTS#${workstream}`)).toBe(false);
      // A decision is under the change approver's partition, and not under the proposer's.
      expect(covers(decisions, `PROPOSALS#${workstream}`)).toBe(true);
      expect(covers(requests, `PROPOSALS#${workstream}`)).toBe(false);
      // Both read both.
      for (const key of [`PROPOSAL-REQUESTS#${workstream}`, `PROPOSALS#${workstream}`]) {
        expect(covers([...PORTAL_PROPOSAL_AUDIT_READ_KEYS], key)).toBe(true);
      }
    }
    // Neither pattern is the beginning of the other: IAM compares each as it is written.
    expect(requests.concat(decisions).join(" ")).toBe("PROPOSAL-REQUESTS#* PROPOSALS#*");
    // Neither writes or reads a registration's history, a containment, a sweep, a release decision or the cost snapshot.
    for (const other of ["RECORD#abc", "RECORD#NAME#x", "REVIEWS", "CONTAINMENT#arn", "SWEEP#arn", "RELEASE#ws1/travel-agent", "COST#RUN", "PROPOSAL", "PROPOSALS", "PROPOSAL-REQUESTS", "PROPOSAL-DECISIONS#x", "DECISIONS#x"]) {
      for (const keys of [requests, decisions, [...PORTAL_PROPOSAL_AUDIT_READ_KEYS]]) expect(covers(keys, other)).toBe(false);
    }
    // And no other function of the stack writes a proposal or a decision on one.
    const others = [
      PORTAL_REGISTRAR_AUDIT_KEYS,
      PORTAL_APPROVER_AUDIT_KEYS,
      PORTAL_CONTAINMENT_AUDIT_KEYS,
      PORTAL_SWEEPER_AUDIT_KEYS,
      PORTAL_RELEASE_APPROVER_AUDIT_KEYS,
      PORTAL_COST_SNAPSHOT_KEYS,
    ].flat();
    for (const key of ["PROPOSAL-REQUESTS#ws1/travel-agent", "PROPOSALS#ws1/travel-agent"]) expect(covers(others, key)).toBe(false);
    const full = Template.fromStack(portal(CELLS, { changeProposals: true, releaseApproval: true }));
    for (const [name, held] of Object.entries(namedRoles(full))) {
      for (const statement of held.filter((entry) => [entry.Action].flat().includes("dynamodb:PutItem"))) {
        const keys = (statement.Condition?.["ForAllValues:StringLike"]?.["dynamodb:LeadingKeys"] ?? []) as string[];
        // Every write of the audit trail is held to a partition, and to one function's own.
        expect(keys.length).toBeGreaterThan(0);
        const writesRequests = keys.some((key) => covers([key], "PROPOSAL-REQUESTS#x"));
        const writesDecisions = keys.some((key) => covers([key], "PROPOSALS#x"));
        expect(writesRequests).toBe(name === PROPOSER_ROLE);
        expect(writesDecisions).toBe(name === CHANGE_APPROVER_ROLE);
      }
    }
  });

  it("hold no write in a Registry, a cell or a pipeline, and no secret: a decision yields a descriptor and nothing else", () => {
    for (const { statements } of [proposer, changeApprover]) {
      const actions = actionsOf(statements);
      // The Registry: two reads, of the Platform Registry only.
      expect(sorted(actions.filter((action) => action.startsWith("agent-registry:")))).toEqual(sorted(PORTAL_PROPOSAL_REGISTRY_ACTIONS));
      for (const write of [...PORTAL_REGISTRAR_REGISTRY_ACTIONS, ...PORTAL_APPROVER_REGISTRY_ACTIONS].filter(
        (action) => !PORTAL_PROPOSAL_REGISTRY_ACTIONS.includes(action),
      )) {
        expect(actions).not.toContain(write);
      }
      const registry = statements.find((statement) => statement.Sid === "RegistryRecords")!;
      expect(JSON.stringify(registry.Resource)).not.toContain(AGENT_REGISTRY.id);
      // No pipeline action, no secret (the portal holds no repository credential), no key, no
      // queue, and no AgentCore or CloudWatch action of its own: what it reads of a cell, it reads
      // as the cell's fleet reader.
      for (const prefix of ["codepipeline:", "secretsmanager:", "kms:", "sqs:", "bedrock", "cloudwatch:", "iam:", "lambda:", "ssm:", "s3:", "codeconnections:", "codestar-connections:", "codecommit:"]) {
        expect(actions.filter((action) => action.startsWith(prefix))).toEqual([]);
      }
      // It appends and reads the audit trail. It cannot rewrite, delete or scan it.
      expect(sorted(actions.filter((action) => action.startsWith("dynamodb:")))).toEqual(["dynamodb:PutItem", "dynamodb:Query"]);
      // It assumes a fleet reader, which is read-only, and no role that can change a cell.
      const assume = statements.find((statement) => statement.Sid === "AssumeCellFleetReader")!;
      const assumed = [assume.Resource].flat().map(text);
      expect(assumed.join(" ")).not.toMatch(/[*?]/);
      for (const refused of [
        `arn:aws:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-nonprod`,
        `arn:aws:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-Sweep-nonprod`,
        `arn:aws:iam::${CELL}:role/AgenticAI-PortalCostReader-nonprod`,
        `arn:aws:iam::${PLATFORM}:role/${READ_ROLE}`,
        `arn:aws:iam::${PLATFORM}:role/${RELEASE_ROLE}`,
        readerOf(PLATFORM),
        // The reader of an account that has cells and did not say it trusts the two functions.
        readerOf(OTHER_CELL),
      ]) {
        expect(covers(assumed, refused)).toBe(false);
      }
      expect(statements.filter((statement) => JSON.stringify(statement.Resource) === '"*"').map((statement) => statement.Sid)).toEqual(["Tracing"]);
    }
    // Neither can answer a pipeline's approval, with or without release approval beside them.
    const full = namedRoles(Template.fromStack(portal(CELLS, { changeProposals: true, releaseApproval: true })));
    for (const name of [PROPOSER_ROLE, CHANGE_APPROVER_ROLE]) {
      expect(actionsOf(full[name]).filter((action) => action.startsWith("codepipeline:"))).toEqual([]);
    }
  });

  it("is handed an account's fleet reader only where a cell of the account says its reader trusts the two functions", () => {
    const cellsOf = (built: Template, handler: string): Array<Record<string, unknown>> =>
      JSON.parse(text(environmentOf(built, handler).PORTAL_CELLS)) as Array<Record<string, unknown>>;
    // No cell says so: no reader is named, the role cannot assume anything, and no cell carries the flag.
    for (const cells of [[], CELLS]) {
      const ungranted = Template.fromStack(portal(cells, { changeProposals: true }));
      for (const name of [PROPOSER_ROLE, CHANGE_APPROVER_ROLE]) {
        const held = roleNamed(ungranted, name).statements;
        expect(held.map((statement) => statement.Sid)).not.toContain("AssumeCellFleetReader");
        expect(actionsOf(held)).not.toContain("sts:AssumeRole");
      }
      expect(cellsOf(ungranted, PORTAL_PROPOSER_HANDLER).map((configured) => configured.proposalChecks)).toEqual(cells.map(() => undefined));
    }
    // One cell of an account says so: the reader is one role of the account, so it is named
    // once and every cell of that account carries the flag. The cells of the other account do not.
    expect(portalProposalCheckAccountIds(PROPOSAL_CELLS)).toEqual([CELL]);
    expect(portalProposalCheckAccountIds(CELLS)).toEqual([]);
    for (const handler of [PORTAL_PROPOSER_HANDLER, PORTAL_CHANGE_APPROVER_HANDLER]) {
      expect(cellsOf(template, handler).map((configured) => [configured.accountId, configured.proposalChecks])).toEqual([
        [CELL, true],
        [OTHER_CELL, undefined],
        [CELL, true],
        [CELL, true],
      ]);
    }
    // Both accounts say so: both readers, each once, in order of account.
    const both = Template.fromStack(portal(CELLS.map((entry) => ({ ...entry, proposalChecks: true })), { changeProposals: true }));
    const assume = roleNamed(both, PROPOSER_ROLE).statements.find((statement) => statement.Sid === "AssumeCellFleetReader")!;
    expect(allows(assume).resources).toEqual([readerOf(CELL), readerOf(OTHER_CELL)]);
    // The read function is told too, to say where a proposal can be checked. No other function is.
    expect(cellsOf(template, "handler.handler").map((configured) => configured.proposalChecks)).toEqual([true, undefined, true, true]);
    const withRelease = Template.fromStack(portal(PROPOSAL_CELLS, { changeProposals: true, releaseApproval: true }));
    for (const handler of ["registrar_handler.handler", "approver_handler.handler", "containment_handler.handler", "sweep_handler.handler", PORTAL_RELEASE_APPROVER_HANDLER]) {
      expect(cellsOf(withRelease, handler).map((configured) => configured.proposalChecks)).toEqual([undefined, undefined, undefined, undefined]);
    }
  });

  it("stops synthesis for a cell that says so while change proposals are off, instead of ignoring it", () => {
    expect(() => portal(PROPOSAL_CELLS)).toThrow(`AgentFactoryPortalStack: ${PORTAL_CHANGE_PROPOSALS_REQUIRED}.`);
    expect(() => portal(PROPOSAL_CELLS, { releaseApproval: true })).toThrow(PORTAL_CHANGE_PROPOSALS_REQUIRED);
    expect(PORTAL_CHANGE_PROPOSALS_REQUIRED).toContain("agenticai/portalChangeProposals=true");
    expect(() => portalStage([{ ...PIPELINE_CELL_CONTEXT, proposalChecks: true }])).toThrow(PORTAL_CHANGE_PROPOSALS_REQUIRED);
    // Twins: the same cells with change proposals on, and cells without the flag with them off.
    expect(() => portal(PROPOSAL_CELLS, { changeProposals: true })).not.toThrow();
    expect(() => portalStage([{ ...PIPELINE_CELL_CONTEXT, proposalChecks: true }], PROPOSALS_ON)).not.toThrow();
    expect(() => portalStage([{ ...PIPELINE_CELL_CONTEXT, proposalChecks: false }])).not.toThrow();
    // The flag is true or false and nothing else, and the message names the cell at fault.
    for (const value of ["yes", "1", "TRUE", 1, "granted", ["true"]]) {
      expect(() => portalStage([PIPELINE_CELL_CONTEXT, { ...CELL_CONTEXT, agentId: "second-agent", proposalChecks: value }], PROPOSALS_ON)).toThrow(
        "agenticai/portalCells[1].proposalChecks must be true or false.",
      );
    }
    for (const value of [true, "true", false, "false", null]) {
      expect(() => portalStage([{ ...PIPELINE_CELL_CONTEXT, proposalChecks: value }], PROPOSALS_ON)).not.toThrow();
    }
  });

  it("run on Python 3.13 on arm64 with two execution environments each, and are told their part, the Platform Registry and the cells", () => {
    expect(PORTAL_PROPOSAL_FUNCTION_CONCURRENCY).toBe(2);
    expect(PORTAL_PROPOSER_ACTION_ROLE).toBe("proposer");
    expect(PORTAL_CHANGE_APPROVER_ACTION_ROLE).toBe("change-approver");
    const registration = environmentOf(template, "approver_handler.handler");
    for (const [fn, handler, part] of [
      [proposerFn, PORTAL_PROPOSER_HANDLER, "proposer"],
      [approverFn, PORTAL_CHANGE_APPROVER_HANDLER, "change-approver"],
    ] as const) {
      expect(fn.Runtime).toBe("python3.13");
      expect(fn.Architectures).toEqual(["arm64"]);
      expect(fn.Timeout).toBe(29);
      expect(fn.ReservedConcurrentExecutions).toBe(2);
      const variables = environmentOf(template, handler);
      // The same variables as the registration functions, with its own part and its own Registry.
      expect(Object.keys(variables).sort()).toEqual(Object.keys(registration).sort());
      expect(variables.PORTAL_ACTION_ROLE).toBe(part);
      // The Registry it is told of is the one it reads: the Platform Registry, with the tool records.
      expect(variables.PORTAL_REGISTRY_ID).toBe(TOOL_REGISTRY.id);
      expect(registration.PORTAL_REGISTRY_ID).toBe(AGENT_REGISTRY.id);
      expect(variables.PORTAL_AUDIT_TABLE).toEqual({ Ref: tableId });
      expect(variables.PORTAL_JWT_ISSUER).toEqual(environmentOf(template, "authorizer_handler.handler").PORTAL_JWT_ISSUER);
      expect(variables.PORTAL_GROUP_TENANT_MAP).toBe(JSON.stringify(TENANT_MAP));
      // The same cells as the registration functions are told, and for each whether its account's
      // reader trusts this function.
      const told = (JSON.parse(text(variables.PORTAL_CELLS)) as Array<Record<string, unknown>>).map(({ proposalChecks: _flag, ...rest }) => rest);
      expect(told).toEqual(JSON.parse(text(registration.PORTAL_CELLS)));
      for (const name of Object.keys(variables)) expect(name).not.toMatch(/QUEUE|COST|SECRET|REPOSITORY|TOKEN/);
    }
    // Twin: the registration functions are told the agent Registry, as before.
    expect(environmentOf(template, "registrar_handler.handler").PORTAL_REGISTRY_ID).toBe(AGENT_REGISTRY.id);
  });

  it("are reached by four routes, each behind the caller authorizer, each with a budget of its own, and each by the function that holds that authority", () => {
    const [[callerId]] = ofType(template, "AWS::ApiGatewayV2::Authorizer").filter(([, authorizer]) => authorizer.Properties.Name === "PortalCaller");
    const budgets = routeBudgets(template);
    const expected: Record<string, string> = {
      "POST /api/v1/proposals": PORTAL_PROPOSER_HANDLER,
      "POST /api/v1/proposals/{proposal_id}/withdraw": PORTAL_PROPOSER_HANDLER,
      "POST /api/v1/proposals/{proposal_id}/approve": PORTAL_CHANGE_APPROVER_HANDLER,
      "POST /api/v1/proposals/{proposal_id}/reject": PORTAL_CHANGE_APPROVER_HANDLER,
    };
    expect([...PORTAL_PROPOSER_ROUTES, ...PORTAL_CHANGE_APPROVER_ROUTES].map((route) => `POST ${route}`).sort()).toEqual(Object.keys(expected).sort());
    for (const [key, handler] of Object.entries(expected)) {
      const { handler: serving, route } = served(template, key);
      expect(serving).toBe(handler);
      expect(route.Properties.AuthorizationType).toBe("CUSTOM");
      expect(route.Properties.AuthorizerId).toEqual({ Ref: callerId });
      expect(budgets[key]).toEqual({ rate: 25, burst: 50 });
    }
    expect(PORTAL_PROPOSAL_ROUTE_THROTTLE).toEqual({ rateLimit: 25, burstLimit: 50 });
    // No decision route reaches the proposer function, and no proposal route the change approver.
    const reaching = (handler: string): string[] => routeKeys(template).filter((key) => served(template, key).handler === handler);
    expect(reaching(PORTAL_PROPOSER_HANDLER)).toEqual(["POST /api/v1/proposals", "POST /api/v1/proposals/{proposal_id}/withdraw"]);
    expect(reaching(PORTAL_CHANGE_APPROVER_HANDLER)).toEqual([
      "POST /api/v1/proposals/{proposal_id}/approve",
      "POST /api/v1/proposals/{proposal_id}/reject",
    ]);
    // Reading the proposals is the read function's: no GET route of their own.
    expect(routeKeys(template).filter((key) => key.startsWith("GET ") && key.includes("proposals"))).toEqual([]);
    const [[, stage]] = ofType(template, "AWS::ApiGatewayV2::Stage");
    for (const [id] of ofType(template, "AWS::ApiGatewayV2::Route").filter(([, route]) => String(route.Properties.RouteKey).includes("/proposals"))) {
      expect(stage.DependsOn).toContain(id);
    }
    expect(dependencyCycle(template.toJSON())).toBeUndefined();
  });

  it("publishes both roles for the operator and for the cells that trust them", () => {
    const outputs = template.findOutputs("*") as Record<string, { Value: unknown; Description?: string }>;
    expect(outputs.PortalProposerRoleArn.Value).toEqual({ "Fn::GetAtt": [proposer.id, "Arn"] });
    expect(outputs.PortalChangeApproverRoleArn.Value).toEqual({ "Fn::GetAtt": [changeApprover.id, "Arn"] });
    for (const name of ["PortalProposerRoleArn", "PortalChangeApproverRoleArn"]) {
      expect(outputs[name].Description).toContain("agenticai/portalProposalChecks=true");
    }
    // The role that records a decision is the one to protect.
    expect(outputs.PortalChangeApproverRoleArn.Description).toContain("protected authority");
    // The read role is no longer the only principal a reader trusts where a cell granted the
    // proposal checks, and its output stops saying so.
    expect(outputs.PortalApiRoleArn.Description).not.toContain("The only principal");
    expect(outputs.PortalApiRoleArn.Description).toContain("agenticai/portalProposalChecks=true also trusts the two proposal roles");
    // Twins: with change proposals and no cell that granted them, and without change proposals,
    // the sentence is the one it always was.
    const only = "The only principal each cell's fleet reader role trusts.";
    for (const built of [portal(CELLS, { changeProposals: true }), portal(CELLS)]) {
      const described = Template.fromStack(built).findOutputs("*") as Record<string, { Description?: string }>;
      expect(described.PortalApiRoleArn.Description).toBe(only);
    }
  });

  it("passes cdk-nag without a warning, with its reasons written down", () => {
    expect(nagErrors(stack)).toEqual([]);
    for (const { policies } of [proposer, changeApprover]) {
      const suppressed = policies[0].Metadata?.cdk_nag?.rules_to_suppress ?? [];
      expect(suppressed.map((entry) => entry.id)).toEqual(["AwsSolutions-IAM5"]);
      expect(suppressed[0].reason).toMatch(/^SEC-049: /);
      expect(suppressed[0].reason).toContain("the records of the Platform Registry");
    }
    for (const handler of [PORTAL_PROPOSER_HANDLER, PORTAL_CHANGE_APPROVER_HANDLER]) {
      const [, , resource] = functionWith(template, handler);
      const reasons = Object.fromEntries((resource.Metadata?.cdk_nag?.rules_to_suppress ?? []).map((entry) => [entry.id, entry.reason]));
      expect(reasons["NIST.800.53.R5-LambdaInsideVPC"]).toBe(
        "SEC-009: calls AWS service endpoints only (Registry, STS, AgentCore, CloudWatch, DynamoDB) and reaches no VPC resource.",
      );
    }
  });
});

describe("Phase 34 — a cell's fleet reader and the proposal functions (opt-in per cell, agenticai/portalProposalChecks)", () => {
  function reader(overrides: Partial<AgentFactoryPortalFleetReaderStackProps> = {}): AgentFactoryPortalFleetReaderStack {
    return new AgentFactoryPortalFleetReaderStack(withNag(new App()), "FleetReader", {
      env: { account: CELL, region: REGION },
      environment: "nonprod",
      platformAccountId: PLATFORM,
      externalId: EXTERNAL_ID,
      ...overrides,
    });
  }
  const READER_CONTEXT = {
    "agenticai/portalEnvironment": "nonprod",
    "agenticai/portalAccountId": PLATFORM,
    "agenticai/portalCellAccountId": CELL,
    "agenticai/portalExternalId": EXTERNAL_ID,
  };
  function readerStage(extra: Record<string, unknown> = {}): Stack {
    const app = withNag(new App({ context: { ...READER_CONTEXT, ...extra } }));
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal-fleet-reader", REGION)).toBe(true);
    return app.node.findChild(portalFleetReaderStackName("nonprod")) as Stack;
  }
  /** The trust policy of the reader role, with its principal and condition values as text. */
  function trustOf(stack: Stack): { principal: string; callers: string[]; externalId: unknown; statements: number; role: Resource } {
    const [[, role]] = ofType(Template.fromStack(stack), "AWS::IAM::Role");
    const document = role.Properties.AssumeRolePolicyDocument as {
      Statement: Array<{ Action: string; Effect: string; Principal: { AWS: unknown }; Condition: Record<string, Record<string, unknown>> }>;
    };
    const [statement] = document.Statement;
    expect(statement.Action).toBe("sts:AssumeRole");
    expect(statement.Effect).toBe("Allow");
    expect(Object.keys(statement.Condition).sort()).toEqual(["ArnEquals", "StringEquals"]);
    return {
      principal: text(statement.Principal.AWS),
      callers: [statement.Condition.ArnEquals["aws:PrincipalArn"]].flat().map(text),
      externalId: statement.Condition.StringEquals["sts:ExternalId"],
      statements: document.Statement.length,
      role,
    };
  }
  const platformRole = (name: string): string => `arn:aws:iam::${PLATFORM}:role/${name}`;

  it("trusts the portal API role alone unless the cell says otherwise, as it always did", () => {
    const trust = trustOf(reader());
    expect(trust.statements).toBe(1);
    expect(trust.principal).toBe(`arn:aws:iam::${PLATFORM}:root`);
    expect(trust.callers).toEqual([platformRole(READ_ROLE)]);
    expect(trust.externalId).toBe(EXTERNAL_ID);
    // The condition holds the one ARN as it always did: a text, not a list.
    const condition = (trust.role.Properties.AssumeRolePolicyDocument as { Statement: Array<{ Condition: { ArnEquals: Record<string, unknown> } }> })
      .Statement[0].Condition.ArnEquals["aws:PrincipalArn"];
    expect(Array.isArray(condition)).toBe(false);
    expect(trust.role.Properties.Description).toBe(
      "Agent Factory Portal fleet reader. Read-only; assumed only by the portal API role of the Platform account.",
    );
    expect(trustOf(reader({ proposalChecks: false })).callers).toEqual([platformRole(READ_ROLE)]);
    expect(Object.keys(Template.fromStack(reader()).findOutputs("*"))).toEqual(["PortalFleetReaderRoleArn"]);
  });

  it("with the opt-in also trusts the two proposal functions, by exact role ARN and with the same external id, and no other role", () => {
    const trust = trustOf(reader({ proposalChecks: true }));
    expect(trust.statements).toBe(1);
    expect(trust.principal).toBe(`arn:aws:iam::${PLATFORM}:root`);
    expect(trust.callers).toEqual([platformRole(READ_ROLE), platformRole(PROPOSER_ROLE), platformRole(CHANGE_APPROVER_ROLE)]);
    expect(trust.externalId).toBe(EXTERNAL_ID);
    expect(trust.callers.join(" ")).not.toMatch(/[*?]/);
    expect(portalFleetReaderCallerArns("aws", PLATFORM, "nonprod", true)).toEqual(trust.callers);
    expect(portalFleetReaderCallerArns("aws", PLATFORM, "nonprod", false)).toEqual([platformRole(READ_ROLE)]);
    // The names are the ones the portal stack gives the two roles.
    const portalRoles = Object.keys(namedRoles(Template.fromStack(portal(CELLS, { changeProposals: true }))));
    for (const caller of trust.callers) expect(portalRoles).toContain(caller.split("/")[1]);
    // Twins: the roles of the portal that write somewhere, and the same names in another account.
    for (const refused of [
      platformRole(RELEASE_ROLE),
      platformRole("AgenticAI-RegistryRegistrar-nonprod"),
      platformRole("AgenticAI-RegistryApprover-nonprod"),
      platformRole("AgenticAI-PortalContainment-nonprod"),
      platformRole("AgenticAI-PortalContainment-Sweeper-nonprod"),
      platformRole("AgenticAI-AgentFactoryPortalCost-nonprod"),
      platformRole("AgenticAI-PortalProposer-prod"),
      `arn:aws:iam::${CELL}:role/${PROPOSER_ROLE}`,
    ]) {
      expect(trust.callers).not.toContain(refused);
    }
    // A prod reader trusts the prod roles.
    expect(trustOf(reader({ environment: "prod", proposalChecks: true })).callers).toEqual([
      platformRole("AgenticAI-PortalApi-prod"),
      platformRole("AgenticAI-PortalProposer-prod"),
      platformRole("AgenticAI-PortalChangeApprover-prod"),
    ]);
    expect(trust.role.Properties.Description).toContain("the two proposal functions");
  });

  it("adds principals and no read: the reader's policies are what they were, and still hold no write", () => {
    const policies = (stack: Stack): unknown[] => Object.values(policiesOf(Template.fromStack(stack))).map((policy) => policy.Properties.PolicyDocument);
    expect(policies(reader({ proposalChecks: true }))).toEqual(policies(reader()));
    expect(policies(reader({ proposalChecks: true, postureReads: true, dataAccessReads: true }))).toEqual(
      policies(reader({ postureReads: true, dataAccessReads: true })),
    );
    const before = resourcesIn(Template.fromStack(reader()));
    const after = resourcesIn(Template.fromStack(reader({ proposalChecks: true })));
    expect(Object.keys(after)).toEqual(Object.keys(before));
    expect(Object.keys(before).filter((id) => JSON.stringify(before[id]) !== JSON.stringify(after[id])).map((id) => after[id].Type)).toEqual(["AWS::IAM::Role"]);
    // What the two functions read of a cell is among the reads every cell grants.
    for (const action of ["bedrock-agentcore:ListGateways", "bedrock-agentcore:GetGateway", "bedrock-agentcore:ListGatewayTargets", "bedrock-agentcore:ListPolicies", "bedrock-agentcore:GetPolicy"]) {
      expect(PORTAL_FLEET_READER_AGENTCORE_ACTIONS).toContain(action);
    }
    expect(nagErrors(reader({ proposalChecks: true }))).toEqual([]);
  });

  it("takes the opt-in from the cell's own stage, as true or false and nothing else, and says what it granted", () => {
    expect(trustOf(readerStage()).callers).toHaveLength(1);
    expect(trustOf(readerStage({ "agenticai/portalProposalChecks": "false" })).callers).toHaveLength(1);
    expect(trustOf(readerStage({ "agenticai/portalProposalChecks": "true" })).callers).toHaveLength(3);
    expect(trustOf(readerStage({ "agenticai/portalProposalChecks": true })).callers).toHaveLength(3);
    for (const value of ["yes", "1", "TRUE", "on", 1, ""]) {
      expect(() => readerStage({ "agenticai/portalProposalChecks": value })).toThrow("Context agenticai/portalProposalChecks must be true or false.");
    }
    const outputs = Template.fromStack(readerStage({ "agenticai/portalProposalChecks": "true" })).findOutputs("*") as Record<string, { Value: unknown; Description?: string }>;
    expect(outputs.PortalFleetReaderProposalChecks.Value).toBe("granted");
    // It says what to set on the portal's side, as the outputs of the two sets of reads do.
    expect(outputs.PortalFleetReaderProposalChecks.Description).toContain('"proposalChecks": true');
    expect(outputs.PortalFleetReaderProposalChecks.Description).toContain("agenticai/portalChangeProposals=true");
    expect(Object.keys(Template.fromStack(readerStage()).findOutputs("*"))).not.toContain("PortalFleetReaderProposalChecks");
    // The portal's own opt-in is not the cell's: the reader stage does not read it.
    expect(trustOf(readerStage({ "agenticai/portalChangeProposals": "true" })).callers).toHaveLength(1);
  });
});

describe("Phase 34 — the read API with change proposals", () => {
  const off = Template.fromStack(portal(CELLS));
  const on = Template.fromStack(portal(CELLS, { changeProposals: true }));

  it("is told that change proposals are on, and its role is what it was", () => {
    expect(PORTAL_CHANGE_PROPOSALS_VARIABLE).toBe("PORTAL_CHANGE_PROPOSALS");
    expect(environmentOf(on, "handler.handler").PORTAL_CHANGE_PROPOSALS).toBe(PORTAL_FEATURE_ON);
    expect(environmentOf(off, "handler.handler").PORTAL_CHANGE_PROPOSALS).toBeUndefined();
    const { PORTAL_CHANGE_PROPOSALS: _told, ...others } = environmentOf(on, "handler.handler");
    expect(others).toEqual(environmentOf(off, "handler.handler"));
    // It reads the proposals from the audit trail it already reads, and cannot write there.
    expect(roleNamed(on, READ_ROLE).statements).toEqual(roleNamed(off, READ_ROLE).statements);
    const audit = roleNamed(on, READ_ROLE).statements.find((statement) => statement.Sid === "PortalReadAuditTrail")!;
    expect([audit.Action].flat()).toEqual(["dynamodb:Query"]);
    expect(actionsOf(roleNamed(on, READ_ROLE).statements).filter((action) => /^dynamodb:(PutItem|UpdateItem|DeleteItem|BatchWriteItem)$/.test(action))).toEqual([]);
    for (const handler of ["registrar_handler.handler", "approver_handler.handler", "containment_handler.handler", "sweep_handler.handler", "authorizer_handler.handler"]) {
      expect(environmentOf(on, handler)).toEqual(environmentOf(off, handler));
    }
  });

  it("tells the web application that a change can be proposed only when a route records one", () => {
    expect(portal(CELLS, { changeProposals: true }).webConfig.features).toEqual({ readOnly: false, governedActions: true, changeProposals: true });
    expect(portal(CELLS, { changeProposals: true, releaseApproval: true }).webConfig.features).toEqual({
      readOnly: false,
      governedActions: true,
      releaseApproval: true,
      changeProposals: true,
    });
    // Twin: without the opt-in the key is not written at all.
    expect(portal(CELLS, { changeProposals: false }).webConfig.features).toEqual({ readOnly: false, governedActions: true });
  });
});

describe("Phase 34 — the opt-in: without agenticai/portalChangeProposals the stack has none of it", () => {
  const off = portal(CELLS);
  const offTemplate = Template.fromStack(off);
  // With the opt-in, and with one account that lets the two functions assume its reader.
  const on = portal(PROPOSAL_CELLS, { changeProposals: true });
  const onTemplate = Template.fromStack(on);

  it("has no proposal function, role, route or statement, and no function reads the Platform Registry but the read function", () => {
    const handlers = ofType(offTemplate, "AWS::Lambda::Function").map(([, fn]) => fn.Properties.Handler);
    expect(handlers).not.toContain(PORTAL_PROPOSER_HANDLER);
    expect(handlers).not.toContain(PORTAL_CHANGE_APPROVER_HANDLER);
    const roles = ofType(offTemplate, "AWS::IAM::Role").map(([, role]) => role.Properties.RoleName);
    expect(roles).not.toContain(PROPOSER_ROLE);
    expect(roles).not.toContain(CHANGE_APPROVER_ROLE);
    expect(routeKeys(offTemplate).filter((key) => key.includes("proposals"))).toEqual([]);
    const written = JSON.stringify(offTemplate.toJSON());
    for (const trace of [
      "PortalProposer",
      "PortalChangeApprover",
      "proposer_handler",
      "change_approver_handler",
      "change-approver",
      '"proposer"',
      "PORTAL_CHANGE_PROPOSALS",
      "PROPOSALS#",
      "PROPOSAL-REQUESTS#",
      "/proposals",
      "AssumeCellFleetReader",
      "proposalChecks",
    ]) {
      expect(written).not.toContain(trace);
    }
    // The action functions that are there write and read the agent Registry only.
    for (const [name, held] of Object.entries(namedRoles(offTemplate))) {
      if (name === READ_ROLE) continue;
      expect(JSON.stringify(held.filter((statement) => statement.Sid === "RegistryRecords").map((statement) => statement.Resource))).not.toContain(TOOL_REGISTRY.id);
    }
    expect(Object.keys(offTemplate.findOutputs("*")).filter((name) => /Proposer|ChangeApprover/.test(name))).toEqual([]);
  });

  it("adds, when it is switched on, exactly the two functions' eighteen resources and changes three that were there", () => {
    const before = resourcesIn(offTemplate);
    const after = resourcesIn(onTemplate);
    const added = Object.keys(after).filter((id) => !(id in before));
    const count = (type: string): number => added.filter((id) => after[id].Type === type).length;
    expect(added).toHaveLength(18);
    expect({
      roles: count("AWS::IAM::Role"),
      policies: count("AWS::IAM::ManagedPolicy"),
      functions: count("AWS::Lambda::Function"),
      logGroups: count("AWS::Logs::LogGroup"),
      integrations: count("AWS::ApiGatewayV2::Integration"),
      routes: count("AWS::ApiGatewayV2::Route"),
      permissions: count("AWS::Lambda::Permission"),
    }).toEqual({ roles: 2, policies: 2, functions: 2, logGroups: 2, integrations: 2, routes: 4, permissions: 4 });
    expect(Object.keys(before).filter((id) => !(id in after))).toEqual([]);
    // What changes among the resources that were there: the read function (one variable), the
    // stage (four route budgets) and the resource that publishes config.json. No policy changes.
    const changed = Object.keys(before).filter((id) => JSON.stringify(before[id]) !== JSON.stringify(after[id]));
    expect(changed.map((id) => after[id].Type).sort()).toEqual(["AWS::ApiGatewayV2::Stage", "AWS::Lambda::Function", "Custom::CDKBucketDeployment"]);
    const names = (template: Template): string[] => Object.keys(template.findOutputs("*")).sort();
    expect(names(onTemplate).filter((name) => !names(offTemplate).includes(name))).toEqual(["PortalChangeApproverRoleArn", "PortalProposerRoleArn"]);
    expect(names(offTemplate).filter((name) => !names(onTemplate).includes(name))).toEqual([]);
  });

  it("is independent of release approval: each opt-in adds its own functions and neither needs the other", () => {
    const both = Template.fromStack(portal(CELLS, { changeProposals: true, releaseApproval: true }));
    const release = Template.fromStack(portal(CELLS, { releaseApproval: true }));
    const added = (from: Template, to: Template): number => Object.keys(resourcesIn(to)).filter((id) => !(id in resourcesIn(from))).length;
    expect(added(offTemplate, release)).toBe(9);
    expect(added(release, both)).toBe(18);
    expect(added(onTemplate, both)).toBe(9);
    // Change proposals need no pipeline: a deployment whose cells name none can still take proposals.
    expect(() => portal([cell()], { changeProposals: true })).not.toThrow();
    expect(() => portal([], { changeProposals: true })).not.toThrow();
    expect(nagErrors(portal(CELLS, { changeProposals: true, releaseApproval: true }))).toEqual([]);
  });

  it("stops synthesis without governed actions", () => {
    const ungoverned = { governedActions: undefined, agentRegistry: undefined };
    const plain = CELLS.map((entry) => ({ ...entry, containment: false }));
    expect(() => portal(plain, { ...ungoverned, changeProposals: true })).toThrow(`AgentFactoryPortalStack: ${PORTAL_CHANGE_PROPOSALS_NEED_ACTIONS}.`);
    expect(PORTAL_CHANGE_PROPOSALS_NEED_ACTIONS).toContain("agenticai/portalGovernedActions=true");
    // Twins.
    expect(() => portal(plain, ungoverned)).not.toThrow();
    expect(() => portal(plain, { changeProposals: true })).not.toThrow();
  });
});

describe("Phase 34 — the portal stage takes change proposals from context", () => {
  const cells = [PIPELINE_CELL_CONTEXT];
  const proposalRoles = (stack: AgentFactoryPortalStack): string[] =>
    ofType(Template.fromStack(stack), "AWS::IAM::Role")
      .map(([, role]) => String(role.Properties.RoleName))
      .filter((name) => name === PROPOSER_ROLE || name === CHANGE_APPROVER_ROLE)
      .sort();

  it("is off unless the deployment says true, and a value that only looks like true stops synthesis", () => {
    expect(proposalRoles(portalStage(cells))).toEqual([]);
    expect(proposalRoles(portalStage(cells, { "agenticai/portalChangeProposals": "false" }))).toEqual([]);
    expect(proposalRoles(portalStage(cells, PROPOSALS_ON))).toEqual([CHANGE_APPROVER_ROLE, PROPOSER_ROLE]);
    expect(proposalRoles(portalStage(cells, { "agenticai/portalChangeProposals": true }))).toEqual([CHANGE_APPROVER_ROLE, PROPOSER_ROLE]);
    for (const value of ["yes", "1", "TRUE", "on", 1, "", ["true"]]) {
      expect(() => portalStage(cells, { "agenticai/portalChangeProposals": value })).toThrow(
        "Context agenticai/portalChangeProposals must be true or false.",
      );
    }
    // The two opt-ins are two switches: one does not turn the other on.
    expect(proposalRoles(portalStage(cells, RELEASE_ON))).toEqual([]);
    expect(routeKeys(Template.fromStack(portalStage(cells, PROPOSALS_ON))).filter((key) => key.includes("/release/"))).toEqual([]);
    // The cell's own opt-in is not the portal's: the portal stage does not read it.
    expect(proposalRoles(portalStage(cells, { "agenticai/portalProposalChecks": "true" }))).toEqual([]);
  });

  it("refuses the opt-in without governed actions", () => {
    expect(() => portalStage(cells, { ...PROPOSALS_ON, "agenticai/portalGovernedActions": "false" })).toThrow(PORTAL_CHANGE_PROPOSALS_NEED_ACTIONS);
    expect(() => portalStage(cells, PROPOSALS_ON)).not.toThrow();
  });

  it("reads the tool records of the Platform Registry the stage resolves, by parameter when the deployment names none", () => {
    // Named by the deployment: the two functions are told its id and may read its records.
    const named = Template.fromStack(portalStage(cells, PROPOSALS_ON));
    expect(environmentOf(named, PORTAL_PROPOSER_HANDLER).PORTAL_REGISTRY_ID).toBe(TOOL_REGISTRY.id);
    // Not named: the id and the ARN are the parameters the Platform Registry stack publishes.
    const { "agenticai/portalRegistryId": _id, "agenticai/portalRegistryArn": _arn, ...withoutRegistry } = PORTAL_CONTEXT;
    const app = new App({ context: { ...withoutRegistry, "agenticai/portalCells": JSON.stringify(cells), ...PROPOSALS_ON } });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
    const resolved = Template.fromStack(app.node.findChild(portalStackName("nonprod")) as Stack);
    const parameters = resolved.toJSON().Parameters as Record<string, { Type: string; Default: string }>;
    const told = environmentOf(resolved, PORTAL_PROPOSER_HANDLER).PORTAL_REGISTRY_ID as { Ref: string };
    expect(parameters[told.Ref].Default).toBe("/agenticai/registry/v1/nonprod/id");
    const registry = roleNamed(resolved, PROPOSER_ROLE).statements.find((statement) => statement.Sid === "RegistryRecords")!;
    const [registryArn] = [registry.Resource].flat() as Array<{ Ref: string }>;
    expect(parameters[registryArn.Ref].Default).toBe("/agenticai/registry/v1/nonprod/arn");
    // The registration functions are still told the agent Registry.
    expect(environmentOf(resolved, "approver_handler.handler").PORTAL_REGISTRY_ID).toBe(AGENT_REGISTRY.id);
  });

  it("refuses an API bundle built before the proposal functions existed, only when they are deployed", () => {
    for (const missing of [PORTAL_PROPOSER_FILE, PORTAL_CHANGE_APPROVER_FILE]) {
      const older = fs.mkdtempSync(path.join(assets, "older-api-"));
      for (const name of fs.readdirSync(apiCode)) {
        if (name !== missing && fs.statSync(path.join(apiCode, name)).isFile()) fs.copyFileSync(path.join(apiCode, name), path.join(older, name));
      }
      const olderBundle = { "agenticai/portalApiCodePath": older };
      expect(() => portalStage(cells, { ...PROPOSALS_ON, ...olderBundle })).toThrow(
        new RegExp(`has no ${missing.replace(".", "\\.")}, which this stack deploys`),
      );
      // Twins: the same bundle without the opt-in, and with release approval alone.
      expect(() => portalStage(cells, olderBundle)).not.toThrow();
      expect(() => portalStage(cells, { ...RELEASE_ON, ...olderBundle })).not.toThrow();
    }
    expect(() => portalStage(cells, PROPOSALS_ON)).not.toThrow();
  });
});

describe("Phase 34 — the scoped CloudFormation execution policies hold what the two opt-ins create", () => {
  const renderer = path.join(BLUEPRINT, "pipelines", "bootstrap", "render-cfn-execution-policy.py");
  type Rendered = { Statement: Array<{ Sid: string; Action: string | string[]; Resource: string | string[]; Condition?: unknown }> };
  const render = (document: string, account: string): Rendered => {
    const result = spawnSync("python3", [renderer, document, "--account-id", account, "--region", REGION], { encoding: "utf8" });
    if (result.status !== 0) throw new Error(`render ${document}: ${result.stderr}`);
    return JSON.parse(result.stdout) as Rendered;
  };
  const portalDocument = render("portal", PLATFORM);
  const extension = render("portal-extension", PLATFORM);
  const of = (document: Rendered, sid: string): { actions: string[]; resources: string[]; condition: unknown } => {
    const found = document.Statement.find((statement) => statement.Sid === sid)!;
    return { actions: [found.Action].flat(), resources: [found.Resource].flat(), condition: found.Condition ?? null };
  };
  const off = Template.fromStack(portal(CELLS));
  const on = Template.fromStack(portal(CELLS, { releaseApproval: true }));
  const added = Object.entries(resourcesIn(on)).filter(([id]) => !(id in resourcesIn(off)));
  const byType = (type: string): Array<[string, Resource]> => added.filter(([, resource]) => resource.Type === type);
  const withProposals = Template.fromStack(portal(CELLS, { changeProposals: true }));
  const proposalsAdded = Object.entries(resourcesIn(withProposals)).filter(([id]) => !(id in resourcesIn(off)));
  /** The name AWS CloudFormation gives a resource without one: the stack, the logical id, a suffix. */
  const generated = (logicalId: string): string => `${portalStackName("nonprod")}-${logicalId}-1A2B3C4D5E6F7`;
  /** For names of at most 64 characters, it cuts the stack's name to its first 25 characters and the logical id to 24. */
  const generatedShort = (logicalId: string): string => `${portalStackName("nonprod").slice(0, 25)}-${logicalId.slice(0, 24)}-1A2B3C4D5E6F7`;
  const roleArn = (name: string, account = PLATFORM): string => `arn:aws:iam::${account}:role/${name}`;

  it("leaves the first document of the Platform account as it was, to the character", () => {
    expect(JSON.stringify(portalDocument).length).toBe(6108);
    expect(JSON.stringify(portalDocument)).not.toMatch(/ReleaseApprover|Proposer|ChangeApprover|codepipeline:/);
  });

  it("names the roles of the three functions in the second document, because the first has no room for them", () => {
    const manage = of(extension, "ManagePortalGovernanceRoles");
    const pass = of(extension, "PassPortalGovernanceRolesToLambda");
    expect(manage.resources).toEqual([
      roleArn("AgenticAI-PortalReleaseApprover-*"),
      roleArn("AgenticAI-PortalProposer-*"),
      roleArn("AgenticAI-PortalChangeApprover-*"),
    ]);
    expect(pass.resources).toEqual(manage.resources);
    expect(manage.condition).toBeNull();
    // The same lifecycle actions as the first document holds for the roles it names.
    expect(sorted(manage.actions)).toEqual(sorted(of(portalDocument, "ManagePortalRoles").actions));
    // Handed to AWS Lambda and to no other service.
    expect(pass.actions).toEqual(["iam:PassRole"]);
    expect(pass.condition).toEqual({ StringEquals: { "iam:PassedToService": "lambda.amazonaws.com" } });
    expect(pass.condition).toEqual(of(portalDocument, "PassPortalRolesToLambda").condition);
    // The roles the stack creates with both opt-ins, each under exactly one of the three patterns.
    const created = [...byType("AWS::IAM::Role"), ...proposalsAdded.filter(([, resource]) => resource.Type === "AWS::IAM::Role")].map(([, role]) =>
      String(role.Properties.RoleName),
    );
    expect(created.sort()).toEqual([CHANGE_APPROVER_ROLE, PROPOSER_ROLE, RELEASE_ROLE]);
    for (const name of created) expect(manage.resources.filter((pattern) => covers([pattern], roleArn(name)))).toHaveLength(1);
    for (const environment of ["nonprod", "prod"] as const) {
      for (const name of [portalReleaseApproverRoleName(environment), portalProposerRoleName(environment), portalChangeApproverRoleName(environment)]) {
        expect(covers(manage.resources, roleArn(name))).toBe(true);
        expect(covers(pass.resources, roleArn(name))).toBe(true);
      }
    }
    // Twin: the first document holds none of them, so a deployment with the first alone stops at the role.
    for (const name of created) {
      expect(covers(of(portalDocument, "ManagePortalRoles").resources, roleArn(name))).toBe(false);
      expect(covers(of(portalDocument, "PassPortalRolesToLambda").resources, roleArn(name))).toBe(false);
    }
    // Twins: a role of another name, the name without an environment, a path, and another account.
    for (const refused of [
      roleArn("AgenticAI-PortalRelease-nonprod"),
      roleArn("AgenticAI-PortalReleaseApprover"),
      roleArn("AgenticAI-PortalReleaseApproverAdmin-nonprod"),
      roleArn("ops/AgenticAI-PortalReleaseApprover-nonprod"),
      roleArn("AgenticAI-PortalApprover-nonprod"),
      roleArn("AgenticAI-PortalProposerAdmin-nonprod"),
      roleArn("AgenticAI-PortalChange-nonprod"),
      roleArn("AgenticAI-Platform-Admin"),
      roleArn(RELEASE_ROLE, CELL),
      roleArn(PROPOSER_ROLE, CELL),
    ]) {
      expect(covers(manage.resources, refused)).toBe(false);
      expect(covers(pass.resources, refused)).toBe(false);
    }
    // And the second document does not hold the roles the first one names.
    for (const name of ["AgenticAI-PortalApi-nonprod", "AgenticAI-RegistryApprover-nonprod", "AgenticAI-PortalContainment-nonprod", "AgenticAI-AgentFactoryPortalCost-nonprod"]) {
      expect(covers(manage.resources, roleArn(name))).toBe(false);
    }
  });

  it("gives the execution role nothing of a pipeline, of the audit trail's data or of a Registry", () => {
    const actions = [...portalDocument.Statement, ...extension.Statement].flatMap((statement) => [statement.Action].flat());
    expect(actions.filter((action) => action.startsWith("codepipeline:") || action.startsWith("agent-registry:"))).toEqual([]);
    expect(actions.filter((action) => /^dynamodb:(PutItem|Query|GetItem|Scan|DeleteItem|UpdateItem)$/.test(action))).toEqual([]);
    // Only the descriptor cache tables can have their expiry configured. The extension has no other DynamoDB access.
    const ttl = extension.Statement.filter((statement) => statement.Sid === "ExpireRegistryDescriptors");
    expect(ttl).toEqual([{
      Sid: "ExpireRegistryDescriptors",
      Effect: "Allow",
      Action: "dynamodb:UpdateTimeToLive",
      Resource: ["nonprod", "prod"].map((environment) =>
        `arn:aws:dynamodb:${REGION}:${PLATFORM}:table/AgenticAI-AgentFactoryPortal-${environment}-RegistryCacheDescriptors`),
    }]);
    const remainingActions = extension.Statement.filter((statement) => !ttl.includes(statement)).flatMap((statement) => [statement.Action].flat());
    expect(remainingActions.filter((action) => !/^(secretsmanager|events|iam):/.test(action))).toEqual([]);
    const iam = extension.Statement.filter((statement) => [statement.Action].flat().some((action) => action.startsWith("iam:")));
    expect(iam.map((statement) => statement.Sid)).toEqual(["ManagePortalGovernanceRoles", "PassPortalGovernanceRolesToLambda"]);
    // No statement of it is on every resource but the one action that has no resource type.
    expect(extension.Statement.filter((statement) => statement.Resource === "*").map((statement) => statement.Sid)).toEqual(["GenerateOriginSecret"]);
    expect(JSON.stringify(extension).length).toBeLessThanOrEqual(6144);
  });

  it("needs nothing else for the nine resources release approval adds: the first document holds them by the stack's prefix", () => {
    expect(added).toHaveLength(9);
    const [[policyId, policy]] = byType("AWS::IAM::ManagedPolicy");
    expect(policy.Properties.ManagedPolicyName).toBeUndefined();
    expect(covers(of(portalDocument, "ManagePortalPolicies").resources, `arn:aws:iam::${PLATFORM}:policy/${generated(policyId)}`)).toBe(true);
    const [[functionId, functionResource]] = byType("AWS::Lambda::Function");
    expect(functionResource.Properties.FunctionName).toBeUndefined();
    const functionArn = `arn:aws:lambda:${REGION}:${PLATFORM}:function:${generatedShort(functionId)}`;
    expect(covers(of(portalDocument, "PortalFunctionsAndLayers").resources, functionArn)).toBe(true);
    // The two permissions that let the API invoke the function are parts of the function: `lambda:*` on its ARN.
    expect(of(portalDocument, "PortalFunctionsAndLayers").actions).toEqual(["lambda:*"]);
    expect(byType("AWS::Lambda::Permission")).toHaveLength(2);
    const [[logsId, logs]] = byType("AWS::Logs::LogGroup");
    expect(logs.Properties.LogGroupName).toBeUndefined();
    expect(covers(of(portalDocument, "PortalLogGroups").resources, `arn:aws:logs:${REGION}:${PLATFORM}:log-group:${generated(logsId)}`)).toBe(true);
    // The integration and the two routes are parts of the HTTP API.
    expect(of(portalDocument, "PortalRegionalServices").actions).toContain("apigateway:*");
    expect(byType("AWS::ApiGatewayV2::Route")).toHaveLength(2);
    expect(byType("AWS::ApiGatewayV2::Integration")).toHaveLength(1);
    // Every type the feature adds is one of these, so a tenth resource fails here until the documents are looked at.
    expect(sorted([...new Set(added.map(([, resource]) => resource.Type))])).toEqual([
      "AWS::ApiGatewayV2::Integration",
      "AWS::ApiGatewayV2::Route",
      "AWS::IAM::ManagedPolicy",
      "AWS::IAM::Role",
      "AWS::Lambda::Function",
      "AWS::Lambda::Permission",
      "AWS::Logs::LogGroup",
    ]);
  });

  it("needs nothing else for the eighteen resources change proposals add either", () => {
    expect(proposalsAdded).toHaveLength(18);
    const ofKind = (type: string): Array<[string, Resource]> => proposalsAdded.filter(([, resource]) => resource.Type === type);
    for (const [policyId, policy] of ofKind("AWS::IAM::ManagedPolicy")) {
      expect(policy.Properties.ManagedPolicyName).toBeUndefined();
      expect(covers(of(portalDocument, "ManagePortalPolicies").resources, `arn:aws:iam::${PLATFORM}:policy/${generated(policyId)}`)).toBe(true);
    }
    for (const [functionId, functionResource] of ofKind("AWS::Lambda::Function")) {
      expect(functionResource.Properties.FunctionName).toBeUndefined();
      expect(covers(of(portalDocument, "PortalFunctionsAndLayers").resources, `arn:aws:lambda:${REGION}:${PLATFORM}:function:${generatedShort(functionId)}`)).toBe(true);
    }
    for (const [logsId, logs] of ofKind("AWS::Logs::LogGroup")) {
      expect(logs.Properties.LogGroupName).toBeUndefined();
      expect(covers(of(portalDocument, "PortalLogGroups").resources, `arn:aws:logs:${REGION}:${PLATFORM}:log-group:${generated(logsId)}`)).toBe(true);
    }
    // The same seven types as release approval adds, and no other: no secret, no queue, no table, no rule.
    expect(sorted([...new Set(proposalsAdded.map(([, resource]) => resource.Type))])).toEqual(sorted([...new Set(added.map(([, resource]) => resource.Type))]));
  });

  it("covers the cell's opt-in with the cell document as it is: a trust change on the reader role it already names", () => {
    const cellDocument = render("portal-cell", CELL);
    const manage = of(cellDocument, "ManagePortalRoles");
    expect(covers(manage.resources, readerOf(CELL))).toBe(true);
    // Changing who may assume the role is one of the role actions the document already holds.
    expect(manage.actions).toContain("iam:UpdateAssumeRolePolicy");
    expect(manage.actions).toContain("iam:UpdateRoleDescription");
    // The cell's execution role cannot create a role of the Platform account's names there.
    for (const name of [PROPOSER_ROLE, CHANGE_APPROVER_ROLE, RELEASE_ROLE]) {
      expect(covers(manage.resources, roleArn(name, CELL))).toBe(false);
    }
  });
});

describe("Phase 34 — SCP-11 and the protected authority manifest", () => {
  const template = Template.fromStack(portal(CELLS, { releaseApproval: true, changeProposals: true }));
  const scp11 = [...SCP11_REGISTRY_ACTIONS, ...SCP11_REGISTRY_CREATE_ACTIONS];

  it("holds no action SCP-11 denies, so none of the three new roles needs an entry in its allow list", () => {
    for (const name of [RELEASE_ROLE, PROPOSER_ROLE, CHANGE_APPROVER_ROLE]) {
      const actions = actionsOf(roleNamed(template, name).statements);
      expect(actions.filter((action) => scp11.includes(action))).toEqual([]);
    }
    // The two proposal roles read the Platform Registry, and SCP-11 denies no read.
    expect(PORTAL_PROPOSAL_REGISTRY_ACTIONS.filter((action) => scp11.includes(action))).toEqual([]);
    expect(scp11.every((action) => /:(Create|Update|Delete)Registry/.test(action))).toBe(true);
    // Twin: the approver role does, which is why its output asks for an entry (purpose: registry).
    const approver = actionsOf(roleNamed(template, "AgenticAI-RegistryApprover-nonprod").statements);
    expect(approver.filter((action) => scp11.includes(action))).toEqual(["agent-registry:UpdateRegistryRecordStatus"]);
    expect([...PORTAL_APPROVER_REGISTRY_ACTIONS]).toContain("agent-registry:UpdateRegistryRecordStatus");
    const outputs = template.findOutputs("*") as Record<string, { Description?: string }>;
    expect(outputs.PortalApproverRoleArn.Description).toContain("purpose: registry");
    for (const name of ["PortalReleaseApproverRoleArn", "PortalProposerRoleArn", "PortalChangeApproverRoleArn"]) {
      expect(outputs[name].Description).not.toContain("purpose: registry");
    }
    // All three are named as authorities to protect: the two that record a decision, and the one
    // that records who proposed, because a proposal in another person's name would let one person
    // be both people of the two-person rule.
    for (const name of ["PortalReleaseApproverRoleArn", "PortalProposerRoleArn", "PortalChangeApproverRoleArn"]) {
      expect(outputs[name].Description).toContain("Treat it as a protected authority");
      expect(outputs[name].Description).toContain("protected authority manifest");
      // CloudFormation holds a description of an output to 1,024 characters.
      expect(outputs[name].Description!.length).toBeLessThanOrEqual(1024);
    }
    // Twin: an output of a role that is no authority of its own does not ask for it.
    expect(outputs.PortalApiRoleArn?.Description ?? "").not.toContain("protected authority");
  });
});

describe("Phase 34 — the stack and the portal API mean the same thing by release approval and change proposals", () => {
  const apiFile = (...parts: string[]): string => path.join(PORTAL_API, ...parts);
  const apiSource = (...parts: string[]): string => fs.readFileSync(apiFile(...parts), "utf8");
  /** A test that reads a file of another area runs only where the file is, and where it holds the feature. */
  const whereApiHas = (file: string, marker?: string): typeof it =>
    fs.existsSync(file) && (marker === undefined || fs.readFileSync(file, "utf8").includes(marker)) ? it : it.skip;
  const CONFIG = apiFile("portal_api", "config.py");

  /** Runs a few lines of Python against the portal API's own modules (standard library only; no bytecode is written). */
  function withApi(code: string, input: unknown): { status: number | null; stdout: string; stderr: string } {
    return spawnSync(
      "python3",
      ["-c", `import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, sys.argv[1])\ngiven = json.loads(sys.argv[2])\n${code}`, PORTAL_API, JSON.stringify(input)],
      { encoding: "utf8" },
    );
  }

  const on = Template.fromStack(portal(CELLS, { releaseApproval: true }));
  /** A function's environment as the function reads it: every value as text, the table and the token settings in their deployed form. */
  const deployed = (variables: Record<string, unknown>): Record<string, string> =>
    Object.fromEntries(
      Object.entries(variables).map(([name, value]) => {
        if (name === "PORTAL_AUDIT_TABLE") return [name, `${portalStackName("nonprod")}-AuditTable2AA149D8-1A2B3C4D5E6F7`];
        if (name === "PORTAL_JWT_ISSUER") return [name, `https://cognito-idp.${REGION}.amazonaws.com/${REGION}_AbCdEfGhI`];
        if (name === "PORTAL_JWT_AUDIENCE") return [name, JSON.stringify(["1example23456789abcdefghij"])];
        if (name === "PORTAL_ALLOWED_ORIGINS") return [name, JSON.stringify(["https://d111111abcdef8.cloudfront.net"])];
        return [name, text(value)];
      }),
    );
  const releaseEnvironment = (): Record<string, string> => deployed(environmentOf(on, PORTAL_RELEASE_APPROVER_HANDLER));

  whereApiHas(CONFIG, `"${PORTAL_RELEASE_APPROVER_ACTION_ROLE}"`)("configures the function with what the action functions' own loader accepts", () => {
    const load =
      "from portal_api import config\n" +
      "settings = config.load_action_settings(given)\n" +
      "print(json.dumps({'role': settings.action_role, 'env': settings.env, 'table': settings.audit_table,\n" +
      "  'pipelines': [cell.pipeline_name for cell in settings.cells], 'tenants': sorted(settings.group_tenant_map)}))";
    const environment = releaseEnvironment();
    const accepted = withApi(load, environment);
    expect(accepted.stderr).toBe("");
    expect(accepted.status).toBe(0);
    expect(JSON.parse(accepted.stdout)).toEqual({
      role: "release-approver",
      env: "nonprod",
      table: environment.PORTAL_AUDIT_TABLE,
      pipelines: [TRAVEL_PIPELINE, TRAVEL_PIPELINE, CLAIMS_PIPELINE, null],
      tenants: ["product-teams"],
    });
    // Twins: the loader refuses a part it does not know, and the variables it is not given.
    expect(withApi(load, { ...environment, PORTAL_ACTION_ROLE: "release" }).status).not.toBe(0);
    for (const name of ["PORTAL_ACTION_ROLE", "PORTAL_AUDIT_TABLE", "PORTAL_CELLS", "PORTAL_JWT_ISSUER"]) {
      const refused = withApi(load, Object.fromEntries(Object.entries(environment).filter(([key]) => key !== name)));
      expect(refused.status).not.toBe(0);
      expect(refused.stderr).toContain(name);
    }
  });

  whereApiHas(apiFile(PORTAL_RELEASE_APPROVER_FILE))("names the entry point the API's build puts in its package", () => {
    expect(apiSource(PORTAL_RELEASE_APPROVER_FILE)).toMatch(/^handler = /m);
    expect(apiSource("build.sh")).toMatch(new RegExp(`^cp handler\\.py .*\\b${PORTAL_RELEASE_APPROVER_FILE.replace(".", "\\.")}\\b`, "m"));
    expect(PORTAL_RELEASE_APPROVER_HANDLER).toBe(`${PORTAL_RELEASE_APPROVER_FILE.replace(/\.py$/, "")}.handler`);
  });

  whereApiHas(apiFile("portal_api", "release.py"), "APPROVAL_STAGE")("names the approval the function looks for as the role names the approval it may answer", () => {
    // The stage and the two actions of the production approval, in the API's release rules and
    // in the one statement that lets the function answer an approval. An approval the function
    // looked for under another name would be refused by IAM, and one the role could answer
    // under a name the function never looks for would be an authority nobody uses.
    const rules = apiSource("portal_api", "release.py");
    const stage = /^APPROVAL_STAGE = "([^"]+)"$/m.exec(rules);
    const actions = /^APPROVAL_ACTIONS = \(([^)]*)\)$/m.exec(rules);
    expect(stage).not.toBeNull();
    expect(actions).not.toBeNull();
    expect(stage![1]).toBe(PORTAL_RELEASE_APPROVAL_STAGE);
    expect([...actions![1].matchAll(/"([^"]+)"/g)].map((match) => match[1])).toEqual([...PORTAL_RELEASE_APPROVAL_ACTIONS]);
    // And the function takes the pipeline from the cell's configuration, which is what the role's statements name.
    expect(rules).toContain("cell.pipeline_name == pipeline_name");
  });

  /** Every Python source of the portal API's own package, as one text (its tests are not part of it). */
  function apiPackageSource(): string {
    const root = apiFile("portal_api");
    if (!fs.existsSync(root)) return "";
    const files: string[] = [];
    const walk = (directory: string): void => {
      for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
        if (entry.isDirectory() && entry.name !== "__pycache__") walk(path.join(directory, entry.name));
        else if (entry.isFile() && entry.name.endsWith(".py")) files.push(path.join(directory, entry.name));
      }
    };
    walk(root);
    return files.sort().map((file) => fs.readFileSync(file, "utf8")).join("\n");
  }
  const packageSource = apiPackageSource();
  const whereApiSays = (marker: string): typeof it => (packageSource.includes(marker) ? it : it.skip);

  (packageSource ? it : it.skip)("holds an action for every AWS CodePipeline operation the portal's code calls, and for no write but the answer to an approval", () => {
    // Every operation of AWS CodePipeline the portal's code could call, by the SDK's name, with
    // the IAM action of each (Service Authorization Reference, read 2026-11-30).
    const actionOf: Record<string, string> = {
      list_pipeline_executions: "codepipeline:ListPipelineExecutions",
      list_action_executions: "codepipeline:ListActionExecutions",
      get_pipeline_state: "codepipeline:GetPipelineState",
      put_approval_result: "codepipeline:PutApprovalResult",
      get_pipeline: "codepipeline:GetPipeline",
      get_pipeline_execution: "codepipeline:GetPipelineExecution",
      list_pipelines: "codepipeline:ListPipelines",
      list_rule_executions: "codepipeline:ListRuleExecutions",
      start_pipeline_execution: "codepipeline:StartPipelineExecution",
      stop_pipeline_execution: "codepipeline:StopPipelineExecution",
      retry_stage_execution: "codepipeline:RetryStageExecution",
      rollback_stage: "codepipeline:RollbackStage",
      override_stage_condition: "codepipeline:OverrideStageCondition",
      enable_stage_transition: "codepipeline:EnableStageTransition",
      disable_stage_transition: "codepipeline:DisableStageTransition",
      put_action_revision: "codepipeline:PutActionRevision",
      update_pipeline: "codepipeline:UpdatePipeline",
    };
    const called = Object.keys(actionOf).filter((operation) => new RegExp(`\\.${operation}\\(|"${operation}"`).test(packageSource));
    const held = [
      ...PORTAL_API_PIPELINE_ACTIONS,
      ...PORTAL_API_RELEASE_STATE_ACTIONS,
      ...PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS,
      ...PORTAL_RELEASE_APPROVER_DECISION_ACTIONS,
    ];
    // An operation the code calls and no role holds would be refused when it is first used.
    for (const operation of called) expect(held).toContain(actionOf[operation]);
    // The release evidence reads were there before this suite.
    expect(called).toEqual(expect.arrayContaining(["list_pipeline_executions", "list_action_executions"]));
    // The one write any of it may be is the answer to an approval.
    expect(called.map((operation) => actionOf[operation]).filter((action) => PIPELINE_WRITES.includes(action))).toEqual(
      called.includes("put_approval_result") ? ["codepipeline:PutApprovalResult"] : [],
    );
  });

  whereApiHas(apiFile("portal_api", "release.py"), "class Pause:")(
    "tells a pause at another manual approval from the state the read role already reads, by no name and with no token read",
    () => {
      const rules = apiSource("portal_api", "release.py");
      // What marks a manual approval that waits: its latest run is in progress and the state
      // holds a token for it. Only whether that member is there is looked at.
      expect(rules).toContain('if latest.get("status") != IN_PROGRESS or "token" not in latest:');
      // The production approval is told apart by the names the role may answer, and by nothing else.
      expect(rules).toContain('if stage_name == APPROVAL_STAGE and action.get("actionName") in APPROVAL_ACTIONS:');
      // The value of a token is read in one place of the whole package: where the token of the
      // production approval is taken for the release approval function.
      expect(packageSource.match(/\.get\("token"\)/g)).toHaveLength(1);
      expect(packageSource.match(/\["token"\]/g)).toBeNull();
      expect(rules).toContain('def _token_of(run: Mapping[str, Any]) -> str | None:\n    token = run.get("token")\n');
      // No name of such an approval is in the package: the names are the pipeline's own, as its state gives them.
      for (const name of ["GatewayPermissionReady", "AssetsQualified", "PlanReview", "SecurityReview"]) {
        expect(packageSource).not.toContain(name);
      }
      // The state has a word of its own, which the read model lists.
      expect(apiSource("portal_api", "models", "release.py")).toContain('"paused_elsewhere"');
      // It is read from the state of the pipeline, which the read role reads with release
      // approval: the role gained no action for it, and still holds no write. The one read the
      // role holds beside it, the declaration of a pipeline, answers another question (REL-05,
      // below) and a pause is found without it: the two functions that find one take the state
      // and nothing else.
      expect([...PORTAL_API_RELEASE_STATE_ACTIONS]).toEqual(["codepipeline:GetPipelineState", "codepipeline:GetPipeline"]);
      expect(sorted(PORTAL_API_PIPELINE_ACTIONS)).toEqual(["codepipeline:ListActionExecutions", "codepipeline:ListPipelineExecutions"]);
      const read = actionsOf(roleNamed(on, READ_ROLE).statements).filter((action) => action.startsWith("codepipeline:"));
      expect(sorted(read)).toEqual([
        "codepipeline:GetPipeline",
        "codepipeline:GetPipelineState",
        "codepipeline:ListActionExecutions",
        "codepipeline:ListPipelineExecutions",
      ]);
      expect(rules).toContain("def _other_approvals(state: Mapping[str, Any]) -> list[Pause]:");
      expect(rules).toContain("def approval_state(state: Mapping[str, Any]) -> ApprovalState:");
    },
  );

  whereApiHas(apiFile("portal_api", "release.py"), "def declares_receipt(")(
    "tells a pipeline that takes its production approval only with a release receipt by what the pipeline source sets only with the managed canary",
    () => {
      const rules = apiSource("portal_api", "release.py");
      const pipeline = fs.readFileSync(path.join(BLUEPRINT, "pipelines", "workload-pipeline-stack.ts"), "utf8");
      const publication = fs.readFileSync(path.join(BLUEPRINT, "pipelines", "runtime_canary_publication.py"), "utf8");
      const named = (name: string): string => {
        const found = new RegExp(`^${name} = "([^"]+)"$`, "m").exec(rules);
        expect(found).not.toBeNull();
        return found![1];
      };
      // What the API looks for in the declaration of a pipeline: one action of one stage, and
      // one environment variable among the settings AWS CodePipeline keeps for that action.
      const stage = named("APPROVAL_STAGE");
      const action = named("RECEIPT_ACTION");
      const variable = named("RECEIPT_VARIABLE");
      expect([stage, action, variable]).toEqual(["Prod", "CanaryDeploy", "CANARY_PIPELINE_EXECUTION_ID"]);
      expect(named("ENVIRONMENT_SETTING")).toBe("EnvironmentVariables");
      expect(stage).toBe(PORTAL_RELEASE_APPROVAL_STAGE);

      // 1. The pipeline source gives that step that variable, and only with the managed canary
      //    (`runtimeCanary`). Without it the step is there all the same, after the approval,
      //    and has no such variable: the name of the step alone tells nothing.
      const step = new RegExp(`new CodeBuildStep\\("${action}", \\{\\n([\\s\\S]*?)\\n    \\}\\);`).exec(pipeline);
      expect(step).not.toBeNull();
      expect(step![1]).toContain(
        `      ...(props.runtimeCanary ? {\n        env: { ${variable}: "#{codepipeline.PipelineExecutionId}" },\n      } : {}),\n`,
      );
      // Wherever the source gives a step that variable, it does so under the same condition:
      // the start of the canary and its soak, and nowhere else.
      const given = pipeline.match(new RegExp(`\\b${variable}: `, "g")) ?? [];
      const underTheCanary = pipeline.match(new RegExp(`\\.\\.\\.\\(props\\.runtimeCanary \\? \\{\\n\\s+env: \\{\\s*${variable}: `, "g")) ?? [];
      expect(given).toHaveLength(2);
      expect(underTheCanary).toHaveLength(2);
      // The step follows the production approval, in the stage the role may answer in.
      expect(pipeline).toContain("const canaryDeployStep = new CodeBuildStep(\"CanaryDeploy\", {");
      expect(pipeline).toContain("canaryDeployStep.addStepDependency(gaApproval);");
      expect(pipeline).toContain("? [...promotionGates, gaApproval, canaryDeployStep, canarySoakStep]");
      expect(pipeline).toContain("pre: [...promotionGates, approvalStep, canaryDeployStep, canarySoakStep],");
      expect(pipeline).toContain(`new WorkloadDeploymentStage(this, "${stage}", {`);

      // 2. The managed canary asks for the Registry pipeline and the evaluation gate, so the
      //    approval it reads is `ProdGatewayApproval`, and for an IAM user of the pipeline's
      //    account as the approver. The portal answers under a role.
      expect(pipeline).toContain("          !props.gaRegistry ||\n");
      expect(pipeline).toContain('throw new Error("WorkloadPipelineStack: runtimeCanary requires the generated-agent evaluation gate.");');
      expect(pipeline).toContain("!new RegExp(`^arn:aws:iam::${this.account}:user/[A-Za-z0-9+=,.@_/-]+$`).test(cfg.approverArn) ||");
      expect(pipeline).toContain('`--pipeline-execution-id "$CANARY_PIPELINE_EXECUTION_ID" --approver-arn ${shellQuote(cfg.approverArn)} ` +');
      expect(pipeline).toContain('return this.runtimeCanaryCommands(props, "start", canaryPercent);');

      // 3. What the canary then takes: exactly one attempt of that approval in the execution,
      //    which succeeded, was given by the approver the pipeline names, and has the pointer to
      //    the release receipt as its summary. An approval through the portal is given by the
      //    release approver's role with the portal's own summary, and a second attempt is one
      //    too many: that is why the portal takes no approval of such a pipeline (REL-05).
      expect(PORTAL_RELEASE_APPROVAL_ACTIONS).toContain("ProdGatewayApproval");
      expect(publication).toContain(
        'approvals = [row for row in rows if row.get("stageName") == "Prod"\n                 and row.get("actionName") == "ProdGatewayApproval"]',
      );
      expect(publication).toContain('require(len(approvals) == 1, "exactly one production approval attempt is required")');
      expect(publication).toContain('require(approval.get("status") == "Succeeded" and approval.get("updatedBy") == approver_arn');
      expect(publication).toContain('require(isinstance(pointer, dict) and set(pointer) == {"v", "b", "k", "i", "h"}');
      expect(publication).toContain('approval.get("output", {}).get("executionResult", {}).get("externalExecutionSummary"),');

      // 4. The rule is asked of an approval before the two that are about the person and the
      //    gate, and the function refuses by it before it reads who proposed and before it
      //    answers anything.
      expect(rules).toContain("            receipt_refusal(needs_receipt=needs_receipt)\n            or proposer_refusal(");
      const flow = apiSource("portal_api", "actions", "release_flow.py");
      const asked = flow.indexOf("refusal = release.receipt_refusal(needs_receipt=facts[\"needs_receipt\"])");
      expect(asked).toBeGreaterThan(-1);
      expect(flow.indexOf("self._approved_proposers(", asked)).toBeGreaterThan(asked);
      expect(flow.indexOf(".put_approval_result(")).toBeGreaterThan(asked);
      expect(flow.lastIndexOf(".put_approval_result(")).toBe(flow.indexOf(".put_approval_result("));
      // The declaration is asked for in one place of the whole package, by the name of the
      // pipeline and for no version, and what leaves that place is the one fact and the
      // version of the pipeline that the declaration is of.
      expect(packageSource.match(/\.get_pipeline\(/g)).toHaveLength(1);
      const stateSource = apiSource("portal_api", "aws", "pipeline_state.py");
      expect(stateSource).toContain(
        "    declaration = client.get_pipeline(name=pipeline_name)\n" +
          "    return release.declares_receipt(declaration), release.version_declared(declaration)\n",
      );
      // The read API takes the fact alone: it offers, and compares no versions.
      expect(stateSource).toContain("    return declared_receipt(client, pipeline_name)[0]\n");
      // The function compares: a declaration of another version than the state it read, or an
      // answer without a version, does not tell, and the approval is refused as not known.
      const compared = flow.indexOf(
        "facts[\"needs_receipt\"] = release.receipt_as_declared(declared, version, declared_version)",
      );
      expect(compared).toBeGreaterThan(-1);
      expect(compared).toBeLessThan(asked);
      expect(flow.match(/facts\["needs_receipt"\] = /g)).toHaveLength(1);
      expect(rules).toContain(
        "    if state_version is None or declared_version is None or state_version != declared_version:\n" +
          "        return None\n    return needs_receipt\n",
      );
      // Both roles that ask hold the action, on the pipelines the cells name.
      expect(PORTAL_API_RELEASE_STATE_ACTIONS).toContain("codepipeline:GetPipeline");
      expect(PORTAL_RELEASE_APPROVER_PIPELINE_READ_ACTIONS).toContain("codepipeline:GetPipeline");
    },
  );

  whereApiSays('"RELEASE#')("writes a release decision under the partition the release approval role is held to", () => {
    const prefixes = [...new Set([...packageSource.matchAll(/["'](RELEASE[A-Z-]*)#/g)].map((match) => match[1]))];
    expect(prefixes).toEqual(["RELEASE"]);
    expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS], "RELEASE#ws1/travel-agent")).toBe(true);
  });

  /** The partition keys the API's code builds for proposals and the decisions on them, by their beginning. */
  const proposalPartitions = (): string[] =>
    [...new Set([...packageSource.matchAll(/["']((?:PROPOSAL|PROPOSED|DECISION|CHANGE)[A-Z-]*)#/g)].map((match) => match[1]))].sort();

  whereApiSays('"PROPOSAL')("builds no partition for proposals that neither proposal role is held to", () => {
    // Whatever of proposals the code reads or writes so far is under one of the two partitions.
    for (const prefix of proposalPartitions()) expect(["PROPOSAL-REQUESTS", "PROPOSALS"]).toContain(prefix);
  });

  const AUDIT = apiFile("portal_api", "aws", "audit.py");
  whereApiHas(AUDIT, "def read_approved_proposals(")("lets the release approval function read the approvals of proposals where its code looks for them", () => {
    // The API's release rule (REL-03) finds the approval of a proposal in the partition its
    // `proposals_key` builds. That is the partition the change approver's role writes, and the
    // one the release approver's role may read and may not write.
    const audit = apiSource("portal_api", "aws", "audit.py");
    const built = /def proposals_key\([^)]*\) -> str:[\s\S]*?return f"([A-Z-]+)#\{tenant_id\}\/\{agent_id\}"/.exec(audit);
    expect(built).not.toBeNull();
    expect(audit).toMatch(/read_back\(client, table, proposals_key\(tenant_id, agent_id\), covered\)/);
    const key = `${built![1]}#ws1/travel-agent`;
    expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_READ_KEYS], key)).toBe(true);
    expect(covers([...PORTAL_RELEASE_APPROVER_AUDIT_KEYS], key)).toBe(false);
    expect(covers([...PORTAL_CHANGE_APPROVER_AUDIT_KEYS], key)).toBe(true);
    // Twin: the proposer's role cannot write there, so it cannot write an approval the rule would find.
    expect(covers([...PORTAL_PROPOSER_AUDIT_KEYS], key)).toBe(false);
  });

  whereApiHas(CONFIG, `"${PORTAL_CHANGE_APPROVER_ACTION_ROLE}"`)(
    "writes a proposal and a decision on one under the two partitions the two roles are held to",
    () => {
      // Once the API has the change approver: a decision on a proposal (an approval, a rejection)
      // is written under `PROPOSALS#<tenant>/<agent id>`, which only the change approver's role
      // may write and which release approval reads; a proposal as it was made, and its
      // withdrawal, under `PROPOSAL-REQUESTS#<tenant>/<agent id>`, which only the proposer's
      // role may write. A proposer that wrote under `PROPOSALS#` would be refused by IAM, and so
      // would a change approver that wrote a proposal.
      expect(proposalPartitions()).toEqual(["PROPOSAL-REQUESTS", "PROPOSALS"]);
      expect([...PORTAL_PROPOSER_AUDIT_KEYS]).toEqual(["PROPOSAL-REQUESTS#*"]);
      expect([...PORTAL_CHANGE_APPROVER_AUDIT_KEYS]).toEqual(["PROPOSALS#*"]);
    },
  );

  const proposalsOn = Template.fromStack(portal(CELLS, { changeProposals: true }));
  const proposalEnvironment = (handler: string): Record<string, string> => deployed(environmentOf(proposalsOn, handler));

  whereApiHas(CONFIG, `"${PORTAL_CHANGE_APPROVER_ACTION_ROLE}"`)("configures the two proposal functions with what the action functions' own loader accepts", () => {
    const load =
      "from portal_api import config\n" +
      "settings = config.load_action_settings(given)\n" +
      "print(json.dumps({'role': settings.action_role, 'registry': settings.registry_id, 'table': settings.audit_table,\n" +
      "  'readers': sorted({cell.reader_role_arn for cell in settings.cells})}))";
    for (const [handler, part] of [
      [PORTAL_PROPOSER_HANDLER, PORTAL_PROPOSER_ACTION_ROLE],
      [PORTAL_CHANGE_APPROVER_HANDLER, PORTAL_CHANGE_APPROVER_ACTION_ROLE],
    ] as const) {
      const environment = proposalEnvironment(handler);
      const accepted = withApi(load, environment);
      expect(accepted.stderr).toBe("");
      expect(accepted.status).toBe(0);
      expect(JSON.parse(accepted.stdout)).toEqual({
        role: part,
        // The Registry the function is told of is the Platform Registry, which it reads.
        registry: TOOL_REGISTRY.id,
        table: environment.PORTAL_AUDIT_TABLE,
        // The readers it is told of are the ones its role may assume.
        readers: [readerOf(CELL), readerOf(OTHER_CELL)],
      });
      // Twin: the loader refuses the variables it is not given.
      for (const name of ["PORTAL_ACTION_ROLE", "PORTAL_REGISTRY_ID", "PORTAL_AUDIT_TABLE", "PORTAL_CELLS"]) {
        const refused = withApi(load, Object.fromEntries(Object.entries(environment).filter(([key]) => key !== name)));
        expect(refused.status).not.toBe(0);
        expect(refused.stderr).toContain(name);
      }
    }
  });

  for (const file of [PORTAL_PROPOSER_FILE, PORTAL_CHANGE_APPROVER_FILE]) {
    whereApiHas(apiFile(file))(`names ${file}, an entry point the API's build puts in its package`, () => {
      expect(apiSource(file)).toMatch(/^handler = /m);
      expect(apiSource("build.sh")).toMatch(new RegExp(`^cp handler\\.py .*\\b${file.replace(".", "\\.")}\\b`, "m"));
    });
  }
  it("names each entry point after its file", () => {
    expect(PORTAL_PROPOSER_HANDLER).toBe(`${PORTAL_PROPOSER_FILE.replace(/\.py$/, "")}.handler`);
    expect(PORTAL_CHANGE_APPROVER_HANDLER).toBe(`${PORTAL_CHANGE_APPROVER_FILE.replace(/\.py$/, "")}.handler`);
    expect(PORTAL_RELEASE_APPROVER_HANDLER).toBe(`${PORTAL_RELEASE_APPROVER_FILE.replace(/\.py$/, "")}.handler`);
  });

  /** The read function's environment as it reads it, from a portal with these opt-ins. */
  const readEnvironment = (cells: PortalCell[], options: Partial<AgentFactoryPortalStackProps>): Record<string, string> =>
    deployed(environmentOf(Template.fromStack(portal(cells, options)), "handler.handler"));

  whereApiHas(CONFIG, '"PORTAL_RELEASE_APPROVAL"')("tells the read function that release approval is on in the word its settings loader takes", () => {
    const load =
      "from portal_api import config\n" +
      "settings = config.load_settings(given)\n" +
      "print(json.dumps({'release': settings.release_approval, 'pipelines': sorted({c.pipeline_name for c in settings.cells if c.pipeline_name})}))";
    const told = withApi(load, readEnvironment(CELLS, { releaseApproval: true }));
    expect(told.stderr).toBe("");
    expect(JSON.parse(told.stdout)).toEqual({ release: true, pipelines: [TRAVEL_PIPELINE, CLAIMS_PIPELINE] });
    // Twin: without the opt-in the variable is absent, and the function takes that as off.
    const untold = withApi(load, readEnvironment(CELLS, {}));
    expect(untold.stderr).toBe("");
    expect(JSON.parse(untold.stdout).release).toBe(false);
    // Twin: a word that only looks like on is refused by the loader, which is why the stack writes this one.
    const refused = withApi(load, { ...readEnvironment(CELLS, { releaseApproval: true }), PORTAL_RELEASE_APPROVAL: "yes" });
    expect(refused.status).not.toBe(0);
    expect(refused.stderr).toContain("PORTAL_RELEASE_APPROVAL");
  });

  whereApiHas(CONFIG, '"PORTAL_CHANGE_PROPOSALS"')("tells the read function that change proposals are on in the word its settings loader takes", () => {
    const load = "from portal_api import config\nconfig.load_settings(given)\nprint('accepted')";
    const environment = readEnvironment(PROPOSAL_CELLS, { changeProposals: true });
    expect(environment.PORTAL_CHANGE_PROPOSALS).toBe("true");
    const told = withApi(load, environment);
    expect(told.stderr).toBe("");
    expect(told.stdout.trim()).toBe("accepted");
    const refused = withApi(load, { ...environment, PORTAL_CHANGE_PROPOSALS: "yes" });
    expect(refused.status).not.toBe(0);
    expect(refused.stderr).toContain("PORTAL_CHANGE_PROPOSALS");
  });

  whereApiHas(CONFIG, 'item.get("proposalChecks")')("writes a cell's proposal checks as the functions' parser of a cell reads them: a boolean, or no key", () => {
    const parse =
      "from portal_api import config\n" +
      "cells = config._parse_cells(given)\n" +
      "print(json.dumps([[c.account_id, bool(getattr(c, 'proposal_checks', False))] for c in cells]))";
    const cellsOf = (handler: string): unknown =>
      JSON.parse(text(environmentOf(Template.fromStack(portal(PROPOSAL_CELLS, { changeProposals: true })), handler).PORTAL_CELLS));
    for (const handler of [PORTAL_PROPOSER_HANDLER, PORTAL_CHANGE_APPROVER_HANDLER, "handler.handler"]) {
      const read = withApi(parse, cellsOf(handler));
      expect(read.stderr).toBe("");
      expect(JSON.parse(read.stdout)).toEqual([
        [CELL, true],
        [OTHER_CELL, false],
        [CELL, true],
        [CELL, true],
      ]);
    }
  });

  const WEB_CONFIG = path.join(BLUEPRINT, "apps", "agent-factory-portal", "web", "src", "config", "runtimeConfig.ts");
  whereApiHas(WEB_CONFIG, "features.releaseApproval")("writes the two flags of config.json as the web application reads them: the boolean true, or no key", () => {
    // The web application's own rule: anything but the boolean `true` leaves the feature out.
    const source = fs.readFileSync(WEB_CONFIG, "utf8");
    expect(source).toContain("const releaseApproval = features.releaseApproval === true;");
    expect(source).toContain("const changeProposals = features.changeProposals === true;");
    const features = portal(CELLS, { releaseApproval: true, changeProposals: true }).webConfig.features as Record<string, unknown>;
    expect(features.releaseApproval).toBe(true);
    expect(features.changeProposals).toBe(true);
    // It offers neither without governed actions, and the stack never writes one without them.
    expect(features.governedActions).toBe(true);
    // Twin: without the opt-ins neither key is written, so no value can be read as on.
    expect(Object.keys(portal(CELLS).webConfig.features as Record<string, unknown>)).toEqual(["readOnly", "governedActions"]);
  });
});
