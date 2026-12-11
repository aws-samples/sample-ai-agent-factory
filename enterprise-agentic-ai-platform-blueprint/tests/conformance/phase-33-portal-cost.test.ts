/**
 * Phase 33 conformance — Agent Factory Portal: billed cost (opt-in).
 *
 * Every request to the AWS Cost Explorer API is billed, and a signed-in
 * person can send the portal as many requests as the edge lets through. So
 * the portal asks AWS Cost Explorer on a schedule, with a function nothing
 * routes to, and serves what that function stored. This suite pins:
 *   - the cost reader role an account deploys: exactly two billing reads,
 *     statement by statement, trusted by the collector's role alone with the
 *     account's external id; any other action stops synthesis;
 *   - the optional billing tag reader of the management account: one read,
 *     the same trust;
 *   - the collector: a role of its own that may assume the cost readers by
 *     exact ARN and put an item under the cost partition of the snapshot
 *     table, and holds no billing action, no Registry action and no cell
 *     reader; a schedule (12 hours unless a deployment says otherwise) and
 *     no route; no retry of a failed run;
 *   - the read API: one more statement, a query of the snapshot table under
 *     the cost partition, and still no mutating verb and no billing action;
 *     only it is told which cells have a cost reader, as a flag;
 *   - the opt-in: with `agenticai/portalCost` off the stack has no collector,
 *     schedule, table or cost statement, and a cell that names a cost reader
 *     stops synthesis instead of being ignored;
 *   - a value that only looks like a setting stops synthesis, on every stage;
 *   - the scoped CloudFormation execution policies hold what the three stacks
 *     create: `portal` unchanged, `portal-extension` with the schedule,
 *     `portal-cell` with the cost reader, `portal-billing` for the management
 *     account;
 *   - cdk-nag AwsSolutions and NIST 800-53 R5 report nothing.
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
  PORTAL_API_COST_SNAPSHOT_ACTIONS,
  PORTAL_BILLING_TAG_READER_ACTIONS,
  PORTAL_BILLING_TAG_READER_GRANTS,
  PORTAL_COST_COLLECTOR_ACTION_ROLE,
  PORTAL_COST_COLLECTOR_FILE,
  PORTAL_COST_COLLECTOR_HANDLER,
  PORTAL_COST_COLLECTOR_SNAPSHOT_ACTIONS,
  PORTAL_COST_COLLECTOR_TIMEOUT,
  PORTAL_COST_READER_ACTIONS,
  PORTAL_COST_READER_BUDGET_NAME_PATTERN,
  PORTAL_COST_READER_GRANTS,
  PORTAL_COST_REFRESH_HOURS_DEFAULT,
  PORTAL_COST_REFRESH_HOURS_MAX,
  PORTAL_COST_REFRESH_HOURS_MIN,
  PORTAL_COST_SNAPSHOT_KEYS,
  PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
  PORTAL_FLEET_READER_ALARM_ACTIONS,
  PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
  PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS,
  PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
  PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
  PORTAL_FLEET_READER_POSTURE_ACTIONS,
  PortalBillingTagReaderRole,
  PortalCell,
  PortalCost,
  PortalCostReaderRole,
  assertPortalBillingTagReaderAction,
  assertPortalCostReaderAction,
  assertPortalCostRefreshHours,
  portalBillingReaderStackName,
  portalBillingTagReaderRoleName,
  portalCellsEnvironment,
  portalCostAccountIds,
  portalCostCellsEnvironment,
  portalCostCollectorRoleArn,
  portalCostCollectorRoleName,
  portalCostReaderRoleName,
  portalCostReaderStackName,
  portalCostScheduleName,
  portalStackName,
} from "@agenticai/agent-factory-portal";
import {
  AgentFactoryPortalStack,
  PORTAL_COST_REQUIRED,
  type AgentFactoryPortalStackProps,
} from "../../apps/platform-account/lib/agent-factory-portal-stack";
import {
  AGENT_FACTORY_PORTAL_STAGES,
  addAgentFactoryPortalStage,
} from "../../apps/platform-account/lib/agent-factory-portal-stages";
import {
  AgentFactoryPortalBillingReaderStack,
  AgentFactoryPortalCostReaderStack,
  AgentFactoryPortalFleetReaderStack,
} from "../../apps/workload-account/lib/agent-factory-portal-fleet-reader-stack";
import { appWritingUnder } from "./fixtures/scratch-app";

const PLATFORM = "222222222222";
const CELL = "444444444444";
const OTHER_CELL = "555555555555";
const MANAGEMENT = "999999999999";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-fleet-reader-0123456789";
const BILLING_EXTERNAL_ID = "portal-billing-reader-0123456789";
const AGENT_REGISTRY = { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` };
const TENANT_MAP = { "product-teams": ["ws1", "ws2"] };
const ALARM_TOPIC_ARN = `arn:aws:sns:${REGION}:${PLATFORM}:agenticai-portal-alarms-nonprod`;
const BLUEPRINT = path.join(__dirname, "..", "..");
const PORTAL_API = path.join(BLUEPRINT, "apps", "agent-factory-portal", "api");
const PORTAL_PACKAGE = path.join(BLUEPRINT, "packages", "agent-factory-portal", "src");

const COLLECTOR_ROLE = `arn:aws:iam::${PLATFORM}:role/AgenticAI-AgentFactoryPortalCost-nonprod`;
const costReaderOf = (account: string): string => `arn:aws:iam::${account}:role/AgenticAI-PortalCostReader-nonprod`;
const BILLING_READER = `arn:aws:iam::${MANAGEMENT}:role/AgenticAI-PortalBillingTagReader-nonprod`;

const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-cost-conformance-"));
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
  DeletionPolicy?: string;
  UpdateReplacePolicy?: string;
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
const typesOf = (template: Template): string[] => Object.values(resourcesIn(template)).map((resource) => resource.Type).sort();
const policiesOf = (template: Template): Record<string, Policy> =>
  template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>;
const statementsOf = (template: Template): Statement[] =>
  Object.values(policiesOf(template)).flatMap((policy) => policy.Properties.PolicyDocument.Statement);
const actionsOf = (statements: Statement[]): string[] => statements.flatMap((s) => [s.Action].flat());
const sorted = (values: readonly string[]): string[] => [...values].sort();

/** The one managed policy that holds the statement with this Sid, with its logical id. */
function policyWith(template: Template, sid: string): [string, Policy] {
  const found = Object.entries(policiesOf(template)).filter(([, policy]) =>
    policy.Properties.PolicyDocument.Statement.some((statement) => statement.Sid === sid),
  );
  expect(found).toHaveLength(1);
  return found[0];
}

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

/** The statements of one policy, by Sid, as what each allows. */
function grantOf(policy: Policy): Record<string, Allowed> {
  return Object.fromEntries(policy.Properties.PolicyDocument.Statement.map((s) => [s.Sid, allows(s)]));
}

/** The logical id of the one role with this name, and the statements of the policies attached to it. */
function roleNamed(template: Template, roleName: string): { id: string; role: Resource; statements: Statement[] } {
  const found = ofType(template, "AWS::IAM::Role").filter(([, role]) => role.Properties.RoleName === roleName);
  expect(found).toHaveLength(1);
  const [id, role] = found[0];
  const statements = Object.values(policiesOf(template))
    .filter((policy) => JSON.stringify(policy.Properties.Roles).includes(`"${id}"`))
    .flatMap((policy) => policy.Properties.PolicyDocument.Statement);
  return { id, role, statements };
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
/** PORTAL_CELLS of the function with this handler, as the function parses it. */
const cellsOf = (template: Template, handler = "handler.handler"): Array<Record<string, unknown>> =>
  JSON.parse(text(environmentOf(template, handler).PORTAL_CELLS)) as Array<Record<string, unknown>>;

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
    // A deployment always says which generation of the origin secret it means; this is a first one.
    originSecretGeneration: 1,
    ...overrides,
  });
}

/** Three cells in two accounts: the first account has a cost reader, the second has none. */
const COST_CELL = cell({ cost: true, accountAlias: "workstream-one" });
const SAME_ACCOUNT_CELL = cell({ tenantId: "ws2", agentId: "claims-agent" });
const PLAIN_CELL = cell({ tenantId: "ws2", agentId: "billing-agent", accountId: OTHER_CELL });
const CELLS = [COST_CELL, SAME_ACCOUNT_CELL, PLAIN_CELL];
/** The same three cells with no cost reader named, for a portal without the cost feature. */
const UNFLAGGED_CELLS = CELLS.map((entry) => ({ ...entry, cost: false }));

const PORTAL_CONTEXT = {
  "agenticai/portalEnvironment": "nonprod",
  "agenticai/portalAccountId": PLATFORM,
  "agenticai/portalWebAclArn": WEB_ACL,
  "agenticai/portalOriginSecretGeneration": 1,
  "agenticai/portalApiCodePath": apiCode,
  "agenticai/portalWebDistPath": webDist,
  "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
};
const CELL_CONTEXT = { tenantId: "ws1", agentId: "travel-agent", accountId: CELL, region: REGION, externalId: EXTERNAL_ID };
const COST_ON = { "agenticai/portalCost": "true" };

/** The portal stack as the stage builds it from context, with these cells. */
function portalStage(cells: unknown[], extra: Record<string, unknown> = {}): AgentFactoryPortalStack {
  const app = new App({ context: { ...PORTAL_CONTEXT, "agenticai/portalCells": JSON.stringify(cells), ...extra } });
  expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
  return app.node.findChild(portalStackName("nonprod")) as AgentFactoryPortalStack;
}
const portalFromContext = (cells: unknown[], extra: Record<string, unknown> = {}): Template =>
  Template.fromStack(portalStage(cells, extra));

const READER_CONTEXT = {
  "agenticai/portalEnvironment": "nonprod",
  "agenticai/portalAccountId": PLATFORM,
  "agenticai/portalCellAccountId": CELL,
  "agenticai/portalExternalId": EXTERNAL_ID,
};
const BILLING_CONTEXT = {
  "agenticai/portalEnvironment": "nonprod",
  "agenticai/portalAccountId": PLATFORM,
  "agenticai/portalBillingAccountId": MANAGEMENT,
  "agenticai/portalBillingExternalId": BILLING_EXTERNAL_ID,
};

function stage(name: string, context: Record<string, unknown>, stackName: string): Stack {
  const app = withNag(new App({ context }));
  expect(addAgentFactoryPortalStage(app, name, REGION)).toBe(true);
  return app.node.findChild(stackName) as Stack;
}
const costReaderStage = (extra: Record<string, unknown> = {}): Stack =>
  stage("agent-factory-portal-cost-reader", { ...READER_CONTEXT, ...extra }, portalCostReaderStackName("nonprod"));
const billingReaderStage = (extra: Record<string, unknown> = {}): Stack =>
  stage("agent-factory-portal-billing-reader", { ...BILLING_CONTEXT, ...extra }, portalBillingReaderStackName("nonprod"));

function costReader(overrides: Partial<{ platformAccountId: string; externalId: string }> = {}): AgentFactoryPortalCostReaderStack {
  return new AgentFactoryPortalCostReaderStack(withNag(new App()), "CostReader", {
    env: { account: CELL, region: REGION },
    environment: "nonprod",
    platformAccountId: PLATFORM,
    externalId: EXTERNAL_ID,
    ...overrides,
  });
}

function billingReader(overrides: Partial<{ platformAccountId: string; externalId: string }> = {}): AgentFactoryPortalBillingReaderStack {
  return new AgentFactoryPortalBillingReaderStack(withNag(new App()), "BillingReader", {
    env: { account: MANAGEMENT, region: REGION },
    environment: "nonprod",
    platformAccountId: PLATFORM,
    externalId: BILLING_EXTERNAL_ID,
    ...overrides,
  });
}

/** The trust policy of a role another account deploys for the collector, as it must stand. */
const trustOf = (callerArn: string, externalId: string): unknown => ({
  Version: "2012-10-17",
  Statement: [
    {
      Action: "sts:AssumeRole",
      Effect: "Allow",
      Principal: { AWS: `arn:aws:iam::${PLATFORM}:root` },
      Condition: { ArnEquals: { "aws:PrincipalArn": callerArn }, StringEquals: { "sts:ExternalId": externalId } },
    },
  ],
});

/** A trust policy with its principal and its condition values as text. */
function trust(role: Resource): unknown {
  const document = role.Properties.AssumeRolePolicyDocument as {
    Version: string;
    Statement: Array<{ Action: string; Effect: string; Principal: { AWS: unknown }; Condition: Record<string, Record<string, unknown>> }>;
  };
  return {
    Version: document.Version,
    Statement: document.Statement.map((statement) => ({
      Action: statement.Action,
      Effect: statement.Effect,
      Principal: { AWS: text(statement.Principal.AWS) },
      Condition: Object.fromEntries(
        Object.entries(statement.Condition).map(([operator, keys]) => [
          operator,
          Object.fromEntries(Object.entries(keys).map(([key, value]) => [key, text(value)])),
        ]),
      ),
    })),
  };
}

const MUTATING = /:(Create|Update|Delete|Put|Tag|Untag|Invoke|Modify|Execute|Start|Stop|Enable|Disable|Associate|Attach|Detach|Set|Pass|Assume|Provide|Batch)/;
const BILLING = /^(ce|budgets|cur|bcm-data-exports|billing|pricing|cost-optimization-hub|aws-portal):/;
const LEADING_COST_KEYS = { "ForAllValues:StringLike": { "dynamodb:LeadingKeys": ["COST#*"] } };

/** Pushes one action into a constant's table for the duration of a check, and takes it out again. */
function withAction(list: readonly string[], action: string, check: () => void): void {
  (list as string[]).push(action);
  try {
    check();
  } finally {
    (list as string[]).pop();
  }
}

describe("Phase 33 — the cost reader role an account deploys (opt-in per account)", () => {
  const stack = costReader();
  const template = Template.fromStack(stack);
  const [, policy] = policyWith(template, "PortalReadCostAndUsage");

  it("holds exactly two billing reads, statement by statement, and creates one role and one policy", () => {
    expect(typesOf(template)).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    expect(grantOf(policy)).toEqual({
      PortalReadCostAndUsage: { actions: ["ce:GetCostAndUsage"], resources: ["*"], condition: null },
      PortalReadBudgets: {
        actions: ["budgets:ViewBudget"],
        resources: [`arn:aws:budgets::${CELL}:budget/agenticai-*`],
        condition: null,
      },
    });
    const actions = actionsOf(statementsOf(template));
    expect(sorted(actions)).toEqual(sorted(PORTAL_COST_READER_ACTIONS));
    expect([...PORTAL_COST_READER_ACTIONS]).toEqual(["ce:GetCostAndUsage", "budgets:ViewBudget"]);
    expect(Object.keys(PORTAL_COST_READER_GRANTS)).toEqual(["PortalReadCostAndUsage", "PortalReadBudgets"]);
    // The policy is attached to the one role, and has no name of its own: AWS CloudFormation
    // names it after the stack, which is what the account's execution policy holds it by.
    const [[roleId, role]] = ofType(template, "AWS::IAM::Role");
    expect(role.Properties.RoleName).toBe("AgenticAI-PortalCostReader-nonprod");
    expect(role.Properties.RoleName).toBe(portalCostReaderRoleName("nonprod"));
    expect(policy.Properties.Roles).toEqual([{ Ref: roleId }]);
    expect(policy.Properties.ManagedPolicyName).toBeUndefined();
    expect(role.Properties.ManagedPolicyArns).toBeUndefined();
    expect(role.Properties.Policies).toBeUndefined();
    expect(stack.node.findAll().filter((child) => child instanceof PortalCostReaderRole)).toHaveLength(1);
  });

  it("trusts the collector's role of the Platform account alone, with the account's external id", () => {
    const [[, role]] = ofType(template, "AWS::IAM::Role");
    expect(trust(role)).toEqual(trustOf(COLLECTOR_ROLE, EXTERNAL_ID));
    expect(COLLECTOR_ROLE).toBe(portalCostCollectorRoleArn("aws", PLATFORM, "nonprod"));
    // Not the role of the read API, which answers requests, nor of any function a route reaches.
    const document = JSON.stringify(role.Properties.AssumeRolePolicyDocument);
    for (const other of [
      "AgenticAI-PortalApi-",
      "AgenticAI-PortalContainment-",
      "AgenticAI-RegistryRegistrar-",
      "AgenticAI-RegistryApprover-",
      "lambda.amazonaws.com",
    ]) {
      expect(document).not.toContain(other);
    }
    // An exact ARN, not a pattern, and one principal.
    expect(document).not.toContain("*");
    expect((role.Properties.AssumeRolePolicyDocument as { Statement: unknown[] }).Statement).toHaveLength(1);
    // Twin: a role for prod trusts the prod collector, and no other.
    const prod = new AgentFactoryPortalCostReaderStack(new App(), "Prod", {
      env: { account: CELL, region: REGION },
      environment: "prod",
      platformAccountId: PLATFORM,
      externalId: EXTERNAL_ID,
    });
    const [[, prodRole]] = ofType(Template.fromStack(prod), "AWS::IAM::Role");
    expect(prodRole.Properties.RoleName).toBe("AgenticAI-PortalCostReader-prod");
    expect(trust(prodRole)).toEqual(trustOf(COLLECTOR_ROLE.replace("-nonprod", "-prod"), EXTERNAL_ID));
  });

  it("reads cost and budgets and can change neither, and reads nothing else of billing", () => {
    const actions = actionsOf(statementsOf(template));
    for (const action of actions) expect(action).not.toMatch(MUTATING);
    expect(actions.filter((action) => action.includes("*"))).toEqual([]);
    // What a wider billing role could do, and this one cannot: writes, and the reads the design leaves out.
    for (const action of [
      "ce:UpdateCostAllocationTagsStatus",
      "ce:StartCostAllocationTagBackfill",
      "ce:CreateCostCategoryDefinition",
      "ce:CreateAnomalyMonitor",
      "budgets:ModifyBudget",
      "budgets:CreateBudgetAction",
      "budgets:ExecuteBudgetAction",
      "ce:GetTags",
      "ce:GetCostForecast",
      "ce:GetCostAndUsageWithResources",
      "ce:GetDimensionValues",
      "ce:ListCostAllocationTags",
      "cur:DescribeReportDefinitions",
      "pricing:GetProducts",
      "budgets:DescribeBudgetActionsForAccount",
    ]) {
      expect(actions).not.toContain(action);
      expect(() => assertPortalCostReaderAction(action)).toThrow(/is not one of the billing reads of the role/);
    }
    // Twins: the two it holds are the two it is asked for.
    for (const action of PORTAL_COST_READER_ACTIONS) expect(() => assertPortalCostReaderAction(action)).not.toThrow();
    // It reads billing and nothing of a cell's agents: that is the fleet reader's, another role.
    expect(actions.every((action) => BILLING.test(action))).toBe(true);
  });

  it("stops every synthesis when a statement holds an action outside the two, a read included", () => {
    // The closed list and the statements are two places on purpose: a third action must be
    // written in both, and this suite pins the list.
    for (const [sid, action] of [
      ["PortalReadCostAndUsage", "ce:GetTags"],
      ["PortalReadCostAndUsage", "ce:UpdateCostAllocationTagsStatus"],
      ["PortalReadBudgets", "budgets:ModifyBudget"],
      ["PortalReadBudgets", "budgets:DescribeBudgetActionsForBudget"],
    ]) {
      withAction(PORTAL_COST_READER_GRANTS[sid], action, () => {
        expect(() => costReader()).toThrow(`Portal cost reader: '${action}' is not one of the billing reads of the role`);
      });
    }
    // An action that is listed and that no statement grants is refused too, and so is one granted twice.
    withAction(PORTAL_COST_READER_ACTIONS, "ce:GetCostForecast", () => {
      expect(() => costReader()).toThrow("'ce:GetCostForecast' is listed as an action of the role, and no statement grants it");
    });
    withAction(PORTAL_COST_READER_GRANTS.PortalReadBudgets, "ce:GetCostAndUsage", () => {
      expect(() => costReader()).toThrow("an action is granted by more than one statement");
    });
    // Twin: with the tables as they are, the stack synthesizes.
    expect(() => costReader()).not.toThrow();
    expect([...PORTAL_COST_READER_GRANTS.PortalReadCostAndUsage]).toEqual(["ce:GetCostAndUsage"]);
    expect([...PORTAL_COST_READER_GRANTS.PortalReadBudgets]).toEqual(["budgets:ViewBudget"]);
  });

  it("reaches the budgets the blueprint creates for a tenant, in this account, and no other budget", () => {
    // The name the Workload stack gives a tenant's budget (packages/cost-allocation).
    const budget = fs.readFileSync(path.join(BLUEPRINT, "packages", "cost-allocation", "src", "app-budget-construct.ts"), "utf8");
    expect(budget).toContain("budgetName: `agenticai-${props.envName}-${props.tenantId}`,");
    expect(PORTAL_COST_READER_BUDGET_NAME_PATTERN).toBe("agenticai-*");
    const [pattern] = grantOf(policy).PortalReadBudgets.resources;
    const covers = (arn: string): boolean =>
      new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn);
    for (const name of ["agenticai-nonprod-ws1", "agenticai-prod-claims", "agenticai-dev-ws2"]) {
      expect(covers(`arn:aws:budgets::${CELL}:budget/${name}`)).toBe(true);
    }
    // Twins: a budget of another name, the account's budgets as a whole, and the same name elsewhere.
    for (const arn of [
      `arn:aws:budgets::${CELL}:budget/Monthly-AWS-Budget`,
      `arn:aws:budgets::${CELL}:budget/AgenticAI-nonprod-ws1`,
      `arn:aws:budgets::${CELL}:budget/*`,
      `arn:aws:budgets::${OTHER_CELL}:budget/agenticai-nonprod-ws1`,
      `arn:aws:budgets::${PLATFORM}:budget/agenticai-nonprod-ws1`,
    ]) {
      expect(covers(arn)).toBe(false);
    }
  });

  it("says what the role can read beyond what the collector asks for", () => {
    // IAM cannot hold the cost read to a tag or a service, so a cell grants more than the
    // collector asks. The table the statements are built from says so, statement by statement.
    const source = fs.readFileSync(path.join(PORTAL_PACKAGE, "portal-cost-reader-role-construct.ts"), "utf8");
    const comment = source.slice(0, source.indexOf("export const PORTAL_COST_READER_GRANTS")).replace(/\n \*\s*/g, " ");
    const entryOf = (sid: string): string => {
      const from = comment.indexOf(` ${sid} `);
      expect(from).toBeGreaterThan(-1);
      const next = comment.slice(from + 1).search(/ PortalRead[A-Za-z]+ {2,}/);
      return comment.slice(from, next < 0 ? undefined : from + 1 + next);
    };
    const cost = entryOf("PortalReadCostAndUsage");
    expect(cost).toMatch(/the role can read every cost and usage figure AWS Cost Explorer has for the account/);
    // The two cases in which that is more than one account's own cost.
    expect(cost).toMatch(/In a management \(payer\) account that is the cost of every account of the organization/);
    expect(cost).toMatch(/any billing view that was shared with the account/);
    expect(cost).toMatch(/The collector asks for unblended cost grouped by the four allocation tags/);
    const budgets = entryOf("PortalReadBudgets");
    expect(budgets).toMatch(/The action authorizes six operations, not one/);
    expect(budgets).toMatch(/subscribers, which can be email addresses/);
    expect(budgets).toMatch(/The collector asks for one budget by its exact name/);
    // And why the cost statement is not narrower: what the reference leaves unsaid.
    expect(cost).toMatch(/does not say which resource a request that names no billing view is authorized against/);
  });

  it("refuses an external id or a Platform account that could not be one", () => {
    for (const externalId of ["short", "", "has spaces in it 0123456789", "a".repeat(129), "quote\"0123456789abcdef"]) {
      expect(() => costReader({ externalId })).toThrow(/externalId must be 16 to 128 characters/);
    }
    for (const platformAccountId of ["12345678901", "1234567890123", "account", ""]) {
      expect(() => costReader({ platformAccountId })).toThrow(/platformAccountId must be 12 digits/);
    }
    // Twins: both ends of the length.
    for (const externalId of ["a".repeat(16), "a".repeat(128), "team:cost/reader+0123=,.@-_"]) {
      expect(() => costReader({ externalId })).not.toThrow();
    }
  });

  it("leaves the fleet reader as it was: it holds no billing action and the cost reader holds none of its reads", () => {
    const fleet = new AgentFactoryPortalFleetReaderStack(new App(), "Fleet", {
      env: { account: CELL, region: REGION },
      environment: "nonprod",
      platformAccountId: PLATFORM,
      externalId: EXTERNAL_ID,
      postureReads: true,
      dataAccessReads: true,
    });
    const fleetActions = actionsOf(statementsOf(Template.fromStack(fleet)));
    expect(fleetActions.filter((action) => BILLING.test(action))).toEqual([]);
    const fleetConstants = [
      ...PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
      ...PORTAL_FLEET_READER_ALARM_ACTIONS,
      ...PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
      ...PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
      ...PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
      ...PORTAL_FLEET_READER_POSTURE_ACTIONS,
      ...PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS,
    ];
    expect(fleetConstants.filter((action) => BILLING.test(action))).toEqual([]);
    for (const action of PORTAL_COST_READER_ACTIONS) expect(fleetConstants).not.toContain(action);
    // The fleet reader trusts the read API's role and the cost reader the collector's: two roles, two callers.
    const [[, fleetRole]] = ofType(Template.fromStack(fleet), "AWS::IAM::Role");
    expect(JSON.stringify(fleetRole.Properties.AssumeRolePolicyDocument)).toContain("role/AgenticAI-PortalApi-nonprod");
    expect(JSON.stringify(fleetRole.Properties.AssumeRolePolicyDocument)).not.toContain("AgenticAI-AgentFactoryPortalCost");
    expect(fleetRole.Properties.RoleName).not.toBe(portalCostReaderRoleName("nonprod"));
  });

  it("tells the operator of the cell what to set on the portal's side", () => {
    const outputs = template.findOutputs("*") as Record<string, { Description?: string }>;
    expect(Object.keys(outputs)).toEqual(["PortalCostReaderRoleArn"]);
    expect(outputs.PortalCostReaderRoleArn.Description).toContain('"cost": true');
    expect(outputs.PortalCostReaderRoleArn.Description).toContain("agenticai/portalCost=true");
  });

  it("passes cdk-nag without a warning, with one reason written down for the read IAM cannot narrow", () => {
    expect(nagErrors(stack)).toEqual([]);
    expect(Annotations.fromStack(stack).findWarning("*", Match.anyValue())).toEqual([]);
    const suppressed = policy.Metadata?.cdk_nag?.rules_to_suppress ?? [];
    expect(suppressed.map((rule) => rule.id)).toEqual(["AwsSolutions-IAM5"]);
    expect(suppressed[0].reason).toMatch(/^SEC-058: /);
    expect(suppressed[0].reason).toContain("billing view");
    expect(suppressed[0].reason).toContain("no mutating action");
  });
});

describe("Phase 33 — the billing tag reader of the management account (optional)", () => {
  const stack = billingReader();
  const template = Template.fromStack(stack);
  const [, policy] = policyWith(template, "PortalReadCostAllocationTags");

  it("holds one read, the list of cost allocation tags, and creates one role and one policy", () => {
    expect(typesOf(template)).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    expect(grantOf(policy)).toEqual({
      PortalReadCostAllocationTags: { actions: ["ce:ListCostAllocationTags"], resources: ["*"], condition: null },
    });
    expect([...PORTAL_BILLING_TAG_READER_ACTIONS]).toEqual(["ce:ListCostAllocationTags"]);
    expect(Object.keys(PORTAL_BILLING_TAG_READER_GRANTS)).toEqual(["PortalReadCostAllocationTags"]);
    const [[roleId, role]] = ofType(template, "AWS::IAM::Role");
    expect(role.Properties.RoleName).toBe("AgenticAI-PortalBillingTagReader-nonprod");
    expect(role.Properties.RoleName).toBe(portalBillingTagReaderRoleName("nonprod"));
    expect(policy.Properties.Roles).toEqual([{ Ref: roleId }]);
    expect(policy.Properties.ManagedPolicyName).toBeUndefined();
    expect(stack.node.findAll().filter((child) => child instanceof PortalBillingTagReaderRole)).toHaveLength(1);
  });

  it("trusts the collector's role alone, with an external id of its own", () => {
    const [[, role]] = ofType(template, "AWS::IAM::Role");
    expect(trust(role)).toEqual(trustOf(COLLECTOR_ROLE, BILLING_EXTERNAL_ID));
    expect(JSON.stringify(role.Properties.AssumeRolePolicyDocument)).not.toContain("AgenticAI-PortalApi-");
    for (const externalId of ["short", "", "a".repeat(129)]) {
      expect(() => billingReader({ externalId })).toThrow(/externalId must be 16 to 128 characters/);
    }
    expect(() => billingReader({ platformAccountId: "platform" })).toThrow(/platformAccountId must be 12 digits/);
    expect(() => billingReader({ externalId: "a".repeat(16) })).not.toThrow();
  });

  it("reads which tags are active and cannot activate one, start a backfill or read an amount", () => {
    const actions = actionsOf(statementsOf(template));
    for (const action of [
      "ce:UpdateCostAllocationTagsStatus",
      "ce:StartCostAllocationTagBackfill",
      "ce:ListCostAllocationTagBackfillHistory",
      "ce:GetCostAndUsage",
      "ce:GetTags",
      "budgets:ViewBudget",
      "organizations:ListAccounts",
    ]) {
      expect(actions).not.toContain(action);
      expect(() => assertPortalBillingTagReaderAction(action)).toThrow(/is not the read of the role/);
    }
    expect(() => assertPortalBillingTagReaderAction("ce:ListCostAllocationTags")).not.toThrow();
    // The closed list stops a second action at synthesis, here as on the cost reader.
    withAction(PORTAL_BILLING_TAG_READER_GRANTS.PortalReadCostAllocationTags, "ce:UpdateCostAllocationTagsStatus", () => {
      expect(() => billingReader()).toThrow("'ce:UpdateCostAllocationTagsStatus' is not the read of the role");
    });
    withAction(PORTAL_BILLING_TAG_READER_ACTIONS, "ce:GetCostAndUsage", () => {
      expect(() => billingReader()).toThrow("'ce:GetCostAndUsage' is listed as an action of the role, and no statement grants it");
    });
    expect(() => billingReader()).not.toThrow();
  });

  it("passes cdk-nag without a warning, with one reason for the action that has no resource type", () => {
    expect(nagErrors(stack)).toEqual([]);
    expect(Annotations.fromStack(stack).findWarning("*", Match.anyValue())).toEqual([]);
    const suppressed = policy.Metadata?.cdk_nag?.rules_to_suppress ?? [];
    expect(suppressed.map((rule) => rule.id)).toEqual(["AwsSolutions-IAM5"]);
    expect(suppressed[0].reason).toMatch(/^SEC-059: /);
    expect(suppressed[0].reason).toContain("no amount");
  });
});

describe("Phase 33 — the cost collector (Platform account, with agenticai/portalCost)", () => {
  const billing = { accountId: MANAGEMENT, externalId: BILLING_EXTERNAL_ID };
  const stack = portal(CELLS, { cost: { billingReader: billing } });
  const template = Template.fromStack(stack);
  const [collectorId, collector, collectorResource] = functionWith(template, PORTAL_COST_COLLECTOR_HANDLER);
  const { id: roleId, role, statements } = roleNamed(template, "AgenticAI-AgentFactoryPortalCost-nonprod");
  const [[tableId, table]] = ofType(template, "AWS::DynamoDB::Table");
  const [, policy] = policyWith(template, "WriteCostSnapshot");

  it("is one function with a role of its own, which only AWS Lambda assumes", () => {
    expect(PORTAL_COST_COLLECTOR_HANDLER).toBe("cost_handler.handler");
    expect(PORTAL_COST_COLLECTOR_FILE).toBe("cost_handler.py");
    expect(collector.Role).toEqual({ "Fn::GetAtt": [roleId, "Arn"] });
    expect(role.Properties.RoleName).toBe(portalCostCollectorRoleName("nonprod"));
    expect(role.Properties.AssumeRolePolicyDocument).toEqual({
      Version: "2012-10-17",
      Statement: [{ Action: "sts:AssumeRole", Effect: "Allow", Principal: { Service: "lambda.amazonaws.com" } }],
    });
    // No other function runs under it, and it has no inline policy and no AWS managed policy.
    const underIt = ofType(template, "AWS::Lambda::Function").filter(([, fn]) => JSON.stringify(fn.Properties.Role).includes(roleId));
    expect(underIt.map(([id]) => id)).toEqual([collectorId]);
    expect(role.Properties.Policies).toBeUndefined();
    expect(role.Properties.ManagedPolicyArns).toBeUndefined();
    expect(ofType(template, "AWS::IAM::Policy").filter(([, inline]) => JSON.stringify(inline.Properties.Roles).includes(roleId))).toEqual([]);
    expect(stack.node.findAll().filter((child) => child instanceof PortalCost)).toHaveLength(1);
  });

  it("may assume the cost readers by exact ARN and write the snapshot, and holds nothing else but its own telemetry", () => {
    const [[logsId]] = ofType(template, "AWS::Logs::LogGroup").filter(([id]) => id.startsWith("CostCollectorLogs"));
    expect(grantOf(policy)).toEqual({
      WriteOwnLogs: {
        actions: ["logs:CreateLogStream", "logs:PutLogEvents"],
        resources: [`<${logsId}.Arn>`, `<${logsId}.Arn>:*`],
        condition: null,
      },
      Tracing: { actions: ["xray:PutTelemetryRecords", "xray:PutTraceSegments"], resources: ["*"], condition: null },
      // One account has a cost reader. The cell of the other account is not named.
      AssumeCellCostReader: { actions: ["sts:AssumeRole"], resources: [costReaderOf(CELL)], condition: null },
      AssumeBillingTagReader: { actions: ["sts:AssumeRole"], resources: [BILLING_READER], condition: null },
      WriteCostSnapshot: { actions: ["dynamodb:PutItem"], resources: [`<${tableId}.Arn>`], condition: LEADING_COST_KEYS },
    });
    // The role's policies are that one document.
    expect(statements.map((statement) => statement.Sid)).toEqual(policy.Properties.PolicyDocument.Statement.map((s) => s.Sid));
    expect([...PORTAL_COST_COLLECTOR_SNAPSHOT_ACTIONS]).toEqual(["dynamodb:PutItem"]);
    expect([...PORTAL_COST_SNAPSHOT_KEYS]).toEqual(["COST#*"]);
    const actions = actionsOf(statements);
    // No billing action of its own: what it reads, it reads as the role an account granted.
    expect(actions.filter((action) => BILLING.test(action))).toEqual([]);
    // No Registry, no AgentCore, no secret, no queue, no pipeline, and nothing of the audit trail.
    for (const prefix of ["agent-registry:", "bedrock", "secretsmanager:", "sqs:", "codepipeline:", "cloudwatch:", "organizations:", "iam:"]) {
      expect(actions.filter((action) => action.startsWith(prefix))).toEqual([]);
    }
    // It writes an item whole. It cannot read the table back, delete an item or scan.
    expect(actions.filter((action) => action.startsWith("dynamodb:"))).toEqual(["dynamodb:PutItem"]);
  });

  it("cannot assume a fleet reader, a containment target or a sweep target, and nobody else can assume a cost reader", () => {
    const assumed = statements.filter((statement) => [statement.Action].flat().includes("sts:AssumeRole")).flatMap((s) => allows(s).resources);
    expect(sorted(assumed)).toEqual(sorted([costReaderOf(CELL), BILLING_READER]));
    for (const arn of assumed) {
      expect(arn).not.toContain("*");
      expect(arn).not.toMatch(/PortalFleetReader|PortalContainmentTarget|ExternalInventoryReader/);
    }
    // Every other role of the stack: none of them names a cost reader or the billing tag reader.
    const governed = Template.fromStack(
      portal([cell({ cost: true, containment: true }), PLAIN_CELL], {
        governedActions: {},
        agentRegistry: AGENT_REGISTRY,
        cost: { billingReader: billing },
      }),
    );
    const collectorRoleId = roleNamed(governed, "AgenticAI-AgentFactoryPortalCost-nonprod").id;
    const others = Object.values(policiesOf(governed)).filter((p) => !JSON.stringify(p.Properties.Roles).includes(`"${collectorRoleId}"`));
    expect(others.length).toBeGreaterThanOrEqual(6);
    for (const other of others) {
      const document = JSON.stringify(other.Properties.PolicyDocument);
      expect(document).not.toContain("AgenticAI-PortalCostReader-");
      expect(document).not.toContain("AgenticAI-PortalBillingTagReader-");
      expect(actionsOf(other.Properties.PolicyDocument.Statement).filter((action) => BILLING.test(action))).toEqual([]);
    }
    // And the collector, in that stack, still reaches no containment or sweep role of the cell.
    const collectorDocument = JSON.stringify(roleNamed(governed, "AgenticAI-AgentFactoryPortalCost-nonprod").statements);
    expect(collectorDocument).not.toMatch(/PortalContainmentTarget|PortalFleetReader/);
  });

  it("names one cost reader for each account that has one, whichever of its cells said so", () => {
    const readersOf = (cells: PortalCell[]): string[] => {
      const built = Template.fromStack(portal(cells, { cost: {} }));
      const assume = roleNamed(built, "AgenticAI-AgentFactoryPortalCost-nonprod").statements.find((s) => s.Sid === "AssumeCellCostReader");
      return assume ? allows(assume).resources : [];
    };
    expect(readersOf(CELLS)).toEqual([costReaderOf(CELL)]);
    // The second cell of the account says it instead of the first: the same one role.
    expect(readersOf([cell(), cell({ tenantId: "ws2", agentId: "claims-agent", cost: true }), PLAIN_CELL])).toEqual([costReaderOf(CELL)]);
    // Both accounts, in order of account id, each once.
    const both = [cell({ cost: true }), cell({ tenantId: "ws2", agentId: "claims-agent", cost: true }), { ...PLAIN_CELL, cost: true }];
    expect(readersOf(both)).toEqual([costReaderOf(CELL), costReaderOf(OTHER_CELL)]);
    expect(portalCostAccountIds(both)).toEqual([CELL, OTHER_CELL]);
    expect(portalCostAccountIds([{ ...PLAIN_CELL, cost: true }, cell({ cost: true })])).toEqual([CELL, OTHER_CELL]);
    expect(portalCostAccountIds([cell(), PLAIN_CELL])).toEqual([]);
    expect(portalCostAccountIds([cell({ cost: false })])).toEqual([]);
  });

  it("runs with no account to ask when no cell has a cost reader, and names no role then", () => {
    const empty = Template.fromStack(portal([cell(), PLAIN_CELL], { cost: {} }));
    const { statements: none } = roleNamed(empty, "AgenticAI-AgentFactoryPortalCost-nonprod");
    expect(none.map((statement) => statement.Sid)).toEqual(["WriteOwnLogs", "Tracing", "WriteCostSnapshot"]);
    expect(actionsOf(none)).not.toContain("sts:AssumeRole");
    expect(cellsOf(empty, PORTAL_COST_COLLECTOR_HANDLER)).toEqual([]);
    // The read function is told that no account has one: no flag on any cell.
    expect(cellsOf(empty).map((configured) => configured.cost)).toEqual([undefined, undefined]);
    expect(environmentOf(empty, "handler.handler").PORTAL_COST_TABLE).toBeDefined();
  });

  it("refuses cells of one account that name different external ids, because the cost reader asks for one", () => {
    const disagreeing = [cell({ cost: true }), cell({ tenantId: "ws2", agentId: "claims-agent", externalId: "another-external-id-0123456789" })];
    expect(() => portal(disagreeing, { cost: {} })).toThrow(
      "Portal cost: the cells ws1/travel-agent, ws2/claims-agent are in one account and name different external ids. The cost reader of an account is one role with one external id",
    );
    // The message names the cells and not the account.
    expect(() => portal(disagreeing, { cost: {} })).not.toThrow(new RegExp(CELL));
    // Twins: the same cells without a cost reader in that account, and with one external id.
    expect(() => portal(disagreeing.map((entry) => ({ ...entry, cost: false })), { cost: {} })).not.toThrow();
    expect(() => portal([cell({ cost: true }), cell({ tenantId: "ws2", agentId: "claims-agent" })], { cost: {} })).not.toThrow();
  });

  it("is configured with the table, the interval, the cells with a cost reader and nothing of the other functions", () => {
    const environment = collector.Environment!.Variables;
    expect(Object.keys(environment).sort()).toEqual([
      "PORTAL_ACTION_ROLE",
      "PORTAL_BILLING_READER_EXTERNAL_ID",
      "PORTAL_BILLING_READER_ROLE_ARN",
      "PORTAL_CELLS",
      "PORTAL_COST_REFRESH_HOURS",
      "PORTAL_COST_TABLE",
      "PORTAL_ENV",
      "PORTAL_REGISTRY_REGION",
    ]);
    expect(environment.PORTAL_ENV).toBe("nonprod");
    expect(environment.PORTAL_ACTION_ROLE).toBe("cost-collector");
    expect(PORTAL_COST_COLLECTOR_ACTION_ROLE).toBe("cost-collector");
    expect(environment.PORTAL_REGISTRY_REGION).toBe(REGION);
    expect(environment.PORTAL_COST_TABLE).toEqual({ Ref: tableId });
    expect(environment.PORTAL_COST_REFRESH_HOURS).toBe("12");
    expect(text(environment.PORTAL_BILLING_READER_ROLE_ARN)).toBe(BILLING_READER);
    expect(environment.PORTAL_BILLING_READER_EXTERNAL_ID).toBe(BILLING_EXTERNAL_ID);
    // It serves no caller: no token settings, no role map, no tenant map, no origins, no Registry.
    for (const name of Object.keys(environment)) {
      expect(name).not.toMatch(/JWT|JWKS|GROUP|ORIGIN|REGISTRY_ID|AUDIT|IDENTITY|SWEEP|GUARDRAIL|MODEL/);
    }
    // The cells of the account with a cost reader, both of them, each with the role's ARN.
    expect(cellsOf(template, PORTAL_COST_COLLECTOR_HANDLER)).toEqual([
      {
        tenantId: "ws1",
        agentId: "travel-agent",
        environment: "nonprod",
        accountId: CELL,
        accountAlias: "workstream-one",
        region: REGION,
        readerRoleArn: `arn:aws:iam::${CELL}:role/AgenticAI-PortalFleetReader-nonprod`,
        externalId: EXTERNAL_ID,
        costRoleArn: costReaderOf(CELL),
      },
      {
        tenantId: "ws2",
        agentId: "claims-agent",
        environment: "nonprod",
        accountId: CELL,
        region: REGION,
        readerRoleArn: `arn:aws:iam::${CELL}:role/AgenticAI-PortalFleetReader-nonprod`,
        externalId: EXTERNAL_ID,
        costRoleArn: costReaderOf(CELL),
      },
    ]);
    // Without the management reader the two variables are absent, not empty.
    const without = environmentOf(Template.fromStack(portal(CELLS, { cost: {} })), PORTAL_COST_COLLECTOR_HANDLER);
    expect("PORTAL_BILLING_READER_ROLE_ARN" in without).toBe(false);
    expect("PORTAL_BILLING_READER_EXTERNAL_ID" in without).toBe(false);
    expect(roleNamed(Template.fromStack(portal(CELLS, { cost: {} })), "AgenticAI-AgentFactoryPortalCost-nonprod").statements.map((s) => s.Sid)).not.toContain(
      "AssumeBillingTagReader",
    );
  });

  it("is told nothing of containment or of what a cell granted on its fleet reader, so it changes only with the cost grants", () => {
    const plain = portalCostCellsEnvironment([cell({ cost: true })], "nonprod", "aws");
    const busy = portalCostCellsEnvironment(
      [
        cell({
          cost: true,
          containment: true,
          containmentSpans: true,
          posture: true,
          dataAccess: true,
          alarmNamePrefix: "agenticai-nonprod-ws1-travel-agent",
          pipelineName: "agenticai-workload-ws1-travel-agent",
          omniDomainUrl: "https://omni.example/space",
          omniRegion: REGION,
        }),
      ],
      "nonprod",
      "aws",
    );
    expect(busy).toEqual(plain);
    expect(Object.keys(plain[0]).sort()).toEqual([
      "accountAlias",
      "accountId",
      "agentId",
      "applicationId",
      "costRoleArn",
      "environment",
      "externalId",
      "readerRoleArn",
      "region",
      "tenantId",
    ]);
    // A cell in an account without a cost reader is not among them.
    expect(portalCostCellsEnvironment(CELLS, "nonprod", "aws").map((configured) => configured.agentId)).toEqual(["travel-agent", "claims-agent"]);
    expect(portalCostCellsEnvironment([cell(), PLAIN_CELL], "nonprod", "aws")).toEqual([]);
    // The role is named for the portal's environment, whatever the cell's own is.
    const [prodCell] = portalCostCellsEnvironment([cell({ cost: true, environment: "prod" })], "nonprod", "aws-cn");
    expect(prodCell.costRoleArn).toBe(`arn:aws-cn:iam::${CELL}:role/AgenticAI-PortalCostReader-nonprod`);
    expect(prodCell.environment).toBe("prod");
  });

  it("runs on Python 3.13 on arm64, one at a time, within two minutes, and a failed run is not tried again", () => {
    expect(collector.Runtime).toBe("python3.13");
    expect(collector.Architectures).toEqual(["arm64"]);
    expect(collector.Timeout).toBe(120);
    expect(PORTAL_COST_COLLECTOR_TIMEOUT.toSeconds()).toBe(120);
    expect(collector.ReservedConcurrentExecutions).toBe(1);
    // A retry would ask AWS Cost Explorer the same billed questions again.
    const configs = ofType(template, "AWS::Lambda::EventInvokeConfig");
    expect(configs).toHaveLength(1);
    expect(configs[0][1].Properties).toEqual({
      FunctionName: { Ref: collectorId },
      MaximumRetryAttempts: 0,
      MaximumEventAgeInSeconds: 3600,
      Qualifier: "$LATEST",
    });
    // It does not start before its permissions exist.
    const [policyId] = policyWith(template, "WriteCostSnapshot");
    expect(collectorResource.DependsOn).toEqual(expect.arrayContaining([policyId, roleId]));
    // Twin: no other function of the stack has such a configuration.
    expect(JSON.stringify(configs[0][1].Properties.FunctionName)).not.toContain("ApiHandler");
  });

  it("is run by one schedule, every twelve hours, and by nothing a caller can reach", () => {
    const rules = ofType(template, "AWS::Events::Rule");
    expect(rules).toHaveLength(1);
    const [ruleId, rule] = rules[0];
    expect(rule.Properties.Name).toBe("AgenticAI-AgentFactoryPortalCost-nonprod");
    expect(rule.Properties.Name).toBe(portalCostScheduleName("nonprod"));
    expect(rule.Properties.ScheduleExpression).toBe("rate(12 hours)");
    expect(PORTAL_COST_REFRESH_HOURS_DEFAULT).toBe(12);
    expect(rule.Properties.State).toBe("ENABLED");
    expect(rule.Properties.EventPattern).toBeUndefined();
    // No role: the rule invokes the function through the function's resource policy.
    expect(rule.Properties.RoleArn).toBeUndefined();
    expect(rule.Properties.Targets).toEqual([
      {
        Arn: { "Fn::GetAtt": [collectorId, "Arn"] },
        Id: "Target0",
        RetryPolicy: { MaximumEventAgeInSeconds: 3600, MaximumRetryAttempts: 2 },
      },
    ]);
    // The function's resource policy names that rule and no other principal or source.
    const permissions = ofType(template, "AWS::Lambda::Permission").filter(([, permission]) =>
      JSON.stringify(permission.Properties.FunctionName).includes(collectorId),
    );
    expect(permissions).toHaveLength(1);
    expect(permissions[0][1].Properties).toEqual({
      Action: "lambda:InvokeFunction",
      FunctionName: { "Fn::GetAtt": [collectorId, "Arn"] },
      Principal: "events.amazonaws.com",
      SourceArn: { "Fn::GetAtt": [ruleId, "Arn"] },
    });
    // No route, integration or authorizer of the API reaches it, and no queue feeds it.
    for (const type of ["AWS::ApiGatewayV2::Integration", "AWS::ApiGatewayV2::Route", "AWS::ApiGatewayV2::Authorizer", "AWS::Lambda::EventSourceMapping"]) {
      for (const [, resource] of ofType(template, type)) expect(JSON.stringify(resource.Properties)).not.toContain(collectorId);
    }
    expect(ofType(template, "AWS::Lambda::Url")).toEqual([]);
    // The routes are what they are without the feature: three, all GET.
    const routeKeys = (built: Template): string[] => ofType(built, "AWS::ApiGatewayV2::Route").map(([, route]) => String(route.Properties.RouteKey)).sort();
    expect(routeKeys(template)).toEqual(routeKeys(Template.fromStack(portal(UNFLAGGED_CELLS))));
    expect(routeKeys(template)).toEqual(["GET /api/v1/health", "GET /api/v1/users/me", "GET /api/v1/{proxy+}"]);
  });

  it("takes another interval from the deployment, as whole hours from six to twenty-four", () => {
    const scheduleOf = (hours?: number): unknown => {
      const built = Template.fromStack(portal(CELLS, { cost: { refreshHours: hours } }));
      const [[, rule]] = ofType(built, "AWS::Events::Rule");
      return [rule.Properties.ScheduleExpression, environmentOf(built, PORTAL_COST_COLLECTOR_HANDLER).PORTAL_COST_REFRESH_HOURS];
    };
    expect(scheduleOf()).toEqual(["rate(12 hours)", "12"]);
    expect(scheduleOf(6)).toEqual(["rate(6 hours)", "6"]);
    expect(scheduleOf(8)).toEqual(["rate(8 hours)", "8"]);
    // A day is a day to Amazon EventBridge; the function is still told 24.
    expect(scheduleOf(24)).toEqual(["rate(1 day)", "24"]);
    expect([PORTAL_COST_REFRESH_HOURS_MIN, PORTAL_COST_REFRESH_HOURS_MAX]).toEqual([6, 24]);
    for (const hours of [5, 25, 0, -12, 1, 12.5, 48, Number.NaN, Number.POSITIVE_INFINITY]) {
      expect(() => portal(CELLS, { cost: { refreshHours: hours } })).toThrow(/the refresh interval must be a whole number of hours from 6 to 24/);
      expect(() => assertPortalCostRefreshHours(hours)).toThrow(/from 6 to 24/);
    }
    for (const hours of [6, 7, 12, 23, 24]) expect(() => assertPortalCostRefreshHours(hours)).not.toThrow();
  });

  it("keeps one small table that holds the last snapshot only and goes with the stack", () => {
    expect(ofType(template, "AWS::DynamoDB::Table")).toHaveLength(1);
    expect(table.Properties).toEqual({
      AttributeDefinitions: [
        { AttributeName: "pk", AttributeType: "S" },
        { AttributeName: "sk", AttributeType: "S" },
      ],
      KeySchema: [
        { AttributeName: "pk", KeyType: "HASH" },
        { AttributeName: "sk", KeyType: "RANGE" },
      ],
      BillingMode: "PAY_PER_REQUEST",
      PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
      // Encrypted with an AWS owned key: no key is named, so the execution role needs none.
      SSESpecification: { SSEEnabled: false },
    });
    // No name of its own, no stream, no expiry: AWS CloudFormation names it after the stack.
    expect(table.Properties.TableName).toBeUndefined();
    expect(table.DeletionPolicy).toBe("Delete");
    expect(table.UpdateReplacePolicy).toBe("Delete");
    // Nothing in it cannot be collected again, so it is not kept where the audit trail is.
    for (const overrides of [{ environment: "prod" as const }, { retainData: true }]) {
      const kept = Template.fromStack(portal(CELLS, { cost: {}, governedActions: {}, agentRegistry: AGENT_REGISTRY, ...overrides }));
      const tables = ofType(kept, "AWS::DynamoDB::Table");
      const caches = tables.filter(([id]) => id.startsWith("RegistryCacheDescriptors"));
      expect(caches).toHaveLength(overrides.environment === "prod" ? 1 : 0);
      expect(tables).toHaveLength(2 + caches.length);
      const [[, snapshot]] = tables.filter(([id]) => id.startsWith("CostSnapshots"));
      const [[, audit]] = tables.filter(([id]) => id.startsWith("AuditTable"));
      expect([snapshot.DeletionPolicy, snapshot.Properties.DeletionProtectionEnabled]).toEqual(["Delete", undefined]);
      expect([audit.DeletionPolicy, audit.Properties.DeletionProtectionEnabled]).toEqual(["Retain", true]);
    }
  });

  it("raises an alarm when a run fails, and tells the operator's topic when there is one", () => {
    const alarms = ofType(template, "AWS::CloudWatch::Alarm");
    expect(alarms).toHaveLength(1);
    const [alarmId, alarm] = alarms[0];
    expect(alarm.Properties).toMatchObject({
      Namespace: "AWS/Lambda",
      MetricName: "Errors",
      Dimensions: [{ Name: "FunctionName", Value: { Ref: collectorId } }],
      Statistic: "Sum",
      Period: 300,
      EvaluationPeriods: 1,
      Threshold: 1,
      ComparisonOperator: "GreaterThanOrEqualToThreshold",
      TreatMissingData: "notBreaching",
    });
    expect(String(alarm.Properties.AlarmDescription)).toContain("cost collector");
    expect(String(alarm.Properties.AlarmDescription)).not.toMatch(/[–—]/);
    expect(alarm.Properties.AlarmActions).toBeUndefined();
    // No name of its own: the example topic's policy lets the stack's alarms publish by the
    // name AWS CloudFormation gives them, which begins with the stack's name.
    expect(alarm.Properties.AlarmName).toBeUndefined();
    const example = fs.readFileSync(path.join(BLUEPRINT, "examples", "agent-factory-portal-alarm-topic", "template.yaml"), "utf8");
    expect(example).toContain("alarm:AgenticAI-AgentFactoryPortal-${Environment}-*");
    expect(`${portalStackName("nonprod")}-${alarmId}-ABCDEFGHIJKL`.startsWith("AgenticAI-AgentFactoryPortal-nonprod-")).toBe(true);
    // With the topic: the alarm notifies it, and nothing but the alarm changes.
    const notified = Template.fromStack(portal(CELLS, { cost: { billingReader: billing }, alarmTopicArn: ALARM_TOPIC_ARN }));
    const [[, withAction]] = ofType(notified, "AWS::CloudWatch::Alarm");
    expect(withAction.Properties.AlarmActions).toEqual([ALARM_TOPIC_ARN]);
    expect(withAction.Properties.OKActions).toBeUndefined();
    expect(ofType(notified, "AWS::SNS::Topic")).toEqual([]);
    const differing = Object.keys(resourcesIn(notified)).filter(
      (id) => JSON.stringify(resourcesIn(notified)[id]) !== JSON.stringify(resourcesIn(template)[id]),
    );
    expect(differing).toEqual([alarmId]);
  });

  it("publishes the collector's role, its function and the table for the operator", () => {
    const outputs = template.findOutputs("*") as Record<string, { Value: unknown; Description?: string }>;
    expect(outputs.PortalCostCollectorRoleArn.Value).toEqual({ "Fn::GetAtt": [roleId, "Arn"] });
    expect(outputs.PortalCostCollectorFunctionName.Value).toEqual({ Ref: collectorId });
    expect(outputs.PortalCostTableName.Value).toEqual({ Ref: tableId });
    // The function's output says that a run by hand is billed like any other.
    expect(outputs.PortalCostCollectorFunctionName.Description).toContain("billed by AWS Cost Explorer");
    for (const output of Object.values(outputs)) expect(String(output.Description ?? "")).not.toMatch(/[–—]/);
  });

  it("passes cdk-nag without a warning, with its reasons written down", () => {
    expect(nagErrors(stack)).toEqual([]);
    expect(Annotations.fromStack(stack).findWarning("*", Match.anyValue())).toEqual([]);
    const reasons = (resource: { Metadata?: { cdk_nag?: { rules_to_suppress?: Array<{ id: string; reason: string }> } } }): Record<string, string> =>
      Object.fromEntries((resource.Metadata?.cdk_nag?.rules_to_suppress ?? []).map((rule) => [rule.id, rule.reason]));
    // No dead-letter target: a failed run holds nothing to keep, and the reason says what stands in for one.
    const collectorReasons = reasons(collectorResource);
    expect(Object.keys(collectorReasons).sort()).toEqual(["AwsSolutions-L1", "NIST.800.53.R5-LambdaDLQ", "NIST.800.53.R5-LambdaInsideVPC"]);
    expect(collectorReasons["NIST.800.53.R5-LambdaDLQ"]).toMatch(/^SEC-060: /);
    expect(collectorReasons["NIST.800.53.R5-LambdaDLQ"]).toContain("next scheduled run");
    expect(Object.keys(reasons(policy))).toEqual(["AwsSolutions-IAM5"]);
    expect(Object.keys(reasons(table))).toEqual(["NIST.800.53.R5-DynamoDBInBackupPlan"]);
    // The alarm's one reason is there only while no topic is given.
    const [[, alarm]] = ofType(template, "AWS::CloudWatch::Alarm");
    expect(Object.keys(reasons(alarm))).toEqual(["NIST.800.53.R5-CloudWatchAlarmAction"]);
    const notifiedStack = portal(CELLS, { cost: {}, alarmTopicArn: ALARM_TOPIC_ARN });
    expect(nagErrors(notifiedStack)).toEqual([]);
    const [[, notifiedAlarm]] = ofType(Template.fromStack(notifiedStack), "AWS::CloudWatch::Alarm");
    expect(Object.keys(reasons(notifiedAlarm))).toEqual([]);
    // With governed actions and containment beside it, and for prod: still nothing reported.
    for (const overrides of [
      { governedActions: {}, agentRegistry: AGENT_REGISTRY, cells: [cell({ cost: true, containment: true })] },
      { environment: "prod" as const },
    ]) {
      const { cells: withCells, ...rest } = { cells: CELLS, ...overrides };
      expect(nagErrors(portal(withCells, { cost: { billingReader: billing }, ...rest }))).toEqual([]);
    }
  });
});

describe("Phase 33 — the read API with the cost feature", () => {
  const withCost = Template.fromStack(portal(CELLS, { cost: {} }));
  const without = Template.fromStack(portal(UNFLAGGED_CELLS));
  const [[tableId]] = ofType(withCost, "AWS::DynamoDB::Table");

  it("gains one statement, a query of the snapshot under the cost partition, and nothing else", () => {
    const before = roleNamed(without, "AgenticAI-PortalApi-nonprod").statements;
    const after = roleNamed(withCost, "AgenticAI-PortalApi-nonprod").statements;
    const added = after.filter((statement) => !before.some((old) => old.Sid === statement.Sid));
    expect(added.map((statement) => statement.Sid)).toEqual(["PortalReadCostSnapshot"]);
    expect(allows(added[0])).toEqual({ actions: ["dynamodb:Query"], resources: [`<${tableId}.Arn>`], condition: LEADING_COST_KEYS });
    expect([...PORTAL_API_COST_SNAPSHOT_ACTIONS]).toEqual(["dynamodb:Query"]);
    // Every statement it had is as it was.
    expect(after.filter((statement) => statement.Sid !== "PortalReadCostSnapshot")).toEqual(before);
    // The same partition as the collector writes, and the same table.
    const collector = roleNamed(withCost, "AgenticAI-AgentFactoryPortalCost-nonprod").statements.find((s) => s.Sid === "WriteCostSnapshot")!;
    expect(allows(collector).resources).toEqual(allows(added[0]).resources);
    expect(collector.Condition).toEqual(added[0].Condition);
  });

  it("still holds no mutating verb and no billing action, and cannot assume a cost reader", () => {
    const { statements } = roleNamed(withCost, "AgenticAI-PortalApi-nonprod");
    const actions = actionsOf(statements);
    const ownTelemetry = new Set(["logs:CreateLogStream", "logs:PutLogEvents", "xray:PutTraceSegments", "xray:PutTelemetryRecords"]);
    for (const action of actions.filter((a) => !ownTelemetry.has(a) && a !== "sts:AssumeRole")) expect(action).not.toMatch(MUTATING);
    // It reads the snapshot. It cannot write an item, so a request never changes what was collected.
    expect(actions.filter((action) => action.startsWith("dynamodb:"))).toEqual(["dynamodb:Query"]);
    // No request path reaches AWS Cost Explorer or AWS Budgets: the role holds neither.
    expect(actions.filter((action) => BILLING.test(action))).toEqual([]);
    const assumed = statements.filter((statement) => [statement.Action].flat().includes("sts:AssumeRole")).flatMap((s) => allows(s).resources);
    expect(sorted(assumed)).toEqual([
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalFleetReader-nonprod`,
      `arn:aws:iam::${OTHER_CELL}:role/AgenticAI-PortalFleetReader-nonprod`,
    ]);
    expect(JSON.stringify(statements)).not.toContain("PortalCostReader");
  });

  it("is told the table and, as a flag, which cells are in an account with a cost reader", () => {
    const environment = environmentOf(withCost, "handler.handler");
    expect(environment.PORTAL_COST_TABLE).toEqual({ Ref: tableId });
    // Both cells of the account with a cost reader carry the flag; the cell of the other account does not.
    expect(cellsOf(withCost).map((configured) => [configured.agentId, configured.cost])).toEqual([
      ["travel-agent", true],
      ["claims-agent", true],
      ["billing-agent", undefined],
    ]);
    // A flag and never the role: the read function has nothing to assume there.
    const raw = text(environment.PORTAL_CELLS);
    expect(raw).toContain('"cost":true');
    expect(raw).not.toContain("costRoleArn");
    expect(raw).not.toContain("PortalCostReader");
    expect(raw).not.toContain('"cost":false');
    // It is not told the interval or the management reader: the snapshot says how old it is.
    for (const name of ["PORTAL_COST_REFRESH_HOURS", "PORTAL_BILLING_READER_ROLE_ARN", "PORTAL_BILLING_READER_EXTERNAL_ID"]) {
      expect(name in environment).toBe(false);
    }
    // Apart from the table and the cells, its configuration is what it was.
    const rest = (variables: Record<string, unknown>): Record<string, unknown> => ({ ...variables, PORTAL_CELLS: null, PORTAL_COST_TABLE: null });
    expect(rest(environment)).toEqual(rest(environmentOf(without, "handler.handler")));
  });

  it("writes the flag only when it is asked for, as true, for every cell of an account that has the role", () => {
    const flags = (options: { readGrants?: boolean; costGrants?: boolean }): unknown[] =>
      portalCellsEnvironment(CELLS, "nonprod", "aws", options).map((configured) => configured.cost);
    expect(flags({ costGrants: true })).toEqual([true, true, undefined]);
    expect(flags({ readGrants: true, costGrants: true })).toEqual([true, true, undefined]);
    // Asked the way the action functions ask, or the way the read function asks without the feature: nothing.
    expect(flags({})).toEqual([undefined, undefined, undefined]);
    expect(flags({ readGrants: true })).toEqual([undefined, undefined, undefined]);
    expect(flags({ costGrants: false })).toEqual([undefined, undefined, undefined]);
    expect(JSON.stringify(portalCellsEnvironment(CELLS, "nonprod", "aws", { costGrants: true }))).not.toContain("costRoleArn");
  });

  it("tells no other function: the functions that act, and the authorizer, are configured as they were", () => {
    const governed = { governedActions: {}, agentRegistry: AGENT_REGISTRY };
    const cells = [cell({ cost: true, containment: true }), SAME_ACCOUNT_CELL, PLAIN_CELL];
    const on = Template.fromStack(portal(cells, { ...governed, cost: { billingReader: { accountId: MANAGEMENT, externalId: BILLING_EXTERNAL_ID } } }));
    const off = Template.fromStack(portal(cells.map((entry) => ({ ...entry, cost: false })), governed));
    for (const handler of [
      "authorizer_handler.handler",
      "registrar_handler.handler",
      "approver_handler.handler",
      "containment_handler.handler",
      "sweep_handler.handler",
    ]) {
      expect(environmentOf(on, handler)).toEqual(environmentOf(off, handler));
      expect(JSON.stringify(environmentOf(on, handler))).not.toMatch(/COST|BILLING|costRoleArn|"cost"/);
    }
    // Their roles are what they were, document for document.
    for (const roleName of [
      "AgenticAI-RegistryRegistrar-nonprod",
      "AgenticAI-RegistryApprover-nonprod",
      "AgenticAI-PortalContainment-nonprod",
      "AgenticAI-PortalContainment-Sweeper-nonprod",
    ]) {
      expect(roleNamed(on, roleName).statements).toEqual(roleNamed(off, roleName).statements);
    }
    // And no function but the read function and the collector is told where the snapshot is.
    const told = ofType(on, "AWS::Lambda::Function")
      .filter(([, fn]) => "PORTAL_COST_TABLE" in ((fn.Properties.Environment as { Variables?: Record<string, unknown> } | undefined)?.Variables ?? {}))
      .map(([, fn]) => fn.Properties.Handler);
    expect(told.sort()).toEqual(["cost_handler.handler", "handler.handler"]);
  });

  it("tells the web application that there is a cost page only when there is one", () => {
    expect(portal(CELLS, { cost: {} }).webConfig.features).toEqual({ readOnly: true, governedActions: false, cost: true });
    expect(portal(CELLS, { cost: {}, governedActions: {}, agentRegistry: AGENT_REGISTRY }).webConfig.features).toEqual({
      readOnly: false,
      governedActions: true,
      cost: true,
    });
    // Off: the key is absent, as it was before the feature existed. Never false.
    const off = portal(UNFLAGGED_CELLS).webConfig.features as Record<string, unknown>;
    expect(off).toEqual({ readOnly: true, governedActions: false });
    expect("cost" in off).toBe(false);
  });
});

describe("Phase 33 — the opt-in: without agenticai/portalCost the stack has none of it", () => {
  const off = portal(UNFLAGGED_CELLS);
  const offTemplate = Template.fromStack(off);
  const on = portal(CELLS, { cost: { billingReader: { accountId: MANAGEMENT, externalId: BILLING_EXTERNAL_ID } } });
  const onTemplate = Template.fromStack(on);

  it("has no collector, schedule, table, alarm or cost statement, and no function is told of cost", () => {
    for (const type of ["AWS::Events::Rule", "AWS::DynamoDB::Table", "AWS::CloudWatch::Alarm", "AWS::Lambda::EventInvokeConfig"]) {
      expect(ofType(offTemplate, type)).toEqual([]);
    }
    expect(ofType(offTemplate, "AWS::Lambda::Function").map(([, fn]) => fn.Properties.Handler)).not.toContain(PORTAL_COST_COLLECTOR_HANDLER);
    expect(ofType(offTemplate, "AWS::IAM::Role").map(([, role]) => role.Properties.RoleName)).not.toContain("AgenticAI-AgentFactoryPortalCost-nonprod");
    const text = JSON.stringify(offTemplate.toJSON());
    for (const trace of [
      "PortalReadCostSnapshot",
      "WriteCostSnapshot",
      "PORTAL_COST_TABLE",
      "PORTAL_COST_REFRESH_HOURS",
      "PORTAL_BILLING_READER",
      "cost-collector",
      "cost_handler",
      "PortalCostReader",
      "PortalBillingTagReader",
      "AgentFactoryPortalCost",
      "COST#",
      "dynamodb:",
      "events.amazonaws.com",
      "SEC-060",
    ]) {
      expect(text).not.toContain(trace);
    }
    expect(Object.keys(offTemplate.findOutputs("*")).filter((name) => name.includes("Cost"))).toEqual([]);
    expect(cellsOf(offTemplate).map((configured) => configured.cost)).toEqual([undefined, undefined, undefined]);
    expect(nagErrors(off)).toEqual([]);
  });

  it("adds, when it is switched on, exactly the collector's nine resources and changes three that were there", () => {
    const before = resourcesIn(offTemplate);
    const after = resourcesIn(onTemplate);
    const added = Object.keys(after).filter((id) => !(id in before));
    expect(added.map((id) => after[id].Type).sort()).toEqual([
      "AWS::CloudWatch::Alarm",
      "AWS::DynamoDB::Table",
      "AWS::Events::Rule",
      "AWS::IAM::ManagedPolicy",
      "AWS::IAM::Role",
      "AWS::Lambda::EventInvokeConfig",
      "AWS::Lambda::Function",
      "AWS::Lambda::Permission",
      "AWS::Logs::LogGroup",
    ]);
    for (const id of added) expect(id.startsWith("Cost")).toBe(true);
    expect(Object.keys(before).filter((id) => !(id in after))).toEqual([]);
    // What changes among the resources that were there: the read role's policy (one statement),
    // the read function (two variables), and the resource that publishes config.json.
    const changed = Object.keys(before).filter((id) => JSON.stringify(before[id]) !== JSON.stringify(after[id]));
    const kinds = changed.map((id) => after[id].Type).sort();
    expect(kinds).toEqual(["AWS::IAM::ManagedPolicy", "AWS::Lambda::Function", "Custom::CDKBucketDeployment"]);
    const [changedFunction] = changed.filter((id) => after[id].Type === "AWS::Lambda::Function");
    expect(after[changedFunction].Properties.Handler).toBe("handler.handler");
    const [changedPolicy] = changed.filter((id) => after[id].Type === "AWS::IAM::ManagedPolicy");
    expect(after[changedPolicy].Properties.PolicyDocument).toEqual(policyWith(onTemplate, "PortalReadCostSnapshot")[1].Properties.PolicyDocument);
    // Three more outputs, and none taken away.
    const names = (template: Template): string[] => Object.keys(template.findOutputs("*")).sort();
    expect(names(onTemplate).filter((name) => !names(offTemplate).includes(name))).toEqual([
      "PortalCostCollectorFunctionName",
      "PortalCostCollectorRoleArn",
      "PortalCostTableName",
    ]);
    expect(names(offTemplate).filter((name) => !names(onTemplate).includes(name))).toEqual([]);
  });

  it("stops synthesis for a cell that names a cost reader while the feature is off, instead of ignoring it", () => {
    expect(() => portal(CELLS)).toThrow(`AgentFactoryPortalStack: ${PORTAL_COST_REQUIRED}.`);
    expect(PORTAL_COST_REQUIRED).toContain("agenticai/portalCost=true");
    expect(() => portalStage([{ ...CELL_CONTEXT, cost: true }])).toThrow(PORTAL_COST_REQUIRED);
    expect(() => portalStage([{ ...CELL_CONTEXT, cost: true }], { "agenticai/portalCost": "false" })).toThrow(PORTAL_COST_REQUIRED);
    // Twins: the same cells with the feature on, and cells without the flag with it off.
    expect(() => portal(CELLS, { cost: {} })).not.toThrow();
    expect(() => portalStage([{ ...CELL_CONTEXT, cost: true }], COST_ON)).not.toThrow();
    expect(() => portalStage([{ ...CELL_CONTEXT, cost: false }])).not.toThrow();
    expect(() => portalStage([CELL_CONTEXT])).not.toThrow();
  });
});

describe("Phase 33 — the portal stage takes the cost feature from context", () => {
  const costCells = [{ ...CELL_CONTEXT, cost: true }];

  it("is off unless the deployment says true, and a value that only looks like true stops synthesis", () => {
    const base = portalFromContext([CELL_CONTEXT]).toJSON();
    for (const off of ["false", false]) expect(portalFromContext([CELL_CONTEXT], { "agenticai/portalCost": off }).toJSON()).toEqual(base);
    const on = portalFromContext(costCells, COST_ON);
    expect(ofType(on, "AWS::Events::Rule")).toHaveLength(1);
    // A value from cdk.json is a boolean, one from the command line is text: both are taken.
    expect(portalFromContext(costCells, { "agenticai/portalCost": true }).toJSON()).toEqual(on.toJSON());
    for (const value of ["yes", "1", "TRUE", "True", "on", "", " true", 1, 0, null, ["true"], { enabled: true }]) {
      expect(() => portalStage([CELL_CONTEXT], { "agenticai/portalCost": value })).toThrow("Context agenticai/portalCost must be true or false.");
    }
  });

  it("takes the interval as whole hours from 6 to 24, and refuses anything else", () => {
    const scheduleOf = (hours: unknown): unknown => {
      const [[, rule]] = ofType(portalFromContext(costCells, { ...COST_ON, "agenticai/portalCostRefreshHours": hours }), "AWS::Events::Rule");
      return rule.Properties.ScheduleExpression;
    };
    expect(scheduleOf("6")).toBe("rate(6 hours)");
    expect(scheduleOf(8)).toBe("rate(8 hours)");
    expect(scheduleOf("24")).toBe("rate(1 day)");
    const [[, byDefault]] = ofType(portalFromContext(costCells, COST_ON), "AWS::Events::Rule");
    expect(byDefault.Properties.ScheduleExpression).toBe("rate(12 hours)");
    for (const hours of ["5", "25", "0", "12.5", "twelve", "", "-6", "1e1", " 12", "012x", 5, 25, 12.5, true, null, [12]]) {
      expect(() => portalStage(costCells, { ...COST_ON, "agenticai/portalCostRefreshHours": hours })).toThrow(
        "Context agenticai/portalCostRefreshHours must be a whole number of hours from 6 to 24.",
      );
    }
  });

  it("takes the management reader as an account and an external id, both or neither", () => {
    const account = "agenticai/portalBillingAccountId";
    const externalId = "agenticai/portalBillingExternalId";
    const both = portalFromContext(costCells, { ...COST_ON, [account]: MANAGEMENT, [externalId]: BILLING_EXTERNAL_ID });
    const environment = environmentOf(both, PORTAL_COST_COLLECTOR_HANDLER);
    expect(text(environment.PORTAL_BILLING_READER_ROLE_ARN)).toBe(BILLING_READER);
    expect(environment.PORTAL_BILLING_READER_EXTERNAL_ID).toBe(BILLING_EXTERNAL_ID);
    const neither = environmentOf(portalFromContext(costCells, COST_ON), PORTAL_COST_COLLECTOR_HANDLER);
    expect("PORTAL_BILLING_READER_ROLE_ARN" in neither).toBe(false);
    // One without the other names half a role.
    expect(() => portalStage(costCells, { ...COST_ON, [account]: MANAGEMENT })).toThrow(/portalBillingExternalId must be the external id/);
    expect(() => portalStage(costCells, { ...COST_ON, [externalId]: BILLING_EXTERNAL_ID })).toThrow(/portalBillingAccountId must be the 12-digit id/);
    for (const value of ["12345", "management", "", 999999999999, null]) {
      expect(() => portalStage(costCells, { ...COST_ON, [account]: value, [externalId]: BILLING_EXTERNAL_ID })).toThrow(
        /portalBillingAccountId must be the 12-digit id/,
      );
    }
    for (const value of ["short", "", "has spaces 0123456789abc", "a".repeat(129), 1234567890123456, null]) {
      expect(() => portalStage(costCells, { ...COST_ON, [account]: MANAGEMENT, [externalId]: value })).toThrow(
        /portalBillingExternalId must be the external id/,
      );
    }
  });

  it("refuses a cost setting that is given while the feature is off: a value that is given is a value that is used", () => {
    for (const [key, value] of [
      ["agenticai/portalCostRefreshHours", "12"],
      ["agenticai/portalBillingAccountId", MANAGEMENT],
      ["agenticai/portalBillingExternalId", BILLING_EXTERNAL_ID],
    ]) {
      const refused = `Context '${key}' belongs to the cost feature and needs 'agenticai/portalCost=true'.`;
      expect(() => portalStage([CELL_CONTEXT], { [key]: value })).toThrow(refused);
      expect(() => portalStage([CELL_CONTEXT], { [key]: value, "agenticai/portalCost": "false" })).toThrow(refused);
    }
    // Twin: the three together with the feature on.
    expect(() =>
      portalStage(costCells, {
        ...COST_ON,
        "agenticai/portalCostRefreshHours": "12",
        "agenticai/portalBillingAccountId": MANAGEMENT,
        "agenticai/portalBillingExternalId": BILLING_EXTERNAL_ID,
      }),
    ).not.toThrow();
  });

  it("reads the cell's flag as true or false and nothing else, and names the cell at fault", () => {
    const flagOf = (entry: Record<string, unknown>): unknown => cellsOf(portalFromContext([{ ...CELL_CONTEXT, ...entry }], COST_ON))[0].cost;
    expect(flagOf({ cost: true })).toBe(true);
    expect(flagOf({ cost: "true" })).toBe(true);
    for (const entry of [{}, { cost: false }, { cost: "false" }, { cost: null }]) expect(flagOf(entry)).toBeUndefined();
    for (const value of ["yes", "1", "TRUE", "", 1, 0, [], {}, "granted"]) {
      expect(() => portalStage([{ ...CELL_CONTEXT, cost: value }], COST_ON)).toThrow("agenticai/portalCells[0].cost must be true or false.");
    }
    expect(() => portalStage([CELL_CONTEXT, { ...CELL_CONTEXT, agentId: "claims-agent", cost: "yes" }], COST_ON)).toThrow(
      "agenticai/portalCells[1].cost must be true or false.",
    );
    // The text of PORTAL_CELLS holds the JSON boolean, never the word in quotes.
    const raw = text(environmentOf(portalFromContext([{ ...CELL_CONTEXT, cost: "true" }], COST_ON), "handler.handler").PORTAL_CELLS);
    expect(raw).toContain('"cost":true');
    expect(raw).not.toContain('"true"');
  });

  it("refuses an API bundle built before the collector existed, only when the collector is deployed", () => {
    const stale = path.join(assets, "api-without-collector");
    fs.mkdirSync(stale);
    for (const name of ["handler.py", "authorizer_handler.py"]) fs.writeFileSync(path.join(stale, name), ENTRY_POINT);
    const withBundle = { "agenticai/portalApiCodePath": stale };
    expect(() => portalStage(costCells, { ...COST_ON, ...withBundle })).toThrow(
      /has no cost_handler\.py, which this stack deploys.*Build it again/,
    );
    // Twins: the same bundle without the feature, and with the entry point.
    expect(() => portalStage([CELL_CONTEXT], withBundle)).not.toThrow();
    fs.writeFileSync(path.join(stale, PORTAL_COST_COLLECTOR_FILE), ENTRY_POINT);
    expect(() => portalStage(costCells, { ...COST_ON, ...withBundle })).not.toThrow();
  });

  it("ignores the keys of the two cost reader stages, as they ignore the portal's", () => {
    // The portal stage does not read a cell's own stage values.
    const withKeys = portalFromContext([CELL_CONTEXT], { "agenticai/portalCellAccountId": CELL, "agenticai/portalExternalId": EXTERNAL_ID });
    expect(withKeys.toJSON()).toEqual(portalFromContext([CELL_CONTEXT]).toJSON());
    // A cost reader is deployed with or without the portal's switch, cells or interval in the context.
    const reader = Template.fromStack(costReaderStage()).toJSON();
    expect(
      Template.fromStack(
        costReaderStage({ "agenticai/portalCost": "true", "agenticai/portalCostRefreshHours": "6", "agenticai/portalCells": JSON.stringify(costCells) }),
      ).toJSON(),
    ).toEqual(reader);
  });
});

describe("Phase 33 — the two stages another account deploys", () => {
  it("are two of the portal's stages, and the entry point names them", () => {
    expect([...AGENT_FACTORY_PORTAL_STAGES]).toEqual(
      expect.arrayContaining(["agent-factory-portal-cost-reader", "agent-factory-portal-billing-reader"]),
    );
    const entry = fs.readFileSync(path.join(BLUEPRINT, "bin", "agentic-ai-platform.ts"), "utf8");
    for (const name of ["agent-factory-portal-cost-reader", "agent-factory-portal-billing-reader"]) {
      expect(entry).toContain(`case "${name}":`);
      // In both messages that list the stages.
      expect(entry.split(name).length - 1).toBe(3);
    }
  });

  it("builds the cost reader from the four values of a cell stage, in the cell's account", () => {
    const stack = costReaderStage();
    expect(stack.stackName).toBe("AgenticAI-AgentFactoryPortal-CostReader-nonprod");
    expect(stack.account).toBe(CELL);
    expect(stack.region).toBe(REGION);
    const template = Template.fromStack(stack);
    expect(typesOf(template)).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    const [[, role]] = ofType(template, "AWS::IAM::Role");
    expect(role.Properties.RoleName).toBe("AgenticAI-PortalCostReader-nonprod");
    expect(trust(role)).toEqual(trustOf(COLLECTOR_ROLE, EXTERNAL_ID));
    // The stage tags what it creates like the other portal stages.
    expect(role.Properties.Tags).toEqual(expect.arrayContaining([{ Key: "application-id", Value: "agent-factory-portal" }]));
    expect(grantOf(policyWith(template, "PortalReadCostAndUsage")[1])).toEqual(
      grantOf(policyWith(Template.fromStack(costReader()), "PortalReadCostAndUsage")[1]),
    );
    expect(nagErrors(stack)).toEqual([]);
    // Each of the four values is asked for.
    for (const key of Object.keys(READER_CONTEXT)) {
      expect(() => costReaderStage({ [key]: undefined })).toThrow(new RegExp(`requires context '${key}'`));
    }
    expect(() => costReaderStage({ "agenticai/portalEnvironment": "staging" })).toThrow(/portalEnvironment/);
    expect(() => costReaderStage({ "agenticai/portalExternalId": "short" })).toThrow(/externalId must be 16 to 128 characters/);
    // For prod, the prod names: the stack, the role, and the collector it trusts.
    const prod = stage(
      "agent-factory-portal-cost-reader",
      { ...READER_CONTEXT, "agenticai/portalEnvironment": "prod" },
      "AgenticAI-AgentFactoryPortal-CostReader-prod",
    );
    expect(prod.stackName).toBe(portalCostReaderStackName("prod"));
    const [[, prodRole]] = ofType(Template.fromStack(prod), "AWS::IAM::Role");
    expect(prodRole.Properties.RoleName).toBe("AgenticAI-PortalCostReader-prod");
    expect(trust(prodRole)).toEqual(trustOf(COLLECTOR_ROLE.replace("-nonprod", "-prod"), EXTERNAL_ID));
  });

  it("builds the billing tag reader in the management account, with an external id of its own", () => {
    const stack = billingReaderStage();
    expect(stack.stackName).toBe("AgenticAI-AgentFactoryPortal-BillingReader-nonprod");
    expect(stack.account).toBe(MANAGEMENT);
    const template = Template.fromStack(stack);
    const [[, role]] = ofType(template, "AWS::IAM::Role");
    expect(role.Properties.RoleName).toBe("AgenticAI-PortalBillingTagReader-nonprod");
    expect(trust(role)).toEqual(trustOf(COLLECTOR_ROLE, BILLING_EXTERNAL_ID));
    expect(actionsOf(statementsOf(template))).toEqual(["ce:ListCostAllocationTags"]);
    expect(nagErrors(stack)).toEqual([]);
    for (const key of Object.keys(BILLING_CONTEXT)) {
      expect(() => billingReaderStage({ [key]: undefined })).toThrow(new RegExp(`requires context '${key}'`));
    }
    // It does not take a cell account for the management account, or the cell's external id for
    // its own: with a cell's values beside its own in the context, it is built from its own.
    expect(() =>
      stage(
        "agent-factory-portal-billing-reader",
        { ...READER_CONTEXT },
        portalBillingReaderStackName("nonprod"),
      ),
    ).toThrow(/requires context 'agenticai\/portalBillingAccountId'/);
    expect(() =>
      stage(
        "agent-factory-portal-billing-reader",
        { ...READER_CONTEXT, "agenticai/portalBillingAccountId": MANAGEMENT },
        portalBillingReaderStackName("nonprod"),
      ),
    ).toThrow(/requires context 'agenticai\/portalBillingExternalId'/);
    const besideACell = billingReaderStage({ "agenticai/portalCellAccountId": CELL, "agenticai/portalExternalId": EXTERNAL_ID });
    expect(besideACell.account).toBe(MANAGEMENT);
    expect(trust(ofType(Template.fromStack(besideACell), "AWS::IAM::Role")[0][1])).toEqual(trustOf(COLLECTOR_ROLE, BILLING_EXTERNAL_ID));
    // And the cost reader, with the management account's values beside its own, is built from the cell's.
    const besideTheReader = costReaderStage({ "agenticai/portalBillingAccountId": MANAGEMENT, "agenticai/portalBillingExternalId": BILLING_EXTERNAL_ID });
    expect(besideTheReader.account).toBe(CELL);
    expect(trust(ofType(Template.fromStack(besideTheReader), "AWS::IAM::Role")[0][1])).toEqual(trustOf(COLLECTOR_ROLE, EXTERNAL_ID));
    const outputs = template.findOutputs("*") as Record<string, { Description?: string }>;
    expect(Object.keys(outputs)).toEqual(["PortalBillingTagReaderRoleArn"]);
    expect(outputs.PortalBillingTagReaderRoleArn.Description).toContain("agenticai/portalBillingAccountId");
    expect(outputs.PortalBillingTagReaderRoleArn.Description).toContain("agenticai/portalBillingExternalId");
  });
});

describe("Phase 33 — the scoped CloudFormation execution policies hold what the cost feature creates", () => {
  const renderer = path.join(BLUEPRINT, "pipelines", "bootstrap", "render-cfn-execution-policy.py");
  type Rendered = { Statement: Array<{ Sid: string; Action: string | string[]; Resource: string | string[]; Condition?: unknown }> };
  const render = (document: string, account: string): Rendered => {
    const result = spawnSync("python3", [renderer, document, "--account-id", account, "--region", REGION], { encoding: "utf8" });
    if (result.status !== 0) throw new Error(`render ${document}: ${result.stderr}`);
    return JSON.parse(result.stdout) as Rendered;
  };
  const portalDocument = render("portal", PLATFORM);
  const extension = render("portal-extension", PLATFORM);
  const cellDocument = render("portal-cell", CELL);
  const billingDocument = render("portal-billing", MANAGEMENT);
  const of = (document: Rendered, sid: string): { actions: string[]; resources: string[]; condition: unknown } => {
    const found = document.Statement.find((statement) => statement.Sid === sid)!;
    return { actions: [found.Action].flat(), resources: [found.Resource].flat(), condition: found.Condition ?? null };
  };
  /** IAM's resource matching for these patterns: `*` is any run of characters, nothing else is special. */
  const covers = (patterns: string[], arn: string): boolean =>
    patterns.some((pattern) =>
      new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn),
    );
  const on = Template.fromStack(portal(CELLS, { cost: { billingReader: { accountId: MANAGEMENT, externalId: BILLING_EXTERNAL_ID } } }));
  const added = Object.entries(resourcesIn(on)).filter(([id]) => id.startsWith("Cost"));
  /** The name AWS CloudFormation gives a resource without one: the stack, the logical id, a suffix. */
  const generated = (logicalId: string): string => `${portalStackName("nonprod")}-${logicalId}-1A2B3C4D5E6F7`;
  /** For names of at most 64 characters, it cuts the stack's name to its first 25 characters and the logical id to 24. */
  const generatedShort = (logicalId: string): string => `${portalStackName("nonprod").slice(0, 25)}-${logicalId.slice(0, 24)}-1A2B3C4D5E6F7`;

  it("leaves the first document of the Platform account as it was, to the character", () => {
    // It has 36 characters left, which is why the schedule is in the second.
    expect(JSON.stringify(portalDocument).length).toBe(6108);
    expect(JSON.stringify(portalDocument)).not.toMatch(/events:|Cost|ce:|budgets:/);
  });

  it("holds the schedule in the second document: the rule by its name, with the handlers' own actions", () => {
    const schedule = of(extension, "PortalSchedule");
    const targets = of(extension, "PortalScheduleTargets");
    const pattern = `arn:aws:events:${REGION}:${PLATFORM}:rule/AgenticAI-AgentFactoryPor*`;
    expect(schedule.resources).toEqual([pattern]);
    expect(targets.resources).toEqual([pattern]);
    const [[, rule]] = ofType(on, "AWS::Events::Rule");
    for (const environment of ["nonprod", "prod"] as const) {
      expect(covers(schedule.resources, `arn:aws:events:${REGION}:${PLATFORM}:rule/${portalCostScheduleName(environment)}`)).toBe(true);
    }
    expect(covers(schedule.resources, `arn:aws:events:${REGION}:${PLATFORM}:rule/${String(rule.Properties.Name)}`)).toBe(true);
    // What the handlers of AWS::Events::Rule call for this rule (registry schema, read 2026-11-30):
    // create, read, update and delete, without iam:PassRole, which a rule without a role never needs.
    expect(sorted([...schedule.actions, ...targets.actions])).toEqual([
      "events:DeleteRule",
      "events:DescribeRule",
      "events:ListTagsForResource",
      "events:ListTargetsByRule",
      "events:PutRule",
      "events:PutTargets",
      "events:RemoveTargets",
      "events:TagResource",
      "events:UntagResource",
    ]);
    expect(rule.Properties.RoleArn).toBeUndefined();
    expect(JSON.stringify(rule.Properties.Targets)).not.toContain("RoleArn");
    expect([...schedule.actions, ...targets.actions]).not.toContain("iam:PassRole");
    // The document passes a role in one statement only (the roles of the governed decisions,
    // phase 34), and only to AWS Lambda: no role can be handed to a rule through it.
    const passing = extension.Statement.filter((statement) => [statement.Action].flat().includes("iam:PassRole"));
    expect(passing.map((statement) => statement.Condition)).toEqual([{ StringEquals: { "iam:PassedToService": "lambda.amazonaws.com" } }]);
    // The stage tags the rule like every resource of the stack, which is why the tag actions are there.
    const [[, staged]] = ofType(portalFromContext([{ ...CELL_CONTEXT, cost: true }], COST_ON), "AWS::Events::Rule");
    expect(staged.Properties.Tags).toEqual(expect.arrayContaining([{ Key: "application-id", Value: "agent-factory-portal" }]));
    // Twins: another rule, and the portal's rule name in another Region or account.
    for (const arn of [
      `arn:aws:events:${REGION}:${PLATFORM}:rule/agenticai-chargeback-nonprod`,
      `arn:aws:events:us-east-1:${PLATFORM}:rule/AgenticAI-AgentFactoryPortalCost-nonprod`,
      `arn:aws:events:${REGION}:${CELL}:rule/AgenticAI-AgentFactoryPortalCost-nonprod`,
      `arn:aws:events:${REGION}:${PLATFORM}:rule/orders/AgenticAI-AgentFactoryPortalCost-nonprod`,
    ]) {
      expect(covers(schedule.resources, arn)).toBe(false);
    }
  });

  it("lets the schedule be pointed at a function of the portal stack and at nothing else", () => {
    const targets = of(extension, "PortalScheduleTargets");
    const functions = `arn:aws:lambda:${REGION}:${PLATFORM}:function:AgenticAI-AgentFactoryPor*`;
    expect(targets.actions).toEqual(["events:PutTargets"]);
    expect(targets.condition).toEqual({
      "ForAllValues:ArnLike": { "events:TargetArn": functions },
      Null: { "events:TargetArn": "false" },
    });
    // The collector has no name of its own, so its ARN is one of those.
    const [collectorId, , collectorResource] = functionWith(on, PORTAL_COST_COLLECTOR_HANDLER);
    expect(collectorResource.Properties.FunctionName).toBeUndefined();
    expect(covers([functions], `arn:aws:lambda:${REGION}:${PLATFORM}:function:${generatedShort(collectorId)}`)).toBe(true);
    expect(covers([functions], `arn:aws:lambda:${REGION}:${PLATFORM}:function:agenticai-chargeback-nonprod`)).toBe(false);
    expect(covers([functions], `arn:aws:lambda:us-east-1:${PLATFORM}:function:${generatedShort(collectorId)}`)).toBe(false);
  });

  it("needs nothing else for the nine resources the feature adds: the first document holds them by the stack's prefix", () => {
    const byType = (type: string): Array<[string, Resource]> => added.filter(([, resource]) => resource.Type === type);
    expect(added).toHaveLength(9);
    // The role, by its name; passing it to AWS Lambda; its policy, the function, the log group,
    // the table and the alarm by the names AWS CloudFormation gives them.
    const [[, role]] = byType("AWS::IAM::Role");
    const roleArn = `arn:aws:iam::${PLATFORM}:role/${String(role.Properties.RoleName)}`;
    expect(covers(of(portalDocument, "ManagePortalRoles").resources, roleArn)).toBe(true);
    expect(covers(of(portalDocument, "PassPortalRolesToLambda").resources, roleArn)).toBe(true);
    const [[policyId, policy]] = byType("AWS::IAM::ManagedPolicy");
    expect(policy.Properties.ManagedPolicyName).toBeUndefined();
    expect(covers(of(portalDocument, "ManagePortalPolicies").resources, `arn:aws:iam::${PLATFORM}:policy/${generated(policyId)}`)).toBe(true);
    const [[functionId]] = byType("AWS::Lambda::Function");
    const functionArn = `arn:aws:lambda:${REGION}:${PLATFORM}:function:${generatedShort(functionId)}`;
    expect(covers(of(portalDocument, "PortalFunctionsAndLayers").resources, functionArn)).toBe(true);
    // The permission and the invocation settings are parts of the function: `lambda:*` on its ARN.
    expect(of(portalDocument, "PortalFunctionsAndLayers").actions).toEqual(["lambda:*"]);
    expect(covers(of(portalDocument, "PortalFunctionsAndLayers").resources, `${functionArn}:$LATEST`)).toBe(true);
    const [[logsId, logs]] = byType("AWS::Logs::LogGroup");
    expect(logs.Properties.LogGroupName).toBeUndefined();
    expect(covers(of(portalDocument, "PortalLogGroups").resources, `arn:aws:logs:${REGION}:${PLATFORM}:log-group:${generated(logsId)}`)).toBe(true);
    const [[tableId, table]] = byType("AWS::DynamoDB::Table");
    expect(table.Properties.TableName).toBeUndefined();
    expect(covers(of(portalDocument, "PortalAuditTable").resources, `arn:aws:dynamodb:${REGION}:${PLATFORM}:table/${generated(tableId)}`)).toBe(true);
    // The role manages the table and never its data.
    expect(of(portalDocument, "PortalAuditTable").actions.filter((action) => /:(PutItem|Query|GetItem|Scan|DeleteItem|UpdateItem)$/.test(action))).toEqual([]);
    for (const needed of ["dynamodb:CreateTable", "dynamodb:DeleteTable", "dynamodb:DescribeTable", "dynamodb:UpdateContinuousBackups", "dynamodb:TagResource"]) {
      expect(of(portalDocument, "PortalAuditTable").actions).toContain(needed);
    }
    const [[alarmId, alarm]] = byType("AWS::CloudWatch::Alarm");
    expect(alarm.Properties.AlarmName).toBeUndefined();
    expect(covers(of(portalDocument, "PortalSweepQueuesAndAlarm").resources, `arn:aws:cloudwatch:${REGION}:${PLATFORM}:alarm:${generated(alarmId)}`)).toBe(true);
    // Every type the feature adds is one of these, so a tenth resource fails here until the documents are looked at.
    expect(sorted([...new Set(added.map(([, resource]) => resource.Type))])).toEqual([
      "AWS::CloudWatch::Alarm",
      "AWS::DynamoDB::Table",
      "AWS::Events::Rule",
      "AWS::IAM::ManagedPolicy",
      "AWS::IAM::Role",
      "AWS::Lambda::EventInvokeConfig",
      "AWS::Lambda::Function",
      "AWS::Lambda::Permission",
      "AWS::Logs::LogGroup",
    ]);
    // Twins: the roles of the two other stacks are not the Platform account's to create.
    for (const name of ["AgenticAI-PortalCostReader-nonprod", "AgenticAI-PortalBillingTagReader-nonprod", "AgenticAI-PortalCost-nonprod"]) {
      expect(covers(of(portalDocument, "ManagePortalRoles").resources, `arn:aws:iam::${PLATFORM}:role/${name}`)).toBe(false);
    }
  });

  it("holds the cost reader stage in the cell document: one more role name, and the policy by the stack's prefix", () => {
    expect(of(cellDocument, "ManagePortalRoles").resources).toEqual([
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalFleetReader-*`,
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-*`,
      `arn:aws:iam::${CELL}:role/AgenticAI-ExternalInventoryReader-*`,
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalCostReader-*`,
    ]);
    const stack = costReaderStage();
    const resources = resourcesIn(Template.fromStack(stack));
    expect(Object.values(resources).map((resource) => resource.Type).sort()).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    for (const [id, resource] of Object.entries(resources)) {
      if (resource.Type === "AWS::IAM::Role") {
        expect(covers(of(cellDocument, "ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/${String(resource.Properties.RoleName)}`)).toBe(true);
      } else {
        expect(resource.Properties.ManagedPolicyName).toBeUndefined();
        expect(covers(of(cellDocument, "ManagePortalPolicies").resources, `arn:aws:iam::${CELL}:policy/${stack.stackName}-${id}-1A2B3C4D5E6F7`)).toBe(true);
      }
    }
    expect(covers(of(cellDocument, "ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/${portalCostReaderRoleName("prod")}`)).toBe(true);
    expect(portalCostReaderStackName("prod").startsWith("AgenticAI-AgentFactoryPor")).toBe(true);
    // The cell's execution role manages IAM for those roles. It holds no billing action and passes no role.
    const actions = cellDocument.Statement.flatMap((statement) => [statement.Action].flat());
    expect(actions.every((action) => action.startsWith("iam:") || action.startsWith("ssm:Get"))).toBe(true);
    expect(actions).not.toContain("iam:PassRole");
    // Twins: the collector's role and the management account's reader are not a cell's to create.
    for (const name of ["AgenticAI-AgentFactoryPortalCost-nonprod", "AgenticAI-PortalBillingTagReader-nonprod", "AgenticAI-PortalCostCollector-nonprod"]) {
      expect(covers(of(cellDocument, "ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/${name}`)).toBe(false);
    }
    expect(covers(of(cellDocument, "ManagePortalRoles").resources, `arn:aws:iam::${OTHER_CELL}:role/AgenticAI-PortalCostReader-nonprod`)).toBe(false);
    expect(JSON.stringify(cellDocument).length).toBeLessThanOrEqual(6144);
  });

  it("gives the management account a document of its own, for the billing tag reader and no other role", () => {
    expect(billingDocument.Statement.map((statement) => statement.Sid)).toEqual([
      "ManagePortalRoles",
      "ManagePortalPolicies",
      "ReadBootstrapVersion",
      "ReadIamMetadata",
    ]);
    expect(of(billingDocument, "ManagePortalRoles").resources).toEqual([`arn:aws:iam::${MANAGEMENT}:role/AgenticAI-PortalBillingTagReader-*`]);
    const stack = billingReaderStage();
    const resources = resourcesIn(Template.fromStack(stack));
    expect(Object.values(resources).map((resource) => resource.Type).sort()).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    for (const [id, resource] of Object.entries(resources)) {
      if (resource.Type === "AWS::IAM::Role") {
        expect(covers(of(billingDocument, "ManagePortalRoles").resources, `arn:aws:iam::${MANAGEMENT}:role/${String(resource.Properties.RoleName)}`)).toBe(true);
      } else {
        expect(resource.Properties.ManagedPolicyName).toBeUndefined();
        expect(covers(of(billingDocument, "ManagePortalPolicies").resources, `arn:aws:iam::${MANAGEMENT}:policy/${stack.stackName}-${id}-1A2B3C4D5E6F7`)).toBe(true);
      }
    }
    // The management account is not handed the cell document's list: no fleet reader, containment
    // role or cost reader can be created there through this document, and no role is passed.
    for (const name of [
      "AgenticAI-PortalFleetReader-nonprod",
      "AgenticAI-PortalContainmentTarget-nonprod",
      "AgenticAI-ExternalInventoryReader-nonprod",
      "AgenticAI-PortalCostReader-nonprod",
      "AgenticAI-AgentFactoryPortalCost-nonprod",
      "OrganizationAccountAccessRole",
    ]) {
      expect(covers(of(billingDocument, "ManagePortalRoles").resources, `arn:aws:iam::${MANAGEMENT}:role/${name}`)).toBe(false);
    }
    const actions = billingDocument.Statement.flatMap((statement) => [statement.Action].flat());
    expect(actions.every((action) => action.startsWith("iam:") || action.startsWith("ssm:Get"))).toBe(true);
    expect(actions).not.toContain("iam:PassRole");
    expect(actions.filter((action) => /^(ce|budgets|organizations):/.test(action))).toEqual([]);
    // And the cell document does not hold the management account's role.
    expect(covers(of(cellDocument, "ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/AgenticAI-PortalBillingTagReader-nonprod`)).toBe(false);
    expect(JSON.stringify(billingDocument).length).toBeLessThanOrEqual(6144);
  });
});

describe("Phase 33 — the stacks, the portal API and the web application mean the same thing by the cost feature", () => {
  const apiFile = (...parts: string[]): string => path.join(PORTAL_API, ...parts);
  const apiSource = (...parts: string[]): string => fs.readFileSync(apiFile(...parts), "utf8");
  /** A test that reads a file of another area runs only where the file is, and where it holds the cost feature. */
  const whereApiHas = (file: string, marker?: string): typeof it =>
    fs.existsSync(file) && (marker === undefined || fs.readFileSync(file, "utf8").includes(marker)) ? it : it.skip;
  const CONFIG = apiFile("portal_api", "config.py");

  /** The operations a module of the portal API calls on an AWS client, by the name the SDK gives them. */
  function operationsCalled(source: string): string[] {
    const found = new Set<string>();
    for (const match of source.matchAll(/\b\w*client\.([a-z][a-z0-9_]*)\(/g)) found.add(match[1]);
    for (const match of source.matchAll(/\bpaginate\(\s*\w*client,\s*"([a-z][a-z0-9_]*)"/g)) found.add(match[1]);
    for (const match of source.matchAll(/\bget_paginator\(\s*"([a-z][a-z0-9_]*)"\s*\)/g)) found.add(match[1]);
    found.delete("get_paginator");
    return [...found].sort();
  }

  /** Runs a few lines of Python against the portal API's own modules (standard library only; no bytecode is written). */
  function withApi(code: string, input: unknown): { status: number | null; stdout: string; stderr: string } {
    return spawnSync(
      "python3",
      ["-c", `import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, sys.argv[1])\ngiven = json.loads(sys.argv[2])\n${code}`, PORTAL_API, JSON.stringify(input)],
      { encoding: "utf8" },
    );
  }

  const on = Template.fromStack(portal(CELLS, { cost: { billingReader: { accountId: MANAGEMENT, externalId: BILLING_EXTERNAL_ID } } }));
  /** The collector's environment as the function reads it: every value as text, the table by a name of the generated form. */
  const collectorEnvironment = (template: Template): Record<string, string> =>
    Object.fromEntries(
      Object.entries(environmentOf(template, PORTAL_COST_COLLECTOR_HANDLER)).map(([name, value]) => [
        name,
        name === "PORTAL_COST_TABLE" ? `${portalStackName("nonprod")}-CostSnapshots2AA149D8-1A2B3C4D5E6F7` : text(value),
      ]),
    );

  whereApiHas(CONFIG, "def load_collector_settings(")("configures the collector with what the collector's own loader accepts, and it finds the accounts", () => {
    const load =
      "from portal_api import config\n" +
      "settings = config.load_collector_settings(given)\n" +
      "print(json.dumps({'env': settings.env, 'region': settings.home_region, 'table': settings.cost_table, 'hours': settings.refresh_hours,\n" +
      "  'accounts': [[a.account_id, a.role_arn, a.external_id, a.alias, [c.key for c in a.cells]] for a in settings.accounts],\n" +
      "  'billing': [settings.billing_reader_role_arn, settings.billing_reader_external_id]}))";
    const environment = collectorEnvironment(on);
    const accepted = withApi(load, environment);
    expect(accepted.stderr).toBe("");
    expect(accepted.status).toBe(0);
    expect(JSON.parse(accepted.stdout)).toEqual({
      env: "nonprod",
      region: REGION,
      table: environment.PORTAL_COST_TABLE,
      hours: 12,
      // One account, with its one role and external id, and both of its cells.
      accounts: [[CELL, costReaderOf(CELL), EXTERNAL_ID, "workstream-one", ["ws1/travel-agent/nonprod", "ws2/claims-agent/nonprod"]]],
      billing: [BILLING_READER, BILLING_EXTERNAL_ID],
    });
    // Without the management reader, and with no account to ask: accepted as well.
    const plain = withApi(load, collectorEnvironment(Template.fromStack(portal([cell(), PLAIN_CELL], { cost: { refreshHours: 24 } }))));
    expect(plain.status).toBe(0);
    expect(JSON.parse(plain.stdout)).toMatchObject({ hours: 24, accounts: [], billing: [null, null] });
    // Twins: the loader refuses the variables it is not given, so a name that drifted would stop the collector.
    for (const name of ["PORTAL_ACTION_ROLE", "PORTAL_ENV", "PORTAL_REGISTRY_REGION", "PORTAL_COST_TABLE", "PORTAL_CELLS"]) {
      const refused = withApi(load, Object.fromEntries(Object.entries(environment).filter(([key]) => key !== name)));
      expect(refused.status).not.toBe(0);
      expect(refused.stderr).toContain(name);
    }
    const halfReader = withApi(load, Object.fromEntries(Object.entries(environment).filter(([key]) => key !== "PORTAL_BILLING_READER_EXTERNAL_ID")));
    expect(halfReader.status).not.toBe(0);
    // And every interval the stack offers is one the collector accepts.
    for (const hours of [PORTAL_COST_REFRESH_HOURS_MIN, PORTAL_COST_REFRESH_HOURS_MAX]) {
      expect(withApi(load, { ...environment, PORTAL_COST_REFRESH_HOURS: String(hours) }).status).toBe(0);
    }
  });

  whereApiHas(CONFIG, 'item.get("costRoleArn")')("writes the cells' cost reader under the names the functions' parser reads", () => {
    const config = apiSource("portal_api", "config.py");
    // The flag for the read function, the role for the collector: the parser is the authority.
    expect(config).toContain('cost=_flag(item.get("cost"), f"{label}.cost")');
    expect(config).toContain('cost_role_arn=_optional(_ROLE_ARN, item.get("costRoleArn"), f"{label}.costRoleArn")');
    expect(config).toMatch(/cost_table=_optional\(_TABLE_NAME, \(env\.get\("PORTAL_COST_TABLE"\) or ""\)\.strip\(\), "PORTAL_COST_TABLE"\)/);
    // The read function's cells, as the stack writes them, parse: the flag is a boolean, and no cell carries a role for cost.
    const parse =
      "from portal_api import config\n" +
      "cells = config._parse_cells(given)\n" +
      "print(json.dumps([[c.agent_id, c.cost, c.cost_role_arn] for c in cells]))";
    const read = withApi(parse, cellsOf(Template.fromStack(portal(CELLS, { cost: {} }))));
    expect(read.stderr).toBe("");
    expect(JSON.parse(read.stdout)).toEqual([
      ["travel-agent", true, null],
      ["claims-agent", true, null],
      ["billing-agent", false, null],
    ]);
    // Twin: a flag written as text is refused by the parser, which is why the stack writes a boolean.
    const asText = withApi(parse, cellsOf(Template.fromStack(portal(CELLS, { cost: {} }))).map((entry) => ({ ...entry, cost: "true" })));
    expect(asText.status).not.toBe(0);
    expect(asText.stderr).toContain("cost must be true or false");
  });

  whereApiHas(apiFile("portal_api", "aws", "cost_store.py"))("grants the read API the one operation its snapshot reads call", () => {
    // What the read function does with the table, by the SDK's names: it queries. An operation
    // added there needs the IAM action first.
    expect(operationsCalled(apiSource("portal_api", "aws", "cost_store.py"))).toEqual(["query"]);
    expect([...PORTAL_API_COST_SNAPSHOT_ACTIONS]).toEqual(["dynamodb:Query"]);
    // The module asks neither AWS Cost Explorer nor AWS Budgets for anything, and assumes no role.
    const source = apiSource("portal_api", "aws", "cost_store.py");
    expect(source).not.toMatch(/get_cost_and_usage|describe_budget|list_cost_allocation_tags|assume_role|\.assumed\(/);
  });

  whereApiHas(apiFile("portal_api", "cost", "snapshot_writer.py"))("grants the collector the one operation its snapshot write calls", () => {
    expect(operationsCalled(apiSource("portal_api", "cost", "snapshot_writer.py"))).toEqual(["put_item"]);
    expect([...PORTAL_COST_COLLECTOR_SNAPSHOT_ACTIONS]).toEqual(["dynamodb:PutItem"]);
  });

  whereApiHas(apiFile("portal_api", "cost", "snapshot.py"))("holds the snapshot's keys under the partition both roles are held to", () => {
    const snapshot = apiSource("portal_api", "cost", "snapshot.py");
    const constant = (name: string): string => {
      const found = new RegExp(`^${name} = "([^"]+)"$`, "m").exec(snapshot);
      expect(found).not.toBeNull();
      return found![1];
    };
    expect(`${constant("LEADING_KEY")}*`).toBe(PORTAL_COST_SNAPSHOT_KEYS[0]);
    expect(PORTAL_COST_SNAPSHOT_KEYS).toHaveLength(1);
    // Every key the collector writes begins with it, so the leading-key condition lets it through.
    for (const name of ["RUN_KEY", "ACCOUNT_KEY_PREFIX"]) expect(constant(name).startsWith(constant("LEADING_KEY"))).toBe(true);
    // Twin: a key of the audit trail is not under it.
    for (const other of ["RECORD#abc", "REVIEWS", "CONTAINMENT#arn", "SWEEP#arn", "COST"]) {
      expect(other.startsWith(constant("LEADING_KEY"))).toBe(false);
    }
  });

  whereApiHas(apiFile("portal_api", "aws", "costexplorer.py"))("holds an action for every billing operation the collector calls, and for no other", () => {
    // What the collector's code calls, by the SDK's names, and the IAM action of each (Service
    // Authorization Reference): two operations of AWS Cost Explorer and one of AWS Budgets.
    const costExplorer = operationsCalled(apiSource("portal_api", "aws", "costexplorer.py"));
    expect(costExplorer).toEqual(["get_cost_and_usage", "list_cost_allocation_tags"]);
    const budgets = fs.existsSync(apiFile("portal_api", "aws", "budgets.py")) ? operationsCalled(apiSource("portal_api", "aws", "budgets.py")) : [];
    expect(budgets).toEqual(["describe_budget"]);
    const actionOf: Record<string, string> = {
      get_cost_and_usage: "ce:GetCostAndUsage",
      describe_budget: "budgets:ViewBudget",
      list_cost_allocation_tags: "ce:ListCostAllocationTags",
    };
    // The first two are asked with an account's cost reader, the third with the management account's reader.
    expect(sorted(["get_cost_and_usage", "describe_budget"].map((operation) => actionOf[operation]))).toEqual(sorted(PORTAL_COST_READER_ACTIONS));
    expect([actionOf.list_cost_allocation_tags]).toEqual([...PORTAL_BILLING_TAG_READER_ACTIONS]);
    expect(sorted([...costExplorer, ...budgets])).toEqual(sorted(Object.keys(actionOf)));
  });

  whereApiHas(apiFile("portal_api", "aws", "session.py"), "SESSION_COST")("is assumed under a session name of its own, which names the collector in an account's CloudTrail", () => {
    expect(apiSource("portal_api", "aws", "session.py")).toMatch(/^SESSION_COST = "portal-cost"$/m);
  });

  whereApiHas(apiFile("cost_handler.py"))("names the entry point the API's build puts in its package", () => {
    expect(apiSource("cost_handler.py")).toMatch(/^handler = /m);
    expect(apiSource("build.sh")).toMatch(/^cp handler\.py .*\bcost_handler\.py\b/m);
    expect(PORTAL_COST_COLLECTOR_HANDLER).toBe(`${PORTAL_COST_COLLECTOR_FILE.replace(/\.py$/, "")}.handler`);
  });

  const WEB_CONFIG = path.join(BLUEPRINT, "apps", "agent-factory-portal", "web", "src", "config", "runtimeConfig.ts");
  whereApiHas(WEB_CONFIG, "features.cost")("writes the cost flag of config.json as the web application reads it: the boolean true, or no key", () => {
    // The web application's own rule: anything but the boolean `true` leaves the Cost page out of the menu.
    expect(fs.readFileSync(WEB_CONFIG, "utf8")).toContain("const cost = features.cost === true;");
    const written = (portal(CELLS, { cost: {} }).webConfig.features as Record<string, unknown>).cost;
    expect(written).toBe(true);
    // Twin: without the feature the key is not written at all, so no value can be read as on.
    expect(Object.keys(portal(UNFLAGGED_CELLS).webConfig.features as Record<string, unknown>)).toEqual(["readOnly", "governedActions"]);
  });

  whereApiHas(apiFile("IAM_ACTIONS.md"), "`ce:GetCostAndUsage`")("matches the billing actions the read API's IAM_ACTIONS.md documents, action for action", () => {
    // A table row begins with the action in backticks. Once the document lists the cost roles,
    // the billing actions it lists are the three of the two reader roles, and no other.
    const documented = [...apiSource("IAM_ACTIONS.md").matchAll(/^\| `((?:ce|budgets):[A-Za-z]+)` \|/gm)].map((match) => match[1]);
    expect(sorted([...new Set(documented)])).toEqual(sorted([...PORTAL_COST_READER_ACTIONS, ...PORTAL_BILLING_TAG_READER_ACTIONS]));
  });
});
