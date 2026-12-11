/**
 * Phase 31 conformance — Agent Factory Portal: what a cell lets the portal
 * read.
 *
 * The fleet reader role of a cell account holds the reads every cell grants,
 * and a cell can add two more sets on the same role, each as a managed policy
 * of its own: the security services of its account ("posture") and the data
 * access of its agents ("data access"). This suite pins:
 *   - the default reader: the reads it had, plus the list of metric names the
 *     pre-promotion check of a policy engine needs, and nothing of either
 *     grant;
 *   - each grant: exactly its reads, statement by statement, with a resource
 *     type where the Service Authorization Reference gives one (one stated
 *     exception) and the Region pinned for the rest; no write; nothing inside
 *     a store;
 *   - both grants are opt-in, per cell, and add no role, principal or trust;
 *   - the actions are those of the operations the read API calls;
 *   - the policy statements the read API learned to read, to say what a
 *     policy engine decides for an agent, are the ones the blueprint's
 *     compiler emits today;
 *   - the portal is told of a grant by a flag on the cell, only the read
 *     function is told, and no role of the Platform account changes;
 *   - a value that only looks like "on" stops synthesis, on both stages;
 *   - the cell's scoped CloudFormation execution policy covers the stage with
 *     both grants, unchanged;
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
  PORTAL_DATA_CLASSIFICATION_TAG_DEFAULT,
  PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
  PORTAL_FLEET_READER_ALARM_ACTIONS,
  PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
  PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS,
  PORTAL_FLEET_READER_DATA_ACCESS_GRANTS,
  PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
  PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
  PORTAL_FLEET_READER_POSTURE_ACTIONS,
  PORTAL_FLEET_READER_POSTURE_GRANTS,
  PORTAL_RUNTIME_ROLE_NAME_PATTERN_DEFAULT,
  PORTAL_TAG_KEY_PATTERN,
  PortalCell,
  PortalFleetReaderRole,
  assertPortalDataClassificationTag,
  assertPortalReadOnlyAction,
  assertPortalRuntimeRoleNamePattern,
  portalCellsEnvironment,
  portalFleetReaderStackName,
  portalStackName,
} from "@agenticai/agent-factory-portal";
import { PLATFORM_TOOL_CATALOGUE, composeAgentCorePolicyDefinitions, type ToolSpec } from "@agenticai/platform-tool-catalogue";
import {
  AgentFactoryPortalStack,
  type AgentFactoryPortalStackProps,
} from "../../apps/platform-account/lib/agent-factory-portal-stack";
import { addAgentFactoryPortalStage } from "../../apps/platform-account/lib/agent-factory-portal-stages";
import {
  AgentFactoryPortalFleetReaderStack,
  type AgentFactoryPortalFleetReaderStackProps,
} from "../../apps/workload-account/lib/agent-factory-portal-fleet-reader-stack";
import { appWritingUnder } from "./fixtures/scratch-app";

const PLATFORM = "222222222222";
const CELL = "444444444444";
const OTHER_CELL = "555555555555";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-fleet-reader-0123456789";
const AGENT_REGISTRY = { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` };
const TENANT_MAP = { "product-teams": ["ws1", "ws2"] };
const PORTAL_API = path.join(__dirname, "..", "..", "apps", "agent-factory-portal", "api");

const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-grants-conformance-"));
// Every App of this suite writes its cloud assembly under `assets`, which is removed when the
// suite ends (see fixtures/scratch-app.ts for why).
const App = appWritingUnder(assets);
type App = CdkApp;
const apiCode = path.join(assets, "api");
const webDist = path.join(assets, "web");
fs.mkdirSync(apiCode);
fs.mkdirSync(webDist);
for (const name of [
  "handler.py",
  "authorizer_handler.py",
  "registrar_handler.py",
  "approver_handler.py",
  "containment_handler.py",
  "sweep_handler.py",
]) {
  fs.writeFileSync(path.join(apiCode, name), "def handler(event, context):\n    return {}\n");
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
type Resource = { Type: string; Properties: Record<string, unknown> };

/** A template value as text. The stacks of this suite name their account and Region; only the partition is a reference. */
function text(value: unknown): string {
  if (typeof value === "string") return value;
  const object = value as Record<string, unknown>;
  if (object && object.Ref === "AWS::Partition") return "aws";
  if (object && Array.isArray(object["Fn::Join"])) {
    const [separator, parts] = object["Fn::Join"] as [string, unknown[]];
    return parts.map(text).join(separator);
  }
  throw new Error(`Not a literal value: ${JSON.stringify(value)}`);
}

const policiesOf = (template: Template): Record<string, Policy> =>
  template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>;
const statementsOf = (template: Template): Statement[] =>
  Object.values(policiesOf(template)).flatMap((policy) => policy.Properties.PolicyDocument.Statement);
const actionsOf = (statements: Statement[]): string[] => statements.flatMap((s) => [s.Action].flat());

/** The one managed policy that holds the statement with this Sid, with its logical id. */
function policyWith(template: Template, sid: string): [string, Policy] {
  const found = Object.entries(policiesOf(template)).filter(([, policy]) =>
    policy.Properties.PolicyDocument.Statement.some((statement) => statement.Sid === sid),
  );
  expect(found).toHaveLength(1);
  return found[0];
}

type Allowed = { actions: string[]; resources: string[]; condition: unknown };

/**
 * A statement as what it allows: its actions, its resources as text, and its condition. Actions
 * and resources are put in order, because the CDK sorts them under some feature flags and a
 * policy means the same either way.
 */
function allows(statement: Statement): Allowed {
  expect(statement.Effect).toBe("Allow");
  return {
    actions: [statement.Action].flat().sort(),
    resources: [statement.Resource].flat().map(text).sort(),
    condition: statement.Condition ?? null,
  };
}

/** A table of expected statements, put in the same order. */
function ordered(table: Record<string, Allowed>): Record<string, Allowed> {
  return Object.fromEntries(
    Object.entries(table).map(([sid, allowed]) => [
      sid,
      { ...allowed, actions: [...allowed.actions].sort(), resources: [...allowed.resources].sort() },
    ]),
  );
}

/** The statements of one policy, by Sid, as what each allows. */
function grantOf(policy: Policy): Record<string, Allowed> {
  return Object.fromEntries(policy.Properties.PolicyDocument.Statement.map((s) => [s.Sid, allows(s)]));
}

function reader(overrides: Partial<AgentFactoryPortalFleetReaderStackProps> = {}): AgentFactoryPortalFleetReaderStack {
  return new AgentFactoryPortalFleetReaderStack(withNag(new App()), "Reader", {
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

/** The fleet reader stack as the stage builds it from context. */
function readerStage(extra: Record<string, unknown> = {}): Stack {
  const app = new App({ context: { ...READER_CONTEXT, ...extra } });
  expect(addAgentFactoryPortalStage(app, "agent-factory-portal-fleet-reader", REGION)).toBe(true);
  return app.node.findChild(portalFleetReaderStackName("nonprod")) as Stack;
}
const readerFromContext = (extra: Record<string, unknown> = {}): Template => Template.fromStack(readerStage(extra));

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

/** The portal stack as the stage builds it from context, with these cells. */
function portalFromContext(cells: unknown[], extra: Record<string, unknown> = {}): Template {
  const app = new App({ context: { ...PORTAL_CONTEXT, "agenticai/portalCells": JSON.stringify(cells), ...extra } });
  expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
  return Template.fromStack(app.node.findChild(portalStackName("nonprod")) as Stack);
}

type LambdaFunction = { Handler: string; Environment?: { Variables: Record<string, unknown> } };
const functionsOf = (template: Template): LambdaFunction[] =>
  Object.values(template.findResources("AWS::Lambda::Function")).map((f) => (f as { Properties: LambdaFunction }).Properties);

/** The environment of the function with this handler. */
function environmentOf(template: Template, handler: string): Record<string, unknown> {
  const found = functionsOf(template).filter((f) => f.Handler === handler);
  expect(found).toHaveLength(1);
  return found[0].Environment!.Variables;
}

/** PORTAL_CELLS of the function with this handler, as the function parses it. */
function cellsOf(template: Template, handler = "handler.handler"): Array<Record<string, unknown>> {
  return JSON.parse(text(environmentOf(template, handler).PORTAL_CELLS)) as Array<Record<string, unknown>>;
}

/** The read API's own source, where this suite pins what the stacks and it must agree on. */
const apiSource = (...parts: string[]): string => fs.readFileSync(path.join(PORTAL_API, ...parts), "utf8");
const apiModule = (name: string): string => path.join(PORTAL_API, "portal_api", "aws", name);
/** A test that reads a module of the read API runs only where the module is. */
const whereApiHas = (name: string): typeof it => (fs.existsSync(apiModule(name)) ? it : it.skip);

/** The operations a module of the read API calls on an AWS client, by the name the SDK gives them. */
function operationsCalled(source: string): string[] {
  const found = new Set<string>();
  for (const match of source.matchAll(/\b\w*client\.([a-z][a-z0-9_]*)\(/g)) found.add(match[1]);
  for (const match of source.matchAll(/\bpaginate\(\s*\w*client,\s*"([a-z][a-z0-9_]*)"/g)) found.add(match[1]);
  for (const match of source.matchAll(/\bget_paginator\(\s*"([a-z][a-z0-9_]*)"\s*\)/g)) found.add(match[1]);
  found.delete("get_paginator");
  return [...found].sort();
}

/**
 * The reads of a module of the read API as `<SDK client>.<operation>`: which client each of its
 * reader functions is handed, and the operations that function calls on it. An operation name can
 * be two operations of two APIs (`list_tags_for_resource` is one of Amazon Bedrock's control plane,
 * one of Agents for Amazon Bedrock and one of Amazon Bedrock AgentCore), and only the client tells
 * them apart. A client is named by a string or by a constant of the module.
 */
function readsByClient(source: string): string[] {
  const constants = new Map(
    [...source.matchAll(/^([A-Z][A-Z_]*) = "([a-z0-9-]+)"/gm)].map((match) => [match[1], match[2]] as [string, string]),
  );
  const serviceOf = (argument: string): string => {
    const literal = /^"([a-z0-9-]+)"$/.exec(argument);
    const service = literal ? literal[1] : constants.get(argument);
    if (!service) throw new Error(`'${argument}' names no SDK client this suite can resolve in the read API's module.`);
    return service;
  };
  const found = new Set<string>();
  const wired = [...source.matchAll(/\b([a-z_]+)\(client(?:_of)?\(("[a-z0-9-]+"|[A-Z][A-Z_]*)\)/g)];
  if (wired.length === 0) throw new Error("The read API's module hands no client to a reader function in a form this suite knows.");
  for (const [, reader, argument] of wired) {
    const start = source.indexOf(`\ndef ${reader}(`);
    if (start < 0) throw new Error(`The read API hands a client to '${reader}', which is not a function of the module.`);
    const next = source.indexOf("\ndef ", start + 1);
    for (const operation of operationsCalled(source.slice(start, next < 0 ? undefined : next))) {
      found.add(`${serviceOf(argument)}.${operation}`);
    }
  }
  return [...found].sort();
}

const sorted = (values: readonly string[]): string[] => [...values].sort();
const MUTATING = /:(Create|Update|Delete|Put|Tag|Untag|Invoke|Archive|Unarchive|Batch|Start(?!Query)|Stop|Enable|Disable|Accept|Associate|Attach|Detach|Set|Pass|Assume)/;

/** The reads every cell grants: seventeen actions, as the cell reader table of the API's IAM_ACTIONS.md lists them. */
const DEFAULT_READS = [
  "bedrock-agentcore:GetAgentRuntime",
  "bedrock-agentcore:GetGateway",
  "bedrock-agentcore:GetGatewayTarget",
  "bedrock-agentcore:GetPolicy",
  "bedrock-agentcore:GetResourcePolicy",
  "bedrock-agentcore:ListAgentRuntimeVersions",
  "bedrock-agentcore:ListAgentRuntimes",
  "bedrock-agentcore:ListGatewayTargets",
  "bedrock-agentcore:ListGateways",
  "bedrock-agentcore:ListPolicies",
  "bedrock-agentcore:ListTagsForResource",
  "cloudwatch:DescribeAlarmHistory",
  "cloudwatch:DescribeAlarms",
  "cloudwatch:GetMetricData",
  "cloudwatch:ListMetrics",
  "logs:GetQueryResults",
  "logs:StartQuery",
];
const DEFAULT_SIDS = ["PortalReadAgentCore", "PortalReadAlarms", "PortalReadCloudWatch", "PortalQuerySpans", "PortalReadQueryResults"];

const THIS_REGION = { StringEquals: { "aws:RequestedRegion": REGION } };
const inCell = (service: string, resource: string): string => `arn:aws:${service}:${REGION}:${CELL}:${resource}`;

/** The posture grant, as it must stand in the template: twelve reads of five services. */
const POSTURE_GRANT = ordered({
  PortalReadGuardDutyDetector: {
    actions: ["guardduty:GetDetector"],
    resources: [inCell("guardduty", "detector/*")],
    condition: null,
  },
  PortalReadGuardDuty: {
    actions: ["guardduty:ListDetectors", "guardduty:ListFindings", "guardduty:GetFindings", "guardduty:GetFindingsStatistics"],
    resources: ["*"],
    condition: THIS_REGION,
  },
  PortalReadSecurityHub: {
    actions: ["securityhub:GetFindings"],
    resources: [inCell("securityhub", "hub/default")],
    condition: null,
  },
  PortalReadInspector: {
    actions: ["inspector2:ListCoverage", "inspector2:ListFindings"],
    resources: ["*"],
    condition: THIS_REGION,
  },
  PortalReadAccessAnalyzers: {
    actions: ["access-analyzer:ListAnalyzers"],
    resources: ["*"],
    condition: THIS_REGION,
  },
  PortalReadAccessAnalyzer: {
    actions: ["access-analyzer:ListFindings"],
    resources: [inCell("access-analyzer", "analyzer/*")],
    condition: null,
  },
  PortalReadConfig: {
    actions: ["config:DescribeConfigurationRecorderStatus", "config:GetComplianceDetailsByResource"],
    resources: ["*"],
    condition: THIS_REGION,
  },
});

/** The data-access grant, as it must stand in the template: ten reads of four services. */
const DATA_ACCESS_GRANT = ordered({
  PortalReadRuntimeRolePolicies: {
    actions: ["iam:ListRolePolicies", "iam:GetRolePolicy", "iam:ListAttachedRolePolicies"],
    resources: [`arn:aws:iam::${CELL}:role/*`],
    condition: null,
  },
  PortalReadManagedPolicies: {
    actions: ["iam:GetPolicy", "iam:GetPolicyVersion"],
    resources: [`arn:aws:iam::${CELL}:policy/*`, "arn:aws:iam::aws:policy/*"],
    condition: null,
  },
  PortalReadMemory: {
    actions: ["bedrock-agentcore:GetMemory", "bedrock-agentcore:ListTagsForResource"],
    resources: [inCell("bedrock-agentcore", "memory/*")],
    condition: null,
  },
  PortalReadCellGuardrails: {
    actions: ["bedrock:GetGuardrail"],
    resources: [inCell("bedrock", "guardrail/*")],
    condition: null,
  },
  PortalReadStoreTags: {
    actions: ["s3:GetBucketTagging"],
    resources: ["arn:aws:s3:::*"],
    condition: { StringEquals: { "s3:ResourceAccount": CELL } },
  },
  PortalReadKnowledgeBaseTags: {
    actions: ["bedrock:ListTagsForResource"],
    resources: [inCell("bedrock", "knowledge-base/*")],
    condition: null,
  },
});

describe("Phase 31 — the reads every cell grants", () => {
  const stack = reader();
  const template = Template.fromStack(stack);

  it("holds the seventeen reads it is documented with, in one policy of five statements", () => {
    expect(Object.keys(policiesOf(template))).toHaveLength(1);
    const statements = statementsOf(template);
    expect(statements.map((s) => s.Sid)).toEqual(DEFAULT_SIDS);
    expect(sorted(actionsOf(statements))).toEqual(DEFAULT_READS);
    expect(DEFAULT_READS).toHaveLength(17);
    // The constants other suites spread are these same seventeen.
    expect(
      sorted([
        ...PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
        ...PORTAL_FLEET_READER_ALARM_ACTIONS,
        ...PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
        ...PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
        ...PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
      ]),
    ).toEqual(DEFAULT_READS);
    for (const action of DEFAULT_READS) expect(action).not.toMatch(MUTATING);
  });

  it("matches the cell reader tables of the read API's IAM_ACTIONS.md, action for action", () => {
    // The document is the contract the comment in the construct names: section 2 for the reads
    // every cell grants, 2a and 2b for the two a cell can add. A table row begins with the
    // action in backticks; the notes under a table are prose.
    const document = apiSource("IAM_ACTIONS.md");
    const documented = (section: string): string[] | undefined => {
      const start = document.indexOf(`\n## ${section}. `);
      if (start < 0) return undefined;
      const end = document.indexOf("\n## ", start + 1);
      const body = document.slice(start, end < 0 ? undefined : end);
      return [...body.matchAll(/^\| `([a-z0-9-]+:[A-Za-z0-9]+)` \|/gm)].map((match) => match[1]).sort();
    };
    expect(documented("2")).toEqual(DEFAULT_READS);
    // The two grants are documented once the read API has them. From then on, exactly.
    const posture = documented("2a");
    const dataAccess = documented("2b");
    if (document.includes("`guardduty:")) expect(posture).toBeDefined();
    if (document.includes("`s3:GetBucketTagging`")) expect(dataAccess).toBeDefined();
    if (posture) expect(posture).toEqual(sorted(PORTAL_FLEET_READER_POSTURE_ACTIONS));
    if (dataAccess) expect(dataAccess).toEqual(sorted(PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS));
    // Twin: the next section is another role's, and holds none of the reader's actions.
    expect(documented("3")!.length).toBeGreaterThan(0);
    for (const action of documented("3")!) expect(DEFAULT_READS).not.toContain(action);
  });

  it("reads metric names beside metric data, in the Region of the cell only", () => {
    // The pre-promotion check of a policy engine lists which decision metrics the engine
    // published. Amazon CloudWatch gives neither action a resource type.
    const [, policy] = policyWith(template, "PortalReadCloudWatch");
    expect(grantOf(policy).PortalReadCloudWatch).toEqual({
      actions: ["cloudwatch:GetMetricData", "cloudwatch:ListMetrics"],
      resources: ["*"],
      condition: THIS_REGION,
    });
    expect([...PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS]).toEqual(["cloudwatch:GetMetricData", "cloudwatch:ListMetrics"]);
    // It reads metrics and alarms. It writes neither, and reads no dashboard, stream or insight rule.
    const cloudwatch = actionsOf(statementsOf(template)).filter((action) => action.startsWith("cloudwatch:"));
    expect(sorted(cloudwatch)).toEqual([
      "cloudwatch:DescribeAlarmHistory",
      "cloudwatch:DescribeAlarms",
      "cloudwatch:GetMetricData",
      "cloudwatch:ListMetrics",
    ]);
    // Twin: the statements that name a resource type keep naming it.
    const all = grantOf(policy);
    expect(all.PortalReadAlarms.resources).toEqual([inCell("cloudwatch", "alarm:*")]);
    expect(all.PortalReadAgentCore.resources).toEqual([
      inCell("bedrock-agentcore", "gateway/*"),
      inCell("bedrock-agentcore", "policy-engine/*"),
      inCell("bedrock-agentcore", "runtime/*"),
    ]);
    expect(all.PortalQuerySpans.resources).toEqual([inCell("logs", "log-group:aws/spans:*")]);
    expect(all.PortalReadQueryResults).toEqual({ actions: ["logs:GetQueryResults"], resources: ["*"], condition: THIS_REGION });
  });

  whereApiHas("cloudwatch.py")("is asked for metric names by the read API's promotion check", () => {
    // An action nobody calls is an action too many: the check lists the metrics and reads their data.
    const called = operationsCalled(apiSource("portal_api", "aws", "cloudwatch.py"));
    expect(called).toContain("list_metrics");
    expect(called).toContain("get_metric_data");
    for (const operation of called) {
      expect(["describe_alarms", "describe_alarm_history", "get_metric_data", "list_metrics"]).toContain(operation);
    }
  });

  it("holds nothing of either grant, and says nothing about one, unless the cell opts in", () => {
    const actions = actionsOf(statementsOf(template));
    for (const action of [...PORTAL_FLEET_READER_POSTURE_ACTIONS, ...PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS]) {
      // One action name is in both the default policy and the data-access grant, on other resources.
      if (action === "bedrock-agentcore:ListTagsForResource") continue;
      expect(actions).not.toContain(action);
    }
    for (const service of ["guardduty", "securityhub", "inspector2", "access-analyzer", "config", "iam", "s3", "bedrock"]) {
      expect(actions.filter((action) => action.startsWith(`${service}:`))).toEqual([]);
    }
    expect(JSON.stringify(template.toJSON())).not.toContain("memory/");
    expect(Object.keys(template.findOutputs("*"))).toEqual(["PortalFleetReaderRoleArn"]);
    expect(stack.node.findAll().filter((child) => child instanceof PortalFleetReaderRole)).toHaveLength(1);
    // Saying "false" is saying nothing: the same template, resource for resource.
    expect(Template.fromStack(reader({ postureReads: false, dataAccessReads: false })).toJSON()).toEqual(template.toJSON());
  });

  it("passes cdk-nag without a warning", () => {
    expect(nagErrors(stack)).toEqual([]);
    expect(Annotations.fromStack(stack).findWarning("*", Match.anyValue())).toEqual([]);
  });
});

describe("Phase 31 — posture reads (opt-in per cell)", () => {
  const stack = reader({ postureReads: true });
  const template = Template.fromStack(stack);
  const [, policy] = policyWith(template, "PortalReadSecurityHub");

  it("adds one managed policy with exactly twelve reads of five services, statement by statement", () => {
    expect(Object.keys(policiesOf(template))).toHaveLength(2);
    expect(grantOf(policy)).toEqual(POSTURE_GRANT);
    const actions = actionsOf(policy.Properties.PolicyDocument.Statement);
    expect(actions).toHaveLength(12);
    expect(new Set(actions).size).toBe(12);
    expect(sorted(actions)).toEqual(sorted(PORTAL_FLEET_READER_POSTURE_ACTIONS));
    // By service: five, one, two, two, two.
    const count = (service: string): number => actions.filter((action) => action.startsWith(`${service}:`)).length;
    expect([count("guardduty"), count("securityhub"), count("inspector2"), count("access-analyzer"), count("config")]).toEqual([5, 1, 2, 2, 2]);
    // The table the construct builds the statements from says the same.
    expect(Object.keys(PORTAL_FLEET_READER_POSTURE_GRANTS)).toEqual(Object.keys(POSTURE_GRANT));
    for (const [sid, grant] of Object.entries(POSTURE_GRANT)) {
      expect(sorted(PORTAL_FLEET_READER_POSTURE_GRANTS[sid])).toEqual(grant.actions);
    }
  });

  it("names the detector, the hub and the analyzer by resource type, and pins the Region for every read it cannot name one for", () => {
    const grant = grantOf(policy);
    const unscoped = Object.entries(grant).filter(([, allowed]) => allowed.resources.includes("*"));
    // The Service Authorization Reference gives these actions no resource type. The one
    // exception is the status of the AWS Config recorder: it is asked for without naming a
    // recorder, and must not be refused in an account that has none (see the construct).
    expect(unscoped.map(([sid]) => sid)).toEqual(["PortalReadGuardDuty", "PortalReadInspector", "PortalReadAccessAnalyzers", "PortalReadConfig"]);
    expect(grant.PortalReadConfig.actions).toEqual(["config:DescribeConfigurationRecorderStatus", "config:GetComplianceDetailsByResource"]);
    for (const [, allowed] of unscoped) {
      expect(allowed.resources).toEqual(["*"]);
      expect(allowed.condition).toEqual(THIS_REGION);
    }
    // Every other statement names resources of this cell's account and Region, and no other.
    for (const [sid, allowed] of Object.entries(grant)) {
      if (allowed.resources.includes("*")) continue;
      expect(allowed.condition).toBeNull();
      for (const resource of allowed.resources) {
        expect(resource).toMatch(new RegExp(`^arn:aws:[a-z0-9-]+:${REGION}:${CELL}:[a-z-]+/`));
        expect(`${sid} ${resource}`).not.toContain(PLATFORM);
      }
    }
    // The hub of AWS Security Hub CSPM is one resource with a fixed name. The same action on
    // the newer hub (`hubv2`), which authorizes another operation, is not granted.
    expect(grant.PortalReadSecurityHub.resources).toEqual([`arn:aws:securityhub:${REGION}:${CELL}:hub/default`]);
    expect(JSON.stringify(grant)).not.toContain("hubv2");
  });

  it("reads findings and settings and can change neither", () => {
    const actions = actionsOf(policy.Properties.PolicyDocument.Statement);
    for (const action of actions) {
      expect(() => assertPortalReadOnlyAction(action)).not.toThrow();
      expect(action).not.toMatch(MUTATING);
    }
    // What a role with these services' write actions could do, and this one cannot.
    for (const action of [
      "guardduty:ArchiveFindings",
      "guardduty:UnarchiveFindings",
      "guardduty:UpdateDetector",
      "guardduty:CreateSampleFindings",
      "guardduty:UpdateFindingsFeedback",
      "securityhub:BatchUpdateFindings",
      "securityhub:EnableSecurityHub",
      "securityhub:UpdateFindings",
      "inspector2:Enable",
      "inspector2:CreateFilter",
      "access-analyzer:UpdateFindings",
      "access-analyzer:CreateAnalyzer",
      "access-analyzer:StartResourceScan",
      "config:StartConfigurationRecorder",
      "config:PutConfigRule",
      "config:DeleteEvaluationResults",
    ]) {
      expect(actions).not.toContain(action);
      expect(() => assertPortalReadOnlyAction(action)).toThrow(/not a read-only operation/);
    }
    // No wildcard in an action: the twelve are named.
    expect(actions.filter((action) => action.includes("*"))).toEqual([]);
  });

  it("asks IAM for the action that authorizes ListFindingsV2, which is not named after it", () => {
    // Service Authorization Reference, AWS IAM Access Analyzer: the operation ListFindingsV2 is
    // authorized by the action access-analyzer:ListFindings, and IAM has no action ListFindingsV2.
    // A policy that named the operation would validate, deploy, and grant nothing.
    const actions = actionsOf(policy.Properties.PolicyDocument.Statement);
    expect(actions).toContain("access-analyzer:ListFindings");
    expect(actions).not.toContain("access-analyzer:ListFindingsV2");
    expect(grantOf(policy).PortalReadAccessAnalyzer.resources).toEqual([inCell("access-analyzer", "analyzer/*")]);
  });

  whereApiHas("posture.py")("holds an action for every operation the read API's posture reads call, and for no other", () => {
    // What the code calls, by the SDK's names, and the IAM action of each (Service Authorization
    // Reference). Two operation names exist in two of the services, and the module calls both.
    const operations: Record<string, string[]> = {
      list_detectors: ["guardduty:ListDetectors"],
      get_detector: ["guardduty:GetDetector"],
      list_findings: ["guardduty:ListFindings", "inspector2:ListFindings"],
      get_findings: ["guardduty:GetFindings", "securityhub:GetFindings"],
      get_findings_statistics: ["guardduty:GetFindingsStatistics"],
      list_coverage: ["inspector2:ListCoverage"],
      list_analyzers: ["access-analyzer:ListAnalyzers"],
      list_findings_v2: ["access-analyzer:ListFindings"],
      describe_configuration_recorder_status: ["config:DescribeConfigurationRecorderStatus"],
      get_compliance_details_by_resource: ["config:GetComplianceDetailsByResource"],
    };
    const source = apiSource("portal_api", "aws", "posture.py");
    expect(operationsCalled(source)).toEqual(sorted(Object.keys(operations)));
    expect(sorted(Object.values(operations).flat())).toEqual(sorted(PORTAL_FLEET_READER_POSTURE_ACTIONS));
    // The five services whose clients the module asks the cell reader for.
    const services = [...new Set([...source.matchAll(/\bclient_of\("([a-z0-9-]+)"\)/g)].map((match) => match[1]))];
    expect(sorted(services)).toEqual(["accessanalyzer", "config", "guardduty", "inspector2", "securityhub"]);
  });

  whereApiHas("posture.py")("is asked only about the cell account, where IAM cannot hold a read to it", () => {
    // Amazon GuardDuty finding reads and Amazon Inspector reads have no resource type, and no
    // condition key names the account a finding is about. An account that is the delegated
    // administrator of one of them also lists what its member accounts hold, where a role or a
    // repository can carry the same name. So what the statement cannot say, each request says.
    const source = apiSource("portal_api", "aws", "posture.py");
    const inGuardDuty = source.slice(source.indexOf("\ndef guardduty("), source.indexOf("\ndef _account_findings("));
    expect(inGuardDuty).toMatch(/"accountId":\s*\{\s*"Equals":\s*\[account_id\]\s*\}/);
    expect(inGuardDuty).toMatch(/item\.get\("AccountId"\)\s*!=\s*account_id/);
    const inInspector = source.slice(source.indexOf("\ndef inspector_image("), source.indexOf("\ndef inspector("));
    expect(inInspector.length).toBeGreaterThan(0);
    // The findings of an image, and whether it is scanned at all: both in the account of its registry.
    expect(inInspector).toMatch(/"awsAccountId":\s*\[_equals\(image\.account_id\)\]/);
    expect(inInspector).toMatch(/"accountId":\s*\[_equals\(image\.account_id\)\]/);
    // The attack sequences of GuardDuty are listed and fetched with the two operations above: the
    // module names their finding types and calls nothing more for them.
    expect(source).toContain("AttackSequence:IAM/CompromisedCredentials");
    expect(operationsCalled(source).filter((operation) => operation.includes("finding"))).toEqual([
      "get_findings",
      "get_findings_statistics",
      "list_findings",
      "list_findings_v2",
    ]);
  });

  it("says, for each of the five services, what the role can read beyond what the portal asks for", () => {
    // IAM cannot hold any of these reads to one resource, so what a cell owner grants is more
    // than what the portal asks. The table the statements are built from says so entry by entry,
    // for the statements that read findings or results.
    const source = fs.readFileSync(
      path.join(__dirname, "..", "..", "packages", "agent-factory-portal", "src", "portal-fleet-reader-role-construct.ts"),
      "utf8",
    );
    const start = source.indexOf(" * Security posture (opt-in per cell)");
    const comment = source.slice(start, source.indexOf("export const PORTAL_FLEET_READER_POSTURE_GRANTS", start));
    const entryOf = (sid: string): string => {
      const from = comment.indexOf(` *   ${sid} `);
      expect(from).toBeGreaterThan(-1);
      const next = comment.slice(from + 1).search(/\n \* {3}PortalRead/);
      return comment
        .slice(from, next < 0 ? undefined : from + 1 + next)
        .replace(/\n \*\s*/g, " ");
    };
    const exposes: Record<string, RegExp> = {
      PortalReadGuardDuty: /role can read every GuardDuty finding of the account \(and of its member accounts/,
      PortalReadSecurityHub: /role can read every finding it holds, of every integrated product \(and of member accounts/,
      PortalReadInspector: /role can read every Amazon Inspector finding of the account \(and of its member accounts/,
      PortalReadAccessAnalyzer: /role can read the findings of every analyzer of the account in the Region, of every type/,
      PortalReadConfig: /role can read the results of any resource the account records/,
    };
    for (const [sid, sentence] of Object.entries(exposes)) {
      expect(Object.keys(PORTAL_FLEET_READER_POSTURE_GRANTS)).toContain(sid);
      expect(entryOf(sid)).toMatch(sentence);
      // And what the portal asks for, beside it.
      expect(entryOf(sid)).toMatch(/The portal asks|the portal asks/);
    }
    // Twin: the statements that read no finding (the detector's state, the list of analyzers) say none of it.
    for (const sid of ["PortalReadGuardDutyDetector", "PortalReadAccessAnalyzers"]) {
      expect(entryOf(sid)).not.toMatch(/role can read/);
    }
    expect(Object.keys(exposes).length + 2).toBe(Object.keys(PORTAL_FLEET_READER_POSTURE_GRANTS).length);
  });

  it("is a second policy on the same role: no new role, principal or trust, and the first policy as it was", () => {
    const base = Template.fromStack(reader());
    const roles = template.findResources("AWS::IAM::Role");
    expect(Object.keys(roles)).toHaveLength(1);
    expect(roles).toEqual(base.findResources("AWS::IAM::Role"));
    const [roleId] = Object.keys(roles);
    for (const attached of Object.values(policiesOf(template))) {
      expect(attached.Properties.Roles).toEqual([{ Ref: roleId }]);
      // No name of its own: AWS CloudFormation names it after the stack (see the last block).
      expect(attached.Properties.ManagedPolicyName).toBeUndefined();
    }
    const [defaultId, defaultPolicy] = policyWith(template, "PortalReadAgentCore");
    expect(defaultPolicy).toEqual(policiesOf(base)[defaultId]);
    expect(template.toJSON().Resources).toEqual({ ...base.toJSON().Resources, ...Object.fromEntries([policyWith(template, "PortalReadSecurityHub")]) });
    // The stack says what to set on the portal's side.
    expect(Object.keys(template.findOutputs("*")).sort()).toEqual(["PortalFleetReaderPostureReads", "PortalFleetReaderRoleArn"]);
    const output = template.findOutputs("PortalFleetReaderPostureReads").PortalFleetReaderPostureReads as { Value: string; Description: string };
    expect(output.Value).toBe("granted");
    expect(output.Description).toContain('"posture": true');
  });

  it("passes cdk-nag without a warning, with one reason written down for the statements IAM cannot narrow", () => {
    expect(nagErrors(stack)).toEqual([]);
    expect(Annotations.fromStack(stack).findWarning("*", Match.anyValue())).toEqual([]);
    const suppressed = policy.Metadata?.cdk_nag?.rules_to_suppress ?? [];
    expect(suppressed.map((rule) => rule.id)).toEqual(["AwsSolutions-IAM5"]);
    expect(suppressed[0].reason).toMatch(/^SEC-056: /);
    expect(suppressed[0].reason).toContain("aws:RequestedRegion");
    // The reason is on the grant's policy only. The default policy keeps its own.
    const [, defaultPolicy] = policyWith(template, "PortalReadAgentCore");
    expect(JSON.stringify(defaultPolicy.Metadata)).not.toContain("SEC-056");
    expect(JSON.stringify(Template.fromStack(reader()).toJSON())).not.toContain("SEC-056");
  });
});

describe("Phase 31 — data-access reads (opt-in per cell)", () => {
  const stack = reader({ dataAccessReads: true });
  const template = Template.fromStack(stack);
  const [, policy] = policyWith(template, "PortalReadMemory");

  it("adds one managed policy with exactly ten reads of four services, statement by statement", () => {
    expect(Object.keys(policiesOf(template))).toHaveLength(2);
    expect(grantOf(policy)).toEqual(DATA_ACCESS_GRANT);
    const actions = actionsOf(policy.Properties.PolicyDocument.Statement);
    expect(actions).toHaveLength(10);
    expect(new Set(actions).size).toBe(10);
    expect(sorted(actions)).toEqual(sorted(PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS));
    const count = (service: string): number => actions.filter((action) => action.startsWith(`${service}:`)).length;
    expect([count("iam"), count("bedrock-agentcore"), count("bedrock"), count("s3")]).toEqual([5, 2, 2, 1]);
    expect(Object.keys(PORTAL_FLEET_READER_DATA_ACCESS_GRANTS)).toEqual(Object.keys(DATA_ACCESS_GRANT));
    for (const [sid, grant] of Object.entries(DATA_ACCESS_GRANT)) {
      expect(sorted(PORTAL_FLEET_READER_DATA_ACCESS_GRANTS[sid])).toEqual(grant.actions);
    }
  });

  it("names a resource type in every statement: nothing is allowed on every resource", () => {
    const grant = grantOf(policy);
    for (const allowed of Object.values(grant)) expect(allowed.resources).not.toContain("*");
    // Buckets have no account in their ARN, so the statement is held to the cell's own by a condition.
    expect(grant.PortalReadStoreTags.condition).toEqual({ StringEquals: { "s3:ResourceAccount": CELL } });
    // Every other statement names this cell's account, and its Region where the ARN has one.
    for (const [sid, allowed] of Object.entries(grant)) {
      if (sid === "PortalReadStoreTags") continue;
      expect(allowed.condition).toBeNull();
      for (const resource of allowed.resources) {
        // The AWS managed policies a role can attach are the one resource of another owner.
        if (resource === "arn:aws:iam::aws:policy/*") continue;
        expect(resource).toContain(`:${CELL}:`);
        if (!resource.startsWith("arn:aws:iam:")) expect(resource).toContain(`:${REGION}:${CELL}:`);
      }
    }
    // The guardrails read are the cell's own. The Platform's guardrails are read by the portal's role.
    expect(grant.PortalReadCellGuardrails.resources).toEqual([`arn:aws:bedrock:${REGION}:${CELL}:guardrail/*`]);
  });

  it("reads policies, settings and tags, and nothing that is inside a store", () => {
    const actions = actionsOf(policy.Properties.PolicyDocument.Statement);
    for (const action of actions) {
      expect(() => assertPortalReadOnlyAction(action)).not.toThrow();
      expect(action).not.toMatch(MUTATING);
    }
    expect(actions.filter((action) => action.includes("*"))).toEqual([]);
    // No object, document, memory event, record or secret, and no key.
    for (const action of [
      "s3:GetObject",
      "s3:ListBucket",
      "s3:GetBucketPolicy",
      "bedrock:Retrieve",
      "bedrock:RetrieveAndGenerate",
      "bedrock:GetKnowledgeBase",
      "bedrock:ApplyGuardrail",
      "bedrock-agentcore:ListEvents",
      "bedrock-agentcore:GetEvent",
      "bedrock-agentcore:ListMemoryRecords",
      "bedrock-agentcore:RetrieveMemoryRecords",
      "bedrock-agentcore:GetMemoryRecord",
      "iam:GetRole",
      "iam:ListRoles",
      "iam:SimulatePrincipalPolicy",
      "iam:PassRole",
    ]) {
      expect(actions).not.toContain(action);
    }
    for (const service of ["secretsmanager", "kms", "dynamodb", "ssm", "sts"]) {
      expect(actions.filter((action) => action.startsWith(`${service}:`))).toEqual([]);
    }
  });

  whereApiHas("datastores.py")("holds an action for every operation the read API's data-access reads call, and for no other", () => {
    const operations: Record<string, string[]> = {
      list_role_policies: ["iam:ListRolePolicies"],
      list_attached_role_policies: ["iam:ListAttachedRolePolicies"],
      get_role_policy: ["iam:GetRolePolicy"],
      get_policy: ["iam:GetPolicy"],
      get_policy_version: ["iam:GetPolicyVersion"],
      get_bucket_tagging: ["s3:GetBucketTagging"],
      // Tags of a knowledge base, and tags of a Memory: one operation name in two services.
      list_tags_for_resource: ["bedrock:ListTagsForResource", "bedrock-agentcore:ListTagsForResource"],
      get_memory: ["bedrock-agentcore:GetMemory"],
      get_guardrail: ["bedrock:GetGuardrail"],
    };
    const source = apiSource("portal_api", "aws", "datastores.py");
    expect(operationsCalled(source)).toEqual(sorted(Object.keys(operations)));
    expect(sorted(Object.values(operations).flat())).toEqual(sorted(PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS));
    // The bucket read names the owner it expects, which is what the condition of the statement holds it to.
    expect(source).toContain("ExpectedBucketOwner=account_id");
  });

  whereApiHas("datastores.py")("is asked through the API that serves each resource, so that a granted action is one that can answer", () => {
    // An operation name does not say which API is called, and the action is granted on one kind
    // of resource. Service Authorization Reference, Amazon Bedrock: `bedrock:ListTagsForResource`
    // authorizes the ListTagsForResource operation of five SDK clients. The tags of a knowledge
    // base are served by the one of Agents for Amazon Bedrock (`bedrock-agent`); the operation of
    // the control plane (`bedrock`) does not take a knowledge base's ARN. A read through the wrong
    // client holds the right action and still reads nothing.
    const reads: Record<string, string> = {
      "iam.list_role_policies": "iam:ListRolePolicies",
      "iam.list_attached_role_policies": "iam:ListAttachedRolePolicies",
      "iam.get_role_policy": "iam:GetRolePolicy",
      "iam.get_policy": "iam:GetPolicy",
      "iam.get_policy_version": "iam:GetPolicyVersion",
      "s3.get_bucket_tagging": "s3:GetBucketTagging",
      "bedrock-agent.list_tags_for_resource": "bedrock:ListTagsForResource",
      "bedrock.get_guardrail": "bedrock:GetGuardrail",
      "bedrock-agentcore-control.get_memory": "bedrock-agentcore:GetMemory",
      "bedrock-agentcore-control.list_tags_for_resource": "bedrock-agentcore:ListTagsForResource",
    };
    const source = apiSource("portal_api", "aws", "datastores.py");
    expect(readsByClient(source)).toEqual(sorted(Object.keys(reads)));
    expect(Object.keys(reads)).toHaveLength(PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS.length);
    expect(sorted(Object.values(reads))).toEqual(sorted(PORTAL_FLEET_READER_DATA_ACCESS_ACTIONS));
    // The statement for knowledge bases grants the one action on knowledge bases, and the
    // guardrail statement no tag read: a guardrail's tags are not read.
    const grant = grantOf(policy);
    expect(grant.PortalReadKnowledgeBaseTags).toEqual({
      actions: ["bedrock:ListTagsForResource"],
      resources: [inCell("bedrock", "knowledge-base/*")],
      condition: null,
    });
    expect(grant.PortalReadCellGuardrails.actions).toEqual(["bedrock:GetGuardrail"]);
    expect(readsByClient(source)).not.toContain("bedrock.list_tags_for_resource");
    // The control plane's parameter is `resourceARN`; the two APIs the module asks for tags take `resourceArn`.
    expect(source).not.toMatch(/list_tags_for_resource\(\s*resourceARN=/);
    expect([...source.matchAll(/list_tags_for_resource\(\s*resourceArn=/g)]).toHaveLength(2);
  });

  it("tells which API a read goes through from the client a reader function is handed", () => {
    // The comparison above reads another area's source. What it would say of a module that asks
    // the control plane for a knowledge base's tags, as the read API once did:
    const module = (client: string): string =>
      [
        'CONTROL = "bedrock"',
        'AGENTS = "bedrock-agent"',
        "",
        "def knowledge_base_tag(client, arn):",
        "    return client.list_tags_for_resource(resourceArn=arn)",
        "",
        "def guardrail(client, arn):",
        "    return client.get_guardrail(guardrailIdentifier=arn)",
        "",
        "def role_policies(client, name):",
        '    return paginate(client, "list_role_policies", "PolicyNames", RoleName=name)',
        "",
        "def observe(client_of):",
        '    role_policies(client_of("iam"), "role")',
        `    knowledge_base_tag(client(${client}), "arn")`,
        '    guardrail(client(CONTROL), "arn")',
        "",
      ].join("\n");
    expect(readsByClient(module("AGENTS"))).toEqual(["bedrock-agent.list_tags_for_resource", "bedrock.get_guardrail", "iam.list_role_policies"]);
    expect(readsByClient(module("CONTROL"))).toEqual(["bedrock.get_guardrail", "bedrock.list_tags_for_resource", "iam.list_role_policies"]);
    expect(readsByClient(module('"bedrock-agent"'))).toEqual(readsByClient(module("AGENTS")));
    // What it cannot read it does not guess at.
    expect(() => readsByClient(module("UNKNOWN"))).toThrow(/names no SDK client/);
    expect(() => readsByClient("def observe():\n    return None\n")).toThrow(/hands no client to a reader function/);
    expect(() => readsByClient('def observe(client_of):\n    missing(client_of("iam"))\n')).toThrow(/is not a function of the module/);
  });

  it("reads the policies of any role by default, and only of the roles a cell names", () => {
    expect(PORTAL_RUNTIME_ROLE_NAME_PATTERN_DEFAULT).toBe("*");
    expect(grantOf(policy).PortalReadRuntimeRolePolicies.resources).toEqual([`arn:aws:iam::${CELL}:role/*`]);
    const narrowed = Template.fromStack(
      reader({
        dataAccessReads: true,
        runtimeRoleNamePatterns: ["agenticai-*-runtime-*", "service-role/AmazonBedrockAgentCore*", "agenticai-*-runtime-*"],
      }),
    );
    const [, narrowedPolicy] = policyWith(narrowed, "PortalReadMemory");
    // Each pattern once; nothing else of the policy moves.
    expect(grantOf(narrowedPolicy).PortalReadRuntimeRolePolicies.resources).toEqual([
      `arn:aws:iam::${CELL}:role/agenticai-*-runtime-*`,
      `arn:aws:iam::${CELL}:role/service-role/AmazonBedrockAgentCore*`,
    ]);
    expect({ ...grantOf(narrowedPolicy), PortalReadRuntimeRolePolicies: null }).toEqual({ ...DATA_ACCESS_GRANT, PortalReadRuntimeRolePolicies: null });
    // The managed policies a role attaches are not roles: that statement does not narrow.
    expect(grantOf(narrowedPolicy).PortalReadManagedPolicies).toEqual(DATA_ACCESS_GRANT.PortalReadManagedPolicies);
  });

  it("refuses a pattern that could not be the end of a role ARN, a list without one, and patterns without the grant", () => {
    const withPatterns = (patterns: string[]): (() => unknown) => () => reader({ dataAccessReads: true, runtimeRoleNamePatterns: patterns });
    for (const pattern of ["", "a b", "/leading-slash", "name:with-colon", "${aws:username}", "a//b", "role/*\n", "é", "a".repeat(129), "*\"", "x,y z"]) {
      expect(withPatterns([pattern])).toThrow(/is not a role-name pattern/);
      expect(() => assertPortalRuntimeRoleNamePattern(pattern)).toThrow(/is not a role-name pattern/);
    }
    // One bad pattern is not excused by a good one beside it.
    expect(withPatterns(["agenticai-*", "a b"])).toThrow(/is not a role-name pattern/);
    // Twins: what a role name, a path and the two IAM wildcards can spell.
    for (const pattern of ["*", "agenticai-*", "a?b", "service-role/*", "Name_+=,.@-", "a/b/c-*", "a".repeat(128)]) {
      expect(withPatterns([pattern])).not.toThrow();
      expect(() => assertPortalRuntimeRoleNamePattern(pattern)).not.toThrow();
    }
    expect(withPatterns([])).toThrow(/holds no pattern/);
    // A pattern narrows the data-access grant. Without the grant it would narrow nothing, silently.
    expect(() => reader({ runtimeRoleNamePatterns: ["agenticai-*"] })).toThrow(/needs dataAccessReads/);
    expect(() => reader({ postureReads: true, runtimeRoleNamePatterns: ["agenticai-*"] })).toThrow(/needs dataAccessReads/);
    expect(() => reader({ dataAccessReads: true, runtimeRoleNamePatterns: ["agenticai-*"] })).not.toThrow();
  });

  it("is a second policy on the same role, with the first policy as it was", () => {
    const base = Template.fromStack(reader());
    const roles = template.findResources("AWS::IAM::Role");
    expect(roles).toEqual(base.findResources("AWS::IAM::Role"));
    const [roleId] = Object.keys(roles);
    for (const attached of Object.values(policiesOf(template))) {
      expect(attached.Properties.Roles).toEqual([{ Ref: roleId }]);
      expect(attached.Properties.ManagedPolicyName).toBeUndefined();
    }
    expect(template.toJSON().Resources).toEqual({ ...base.toJSON().Resources, ...Object.fromEntries([policyWith(template, "PortalReadMemory")]) });
    expect(Object.keys(template.findOutputs("*")).sort()).toEqual(["PortalFleetReaderDataAccessReads", "PortalFleetReaderRoleArn"]);
    const output = template.findOutputs("PortalFleetReaderDataAccessReads").PortalFleetReaderDataAccessReads as { Description: string };
    expect(output.Description).toContain('"dataAccess": true');
  });

  it("passes cdk-nag without a warning, with one reason written down for what cannot be enumerated", () => {
    expect(nagErrors(stack)).toEqual([]);
    expect(Annotations.fromStack(stack).findWarning("*", Match.anyValue())).toEqual([]);
    const suppressed = policy.Metadata?.cdk_nag?.rules_to_suppress ?? [];
    expect(suppressed.map((rule) => rule.id)).toEqual(["AwsSolutions-IAM5"]);
    expect(suppressed[0].reason).toMatch(/^SEC-057: /);
    // The reason says what the default lets the role read, and how a cell narrows it.
    expect(suppressed[0].reason).toContain("agenticai/portalRuntimeRoleNamePatterns");
    expect(JSON.stringify(Template.fromStack(reader()).toJSON())).not.toContain("SEC-057");
  });
});

describe("Phase 31 — the two grants are independent of each other", () => {
  const both = reader({ postureReads: true, dataAccessReads: true });
  const template = Template.fromStack(both);

  it("holds three policies on one role when a cell grants both, each as it is alone", () => {
    expect(Object.keys(policiesOf(template))).toHaveLength(3);
    expect(Object.keys(template.findResources("AWS::IAM::Role"))).toHaveLength(1);
    expect(grantOf(policyWith(template, "PortalReadSecurityHub")[1])).toEqual(POSTURE_GRANT);
    expect(grantOf(policyWith(template, "PortalReadMemory")[1])).toEqual(DATA_ACCESS_GRANT);
    expect(sorted(actionsOf(policyWith(template, "PortalReadAgentCore")[1].Properties.PolicyDocument.Statement))).toEqual(DEFAULT_READS);
    // Only roles and their policies: the stage creates nothing else in a cell account.
    const types = Object.values(template.toJSON().Resources as Record<string, Resource>).map((resource) => resource.Type);
    expect([...new Set(types)].sort()).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    // No Sid is used twice across the three policies.
    const sids = statementsOf(template).map((statement) => statement.Sid);
    expect(new Set(sids).size).toBe(sids.length);
    expect(sids).toHaveLength(DEFAULT_SIDS.length + 7 + 6);
  });

  it("trusts whom it trusted: the portal API role of the Platform account, with the external id", () => {
    for (const stack of [reader(), reader({ postureReads: true }), reader({ dataAccessReads: true }), both]) {
      Template.fromStack(stack).hasResourceProperties("AWS::IAM::Role", {
        RoleName: "AgenticAI-PortalFleetReader-nonprod",
        AssumeRolePolicyDocument: {
          Statement: [
            Match.objectLike({
              Action: "sts:AssumeRole",
              Effect: "Allow",
              Condition: {
                ArnEquals: {
                  "aws:PrincipalArn": { "Fn::Join": ["", Match.arrayWith([`:iam::${PLATFORM}:role/AgenticAI-PortalApi-nonprod`])] },
                },
                StringEquals: { "sts:ExternalId": EXTERNAL_ID },
              },
            }),
          ],
        },
      });
    }
  });

  it("stops every synthesis when a grant's table holds an action that is not a read", () => {
    // The tables are checked whether or not a cell opts in, so a write cannot wait in one unseen.
    const cases: Array<[Readonly<Record<string, readonly string[]>>, string, string]> = [
      [PORTAL_FLEET_READER_POSTURE_GRANTS, "PortalReadGuardDuty", "guardduty:ArchiveFindings"],
      [PORTAL_FLEET_READER_POSTURE_GRANTS, "PortalReadSecurityHub", "securityhub:BatchUpdateFindings"],
      [PORTAL_FLEET_READER_DATA_ACCESS_GRANTS, "PortalReadRuntimeRolePolicies", "iam:PutRolePolicy"],
      [PORTAL_FLEET_READER_DATA_ACCESS_GRANTS, "PortalReadStoreTags", "s3:PutBucketTagging"],
    ];
    for (const [table, sid, action] of cases) {
      const actions = table[sid] as string[];
      actions.push(action);
      try {
        expect(() => reader()).toThrow(`'${action}' is not a read-only operation`);
        expect(() => reader({ postureReads: true, dataAccessReads: true })).toThrow(/is not a read-only operation/);
      } finally {
        actions.pop();
      }
    }
    // Twin: with the tables as they are, every stack of this suite synthesizes.
    expect(() => reader()).not.toThrow();
    expect(() => reader({ postureReads: true, dataAccessReads: true })).not.toThrow();
  });

  it("passes cdk-nag without a warning", () => {
    expect(nagErrors(both)).toEqual([]);
    expect(Annotations.fromStack(both).findWarning("*", Match.anyValue())).toEqual([]);
  });
});

describe("Phase 31 — the fleet reader stage takes the two opt-ins from context", () => {
  it("grants nothing more unless the cell says true, and each grant on its own key", () => {
    const base = readerFromContext();
    expect(Object.keys(policiesOf(base))).toHaveLength(1);
    const posture = readerFromContext({ "agenticai/portalPostureReads": "true" });
    expect(Object.keys(policiesOf(posture))).toHaveLength(2);
    expect(grantOf(policyWith(posture, "PortalReadSecurityHub")[1])).toEqual(POSTURE_GRANT);
    const data = readerFromContext({ "agenticai/portalDataAccessReads": "true" });
    expect(Object.keys(policiesOf(data))).toHaveLength(2);
    expect(grantOf(policyWith(data, "PortalReadMemory")[1])).toEqual(DATA_ACCESS_GRANT);
    const both = readerFromContext({ "agenticai/portalPostureReads": "true", "agenticai/portalDataAccessReads": "true" });
    expect(Object.keys(policiesOf(both))).toHaveLength(3);
    // A value from cdk.json is a boolean, one from the command line is text: both are taken.
    expect(readerFromContext({ "agenticai/portalPostureReads": true }).toJSON()).toEqual(posture.toJSON());
    expect(readerFromContext({ "agenticai/portalDataAccessReads": true }).toJSON()).toEqual(data.toJSON());
    // "false" is the default written out.
    for (const off of ["false", false]) {
      expect(readerFromContext({ "agenticai/portalPostureReads": off, "agenticai/portalDataAccessReads": off }).toJSON()).toEqual(base.toJSON());
    }
  });

  it("stops on a value that only looks like true or false, instead of granting nothing in silence", () => {
    for (const key of ["agenticai/portalPostureReads", "agenticai/portalDataAccessReads"]) {
      for (const value of ["yes", "1", "TRUE", "True", "on", "", " true", 1, 0, null, ["true"], { enabled: true }]) {
        expect(() => readerStage({ [key]: value })).toThrow(`Context ${key} must be true or false.`);
      }
      // Twins: the four spellings that are taken.
      for (const value of ["true", "false", true, false]) expect(() => readerStage({ [key]: value })).not.toThrow();
    }
  });

  it("takes the role-name patterns as a list, and only with the data-access grant", () => {
    const patternsOf = (extra: Record<string, unknown>): string[] =>
      grantOf(policyWith(readerFromContext({ "agenticai/portalDataAccessReads": "true", ...extra }), "PortalReadMemory")[1])
        .PortalReadRuntimeRolePolicies.resources;
    const expected = [`arn:aws:iam::${CELL}:role/agenticai-*-runtime-*`, `arn:aws:iam::${CELL}:role/service-role/*`];
    const key = "agenticai/portalRuntimeRoleNamePatterns";
    expect(patternsOf({ [key]: "agenticai-*-runtime-*,service-role/*" })).toEqual(expected);
    expect(patternsOf({ [key]: " agenticai-*-runtime-* , service-role/* " })).toEqual(expected);
    expect(patternsOf({ [key]: '["agenticai-*-runtime-*","service-role/*"]' })).toEqual(expected);
    expect(patternsOf({ [key]: ["agenticai-*-runtime-*", "service-role/*"] })).toEqual(expected);
    expect(patternsOf({})).toEqual([`arn:aws:iam::${CELL}:role/*`]);
    // Refused: patterns without the grant, with the other grant only, a list that names none, a bad pattern.
    const needsGrant = "'agenticai/portalRuntimeRoleNamePatterns' narrows the data-access reads and needs 'agenticai/portalDataAccessReads=true'";
    expect(() => readerStage({ [key]: "agenticai-*" })).toThrow(needsGrant);
    expect(() => readerStage({ [key]: "agenticai-*", "agenticai/portalPostureReads": "true" })).toThrow(needsGrant);
    expect(() => readerStage({ [key]: "agenticai-*", "agenticai/portalDataAccessReads": "false" })).toThrow(needsGrant);
    expect(() => readerStage({ [key]: "", "agenticai/portalDataAccessReads": "true" })).toThrow(/holds no pattern/);
    expect(() => readerStage({ [key]: "agenticai-*,bad pattern", "agenticai/portalDataAccessReads": "true" })).toThrow(/'bad pattern' is not a role-name pattern/);
  });

  it("ignores the two keys on every other stage, and the portal's keys on this one", () => {
    // The portal stage does not read the cell's opt-ins: a cell grants, the portal is told by its cells.
    const withKeys = portalFromContext([CELL_CONTEXT], { "agenticai/portalPostureReads": "true", "agenticai/portalDataAccessReads": "true" });
    expect(withKeys.toJSON()).toEqual(portalFromContext([CELL_CONTEXT]).toJSON());
    // The reader stage does not read the portal's cells or its tag key.
    const cells = JSON.stringify([{ ...CELL_CONTEXT, posture: true, dataAccess: true }]);
    expect(readerFromContext({ "agenticai/portalCells": cells, "agenticai/portalDataClassificationTag": "classification" }).toJSON()).toEqual(
      readerFromContext().toJSON(),
    );
  });
});

describe("Phase 31 — the portal is told which reads a cell granted", () => {
  const granted = cell({ posture: true, dataAccess: true });
  const plain = cell({ tenantId: "ws2", agentId: "claims-agent", accountId: OTHER_CELL });

  it("writes a grant as true on the cell that has it, and writes nothing for a cell without", () => {
    const [first, second] = portalCellsEnvironment([granted, plain], "nonprod", "aws", { readGrants: true });
    expect(first.posture).toBe(true);
    expect(first.dataAccess).toBe(true);
    expect("posture" in second && second.posture !== undefined).toBe(false);
    expect("dataAccess" in second && second.dataAccess !== undefined).toBe(false);
    // Each on its own.
    const [postureOnly, dataOnly, off] = portalCellsEnvironment(
      [cell({ posture: true }), cell({ dataAccess: true }), cell({ posture: false, dataAccess: false })],
      "nonprod",
      "aws",
      { readGrants: true },
    );
    expect([postureOnly.posture, postureOnly.dataAccess]).toEqual([true, undefined]);
    expect([dataOnly.posture, dataOnly.dataAccess]).toEqual([undefined, true]);
    // Never false: the read function takes an absent flag as "not granted", and nothing else as a boolean.
    expect([off.posture, off.dataAccess]).toEqual([undefined, undefined]);
    expect(JSON.stringify([postureOnly, dataOnly, off])).not.toContain("false");
  });

  it("tells the read function alone: the functions that act are not told, and do not change", () => {
    // Asked the way the action functions ask, the cells say nothing of a grant.
    for (const configured of portalCellsEnvironment([granted, plain], "nonprod", "aws")) {
      expect(JSON.stringify(configured)).not.toContain("posture");
      expect(JSON.stringify(configured)).not.toContain("dataAccess");
    }
    const governed = { governedActions: {}, agentRegistry: AGENT_REGISTRY };
    const withGrants = Template.fromStack(portal([cell({ containment: true, posture: true, dataAccess: true }), plain], governed));
    const without = Template.fromStack(portal([cell({ containment: true }), plain], governed));
    const [readCell, readOther] = cellsOf(withGrants);
    expect([readCell.posture, readCell.dataAccess]).toEqual([true, true]);
    expect([readOther.posture, readOther.dataAccess]).toEqual([undefined, undefined]);
    for (const handler of ["registrar_handler.handler", "approver_handler.handler", "containment_handler.handler", "sweep_handler.handler"]) {
      expect(environmentOf(withGrants, handler)).toEqual(environmentOf(without, handler));
      for (const configured of cellsOf(withGrants, handler)) {
        expect(configured.posture).toBeUndefined();
        expect(configured.dataAccess).toBeUndefined();
      }
    }
    // Twin: without a grant the read function's cells are what they were.
    expect(cellsOf(without)).toEqual(cellsOf(without, "containment_handler.handler"));
  });

  it("changes one variable of one function: no role, policy, route or other resource of the Platform account", () => {
    const withGrants = Template.fromStack(portal([granted, plain])).toJSON() as { Resources: Record<string, Resource> };
    const without = Template.fromStack(portal([cell(), plain])).toJSON() as { Resources: Record<string, Resource> };
    expect(withGrants).not.toEqual(without);
    const differing = Object.keys(withGrants.Resources).filter(
      (id) => JSON.stringify(withGrants.Resources[id]) !== JSON.stringify(without.Resources[id]),
    );
    expect(Object.keys(withGrants.Resources).sort()).toEqual(Object.keys(without.Resources).sort());
    expect(differing).toHaveLength(1);
    const changed = withGrants.Resources[differing[0]];
    expect(changed.Type).toBe("AWS::Lambda::Function");
    expect(changed.Properties.Handler).toBe("handler.handler");
    const variables = (resource: Resource): Record<string, unknown> => ({
      ...(resource.Properties.Environment as { Variables: Record<string, unknown> }).Variables,
      PORTAL_CELLS: null,
    });
    expect(variables(changed)).toEqual(variables(without.Resources[differing[0]]));
    // The read API's role reaches the cell through the reader it already assumes: its policy is the same document.
    const roleDocuments = (template: { Resources: Record<string, Resource> }): unknown[] =>
      Object.values(template.Resources).filter((r) => r.Type === "AWS::IAM::ManagedPolicy" || r.Type === "AWS::IAM::Role");
    expect(roleDocuments(withGrants)).toEqual(roleDocuments(without));
    expect(JSON.stringify(roleDocuments(withGrants))).not.toMatch(/guardduty|securityhub|inspector2|access-analyzer|config:|s3:GetBucketTagging|iam:GetRolePolicy/);
  });

  it("reads the flags from the cells of the stage, as true or false and nothing else", () => {
    const flagsOf = (entry: Record<string, unknown>): unknown[] => {
      const [configured] = cellsOf(portalFromContext([{ ...CELL_CONTEXT, ...entry }]));
      return [configured.posture, configured.dataAccess];
    };
    expect(flagsOf({ posture: true, dataAccess: true })).toEqual([true, true]);
    expect(flagsOf({ posture: "true", dataAccess: "true" })).toEqual([true, true]);
    expect(flagsOf({ posture: true })).toEqual([true, undefined]);
    expect(flagsOf({ dataAccess: true })).toEqual([undefined, true]);
    expect(flagsOf({})).toEqual([undefined, undefined]);
    expect(flagsOf({ posture: false, dataAccess: "false" })).toEqual([undefined, undefined]);
    expect(flagsOf({ posture: null, dataAccess: null })).toEqual([undefined, undefined]);
    for (const field of ["posture", "dataAccess"]) {
      for (const value of ["yes", "1", "TRUE", "", 1, 0, [], {}, "granted"]) {
        expect(() => portalFromContext([{ ...CELL_CONTEXT, [field]: value }])).toThrow(
          `agenticai/portalCells[0].${field} must be true or false.`,
        );
      }
    }
    // The index names the cell at fault.
    expect(() => portalFromContext([CELL_CONTEXT, { ...CELL_CONTEXT, agentId: "claims-agent", dataAccess: "yes" }])).toThrow(
      "agenticai/portalCells[1].dataAccess must be true or false.",
    );
  });

  it("writes the flags under the names, and as the booleans, the read function parses", () => {
    // The read function's parser is the authority (portal_api/config.py, _parse_cells and _flag).
    const config = apiSource("portal_api", "config.py");
    expect(config).toContain('posture=_flag(item.get("posture"), f"{label}.posture")');
    expect(config).toContain('data_access=_flag(item.get("dataAccess"), f"{label}.dataAccess")');
    const flag = config.slice(config.indexOf("def _flag("), config.indexOf("def _parse_cells("));
    expect(flag).toContain("if value is None:");
    expect(flag).toContain("if not isinstance(value, bool):");
    // So the text of PORTAL_CELLS holds the JSON booleans, never the words in quotes.
    const raw = text(environmentOf(portalFromContext([{ ...CELL_CONTEXT, posture: "true", dataAccess: "true" }]), "handler.handler").PORTAL_CELLS);
    expect(raw).toContain('"posture":true');
    expect(raw).toContain('"dataAccess":true');
    expect(raw).not.toContain('"true"');
  });
});

describe("Phase 31 — the tag that carries a data store's classification", () => {
  it("is left to the read function's default unless the deployment names another key", () => {
    const base = portalFromContext([CELL_CONTEXT]);
    expect("PORTAL_DATA_CLASSIFICATION_TAG" in environmentOf(base, "handler.handler")).toBe(false);
    const named = portalFromContext([CELL_CONTEXT], { "agenticai/portalDataClassificationTag": "sec:classification" });
    expect(environmentOf(named, "handler.handler").PORTAL_DATA_CLASSIFICATION_TAG).toBe("sec:classification");
    // The default is the read function's, and it is what the construct documents.
    expect(/^DEFAULT_DATA_CLASSIFICATION_TAG = "([^"]+)"$/m.exec(apiSource("portal_api", "config.py"))![1]).toBe(
      PORTAL_DATA_CLASSIFICATION_TAG_DEFAULT,
    );
    expect(PORTAL_DATA_CLASSIFICATION_TAG_DEFAULT).toBe("data-classification");
    // One variable of the read function, and nothing else of the stack.
    const resources = (template: Template): Record<string, Resource> => template.toJSON().Resources as Record<string, Resource>;
    const differing = Object.keys(resources(named)).filter((id) => JSON.stringify(resources(named)[id]) !== JSON.stringify(resources(base)[id]));
    expect(differing).toHaveLength(1);
    expect(resources(named)[differing[0]].Properties.Handler).toBe("handler.handler");
  });

  it("is handed to the read function only", () => {
    const governed = Template.fromStack(
      portal([cell({ containment: true, dataAccess: true })], {
        governedActions: {},
        agentRegistry: AGENT_REGISTRY,
        dataClassificationTag: "classification",
      }),
    );
    expect(environmentOf(governed, "handler.handler").PORTAL_DATA_CLASSIFICATION_TAG).toBe("classification");
    for (const handler of [
      "authorizer_handler.handler",
      "registrar_handler.handler",
      "approver_handler.handler",
      "containment_handler.handler",
      "sweep_handler.handler",
    ]) {
      expect("PORTAL_DATA_CLASSIFICATION_TAG" in environmentOf(governed, handler)).toBe(false);
    }
  });

  it("refuses at synthesis a key the read function would refuse when it starts", () => {
    const refused = /is not a tag key for the data classification/;
    for (const key of ["aws:classification", "AWS:Classification", "Aws:x", " classification", "classification ", "", "-classification", "data#class", "data\nclass", "é", "a".repeat(129)]) {
      expect(() => assertPortalDataClassificationTag(key)).toThrow(refused);
      expect(() => portal([cell()], { dataClassificationTag: key })).toThrow(refused);
      expect(() => portalFromContext([CELL_CONTEXT], { "agenticai/portalDataClassificationTag": key })).toThrow(
        /^Context agenticai\/portalDataClassificationTag: Portal API: /,
      );
    }
    for (const notText of [5, true, null, ["classification"], { key: "classification" }]) {
      expect(() => assertPortalDataClassificationTag(notText as unknown as string)).toThrow(refused);
      expect(() => portalFromContext([CELL_CONTEXT], { "agenticai/portalDataClassificationTag": notText })).toThrow(refused);
    }
    // Twins: keys of that shape, at both ends of the length.
    for (const key of ["data-classification", "Classification", "sec:data class", "a", "0", "awsome:tag", "team/data_class=+@.", "a".repeat(128)]) {
      expect(() => assertPortalDataClassificationTag(key)).not.toThrow();
      expect(() => portalFromContext([CELL_CONTEXT], { "agenticai/portalDataClassificationTag": key })).not.toThrow();
    }
  });

  it("keeps the synthesis rule for the key the same as the read function's", () => {
    // The parser is the authority (portal_api/config.py, _parse_classification_tag). Its pattern
    // is read from the source, so a change there fails here.
    const config = apiSource("portal_api", "config.py");
    const pattern = /^_TAG_KEY = re\.compile\(r"([^"]+)", re\.ASCII\)$/m.exec(config);
    expect(pattern).not.toBeNull();
    // The parser matches the whole string (fullmatch); the synthesis pattern is anchored.
    expect(PORTAL_TAG_KEY_PATTERN.source).toBe(`^${pattern![1]}$`);
    expect(PORTAL_TAG_KEY_PATTERN.flags).toBe("");
    const parser = config.slice(config.indexOf("def _parse_classification_tag("), config.indexOf("def load_settings("));
    expect(parser).toContain('env.get("PORTAL_DATA_CLASSIFICATION_TAG")');
    expect(parser).toContain('if not _TAG_KEY.fullmatch(value) or value.lower().startswith("aws:"):');
  });
});

describe("Phase 31 — the cell's scoped CloudFormation execution policy covers both grants as it is", () => {
  const renderer = path.join(__dirname, "..", "..", "pipelines", "bootstrap", "render-cfn-execution-policy.py");
  type Document = { Statement: Array<{ Sid: string; Action: string | string[]; Resource: string | string[] }> };
  const rendered = spawnSync("python3", [renderer, "portal-cell", "--account-id", CELL, "--region", REGION], { encoding: "utf8" });
  const document = (rendered.status === 0 ? JSON.parse(rendered.stdout) : { Statement: [] }) as Document;
  const of = (sid: string): { actions: string[]; resources: string[] } => {
    const found = document.Statement.find((statement) => statement.Sid === sid)!;
    return { actions: [found.Action].flat(), resources: [found.Resource].flat() };
  };
  /** IAM's resource matching for these patterns: `*` is any run of characters, nothing else is special. */
  const covers = (patterns: string[], arn: string): boolean =>
    patterns.some((pattern) =>
      new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn),
    );
  const stage = readerStage({ "agenticai/portalPostureReads": "true", "agenticai/portalDataAccessReads": "true" });
  const resources = Template.fromStack(stage).toJSON().Resources as Record<string, Resource>;

  it("renders, for the grants, the document it rendered before they existed", () => {
    expect(rendered.status).toBe(0);
    expect(document.Statement.map((statement) => statement.Sid)).toEqual([
      "ManagePortalRoles",
      "ManagePortalPolicies",
      "ReadBootstrapVersion",
      "ReadIamMetadata",
    ]);
    expect(of("ManagePortalRoles").resources).toEqual([
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalFleetReader-*`,
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-*`,
      `arn:aws:iam::${CELL}:role/AgenticAI-ExternalInventoryReader-*`,
      // The one name added since is not a grant on the reader: it is the cost reader, a role
      // of its own for the portal's cost collector (phase 33).
      `arn:aws:iam::${CELL}:role/AgenticAI-PortalCostReader-*`,
    ]);
    expect(of("ManagePortalPolicies").resources).toEqual([`arn:aws:iam::${CELL}:policy/AgenticAI-AgentFactoryPor*`]);
    // Nothing was added for the grants, and the role still manages IAM in its own account only.
    expect(JSON.stringify(document)).not.toMatch(/Posture|DataAccess|guardduty|securityhub|inspector|access-analyzer|config:/);
    const actions = document.Statement.flatMap((statement) => [statement.Action].flat());
    expect(actions.every((action) => action.startsWith("iam:") || action.startsWith("ssm:Get"))).toBe(true);
    expect(actions).not.toContain("iam:PassRole");
    expect(JSON.stringify(document).length).toBeLessThanOrEqual(6144);
  });

  it("holds every resource the stage creates with both grants: one role and three policies of it", () => {
    const types = Object.values(resources).map((resource) => resource.Type);
    expect(types.sort()).toEqual(["AWS::IAM::ManagedPolicy", "AWS::IAM::ManagedPolicy", "AWS::IAM::ManagedPolicy", "AWS::IAM::Role"]);
    // The role is the one that was there: its name falls under the first role pattern.
    const [role] = Object.values(resources).filter((resource) => resource.Type === "AWS::IAM::Role");
    expect(role.Properties.RoleName).toBe("AgenticAI-PortalFleetReader-nonprod");
    expect(covers(of("ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/${String(role.Properties.RoleName)}`)).toBe(true);
    expect(covers(of("ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/AgenticAI-PortalFleetReader-prod`)).toBe(true);
    // A managed policy without a name of its own is named by AWS CloudFormation: the stack name,
    // the logical id and a suffix. The document's pattern is the first 25 characters of the stack name.
    expect(stage.stackName).toBe("AgenticAI-AgentFactoryPortal-FleetReader-nonprod");
    const prefix = of("ManagePortalPolicies").resources[0].replace(`arn:aws:iam::${CELL}:policy/`, "").replace(/\*$/, "");
    expect(prefix).toBe("AgenticAI-AgentFactoryPor");
    expect(stage.stackName.startsWith(prefix)).toBe(true);
    expect(portalFleetReaderStackName("prod").startsWith(prefix)).toBe(true);
    const policies = Object.entries(resources).filter(([, resource]) => resource.Type === "AWS::IAM::ManagedPolicy");
    expect(policies.map(([id]) => id.replace(/[0-9A-F]{8}$/, "")).sort()).toEqual([
      "FleetReaderDataAccessReadOnly",
      "FleetReaderPostureReadOnly",
      "FleetReaderReadOnly",
    ]);
    for (const [id, policy] of policies) {
      expect(policy.Properties.ManagedPolicyName).toBeUndefined();
      expect(covers(of("ManagePortalPolicies").resources, `arn:aws:iam::${CELL}:policy/${stage.stackName}-${id}-1A2B3C4D5E6F7`)).toBe(true);
    }
  });

  it("lets the role create a policy, attach it to the reader and take it away again, which is all a grant needs", () => {
    // What AWS CloudFormation calls for a managed policy with a role: on the policy ...
    for (const action of [
      "iam:CreatePolicy",
      "iam:CreatePolicyVersion",
      "iam:DeletePolicyVersion",
      "iam:ListPolicyVersions",
      "iam:GetPolicy",
      "iam:DeletePolicy",
      "iam:TagPolicy",
    ]) {
      expect(of("ManagePortalPolicies").actions).toContain(action);
    }
    // ... and on the role it is attached to.
    for (const action of ["iam:AttachRolePolicy", "iam:DetachRolePolicy", "iam:GetRole"]) {
      expect(of("ManagePortalRoles").actions).toContain(action);
    }
  });

  it("would not cover a policy or a role named outside the patterns, which is why the grants name neither", () => {
    for (const name of ["PostureReadOnly", "AgenticAI-PortalPostureReadOnly-nonprod", "agenticai-agentfactoryportal-posture"]) {
      expect(covers(of("ManagePortalPolicies").resources, `arn:aws:iam::${CELL}:policy/${name}`)).toBe(false);
    }
    for (const name of ["AgenticAI-PortalPostureReader-nonprod", "AgenticAI-PortalDataAccessReader-nonprod"]) {
      expect(covers(of("ManagePortalRoles").resources, `arn:aws:iam::${CELL}:role/${name}`)).toBe(false);
    }
    // Another account's reader is not this role's to manage.
    expect(covers(of("ManagePortalRoles").resources, `arn:aws:iam::${OTHER_CELL}:role/AgenticAI-PortalFleetReader-nonprod`)).toBe(false);
    expect(covers(of("ManagePortalPolicies").resources, `arn:aws:iam::${OTHER_CELL}:policy/AgenticAI-AgentFactoryPortal-FleetReader-nonprod-X`)).toBe(false);
  });
});

describe("Phase 31 — the policies the reader reads are the permits the blueprint compiles", () => {
  // The read API says what a policy engine decides for an agent only when every policy of the
  // engine is a permit of the forms this blueprint compiles (composeAgentCorePolicyDefinitions).
  // Its parser is checked against a file of such statements, each with the permits it stands
  // for. This is the other end: for the permits a vector names, the compiler still emits exactly
  // the statement the vector holds. A change to the compiler's output fails here, in the suite
  // its author runs, and not only in the API's.
  const vectorsFile = path.join(PORTAL_API, "tests", "fixtures", "agentcore-permit-vectors.json");
  type Permit = { kind: "iam_role" | "oauth_user"; principal: string | null; action: string; gatewayArn: string; groups: string[] };
  type Vector = { name: string; authorizerType: "AWS_IAM" | "CUSTOM_JWT"; toolId: string; policyName: string; statement: string; permits: Permit[] };
  type Vectors = { source: string; gatewayArn: string; vectors: Vector[] };

  /** What the compiler emits for the permits one vector names. */
  function compiled(file: Vectors, vector: Vector): { policyName: string; toolId: string; statement: string } {
    const catalogue = PLATFORM_TOOL_CATALOGUE as Readonly<Record<string, ToolSpec>>;
    const [first] = vector.permits;
    const groups = vector.authorizerType === "CUSTOM_JWT" ? first.groups : [];
    const tool: ToolSpec = groups.length > 0 ? { ...catalogue[vector.toolId], allowedGroups: groups } : catalogue[vector.toolId];
    const [definition] = composeAgentCorePolicyDefinitions([tool], {
      authorizerType: vector.authorizerType,
      gatewayArn: file.gatewayArn,
      // An action is `<target>___<tool>`, and a policy is named `<prefix>_<tool>`.
      targetNames: { [vector.toolId]: first.action.slice(0, first.action.indexOf("___")) },
      policyNamePrefix: vector.policyName.slice(0, -(vector.toolId.length + 1)),
      ...(vector.authorizerType === "AWS_IAM"
        ? {
            // A role session's ARN, back to the role's: the form the compiler is given. Handed
            // over in the other order, because the compiler puts the roles in order itself.
            iamRoleArns: vector.permits
              .map((permit) => permit.principal!.replace(":sts::", ":iam::").replace(":assumed-role/", ":role/"))
              .reverse(),
          }
        : {}),
    });
    return definition;
  }

  (fs.existsSync(vectorsFile) ? it : it.skip)("emits, for the permits each vector names, the statement the read API's parser is checked against", () => {
    const file = JSON.parse(fs.readFileSync(vectorsFile, "utf8")) as Vectors;
    expect(file.source).toBe("packages/platform-tool-catalogue/src/tool-catalogue.ts");
    expect(file.vectors.length).toBeGreaterThanOrEqual(8);
    // Both kinds of caller, and a permit with a group condition, are among them.
    expect(new Set(file.vectors.map((vector) => vector.authorizerType))).toEqual(new Set(["AWS_IAM", "CUSTOM_JWT"]));
    expect(file.vectors.some((vector) => vector.permits.some((permit) => permit.groups.length > 0))).toBe(true);
    expect(file.vectors.some((vector) => vector.permits.length > 1)).toBe(true);
    for (const vector of file.vectors) {
      for (const permit of vector.permits) {
        expect(permit.gatewayArn).toBe(file.gatewayArn);
        expect(permit.action.endsWith(`___${vector.toolId}`)).toBe(true);
        expect(permit.kind).toBe(vector.authorizerType === "AWS_IAM" ? "iam_role" : "oauth_user");
      }
      expect(compiled(file, vector)).toEqual({ policyName: vector.policyName, toolId: vector.toolId, statement: vector.statement });
    }
    // Twin: the comparison is not an empty one. The same permits for another gateway compile to another statement.
    const [vector] = file.vectors;
    const elsewhere = { ...file, gatewayArn: file.gatewayArn.replace(/gateway\/.*$/, "gateway/another-gateway-0123456789") };
    expect(compiled(elsewhere, vector).statement).not.toBe(vector.statement);
    expect(compiled(elsewhere, vector).statement).toBe(vector.statement.split(file.gatewayArn).join(elsewhere.gatewayArn));
  });
});
