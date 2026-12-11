/**
 * Phase 29 conformance — Agent Factory Portal: incident containment, the
 * organization discovery Registry, and the external inventory reader.
 *
 * Containment is the one deliberate exception to "central visibility must not
 * become central write access". This suite pins how narrow it is:
 *   - a cell is containable only when it deploys the target role;
 *   - the target role holds six actions on that cell's Runtimes (resource
 *     policy read, put and delete; stop a session; list endpoints; read
 *     tags, for the tenant tag in a shared account), may find
 *     the sessions in the names of the Runtimes' log streams, and trusts only
 *     the portal's containment function role, with the cell's external id.
 *     It cannot run a query: a role that can query the spans log group can
 *     read span content, so that second source of session ids is a separate,
 *     explicit opt-in;
 *   - the containment function's own role can only assume those target roles,
 *     read one record of the agent Registry and append to and read the audit
 *     trail: no AgentCore permission of its own, and no Registry write;
 *   - the background sweeper has a role of its own, and its own role in each
 *     cell, which holds no resource policy write: IAM, not the sweeper's code,
 *     keeps it from containing or releasing a Runtime. The containment
 *     function sends the sweep messages and only the sweeper takes them; the
 *     sweeper writes only into its own partition of the audit table;
 *   - the write routes go to that function, behind the portal's caller authorizer;
 *   - without a containable cell the function, role and routes do not exist.
 *
 * The external inventory reader is read-only by construction: no invoke, no
 * data access, no change, assumed with an external id and no access key.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { spawnSync } from "node:child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App as CdkApp, Aspects, DefaultStackSynthesizer, Stack } from "aws-cdk-lib";
import { Annotations, Match, Template } from "aws-cdk-lib/assertions";
import { CfnInclude } from "aws-cdk-lib/cloudformation-include";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";

import {
  PORTAL_CONTAINMENT_AUDIT_KEYS,
  PORTAL_CONTAINMENT_AUDIT_READ_KEYS,
  PORTAL_CONTAINMENT_QUEUE_ACTIONS,
  PORTAL_CONTAINMENT_REGISTRY_ACTIONS,
  PORTAL_CONTAINMENT_ROUTE_THROTTLE,
  PORTAL_HEALTH_ROUTE_THROTTLE,
  PORTAL_SWEEP_BACKLOG_SECONDS,
  PORTAL_SWEEP_PURGE_ACTIONS,
  PORTAL_SWEEP_SEND_ACTIONS,
  PORTAL_SWEEP_TAKE_ACTIONS,
  PORTAL_SWEEP_TARGET_ACTIONS,
  PORTAL_SWEEPER_AUDIT_KEYS,
  PORTAL_SWEEPER_AUDIT_READ_KEYS,
  PORTAL_SWEEPER_CONCURRENCY,
  PORTAL_SWEEPER_QUEUE_ACTIONS,
  PORTAL_CONTAINMENT_TARGET_ACTIONS,
  PORTAL_EXTERNAL_READER_AGENTCORE_ACTIONS,
  PORTAL_EXTERNAL_READER_METRIC_ACTIONS,
  PortalCell,
  PortalSweepTargetRole,
  portalCellsEnvironment,
  portalContainmentRoleName,
  portalContainmentTargetRoleName,
  portalStackName,
  portalSweeperRoleName,
  portalSweepTargetRoleName,
} from "@agenticai/agent-factory-portal";
import { AgentFactoryPortalStack } from "../../apps/platform-account/lib/agent-factory-portal-stack";
import { addAgentFactoryPortalStage } from "../../apps/platform-account/lib/agent-factory-portal-stages";
import {
  AgentFactoryPortalContainmentStack,
  AgentFactoryPortalExternalReaderStack,
} from "../../apps/workload-account/lib/agent-factory-portal-fleet-reader-stack";
import { appWritingUnder } from "./fixtures/scratch-app";
import { dependencyCycle } from "./fixtures/template-graph";

const PLATFORM = "222222222222";
const CELL = "444444444444";
const EXTERNAL = "999999999999";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-external-id-0123456789";
const AGENT_REGISTRY = { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` };
const DISCOVERY_REGISTRY = { id: "abcdEFGH1234ijkl", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/abcdEFGH1234ijkl` };

const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-containment-conformance-"));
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

/** PORTAL_CELLS is a token-joined string when it holds an account-derived ARN; resolve the literal parts. */
function resolveJoin(value: unknown): string {
  const join = (value as { "Fn::Join": [string, unknown[]] })["Fn::Join"];
  return join[1].map((part) => (typeof part === "string" ? part : "aws")).join(join[0]);
}

function portal(cells: PortalCell[]): AgentFactoryPortalStack {
  return new AgentFactoryPortalStack(withNag(new App()), "Portal", {
    env: { account: PLATFORM, region: REGION },
    environment: "nonprod",
    identityProvider: "cognito",
    webAclArn: WEB_ACL,
    cells,
    apiCodePath: apiCode,
    webDistPath: webDist,
    governedActions: { groupTenantMap: { "product-teams": ["ws1"] } },
    agentRegistry: AGENT_REGISTRY,
    discoveryRegistry: DISCOVERY_REGISTRY,
    ownerGroups: ["travel-platform"],
    inactiveDays: 14,
    // A deployment always says which generation of the origin secret it means; this is a first one.
    originSecretGeneration: 1,
  });
}

type Statement = { Action: string | string[]; Resource: unknown; Sid?: string; Condition?: unknown };
type Policy = { Properties: { Roles: unknown; PolicyDocument: { Statement: Statement[] } } };

function statementsOfRole(template: Template, roleName: string): Statement[] {
  const roles = template.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } });
  expect(Object.keys(roles)).toHaveLength(1);
  const roleId = Object.keys(roles)[0];
  return Object.values(template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>)
    .filter((p) => JSON.stringify(p.Properties.Roles).includes(roleId))
    .flatMap((p) => p.Properties.PolicyDocument.Statement);
}

const actions = (statements: Statement[]): string[] =>
  statements.flatMap((s) => (Array.isArray(s.Action) ? s.Action : [s.Action]));

describe("Phase 29 — containment target role (Workstream cell)", () => {
  const stack = new AgentFactoryPortalContainmentStack(withNag(new App()), "Target", {
    env: { account: CELL, region: REGION },
    environment: "nonprod",
    platformAccountId: PLATFORM,
    externalId: EXTERNAL_ID,
  });
  const template = Template.fromStack(stack);
  const statements = statementsOfRole(template, "AgenticAI-PortalContainmentTarget-nonprod");

  it("holds exactly six actions on this cell's Runtimes, and the read that finds sessions", () => {
    expect([...PORTAL_CONTAINMENT_TARGET_ACTIONS].sort()).toEqual([
      "bedrock-agentcore:DeleteResourcePolicy",
      "bedrock-agentcore:GetResourcePolicy",
      "bedrock-agentcore:ListAgentRuntimeEndpoints",
      // The Runtime's tenant tag: in an account several tenants share, it says whose Runtime it is.
      "bedrock-agentcore:ListTagsForResource",
      "bedrock-agentcore:PutResourcePolicy",
      "bedrock-agentcore:StopRuntimeSession",
    ]);
    const runtime = statements.find((s) => s.Sid === "ContainRuntimes")!;
    expect(actions([runtime]).sort()).toEqual([...PORTAL_CONTAINMENT_TARGET_ACTIONS].sort());
    expect(JSON.stringify(runtime.Resource)).toContain(`:bedrock-agentcore:${REGION}:${CELL}:runtime/*`);
    expect(JSON.stringify(runtime.Resource)).not.toMatch(/gateway|memory|"\*"/);
    // By default: those six, and the names of session log streams. No query, so no span content.
    expect(actions(statements).sort()).toEqual([...PORTAL_CONTAINMENT_TARGET_ACTIONS, "logs:DescribeLogStreams"].sort());
    expect(statements.map((s) => s.Sid).sort()).toEqual(["ContainRuntimes", "FindRuntimeSessionStreams"]);
  });

  it("can query the spans log group only when the cell asks for that source of session ids", () => {
    const optIn = new AgentFactoryPortalContainmentStack(withNag(new App()), "TargetWithSpans", {
      env: { account: CELL, region: REGION },
      environment: "nonprod",
      platformAccountId: PLATFORM,
      externalId: EXTERNAL_ID,
      spanSessionDiscovery: true,
    });
    const withSpans = statementsOfRole(Template.fromStack(optIn), "AgenticAI-PortalContainmentTarget-nonprod");
    expect(actions(withSpans).sort()).toEqual(
      [...PORTAL_CONTAINMENT_TARGET_ACTIONS, "logs:DescribeLogStreams", "logs:StartQuery", "logs:GetQueryResults"].sort(),
    );
    const query = withSpans.find((s) => s.Sid === "FindRuntimeSessionsInSpans")!;
    expect(JSON.stringify(query.Resource)).toContain(`:logs:${REGION}:${CELL}:log-group:aws/spans:*`);
    const results = withSpans.find((s) => s.Sid === "ReadSessionQueryResults")!;
    expect(results.Condition).toEqual({ StringEquals: { "aws:RequestedRegion": REGION } });
    expect(nagErrors(optIn)).toEqual([]);
  });

  it("lists session log stream names only in the log groups of this cell's Runtimes", () => {
    const streams = statements.find((s) => s.Sid === "FindRuntimeSessionStreams")!;
    expect(streams.Action).toBe("logs:DescribeLogStreams");
    const resource = JSON.stringify(streams.Resource);
    expect(resource).toContain(`:logs:${REGION}:${CELL}:log-group:/aws/bedrock-agentcore/runtimes/*`);
    expect(resource).not.toContain("log-group:*");
  });

  it("cannot invoke, change or delete a Runtime, read a log event, or touch anything else", () => {
    for (const action of actions(statements)) {
      expect(action).not.toMatch(/:(Invoke|Update|Create|DeleteAgentRuntime|Tag|ListSessions)/);
      expect(action).not.toMatch(
        /^logs:(GetLogEvents|FilterLogEvents|GetLogRecord|StartLiveTail|StartQuery|GetQueryResults|Put|Create|Delete)/,
      );
      expect(action.startsWith("bedrock-agentcore:") || action.startsWith("logs:")).toBe(true);
    }
  });

  it("trusts only the portal containment role, with the external id", () => {
    template.hasResourceProperties("AWS::IAM::Role", {
      RoleName: "AgenticAI-PortalContainmentTarget-nonprod",
      AssumeRolePolicyDocument: {
        Statement: [
          Match.objectLike({
            Action: "sts:AssumeRole",
            Condition: {
              ArnEquals: {
                "aws:PrincipalArn": {
                  "Fn::Join": ["", Match.arrayWith([`:iam::${PLATFORM}:role/AgenticAI-PortalContainment-nonprod`])],
                },
              },
              StringEquals: { "sts:ExternalId": EXTERNAL_ID },
            },
          }),
        ],
      },
    });
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });

  it("is deployed by its own stage: no query by default, and the spans option honours a custom log group", () => {
    const base = {
      "agenticai/portalEnvironment": "nonprod",
      "agenticai/portalAccountId": PLATFORM,
      "agenticai/portalCellAccountId": CELL,
      "agenticai/portalExternalId": EXTERNAL_ID,
      "agenticai/portalSpansLogGroupNames": "custom/agent-spans",
    };
    const staged = (context: Record<string, string>): Statement[] => {
      const app = new App({ context });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal-containment", REGION)).toBe(true);
      const template = Template.fromStack(app.node.findChild("AgenticAI-AgentFactoryPortal-Containment-nonprod") as Stack);
      return statementsOfRole(template, "AgenticAI-PortalContainmentTarget-nonprod");
    };
    // Naming a spans log group does not grant a query on it.
    expect(actions(staged(base)).some((a) => a === "logs:StartQuery")).toBe(false);
    const query = staged({ ...base, "agenticai/portalContainmentSpans": "true" }).find(
      (s) => s.Sid === "FindRuntimeSessionsInSpans",
    )!;
    expect(JSON.stringify(query.Resource)).toContain(`:logs:${REGION}:${CELL}:log-group:custom/agent-spans:*`);
    expect(JSON.stringify(query.Resource)).not.toContain("aws/spans");
    expect(() => staged({ ...base, "agenticai/portalContainmentSpans": "yes" })).toThrow(/must be true or false/);
  });

  it("refuses to synthesize without the cell's external id", () => {
    const app = new App({
      context: {
        "agenticai/portalEnvironment": "nonprod",
        "agenticai/portalAccountId": PLATFORM,
        "agenticai/portalCellAccountId": CELL,
      },
    });
    expect(() => addAgentFactoryPortalStage(app, "agent-factory-portal-containment", REGION)).toThrow(
      /requires context 'agenticai\/portalExternalId'/,
    );
  });
});

describe("Phase 29 — containment function (Platform account)", () => {
  const stack = portal([cell({ containment: true }), cell({ tenantId: "ws2", accountId: "555555555555" })]);
  const template = Template.fromStack(stack);
  const statements = statementsOfRole(template, "AgenticAI-PortalContainment-nonprod");

  it("can only assume the target role of cells that deployed one, read one Registry record, and use the audit trail", () => {
    const allowed = new Set([
      "sts:AssumeRole",
      "agent-registry:GetRegistryRecord",
      // It sends the sweep messages. Taking them off the queue is the sweeper's, under another role.
      "sqs:SendMessage",
      "dynamodb:PutItem",
      "dynamodb:Query",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "xray:PutTraceSegments",
      "xray:PutTelemetryRecords",
    ]);
    for (const action of actions(statements)) expect(allowed.has(action)).toBe(true);
    const assume = statements.find((s) => s.Sid === "AssumeCellContainmentTarget")!;
    expect(JSON.stringify(assume.Resource)).toContain(`:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-nonprod`);
    // The cell that did not opt in is not reachable.
    expect(JSON.stringify(assume.Resource)).not.toContain("555555555555");
    expect(actions(statements).some((a) => a.startsWith("bedrock-agentcore:"))).toBe(false);
    // The Registry is read, never written, and only the agent Registry.
    expect([...PORTAL_CONTAINMENT_REGISTRY_ACTIONS]).toEqual(["agent-registry:GetRegistryRecord"]);
    const registry = statements.filter((s) => actions([s]).some((a) => a.startsWith("agent-registry:")));
    expect(registry).toHaveLength(1);
    expect(actions(registry)).toEqual(["agent-registry:GetRegistryRecord"]);
    expect(JSON.stringify(registry[0].Resource)).toContain(AGENT_REGISTRY.arn);
    expect(JSON.stringify(registry[0].Resource)).not.toContain(DISCOVERY_REGISTRY.arn);
  });

  it("tells the functions about the spans option only for a cell that has containment and asked for it", () => {
    const cellsOf = (portalStack: AgentFactoryPortalStack): Array<Record<string, unknown>> => {
      const functions = Object.values(Template.fromStack(portalStack).findResources("AWS::Lambda::Function")).map(
        (f) => (f as { Properties: { Handler: string; Environment?: { Variables: Record<string, unknown> } } }).Properties,
      );
      const raw = functions.find((f) => f.Handler === "containment_handler.handler")!.Environment!.Variables.PORTAL_CELLS;
      return JSON.parse(typeof raw === "string" ? raw : resolveJoin(raw)) as Array<Record<string, unknown>>;
    };
    const [contained, other] = cellsOf(
      portal([cell({ containment: true, containmentSpans: true }), cell({ tenantId: "ws2", accountId: "555555555555" })]),
    );
    expect(contained.containmentSpans).toBe(true);
    expect(String(contained.containmentRoleArn)).toContain("AgenticAI-PortalContainmentTarget-nonprod");
    expect(other.containmentSpans).toBeUndefined();
    expect(other.containmentRoleArn).toBeUndefined();
    // Without the option nothing is said: the default is stream names only.
    for (const configured of cellsOf(stack)) expect(configured.containmentSpans).toBeUndefined();
  });

  it("refuses the spans option on a cell that did not enable containment", () => {
    const app = new App({
      context: {
        "agenticai/portalEnvironment": "nonprod",
        "agenticai/portalAccountId": PLATFORM,
        "agenticai/portalWebAclArn": WEB_ACL,
        "agenticai/portalOriginSecretGeneration": 1,
        "agenticai/portalApiCodePath": apiCode,
        "agenticai/portalWebDistPath": webDist,
        "agenticai/portalCells": JSON.stringify([
          { tenantId: "ws1", agentId: "a", accountId: CELL, region: REGION, externalId: EXTERNAL_ID, containmentSpans: true },
        ]),
      },
    });
    expect(() => addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toThrow(
      /containmentSpans needs containment: true/,
    );
  });

  it("finishes containment in the background through one queue and a sweeper with a role of its own", () => {
    const json = template.toJSON() as { Resources: Record<string, { Type: string; Properties: Record<string, unknown> }> };
    const of = (type: string): Array<[string, Record<string, unknown>]> =>
      Object.entries(json.Resources)
        .filter(([, r]) => r.Type === type)
        .map(([id, r]) => [id, r.Properties]);

    // Two queues: the sweep queue and its dead-letter queue. Encrypted, TLS only, short-lived.
    const queues = of("AWS::SQS::Queue");
    expect(queues).toHaveLength(2);
    const [queueId, queue] = queues.find(([, q]) => q.RedrivePolicy !== undefined)!;
    expect(queue.VisibilityTimeout).toBe(900);
    expect(queue.MessageRetentionPeriod).toBe(14400);
    expect((queue.RedrivePolicy as { maxReceiveCount: number }).maxReceiveCount).toBe(2);
    for (const [, q] of queues) expect(q.SqsManagedSseEnabled).toBe(true);
    const policies = of("AWS::SQS::QueuePolicy").map(([, p]) => JSON.stringify(p));
    expect(policies).toHaveLength(2);
    for (const policy of policies) expect(policy).toContain('"aws:SecureTransport":"false"');
    // Whatever a principal's own policy allows, only the containment function's role sends a
    // message of the sweep queue: nobody else starts a sweep. (Who takes a message off the queue,
    // and that nobody purges, is pinned in the sweeper role suite below.)
    type QueueStatement = { Sid?: string; Effect: string; Action: string | string[]; Principal: unknown; Condition?: Record<string, unknown> };
    const queuePolicy = of("AWS::SQS::QueuePolicy").find(([, p]) => JSON.stringify(p.Queues).includes(queueId))![1];
    const senders = (queuePolicy.PolicyDocument as { Statement: QueueStatement[] }).Statement.find(
      (s) => s.Sid === "OnlyTheContainmentFunctionSends",
    )!;
    expect(senders.Effect).toBe("Deny");
    expect(senders.Action).toBe("sqs:SendMessage");
    expect(senders.Principal).toEqual({ AWS: "*" });
    expect(Object.keys(senders.Condition!)).toEqual(["ArnNotEquals"]);
    const onlySender = JSON.stringify(senders.Condition!.ArnNotEquals);
    expect(onlySender).toContain("aws:PrincipalArn");

    // The sweeper: its own handler and timeout, no route, and a role that is not the
    // containment function's.
    const functions = of("AWS::Lambda::Function");
    const [sweeperId, sweeper] = functions.find(([, f]) => f.Handler === "sweep_handler.handler")!;
    const [, containment] = functions.find(([, f]) => f.Handler === "containment_handler.handler")!;
    expect(sweeper.Role).not.toEqual(containment.Role);
    expect(onlySender).toContain(JSON.stringify(containment.Role).slice(1, -1));
    expect(onlySender).not.toContain(JSON.stringify(sweeper.Role).slice(1, -1));
    expect(sweeper.Timeout).toBe(900);
    expect(containment.Timeout).toBe(29);
    const sweeperEnvironment = (sweeper.Environment as { Variables: Record<string, unknown> }).Variables;
    expect(sweeperEnvironment.PORTAL_ACTION_ROLE).toBe("sweeper");
    expect(Object.keys(sweeperEnvironment).sort()).toEqual(
      ["PORTAL_ACTION_ROLE", "PORTAL_AUDIT_TABLE", "PORTAL_CELLS", "PORTAL_ENV", "PORTAL_REGISTRY_REGION"].sort(),
    );
    // The functions a person calls verify that person's token themselves; the sweeper has no caller.
    const containmentVariables = (containment.Environment as { Variables: Record<string, unknown> }).Variables;
    expect(JSON.stringify(containmentVariables.PORTAL_JWT_ISSUER)).toContain("cognito-idp.");
    expect(containmentVariables.PORTAL_JWT_AUDIENCE).toBeDefined();
    expect(sweeperEnvironment.PORTAL_JWT_ISSUER).toBeUndefined();
    expect(JSON.stringify(of("AWS::ApiGatewayV2::Integration"))).not.toContain(sweeperId);

    // Only the queue invokes it, one message at a time.
    const mappings = of("AWS::Lambda::EventSourceMapping");
    expect(mappings).toHaveLength(1);
    expect(JSON.stringify(mappings[0][1].EventSourceArn)).toContain(queueId);
    expect(JSON.stringify(mappings[0][1].FunctionName)).toContain(sweeperId);
    expect(mappings[0][1].BatchSize).toBe(1);
    expect(mappings[0][1].ScalingConfig).toEqual({ MaximumConcurrency: PORTAL_SWEEPER_CONCURRENCY });
    expect(sweeper.ReservedConcurrentExecutions).toBe(PORTAL_SWEEPER_CONCURRENCY);
    expect(PORTAL_SWEEPER_CONCURRENCY).toBeGreaterThan(1);

    // The containment function knows the queue; the role may send to that queue and no other.
    const containmentEnvironment = (containment.Environment as { Variables: Record<string, unknown> }).Variables;
    expect(JSON.stringify(containmentEnvironment.PORTAL_SWEEP_QUEUE_URL)).toContain(queueId);
    const sweep = statements.find((s) => s.Sid === "SweepQueue")!;
    expect([...actions([sweep])].sort()).toEqual([...PORTAL_CONTAINMENT_QUEUE_ACTIONS].sort());
    expect(JSON.stringify(sweep.Resource)).toContain(queueId);
    expect(JSON.stringify(sweep.Resource)).not.toContain("*");

    // A sweep that could not be processed raises an alarm, and so do sweeps that wait: a message
    // that outlives the queue's retention is discarded without reaching the dead-letter queue.
    const alarms = of("AWS::CloudWatch::Alarm").map(([, a]) => a);
    expect(alarms).toHaveLength(2);
    for (const alarm of alarms) expect(alarm.Namespace).toBe("AWS/SQS");
    const stuck = alarms.find((a) => a.MetricName === "ApproximateNumberOfMessagesVisible")!;
    const waiting = alarms.find((a) => a.MetricName === "ApproximateAgeOfOldestMessage")!;
    expect(JSON.stringify(stuck.Dimensions)).not.toContain(queueId);
    expect(JSON.stringify(waiting.Dimensions)).toContain(queueId);
    expect(waiting.Threshold).toBe(PORTAL_SWEEP_BACKLOG_SECONDS);
    expect(waiting.Threshold as number).toBeLessThan(queue.MessageRetentionPeriod as number);
  });

  it("lets the containment function write containment histories and nothing else in the audit table", () => {
    const write = statements.find((s) => s.Sid === "AuditTrailWrite")!;
    expect(write.Action).toBe("dynamodb:PutItem");
    expect(write.Condition).toEqual({
      "ForAllValues:StringLike": { "dynamodb:LeadingKeys": [...PORTAL_CONTAINMENT_AUDIT_KEYS] },
    });
    expect(PORTAL_CONTAINMENT_AUDIT_KEYS).toEqual(["CONTAINMENT#*"]);
    // It reads a Runtime's history from both partitions: its own and the sweeper's.
    const read = statements.find((s) => s.Sid === "AuditTrailRead")!;
    expect(read.Action).toBe("dynamodb:Query");
    expect(read.Condition).toEqual({
      "ForAllValues:StringLike": { "dynamodb:LeadingKeys": [...PORTAL_CONTAINMENT_AUDIT_READ_KEYS] },
    });
    // No statement gives the role the table without a leading-key condition.
    const onTable = statements.filter((s) => actions([s]).some((a) => a.startsWith("dynamodb:")));
    expect(onTable.map((s) => s.Sid).sort()).toEqual(["AuditTrailRead", "AuditTrailWrite"]);
  });

  it("gives contain and release a request budget that traffic on other routes cannot use up", () => {
    const json = template.toJSON() as {
      Resources: Record<string, { Type: string; Properties: Record<string, unknown>; DependsOn?: string[] }>;
    };
    const [stage] = Object.values(json.Resources).filter((r) => r.Type === "AWS::ApiGatewayV2::Stage");
    const settings = stage.Properties.RouteSettings as Record<string, Record<string, unknown>>;
    for (const action of ["contain", "release"]) {
      const key = `POST /api/v1/agents/{agent_id}/containment/${action}`;
      expect(settings[key]).toEqual({
        ThrottlingRateLimit: PORTAL_CONTAINMENT_ROUTE_THROTTLE.rateLimit,
        ThrottlingBurstLimit: PORTAL_CONTAINMENT_ROUTE_THROTTLE.burstLimit,
        DetailedMetricsEnabled: true,
      });
      // The stage is created after the route it names.
      const [routeId] = Object.entries(json.Resources).find(
        ([, r]) => r.Type === "AWS::ApiGatewayV2::Route" && r.Properties.RouteKey === key,
      )!;
      expect(stage.DependsOn).toContain(routeId);
    }
    // A route's budget is one bucket for every caller and is counted before the function decides
    // who may act, so it is far above what responders need and above the default budget.
    expect(PORTAL_CONTAINMENT_ROUTE_THROTTLE.rateLimit).toBeGreaterThanOrEqual(100);
    expect(PORTAL_CONTAINMENT_ROUTE_THROTTLE.rateLimit).toBeGreaterThan(
      (stage.Properties.DefaultRouteSettings as { ThrottlingRateLimit: number }).ThrottlingRateLimit,
    );
    // The unauthenticated liveness route cannot use up the budget of the signed-in routes either.
    expect(settings["GET /api/v1/health"]).toEqual({
      ThrottlingRateLimit: PORTAL_HEALTH_ROUTE_THROTTLE.rateLimit,
      ThrottlingBurstLimit: PORTAL_HEALTH_ROUTE_THROTTLE.burstLimit,
      DetailedMetricsEnabled: true,
    });
    expect(settings["GET /api/v1/{proxy+}"]).toBeUndefined();
  });

  it("gives the containment function more reserved concurrency than the registration functions", () => {
    const functions = Object.values(template.findResources("AWS::Lambda::Function")).map(
      (f) => (f as { Properties: { Handler: string; ReservedConcurrentExecutions?: number } }).Properties,
    );
    expect(functions.find((f) => f.Handler === "containment_handler.handler")!.ReservedConcurrentExecutions).toBe(20);
    expect(functions.find((f) => f.Handler === "approver_handler.handler")!.ReservedConcurrentExecutions).toBe(5);
  });

  it("serves the two containment routes behind the caller authorizer, each with its own budget", () => {
    const json = template.toJSON() as { Resources: Record<string, { Type: string; Properties: Record<string, unknown> }> };
    const [callerAuthorizerId] = Object.entries(json.Resources)
      .filter(([, r]) => r.Type === "AWS::ApiGatewayV2::Authorizer" && r.Properties.Name === "PortalCaller")
      .map(([id]) => id);
    expect(callerAuthorizerId).toBeDefined();
    const stage = Object.values(json.Resources).find((r) => r.Type === "AWS::ApiGatewayV2::Stage")!;
    const budgets = stage.Properties.RouteSettings as Record<string, Record<string, unknown>>;
    for (const action of ["contain", "release"]) {
      const route = Object.values(json.Resources).find(
        (r) =>
          r.Type === "AWS::ApiGatewayV2::Route" &&
          r.Properties.RouteKey === `POST /api/v1/agents/{agent_id}/containment/${action}`,
      )!;
      expect(route).toBeDefined();
      expect(route.Properties.AuthorizationType).toBe("CUSTOM");
      expect(route.Properties.AuthorizerId).toEqual({ Ref: callerAuthorizerId });
      // Unchanged by the authorizer: an emergency action keeps a budget of its own.
      expect(budgets[String(route.Properties.RouteKey)]).toMatchObject({
        ThrottlingRateLimit: 100,
        ThrottlingBurstLimit: 200,
      });
      const integrationId = JSON.stringify(route.Properties.Target).match(/"Ref":"([^"]+)"/)![1];
      const functionId = JSON.stringify(json.Resources[integrationId].Properties.IntegrationUri).match(
        /"Fn::GetAtt":\["([^"]+)"/,
      )![1];
      expect(json.Resources[functionId].Properties.Handler).toBe("containment_handler.handler");
    }
    // The other budgets are what they were: the liveness route's own, and the shared one of the reads.
    expect(budgets["GET /api/v1/health"]).toMatchObject({
      ThrottlingRateLimit: PORTAL_HEALTH_ROUTE_THROTTLE.rateLimit,
      ThrottlingBurstLimit: PORTAL_HEALTH_ROUTE_THROTTLE.burstLimit,
    });
    expect(stage.Properties.DefaultRouteSettings).toMatchObject({ ThrottlingRateLimit: 25, ThrottlingBurstLimit: 50 });
    // No route of the stack is left without an authorizer. Only the liveness route does without
    // a token, and only the profile read, which hands a person their caller key, without the key.
    const routes = Object.values(json.Resources).filter((r) => r.Type === "AWS::ApiGatewayV2::Route");
    const authorizerOf = (name: string): { Ref: string } => ({
      Ref: Object.entries(json.Resources).find(([, r]) => r.Type === "AWS::ApiGatewayV2::Authorizer" && r.Properties.Name === name)![0],
    });
    const lesser: Record<string, { Ref: string }> = {
      "GET /api/v1/health": authorizerOf("PortalOrigin"),
      "GET /api/v1/users/me": authorizerOf("PortalSession"),
    };
    for (const route of routes) {
      expect(route.Properties.AuthorizationType).toBe("CUSTOM");
      expect(route.Properties.AuthorizerId).toEqual(lesser[String(route.Properties.RouteKey)] ?? { Ref: callerAuthorizerId });
    }
    for (const key of Object.keys(lesser)) expect(routes.map((r) => r.Properties.RouteKey)).toContain(key);
    // The profile read's own budget does not come out of the responders' one.
    expect(budgets["GET /api/v1/users/me"]).toMatchObject({ ThrottlingRateLimit: 30, ThrottlingBurstLimit: 60 });
  });

  it("has no circle of dependencies with containment, the sweep queue and the alarm", () => {
    // CloudFormation refuses one at deployment and synthesis does not look. The distribution
    // names the API and a secret, and every function names the distribution.
    expect(dependencyCycle(template.toJSON())).toBeUndefined();
  });

  it("gives the read API the discovery Registry, the owner roster and the inactivity window, read-only", () => {
    const read = statementsOfRole(template, "AgenticAI-PortalApi-nonprod").find((s) => s.Sid === "PortalReadRegistry")!;
    expect(JSON.stringify(read.Resource)).toContain(DISCOVERY_REGISTRY.arn);
    const functions = Object.values(template.findResources("AWS::Lambda::Function")).map(
      (f) => (f as { Properties: { Handler: string; Environment?: { Variables: Record<string, unknown> } } }).Properties,
    );
    const readFunction = functions.find((f) => f.Handler === "handler.handler")!;
    expect(readFunction.Environment!.Variables.PORTAL_DISCOVERY_REGISTRY_ID).toBe(DISCOVERY_REGISTRY.id);
    expect(readFunction.Environment!.Variables.PORTAL_OWNER_GROUPS).toBe('["travel-platform"]');
    expect(readFunction.Environment!.Variables.PORTAL_INACTIVE_DAYS).toBe("14");
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });

  it("refuses a containment cell when governed actions are off: there would be no audit trail", () => {
    expect(
      () =>
        new AgentFactoryPortalStack(new App(), "NoActions", {
          env: { account: PLATFORM, region: REGION },
          environment: "nonprod",
          identityProvider: "cognito",
          webAclArn: WEB_ACL,
          cells: [cell({ containment: true })],
          apiCodePath: apiCode,
          webDistPath: webDist,
          originSecretGeneration: 1,
        }),
    ).toThrow(/containment, which needs governed actions/);
  });

  it("creates no containment function, role, route, queue or sweeper when no cell opted in", () => {
    const none = Template.fromStack(portal([cell()]));
    none.resourceCountIs("AWS::SQS::Queue", 0);
    none.resourceCountIs("AWS::Lambda::EventSourceMapping", 0);
    for (const RoleName of ["AgenticAI-PortalContainment-nonprod", "AgenticAI-PortalContainment-Sweeper-nonprod"]) {
      expect(Object.keys(none.findResources("AWS::IAM::Role", { Properties: { RoleName } }))).toHaveLength(0);
    }
    expect(Object.keys(none.findOutputs("PortalSweeperRoleArn"))).toHaveLength(0);
    const routes = Object.values(none.findResources("AWS::ApiGatewayV2::Route")).map(
      (r) => (r as { Properties: { RouteKey: string } }).Properties.RouteKey,
    );
    expect(routes.some((key) => key.includes("containment"))).toBe(false);
  });
});

describe("Phase 29 — Omni context graph read", () => {
  it("is granted only for an Omni space in the portal's own account, pinned to its Region", () => {
    const own = Template.fromStack(
      portal([cell({ accountId: PLATFORM, omniRegion: "us-west-2", omniDomainUrl: "https://example.cloudwatch-omni.global.app.aws" })]),
    );
    const statement = statementsOfRole(own, "AgenticAI-PortalApi-nonprod").find((s) => s.Sid === "PortalReadOmniContextGraph")!;
    expect(statement.Action).toBe("cloudwatch:GetContextGraph");
    expect(statement.Condition).toEqual({ StringEquals: { "aws:RequestedRegion": ["us-west-2"] } });

    const other = Template.fromStack(portal([cell({ omniRegion: "us-west-2" })]));
    expect(statementsOfRole(other, "AgenticAI-PortalApi-nonprod").some((s) => s.Sid === "PortalReadOmniContextGraph")).toBe(false);
  });

  it("rejects an Omni URL that is not https", () => {
    const app = new App({
      context: {
        "agenticai/portalEnvironment": "nonprod",
        "agenticai/portalAccountId": PLATFORM,
        "agenticai/portalWebAclArn": WEB_ACL,
        "agenticai/portalOriginSecretGeneration": 1,
        "agenticai/portalApiCodePath": apiCode,
        "agenticai/portalWebDistPath": webDist,
        "agenticai/portalCells": JSON.stringify([
          { tenantId: "ws1", agentId: "a", accountId: CELL, region: REGION, externalId: EXTERNAL_ID, omniDomainUrl: "http://insecure.example" },
        ]),
      },
    });
    expect(() => addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toThrow(/must be an https URL/);
  });
});

describe("Phase 29 — external inventory reader", () => {
  const stack = new AgentFactoryPortalExternalReaderStack(withNag(new App()), "External", {
    env: { account: CELL, region: REGION },
    environment: "nonprod",
    trustedAccountId: EXTERNAL,
    trustedPrincipalArn: `arn:aws:iam::${EXTERNAL}:role/inventory-connector`,
    externalId: EXTERNAL_ID,
    sourceIpv4Cidrs: ["198.51.100.10/32"],
  });
  const template = Template.fromStack(stack);
  const statements = statementsOfRole(template, "AgenticAI-ExternalInventoryReader-nonprod");

  it("does not read a Runtime's configuration, which holds its environment variables", () => {
    expect(PORTAL_EXTERNAL_READER_AGENTCORE_ACTIONS).not.toContain("bedrock-agentcore:GetAgentRuntime");
    expect(actions(statements)).not.toContain("bedrock-agentcore:GetAgentRuntime");
  });

  it("reads inventory and metrics and nothing else", () => {
    expect(actions(statements).sort()).toEqual(
      [...PORTAL_EXTERNAL_READER_AGENTCORE_ACTIONS, ...PORTAL_EXTERNAL_READER_METRIC_ACTIONS].sort(),
    );
    for (const action of actions(statements)) {
      expect(action).toMatch(/:(Get|List)/);
      expect(action).not.toMatch(/Invoke|Delete|Update|Create|Put|Memory|Session|Policy/);
    }
    expect(actions(statements).some((a) => a.startsWith("bedrock:") || a.startsWith("logs:") || a.startsWith("s3:"))).toBe(false);
  });

  it("is assumed with an external id, by the named principal, from the named addresses", () => {
    template.hasResourceProperties("AWS::IAM::Role", {
      RoleName: "AgenticAI-ExternalInventoryReader-nonprod",
      AssumeRolePolicyDocument: {
        Statement: [
          Match.objectLike({
            Action: "sts:AssumeRole",
            Principal: { AWS: `arn:aws:iam::${EXTERNAL}:role/inventory-connector` },
            Condition: {
              StringEquals: { "sts:ExternalId": EXTERNAL_ID },
              IpAddress: { "aws:SourceIp": ["198.51.100.10/32"] },
            },
          }),
        ],
      },
    });
    template.resourceCountIs("AWS::IAM::AccessKey", 0);
    template.resourceCountIs("AWS::IAM::User", 0);
  });

  it("refuses a principal outside the trusted account and a malformed address", () => {
    const base = {
      env: { account: CELL, region: REGION },
      environment: "nonprod" as const,
      trustedAccountId: EXTERNAL,
      externalId: EXTERNAL_ID,
    };
    expect(
      () =>
        new AgentFactoryPortalExternalReaderStack(new App(), "BadPrincipal", {
          ...base,
          trustedPrincipalArn: `arn:aws:iam::${PLATFORM}:role/someone-else`,
        }),
    ).toThrow(/must belong to trustedAccountId/);
    expect(
      () => new AgentFactoryPortalExternalReaderStack(new App(), "BadCidr", { ...base, sourceIpv4Cidrs: ["anywhere"] }),
    ).toThrow(/not an IPv4 CIDR/);
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 29 — organization discovery Registry stage", () => {
  it("turns on organization-scoped auto-detection and publishes its id and ARN", () => {
    const app = new App({ context: { "agenticai/portalAccountId": PLATFORM } });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal-discovery-registry", REGION)).toBe(true);
    const template = Template.fromStack(app.node.findChild("AgenticAI-AgentFactoryPortal-DiscoveryRegistry") as Stack);
    template.hasResourceProperties("AWS::AgentRegistry::Registry", {
      Name: "agenticai-discovery-v1",
      AutoDetectionEnabled: true,
      AutoDetectionScope: "ORGANIZATION",
    });
    template.hasResourceProperties("AWS::SSM::Parameter", { Name: "/agenticai/registry/discovery/v1/id" });
  });
});

/** An ARN as the template writes it: a plain string, a join around the partition, or a reference to a stack resource. */
function arnOf(value: unknown): string {
  if (typeof value === "string") return value;
  return (value as Record<string, unknown>)["Fn::Join"] ? resolveJoin(value) : JSON.stringify(value);
}

const resourcesOf = (statement: Statement): string[] =>
  (Array.isArray(statement.Resource) ? statement.Resource : [statement.Resource]).map(arnOf);

const CONTAINMENT_TARGET_ARN = `arn:aws:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-nonprod`;
const SWEEP_TARGET_ARN = `arn:aws:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-Sweep-nonprod`;
const OTHER_CELL = "555555555555";

describe("Phase 29 — sweeper role (Platform account)", () => {
  // Two cells that deployed containment (one of them twice, for two agents) and one that did not.
  const stack = portal([
    cell({ containment: true }),
    cell({ agentId: "second-agent", containment: true }),
    cell({ tenantId: "ws2", accountId: OTHER_CELL }),
  ]);
  const template = Template.fromStack(stack);
  const json = template.toJSON() as {
    Resources: Record<string, { Type: string; Properties: Record<string, unknown> }>;
    Outputs: Record<string, { Value: unknown }>;
  };
  const of = (type: string): Array<[string, Record<string, unknown>]> =>
    Object.entries(json.Resources)
      .filter(([, r]) => r.Type === type)
      .map(([id, r]) => [id, r.Properties]);
  const functionOf = (handler: string): Record<string, unknown> =>
    of("AWS::Lambda::Function").find(([, f]) => f.Handler === handler)![1];
  const sweeper = statementsOfRole(template, "AgenticAI-PortalContainment-Sweeper-nonprod");
  const containment = statementsOfRole(template, "AgenticAI-PortalContainment-nonprod");
  const roleRef = (roleName: string): string => {
    const [id] = Object.keys(template.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } }));
    return JSON.stringify({ "Fn::GetAtt": [id, "Arn"] });
  };
  const sweeperRef = roleRef("AgenticAI-PortalContainment-Sweeper-nonprod");
  const containmentRef = roleRef("AgenticAI-PortalContainment-nonprod");

  it("gives the sweeper function a role that is not the containment function's", () => {
    expect(portalSweeperRoleName("nonprod")).toBe("AgenticAI-PortalContainment-Sweeper-nonprod");
    expect(JSON.stringify(functionOf("sweep_handler.handler").Role)).toBe(sweeperRef);
    expect(JSON.stringify(functionOf("containment_handler.handler").Role)).toBe(containmentRef);
    expect(sweeperRef).not.toBe(containmentRef);
    // Only AWS Lambda assumes it, and no other function runs with it.
    template.hasResourceProperties("AWS::IAM::Role", {
      RoleName: "AgenticAI-PortalContainment-Sweeper-nonprod",
      AssumeRolePolicyDocument: {
        Statement: [{ Action: "sts:AssumeRole", Effect: "Allow", Principal: { Service: "lambda.amazonaws.com" } }],
      },
    });
    expect(of("AWS::Lambda::Function").filter(([, f]) => JSON.stringify(f.Role) === sweeperRef)).toHaveLength(1);
    // Its permissions come from one managed policy: no inline policy, no AWS managed policy.
    const [, role] = of("AWS::IAM::Role").find(([, r]) => r.RoleName === "AgenticAI-PortalContainment-Sweeper-nonprod")!;
    expect(role.ManagedPolicyArns).toBeUndefined();
    expect(role.Policies).toBeUndefined();
    expect(of("AWS::IAM::Policy").filter(([, p]) => JSON.stringify(p.Roles).includes("SweeperRole"))).toHaveLength(0);
    expect(json.Outputs.PortalSweeperRoleArn.Value).toEqual(JSON.parse(sweeperRef));
    // The function is created after its permissions.
    const [sweeperId] = Object.entries(json.Resources).find(([, r]) => r.Properties?.Handler === "sweep_handler.handler")!;
    const dependsOn = (json.Resources[sweeperId] as unknown as { DependsOn: string[] }).DependsOn;
    expect(dependsOn.some((id) => id.includes("SweeperPolicy"))).toBe(true);
  });

  it("holds exactly its logs, tracing, the cells' sweep target roles, three queue actions and the audit trail", () => {
    expect(actions(sweeper).sort()).toEqual(
      [
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "xray:PutTraceSegments",
        "xray:PutTelemetryRecords",
        "sts:AssumeRole",
        "sqs:ReceiveMessage",
        "sqs:DeleteMessage",
        "sqs:GetQueueAttributes",
        "dynamodb:Query",
        "dynamodb:PutItem",
      ].sort(),
    );
    expect(sweeper.map((s) => s.Sid).sort()).toEqual(
      ["AssumeCellSweepTarget", "AuditTrailRead", "AuditTrailWrite", "SweepQueueReceive", "Tracing", "WriteOwnLogs"].sort(),
    );
    // Exactly the sweep target role of each cell that deployed containment, once per account.
    const assume = sweeper.filter((s) => actions([s]).includes("sts:AssumeRole"));
    expect(assume).toHaveLength(1);
    expect(resourcesOf(assume[0])).toEqual([SWEEP_TARGET_ARN]);
    expect(portalSweepTargetRoleName("nonprod")).toBe("AgenticAI-PortalContainmentTarget-Sweep-nonprod");
    // Its own log group, not the containment function's.
    const logs = JSON.stringify(sweeper.find((s) => s.Sid === "WriteOwnLogs")!.Resource);
    expect(logs).toContain("SweeperLogs");
    expect(logs).not.toContain("ContainmentLogs");
    // Only the X-Ray statement is on every resource.
    expect(sweeper.filter((s) => JSON.stringify(s.Resource) === '"*"').map((s) => s.Sid)).toEqual(["Tracing"]);
  });

  it("cannot reach a containment target role, send a sweep message or touch a Registry", () => {
    const everything = JSON.stringify(sweeper.map((s) => resourcesOf(s)));
    expect(everything).not.toContain(CONTAINMENT_TARGET_ARN);
    // The cell that did not deploy containment is not reachable under either role name.
    expect(everything).not.toContain(OTHER_CELL);
    for (const action of actions(sweeper)) {
      expect(action).not.toBe("sqs:SendMessage");
      expect(action).not.toMatch(/^sqs:(Purge|ChangeMessageVisibility|SetQueueAttributes|DeleteQueue|AddPermission)/);
      expect(action).not.toMatch(/^(agent-registry|bedrock-agentcore|iam|lambda):/);
    }
    // The positive twin: the role the sweeper may not assume is exactly the one the containment
    // function may, in the same template.
    const containmentAssume = containment.find((s) => s.Sid === "AssumeCellContainmentTarget")!;
    expect(resourcesOf(containmentAssume)).toEqual([CONTAINMENT_TARGET_ARN]);
  });

  it("leaves the containment role sending only, with no hold on the sweeper's log group or its cell role", () => {
    const onQueue = containment.filter((s) => actions([s]).some((a) => a.startsWith("sqs:")));
    expect(onQueue).toHaveLength(1);
    expect(actions(onQueue)).toEqual(["sqs:SendMessage"]);
    expect([...PORTAL_CONTAINMENT_QUEUE_ACTIONS]).toEqual(["sqs:SendMessage"]);
    expect([...PORTAL_SWEEPER_QUEUE_ACTIONS].sort()).toEqual(
      ["sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ReceiveMessage"].sort(),
    );
    // The two roles hold the same queue and share no action on it.
    const sweeperQueue = sweeper.find((s) => s.Sid === "SweepQueueReceive")!;
    expect(sweeperQueue.Resource).toEqual(onQueue[0].Resource);
    expect(actions([sweeperQueue]).filter((a) => actions(onQueue).includes(a))).toEqual([]);
    // It writes its own log group only.
    expect(containment.some((s) => s.Sid === "WriteSweeperLogs")).toBe(false);
    const logStatements = containment.filter((s) => actions([s]).some((a) => a.startsWith("logs:")));
    expect(logStatements.map((s) => s.Sid)).toEqual(["WriteOwnLogs"]);
    expect(JSON.stringify(logStatements[0].Resource)).toContain("ContainmentLogs");
    expect(JSON.stringify(logStatements[0].Resource)).not.toContain("SweeperLogs");
    // It cannot assume the sweeper's role in a cell.
    const assume = containment.filter((s) => actions([s]).includes("sts:AssumeRole"));
    expect(assume).toHaveLength(1);
    expect(resourcesOf(assume[0])).not.toContain(SWEEP_TARGET_ARN);
    expect(resourcesOf(assume[0])).toEqual([CONTAINMENT_TARGET_ARN]);
  });

  it("splits the queue's messages in the queue policy: one role sends, the other takes, nobody purges", () => {
    type QueueStatement = {
      Sid?: string;
      Effect: string;
      Action: string | string[];
      Principal: unknown;
      Resource: unknown;
      Condition?: Record<string, Record<string, unknown>>;
    };
    const [queueId] = of("AWS::SQS::Queue").find(([, q]) => q.RedrivePolicy !== undefined)!;
    const document = of("AWS::SQS::QueuePolicy").find(([, p]) => JSON.stringify(p.Queues).includes(queueId))![1]
      .PolicyDocument as { Statement: QueueStatement[] };
    const denies = document.Statement.filter((s) => s.Sid !== undefined && s.Effect === "Deny" && !JSON.stringify(s).includes("aws:SecureTransport"));
    expect(denies.map((s) => s.Sid).sort()).toEqual(
      ["NobodyPurges", "OnlyTheContainmentFunctionSends", "OnlyTheSweeperTakesMessages"].sort(),
    );
    // The statement of the earlier design, which let one role do everything, is gone.
    expect(document.Statement.some((s) => s.Sid === "OnlyTheContainmentRoleHandlesMessages")).toBe(false);
    // Nothing in the queue policy allows anything: the roles' own policies do that.
    expect(document.Statement.every((s) => s.Effect === "Deny")).toBe(true);
    const list = (s: QueueStatement): string[] => (Array.isArray(s.Action) ? [...s.Action] : [s.Action]).sort();
    const bySid = (sid: string): QueueStatement => denies.find((s) => s.Sid === sid)!;
    for (const statement of denies) {
      expect(statement.Principal).toEqual({ AWS: "*" });
      expect(JSON.stringify(statement.Resource)).toContain(queueId);
    }

    const send = bySid("OnlyTheContainmentFunctionSends");
    expect(list(send)).toEqual([...PORTAL_SWEEP_SEND_ACTIONS].sort());
    expect(list(send)).toEqual(["sqs:SendMessage"]);
    expect(Object.keys(send.Condition!)).toEqual(["ArnNotEquals"]);
    expect(JSON.stringify(send.Condition!.ArnNotEquals)).toBe(`{"aws:PrincipalArn":${containmentRef}}`);

    const take = bySid("OnlyTheSweeperTakesMessages");
    expect(list(take)).toEqual([...PORTAL_SWEEP_TAKE_ACTIONS].sort());
    expect(list(take)).toEqual(["sqs:ChangeMessageVisibility", "sqs:DeleteMessage", "sqs:ReceiveMessage"]);
    expect(Object.keys(take.Condition!)).toEqual(["ArnNotEquals"]);
    // The Deny leaves out the sweeper role, and the containment role beside it: on the upgrade
    // of a portal whose sweeper still runs under the containment role, the event source mapping
    // polls with that role until the function has switched, and a refused poll deactivates it.
    expect(JSON.stringify(take.Condition!.ArnNotEquals)).toBe(`{"aws:PrincipalArn":[${sweeperRef},${containmentRef}]}`);
    // Being left out of a Deny allows nothing. The queue policy allows nothing (asserted above),
    // and the containment role's own policy holds no action of the take statement.
    for (const action of list(take)) expect(actions(containment)).not.toContain(action);
    expect(actions(containment).filter((a) => a.startsWith("sqs:"))).toEqual(["sqs:SendMessage"]);
    // Twin: the sweeper's own policy does hold the two it polls with.
    expect(actions(sweeper)).toEqual(expect.arrayContaining(["sqs:ReceiveMessage", "sqs:DeleteMessage"]));

    // The sweeper is not the exception in the send statement: it can never schedule a sweep.
    expect(JSON.stringify(send)).not.toContain(sweeperRef);

    // Purging is denied to every principal, the two functions included: no condition at all.
    const purge = bySid("NobodyPurges");
    expect(list(purge)).toEqual([...PORTAL_SWEEP_PURGE_ACTIONS]);
    expect(list(purge)).toEqual(["sqs:PurgeQueue"]);
    expect(purge.Condition).toBeUndefined();

    // Every message action is in exactly one of the three statements.
    const all = denies.flatMap(list);
    expect(new Set(all).size).toBe(all.length);
    // The event source mapping polls with the sweeper function's role, the one the take statement exempts.
    const [mapping] = of("AWS::Lambda::EventSourceMapping");
    const [sweeperId] = of("AWS::Lambda::Function").find(([, f]) => f.Handler === "sweep_handler.handler")!;
    expect(JSON.stringify(mapping[1].FunctionName)).toContain(sweeperId);
  });

  it("orders an upgrade so that the event source mapping is never refused a poll", () => {
    type Node = { Type: string; Properties?: Record<string, unknown>; DependsOn?: string[] };
    const resources = json.Resources as unknown as Record<string, Node>;
    const idOf = (type: string, where: (properties: Record<string, unknown>) => boolean): string => {
      const found = Object.entries(resources).filter(([, r]) => r.Type === type && where(r.Properties ?? {}));
      expect(found).toHaveLength(1);
      return found[0][0];
    };
    const roleId = (name: string): string => idOf("AWS::IAM::Role", (p) => p.RoleName === name);
    const policyOf = (role: string): string =>
      idOf("AWS::IAM::ManagedPolicy", (p) => JSON.stringify(p.Roles) === JSON.stringify([{ Ref: role }]));
    const sweeperRole = roleId("AgenticAI-PortalContainment-Sweeper-nonprod");
    const containmentRole = roleId("AgenticAI-PortalContainment-nonprod");
    const sweeperPolicy = policyOf(sweeperRole);
    const containmentPolicy = policyOf(containmentRole);
    const sweeperFunction = idOf("AWS::Lambda::Function", (p) => p.Handler === "sweep_handler.handler");
    const containmentFunction = idOf("AWS::Lambda::Function", (p) => p.Handler === "containment_handler.handler");
    const queue = idOf("AWS::SQS::Queue", (p) => p.RedrivePolicy !== undefined);
    const queuePolicy = idOf("AWS::SQS::QueuePolicy", (p) => JSON.stringify(p.Queues).includes(queue));
    const mapping = idOf("AWS::Lambda::EventSourceMapping", () => true);

    // What CloudFormation finishes before it touches a resource: DependsOn, and everything the
    // resource refers to.
    const direct = (id: string): Set<string> => {
      const found = new Set<string>(resources[id].DependsOn ?? []);
      const walk = (value: unknown): void => {
        if (Array.isArray(value)) value.forEach(walk);
        else if (value !== null && typeof value === "object") {
          for (const [key, inner] of Object.entries(value)) {
            if (key === "Ref" && typeof inner === "string" && inner in resources) found.add(inner);
            else if (key === "Fn::GetAtt" && Array.isArray(inner) && String(inner[0]) in resources) found.add(String(inner[0]));
            else walk(inner);
          }
        }
      };
      walk(resources[id].Properties);
      return found;
    };
    const before = (id: string): Set<string> => {
      const seen = new Set<string>();
      const queueOf = [...direct(id)];
      while (queueOf.length > 0) {
        const next = queueOf.pop()!;
        if (seen.has(next)) continue;
        seen.add(next);
        queueOf.push(...direct(next));
      }
      return seen;
    };

    // 1. The queue policy waits for the sweeper role (it names it), and for nothing that would
    //    make it wait for the function: it is in place before the function switches roles.
    expect(direct(queuePolicy)).toEqual(new Set([queue, sweeperRole, containmentRole]));
    expect(before(queuePolicy).has(sweeperFunction)).toBe(false);
    // 2. The sweeper function switches to its role only after that role's policy and the queue
    //    policy that leaves the role out of the Deny.
    expect(resources[sweeperFunction].DependsOn).toEqual(expect.arrayContaining([sweeperPolicy, queuePolicy]));
    expect(before(sweeperFunction).has(sweeperRole)).toBe(true);
    // 3. The containment role, which an upgraded portal's mapping still polls with, loses the
    //    receive actions only after the function has switched, and after the mapping.
    expect(resources[containmentPolicy].DependsOn).toEqual(expect.arrayContaining([sweeperFunction, mapping]));
    expect(before(containmentPolicy).has(queuePolicy)).toBe(true);
    expect(before(containmentPolicy).has(sweeperPolicy)).toBe(true);
    // The order has no cycle: nothing the sweeper needs waits for the containment policy.
    for (const id of [sweeperFunction, sweeperPolicy, sweeperRole, queuePolicy, queue, mapping]) {
      expect(before(id).has(containmentPolicy)).toBe(false);
      expect(before(id).has(containmentFunction)).toBe(false);
      expect(before(id).has(id)).toBe(false);
    }
    expect(before(containmentPolicy).has(containmentPolicy)).toBe(false);
    // The containment function still starts after its own policy, as before.
    expect(resources[containmentFunction].DependsOn).toEqual(expect.arrayContaining([containmentPolicy]));

    // The mapping polls for the sweeper function, starts after it, and is never created switched
    // off. Nothing in it changes on an upgrade, so CloudFormation would not switch it back on:
    // that is why no step above may refuse a poll.
    const properties = resources[mapping].Properties!;
    expect(properties.FunctionName).toEqual({ Ref: sweeperFunction });
    expect(JSON.stringify(properties.EventSourceArn)).toContain(queue);
    expect(properties.Enabled).not.toBe(false);
    expect(before(mapping).has(queuePolicy)).toBe(true);
    expect(before(mapping).has(sweeperPolicy)).toBe(true);

    // Twins: the registration functions' policies wait for nothing of the sweeper's, and a
    // portal without a containment cell has none of this.
    for (const name of ["AgenticAI-RegistryRegistrar-nonprod", "AgenticAI-RegistryApprover-nonprod"]) {
      expect(resources[policyOf(roleId(name))].DependsOn ?? []).toEqual([]);
    }
  });

  it("lets the sweeper write only its own partition of the audit table, and both functions read both", () => {
    const keys = (statement: Statement): unknown =>
      (statement.Condition as Record<string, Record<string, unknown>>)["ForAllValues:StringLike"]["dynamodb:LeadingKeys"];
    const statementFor = (statements: Statement[], action: string): Statement => {
      const found = statements.filter((s) => actions([s]).includes(action));
      expect(found).toHaveLength(1);
      // One action per statement: a write key can never be read as covering a read, or the reverse.
      expect(actions(found)).toEqual([action]);
      return found[0];
    };
    expect([...PORTAL_SWEEPER_AUDIT_KEYS]).toEqual(["SWEEP#*"]);
    expect([...PORTAL_CONTAINMENT_AUDIT_KEYS]).toEqual(["CONTAINMENT#*"]);
    expect([...PORTAL_SWEEPER_AUDIT_READ_KEYS]).toEqual(["CONTAINMENT#*", "SWEEP#*"]);
    expect([...PORTAL_CONTAINMENT_AUDIT_READ_KEYS]).toEqual(["CONTAINMENT#*", "SWEEP#*"]);

    // The sweeper cannot write the events that decide who holds a containment.
    expect(keys(statementFor(sweeper, "dynamodb:PutItem"))).toEqual(["SWEEP#*"]);
    // The containment function cannot write anything under SWEEP#: no sweep claim and no event
    // in the sweeper's partition. That is all IAM can say. An item under CONTAINMENT# whose
    // `action` says `sweep` is still read as a sweep of the time before the split, and a
    // DynamoDB policy cannot tell it from a containment event: the only condition on a write
    // is the leading key (asserted below), and there is none on the sort key or on a value.
    expect(keys(statementFor(containment, "dynamodb:PutItem"))).toEqual(["CONTAINMENT#*"]);
    // Both read a Runtime's whole history.
    expect(keys(statementFor(sweeper, "dynamodb:Query"))).toEqual(["CONTAINMENT#*", "SWEEP#*"]);
    expect(keys(statementFor(containment, "dynamodb:Query"))).toEqual(["CONTAINMENT#*", "SWEEP#*"]);

    // No statement on the table lacks the leading-key condition, names another table action,
    // or reaches a registration's history.
    for (const statements of [sweeper, containment]) {
      const onTable = statements.filter((s) => actions([s]).some((a) => a.startsWith("dynamodb:")));
      expect(onTable).toHaveLength(2);
      for (const statement of onTable) {
        expect(Object.keys(statement.Condition as object)).toEqual(["ForAllValues:StringLike"]);
        expect(JSON.stringify(keys(statement))).not.toMatch(/RECORD#|REVIEWS|"\*"/);
        for (const action of actions([statement])) expect(["dynamodb:PutItem", "dynamodb:Query"]).toContain(action);
      }
    }
    // The registration functions keep their one statement and their own partitions.
    const registrar = statementsOfRole(template, "AgenticAI-RegistryRegistrar-nonprod").filter((s) =>
      actions([s]).some((a) => a.startsWith("dynamodb:")),
    );
    expect(registrar.map((s) => s.Sid)).toEqual(["AuditTrail"]);
    expect(JSON.stringify(registrar[0].Condition)).not.toMatch(/SWEEP#|CONTAINMENT#/);
  });

  it("tells every function which role the sweeper assumes in a cell, and only for a cell with containment", () => {
    const cellsOf = (handler: string): Array<Record<string, unknown>> => {
      const raw = (functionOf(handler).Environment as { Variables: Record<string, unknown> }).Variables.PORTAL_CELLS;
      return JSON.parse(typeof raw === "string" ? raw : resolveJoin(raw)) as Array<Record<string, unknown>>;
    };
    for (const handler of ["sweep_handler.handler", "containment_handler.handler", "handler.handler"]) {
      const [contained, second, other] = cellsOf(handler);
      expect(contained.sweepRoleArn).toBe(SWEEP_TARGET_ARN);
      expect(second.sweepRoleArn).toBe(SWEEP_TARGET_ARN);
      // The containment role's entry is unchanged.
      expect(contained.containmentRoleArn).toBe(CONTAINMENT_TARGET_ARN);
      expect(other.sweepRoleArn).toBeUndefined();
      expect(other.containmentRoleArn).toBeUndefined();
    }
    // The sweeper's environment is the same five variables as before: the role is in PORTAL_CELLS.
    const variables = (functionOf("sweep_handler.handler").Environment as { Variables: Record<string, unknown> }).Variables;
    expect(Object.keys(variables).sort()).toEqual(
      ["PORTAL_ACTION_ROLE", "PORTAL_AUDIT_TABLE", "PORTAL_CELLS", "PORTAL_ENV", "PORTAL_REGISTRY_REGION"].sort(),
    );
    // In another partition the role follows the partition, as the containment role does.
    const [china] = portalCellsEnvironment([cell({ containment: true })], "prod", "aws-cn");
    expect(china.sweepRoleArn).toBe(`arn:aws-cn:iam::${CELL}:role/AgenticAI-PortalContainmentTarget-Sweep-prod`);
    expect(portalCellsEnvironment([cell()], "prod", "aws-cn")[0].sweepRoleArn).toBeUndefined();
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 29 — sweep target role (Workstream cell)", () => {
  const stack = new AgentFactoryPortalContainmentStack(withNag(new App()), "TargetAndSweep", {
    env: { account: CELL, region: REGION },
    environment: "nonprod",
    platformAccountId: PLATFORM,
    externalId: EXTERNAL_ID,
  });
  const template = Template.fromStack(stack);
  const sweep = statementsOfRole(template, "AgenticAI-PortalContainmentTarget-Sweep-nonprod");
  type Trust = { Action: string; Effect: string; Principal: unknown; Condition: Record<string, Record<string, unknown>> };
  const trustOf = (source: Template, roleName: string): Trust[] => {
    const [role] = Object.values(source.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } }));
    return (role as { Properties: { AssumeRolePolicyDocument: { Statement: Trust[] } } }).Properties.AssumeRolePolicyDocument
      .Statement;
  };

  it("is the second of exactly two roles the containment stage deploys, each with one policy and an output", () => {
    template.resourceCountIs("AWS::IAM::Role", 2);
    template.resourceCountIs("AWS::IAM::ManagedPolicy", 2);
    template.resourceCountIs("AWS::IAM::Policy", 0);
    const names = Object.values(template.findResources("AWS::IAM::Role")).map(
      (r) => (r as { Properties: { RoleName: string } }).Properties.RoleName,
    );
    expect(names.sort()).toEqual([portalContainmentTargetRoleName("nonprod"), portalSweepTargetRoleName("nonprod")].sort());
    expect(Object.keys(template.findOutputs("*")).sort()).toEqual(["PortalContainmentTargetRoleArn", "PortalSweepTargetRoleArn"]);
  });

  it("holds exactly three actions on this cell's Runtimes, and the read that finds sessions", () => {
    expect([...PORTAL_SWEEP_TARGET_ACTIONS].sort()).toEqual([
      "bedrock-agentcore:GetResourcePolicy",
      "bedrock-agentcore:ListAgentRuntimeEndpoints",
      "bedrock-agentcore:StopRuntimeSession",
    ]);
    const runtime = sweep.find((s) => s.Sid === "SweepRuntimes")!;
    expect(actions([runtime]).sort()).toEqual([...PORTAL_SWEEP_TARGET_ACTIONS].sort());
    expect(JSON.stringify(runtime.Resource)).toContain(`:bedrock-agentcore:${REGION}:${CELL}:runtime/*`);
    expect(JSON.stringify(runtime.Resource)).not.toMatch(/gateway|memory|"\*"/);
    expect(actions(sweep).sort()).toEqual([...PORTAL_SWEEP_TARGET_ACTIONS, "logs:DescribeLogStreams"].sort());
    expect(sweep.map((s) => s.Sid).sort()).toEqual(["FindRuntimeSessionStreams", "SweepRuntimes"]);
    const streams = sweep.find((s) => s.Sid === "FindRuntimeSessionStreams")!;
    expect(JSON.stringify(streams.Resource)).toContain(`:logs:${REGION}:${CELL}:log-group:/aws/bedrock-agentcore/runtimes/*`);
    expect(JSON.stringify(streams.Resource)).not.toContain("log-group:*");
  });

  it("cannot write or delete a resource policy or read a tag, which the containment target beside it can", () => {
    for (const action of actions(sweep)) {
      expect(action).not.toMatch(/:(PutResourcePolicy|DeleteResourcePolicy|ListTagsForResource)$/);
      expect(action).not.toMatch(/:(Invoke|Update|Create|Delete|Put|Tag|Untag|ListSessions)/);
      expect(action).not.toMatch(/^logs:(GetLogEvents|FilterLogEvents|GetLogRecord|StartLiveTail|StartQuery|GetQueryResults)/);
      expect(action.startsWith("bedrock-agentcore:") || action.startsWith("logs:")).toBe(true);
    }
    // Every action of the sweep target is one the containment target also holds: it is a subset.
    const containment = actions(statementsOfRole(template, "AgenticAI-PortalContainmentTarget-nonprod"));
    for (const action of actions(sweep)) expect(containment).toContain(action);
    // The positive twin, in the same stack: the three actions the sweep role lacks are on the
    // containment target, unchanged.
    for (const action of [
      "bedrock-agentcore:PutResourcePolicy",
      "bedrock-agentcore:DeleteResourcePolicy",
      "bedrock-agentcore:ListTagsForResource",
    ]) {
      expect(containment).toContain(action);
      expect(actions(sweep)).not.toContain(action);
    }
    expect(containment.sort()).toEqual([...PORTAL_CONTAINMENT_TARGET_ACTIONS, "logs:DescribeLogStreams"].sort());
  });

  it("trusts only the portal sweeper role, with the cell's external id", () => {
    const trust = trustOf(template, "AgenticAI-PortalContainmentTarget-Sweep-nonprod");
    expect(trust).toHaveLength(1);
    expect(trust[0].Action).toBe("sts:AssumeRole");
    expect(trust[0].Effect).toBe("Allow");
    expect(arnOf((trust[0].Principal as { AWS: unknown }).AWS)).toBe(`arn:aws:iam::${PLATFORM}:root`);
    expect(Object.keys(trust[0].Condition).sort()).toEqual(["ArnEquals", "StringEquals"]);
    expect(arnOf(trust[0].Condition.ArnEquals["aws:PrincipalArn"])).toBe(
      `arn:aws:iam::${PLATFORM}:role/AgenticAI-PortalContainment-Sweeper-nonprod`,
    );
    expect(trust[0].Condition.StringEquals).toEqual({ "sts:ExternalId": EXTERNAL_ID });
  });

  it("leaves the containment target's trust as it was: the containment role only, never the sweeper", () => {
    const trust = trustOf(template, "AgenticAI-PortalContainmentTarget-nonprod");
    expect(trust).toHaveLength(1);
    expect(Object.keys(trust[0].Condition).sort()).toEqual(["ArnEquals", "StringEquals"]);
    // An exact ARN, compared whole: the sweeper role's name starts with the containment role's
    // name, and a pattern here would let it in.
    const caller = arnOf(trust[0].Condition.ArnEquals["aws:PrincipalArn"]);
    expect(caller).toBe(`arn:aws:iam::${PLATFORM}:role/${portalContainmentRoleName("nonprod")}`);
    expect(caller).not.toMatch(/[*?]/);
    expect(caller).not.toContain("Sweeper");
    expect(trust[0].Condition.StringEquals).toEqual({ "sts:ExternalId": EXTERNAL_ID });
    for (const roleName of ["AgenticAI-PortalContainmentTarget-nonprod", "AgenticAI-PortalContainmentTarget-Sweep-nonprod"]) {
      const text = JSON.stringify(trustOf(template, roleName));
      expect(text).not.toMatch(/ArnLike|StringLike/);
    }
  });

  it("can query the spans log group only when the cell asks for that source of session ids", () => {
    expect(actions(sweep).some((a) => a === "logs:StartQuery" || a === "logs:GetQueryResults")).toBe(false);
    const optIn = new AgentFactoryPortalContainmentStack(withNag(new App()), "SweepWithSpans", {
      env: { account: CELL, region: REGION },
      environment: "nonprod",
      platformAccountId: PLATFORM,
      externalId: EXTERNAL_ID,
      spanSessionDiscovery: true,
      spansLogGroupNames: ["custom/agent-spans"],
    });
    const withSpans = statementsOfRole(Template.fromStack(optIn), "AgenticAI-PortalContainmentTarget-Sweep-nonprod");
    expect(actions(withSpans).sort()).toEqual(
      [...PORTAL_SWEEP_TARGET_ACTIONS, "logs:DescribeLogStreams", "logs:StartQuery", "logs:GetQueryResults"].sort(),
    );
    const query = withSpans.find((s) => s.Sid === "FindRuntimeSessionsInSpans")!;
    expect(JSON.stringify(query.Resource)).toContain(`:logs:${REGION}:${CELL}:log-group:custom/agent-spans:*`);
    expect(JSON.stringify(query.Resource)).not.toContain("aws/spans");
    const results = withSpans.find((s) => s.Sid === "ReadSessionQueryResults")!;
    expect(results.Condition).toEqual({ StringEquals: { "aws:RequestedRegion": REGION } });
    // With the option it still holds no policy write and no tag read.
    expect(actions(withSpans).some((a) => /PutResourcePolicy|DeleteResourcePolicy|ListTagsForResource/.test(a))).toBe(false);
    expect(nagErrors(optIn)).toEqual([]);
  });

  it("is deployed by the containment stage, with the same context as before", () => {
    const context = {
      "agenticai/portalEnvironment": "prod",
      "agenticai/portalAccountId": PLATFORM,
      "agenticai/portalCellAccountId": CELL,
      "agenticai/portalExternalId": EXTERNAL_ID,
    };
    const staged = (extra: Record<string, string> = {}): Template => {
      const app = new App({ context: { ...context, ...extra } });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal-containment", REGION)).toBe(true);
      return Template.fromStack(app.node.findChild("AgenticAI-AgentFactoryPortal-Containment-prod") as Stack);
    };
    const plain = staged();
    plain.resourceCountIs("AWS::IAM::Role", 2);
    const trust = trustOf(plain, "AgenticAI-PortalContainmentTarget-Sweep-prod");
    expect(arnOf(trust[0].Condition.ArnEquals["aws:PrincipalArn"])).toBe(
      `arn:aws:iam::${PLATFORM}:role/AgenticAI-PortalContainment-Sweeper-prod`,
    );
    expect(actions(statementsOfRole(plain, "AgenticAI-PortalContainmentTarget-Sweep-prod")).sort()).toEqual(
      [...PORTAL_SWEEP_TARGET_ACTIONS, "logs:DescribeLogStreams"].sort(),
    );
    // The stage's spans option reaches both roles.
    const spans = staged({ "agenticai/portalContainmentSpans": "true" });
    for (const roleName of ["AgenticAI-PortalContainmentTarget-prod", "AgenticAI-PortalContainmentTarget-Sweep-prod"]) {
      expect(actions(statementsOfRole(spans, roleName))).toContain("logs:StartQuery");
    }
  });

  it("refuses a malformed platform account id or external id, and accepts well-formed ones", () => {
    const build = (platformAccountId: string, externalId: string): PortalSweepTargetRole =>
      new PortalSweepTargetRole(new Stack(new App(), "S", { env: { account: CELL, region: REGION } }), "Sweep", {
        environment: "nonprod",
        platformAccountId,
        externalId,
      });
    expect(() => build("12345", EXTERNAL_ID)).toThrow(/platformAccountId must be 12 digits/);
    expect(() => build(PLATFORM, "short")).toThrow(/externalId must be 16 to 128 characters/);
    expect(build(PLATFORM, EXTERNAL_ID).role).toBeDefined();
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 29 — the sweeper's role names and the scoped CloudFormation execution policies", () => {
  const renderer = path.join(__dirname, "..", "..", "pipelines", "bootstrap", "render-cfn-execution-policy.py");
  type Document = { Statement: Array<{ Sid: string; Action: string | string[]; Resource: string | string[] }> };
  const render = (role: string, account: string): Document => {
    const result = spawnSync("python3", [renderer, role, "--account-id", account, "--region", REGION], { encoding: "utf8" });
    expect(result.status).toBe(0);
    return JSON.parse(result.stdout) as Document;
  };
  const resources = (document: Document, sid: string): string[] => {
    const found = document.Statement.find((s) => s.Sid === sid)!.Resource;
    return Array.isArray(found) ? found : [found];
  };
  /** IAM's resource matching for these patterns: `*` is any run of characters, nothing else is special. */
  const covers = (patterns: string[], arn: string): boolean =>
    patterns.some((pattern) =>
      new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn),
    );
  const portalDocument = render("portal", PLATFORM);
  const cellDocument = render("portal-cell", CELL);
  const platformRole = (name: string): string => `arn:aws:iam::${PLATFORM}:role/${name}`;
  const cellRole = (name: string): string => `arn:aws:iam::${CELL}:role/${name}`;

  it("lets the portal stage create the sweeper role and pass it to AWS Lambda, with the policy as it was", () => {
    for (const environment of ["nonprod", "prod"] as const) {
      const arn = platformRole(portalSweeperRoleName(environment));
      expect(covers(resources(portalDocument, "ManagePortalRoles"), arn)).toBe(true);
      expect(covers(resources(portalDocument, "PassPortalRolesToLambda"), arn)).toBe(true);
    }
    // The patterns are the ones that were there before the sweeper had a role: nothing was added for it.
    expect(resources(portalDocument, "ManagePortalRoles")).toEqual([
      platformRole("AgenticAI-AgentFactoryPor*"),
      platformRole("AgenticAI-PortalApi-*"),
      platformRole("AgenticAI-RegistryRegistrar-*"),
      platformRole("AgenticAI-RegistryApprover-*"),
      platformRole("AgenticAI-PortalContainment-*"),
    ]);
    expect(JSON.stringify(portalDocument)).not.toContain("Sweeper-");
    expect(JSON.stringify(portalDocument).length).toBeLessThanOrEqual(6144);
  });

  it("lets the cell's containment stage create the sweep target role, with the policy as it was", () => {
    for (const environment of ["nonprod", "prod"] as const) {
      expect(covers(resources(cellDocument, "ManagePortalRoles"), cellRole(portalSweepTargetRoleName(environment)))).toBe(true);
    }
    expect(resources(cellDocument, "ManagePortalRoles")).toEqual([
      cellRole("AgenticAI-PortalFleetReader-*"),
      cellRole("AgenticAI-PortalContainmentTarget-*"),
      cellRole("AgenticAI-ExternalInventoryReader-*"),
      // Added for billed cost (phase 33): a role of its own, which no containment role is under.
      cellRole("AgenticAI-PortalCostReader-*"),
    ]);
    expect(JSON.stringify(cellDocument)).not.toContain("Sweep");
    // A cell's execution role still passes no role to anything.
    expect(cellDocument.Statement.flatMap((s) => (Array.isArray(s.Action) ? s.Action : [s.Action]))).not.toContain("iam:PassRole");
  });

  it("would refuse a name spelled without the hyphen, which is why the names are spelled as they are", () => {
    for (const name of ["AgenticAI-PortalContainmentSweeper-nonprod", "AgenticAI-PortalSweeper-nonprod"]) {
      expect(covers(resources(portalDocument, "ManagePortalRoles"), platformRole(name))).toBe(false);
      expect(covers(resources(portalDocument, "PassPortalRolesToLambda"), platformRole(name))).toBe(false);
    }
    for (const name of ["AgenticAI-PortalSweepTarget-nonprod", "AgenticAI-PortalContainmentSweepTarget-nonprod"]) {
      expect(covers(resources(cellDocument, "ManagePortalRoles"), cellRole(name))).toBe(false);
    }
    // The cell's policy does not reach the Platform account's role name pattern, or the reverse.
    expect(covers(resources(cellDocument, "ManagePortalRoles"), cellRole(portalSweeperRoleName("nonprod")))).toBe(false);
    expect(covers(resources(portalDocument, "ManagePortalRoles"), platformRole(portalSweepTargetRoleName("nonprod")))).toBe(false);
  });
});

const ALARM_TOPIC_ARN = `arn:aws:sns:${REGION}:${PLATFORM}:agenticai-portal-alarms-nonprod`;

type Synthesized = { Type: string; Properties: Record<string, unknown>; Metadata?: Record<string, unknown>; Condition?: string };

function synthesized(stack: Stack): Record<string, Synthesized> {
  return (Template.fromStack(stack).toJSON() as { Resources: Record<string, Synthesized> }).Resources;
}

function ofType(resources: Record<string, Synthesized>, type: string): Array<[string, Synthesized]> {
  return Object.entries(resources).filter(([, r]) => r.Type === type);
}

/** Rule ids suppressed on one resource (cdk-nag writes them into the resource metadata). */
function suppressedRules(resource: Synthesized): string[] {
  const nag = resource.Metadata?.cdk_nag as { rules_to_suppress?: Array<{ id: string }> } | undefined;
  return (nag?.rules_to_suppress ?? []).map((rule) => rule.id);
}

function portalWithAlarmTopic(alarmTopicArn: string | undefined): AgentFactoryPortalStack {
  return new AgentFactoryPortalStack(withNag(new App()), "Portal", {
    env: { account: PLATFORM, region: REGION },
    environment: "nonprod",
    identityProvider: "cognito",
    webAclArn: WEB_ACL,
    cells: [cell({ containment: true })],
    apiCodePath: apiCode,
    webDistPath: webDist,
    governedActions: { groupTenantMap: { "product-teams": ["ws1"] } },
    agentRegistry: AGENT_REGISTRY,
    alarmTopicArn,
    originSecretGeneration: 1,
  });
}

describe("Phase 29 — the sweep alarms and the operator's topic", () => {
  const withTopic = portalWithAlarmTopic(ALARM_TOPIC_ARN);
  const withoutTopic = portalWithAlarmTopic(undefined);
  const alarmsOf = (stack: Stack): Array<[string, Synthesized]> => ofType(synthesized(stack), "AWS::CloudWatch::Alarm");

  it("tells exactly the operator's topic when an alarm goes to ALARM, and nothing on the way back", () => {
    const alarms = alarmsOf(withTopic);
    expect(alarms.map(([id]) => id.replace(/[0-9A-F]{8}$/, "")).sort()).toEqual([
      "ActionsSweepBacklogAlarm",
      "ActionsSweepDeadLettersAlarm",
    ]);
    for (const [, alarm] of alarms) {
      expect(alarm.Properties.AlarmActions).toEqual([ALARM_TOPIC_ARN]);
      expect(alarm.Properties.OKActions).toBeUndefined();
      expect(alarm.Properties.InsufficientDataActions).toBeUndefined();
      expect(alarm.Properties.ActionsEnabled).not.toBe(false);
      // The rule is met, so nothing is suppressed for it.
      expect(suppressedRules(alarm)).not.toContain("NIST.800.53.R5-CloudWatchAlarmAction");
    }
    // The stack still creates no topic and no subscription.
    expect(ofType(synthesized(withTopic), "AWS::SNS::Topic")).toHaveLength(0);
    expect(ofType(synthesized(withTopic), "AWS::SNS::Subscription")).toHaveLength(0);
    expect(nagErrors(withTopic)).toEqual([]);
  });

  it("keeps both alarms without a topic, with no action and the reason written down", () => {
    const alarms = alarmsOf(withoutTopic);
    expect(alarms).toHaveLength(2);
    for (const [, alarm] of alarms) {
      expect(alarm.Properties.AlarmActions).toBeUndefined();
      expect(alarm.Properties.OKActions).toBeUndefined();
      expect(suppressedRules(alarm)).toContain("NIST.800.53.R5-CloudWatchAlarmAction");
    }
    expect(nagErrors(withoutTopic)).toEqual([]);
  });

  it("changes nothing but the alarm actions", () => {
    const strip = (stack: Stack): unknown =>
      Object.fromEntries(
        Object.entries(synthesized(stack)).map(([id, r]) => {
          const properties = { ...r.Properties };
          if (r.Type === "AWS::CloudWatch::Alarm") delete properties.AlarmActions;
          return [id, { Type: r.Type, Properties: properties }];
        }),
      );
    expect(strip(withTopic)).toEqual(strip(withoutTopic));
  });

  it("watches the dead-letter queue for one message and the sweep queue for an hour's wait", () => {
    const resources = synthesized(withTopic);
    const queues = ofType(resources, "AWS::SQS::Queue");
    const [sweepQueueId] = queues.find(([, q]) => q.Properties.RedrivePolicy !== undefined)!;
    const [deadLettersId] = queues.find(([, q]) => q.Properties.RedrivePolicy === undefined)!;
    const alarm = (prefix: string): Record<string, unknown> =>
      alarmsOf(withTopic).find(([id]) => id.startsWith(prefix))![1].Properties;
    expect(alarm("ActionsSweepDeadLettersAlarm")).toMatchObject({
      Namespace: "AWS/SQS",
      MetricName: "ApproximateNumberOfMessagesVisible",
      Dimensions: [{ Name: "QueueName", Value: { "Fn::GetAtt": [deadLettersId, "QueueName"] } }],
      Threshold: 1,
      Period: 60,
      ComparisonOperator: "GreaterThanOrEqualToThreshold",
      TreatMissingData: "notBreaching",
    });
    expect(alarm("ActionsSweepBacklogAlarm")).toMatchObject({
      Namespace: "AWS/SQS",
      MetricName: "ApproximateAgeOfOldestMessage",
      Dimensions: [{ Name: "QueueName", Value: { "Fn::GetAtt": [sweepQueueId, "QueueName"] } }],
      Threshold: PORTAL_SWEEP_BACKLOG_SECONDS,
      Period: 300,
      ComparisonOperator: "GreaterThanOrEqualToThreshold",
      TreatMissingData: "notBreaching",
    });
    expect(PORTAL_SWEEP_BACKLOG_SECONDS).toBe(3600);
  });

  it("sets a sweep aside after two failed deliveries, in a queue an operator can clear by hand", () => {
    const resources = synthesized(withTopic);
    const queues = ofType(resources, "AWS::SQS::Queue");
    expect(queues).toHaveLength(2);
    const [sweepQueueId, sweepQueue] = queues.find(([, q]) => q.Properties.RedrivePolicy !== undefined)!;
    const [deadLettersId, deadLetters] = queues.find(([, q]) => q.Properties.RedrivePolicy === undefined)!;
    expect(sweepQueue.Properties.RedrivePolicy).toEqual({
      deadLetterTargetArn: { "Fn::GetAtt": [deadLettersId, "Arn"] },
      maxReceiveCount: 2,
    });
    expect(deadLetters.Properties.MessageRetentionPeriod).toBe(14 * 24 * 3600);

    type QueueStatement = { Sid?: string; Effect: string; Action: string | string[]; Condition?: Record<string, unknown> };
    const statementsFor = (queueId: string): QueueStatement[] =>
      ofType(resources, "AWS::SQS::QueuePolicy")
        .filter(([, p]) => JSON.stringify(p.Properties.Queues).includes(queueId))
        .flatMap(([, p]) => (p.Properties.PolicyDocument as { Statement: QueueStatement[] }).Statement);
    const tlsOnly = (s: QueueStatement): boolean => JSON.stringify(s.Condition ?? {}).includes("aws:SecureTransport");

    // The sweep queue: the three statements that say who sends, who takes and that nobody purges.
    expect(
      statementsFor(sweepQueueId)
        .filter((s) => !tlsOnly(s))
        .map((s) => s.Sid)
        .sort(),
    ).toEqual(["NobodyPurges", "OnlyTheContainmentFunctionSends", "OnlyTheSweeperTakesMessages"]);
    // Twin, the dead-letter queue: nothing but the refusal of requests without TLS, so an
    // administrator can read a set-aside sweep and delete the one message that was handled.
    const deadLetterStatements = statementsFor(deadLettersId);
    expect(deadLetterStatements).toHaveLength(1);
    expect(deadLetterStatements.every(tlsOnly)).toBe(true);
    for (const action of ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:SendMessage", "sqs:PurgeQueue"]) {
      expect(deadLetterStatements.some((s) => !tlsOnly(s) && JSON.stringify(s.Action).includes(action))).toBe(false);
    }
  });

  it("takes the topic from context, in the portal's Region only", () => {
    const base = {
      "agenticai/portalEnvironment": "nonprod",
      "agenticai/portalAccountId": PLATFORM,
      "agenticai/portalWebAclArn": WEB_ACL,
      "agenticai/portalOriginSecretGeneration": 1,
      "agenticai/portalApiCodePath": apiCode,
      "agenticai/portalWebDistPath": webDist,
      "agenticai/portalGovernedActions": "true",
      "agenticai/portalGroupTenantMap": '{"product-teams":["ws1"]}',
      "agenticai/portalAgentRegistryId": AGENT_REGISTRY.id,
      "agenticai/portalAgentRegistryArn": AGENT_REGISTRY.arn,
      "agenticai/portalCells": JSON.stringify([
        { tenantId: "ws1", agentId: "a", accountId: CELL, region: REGION, externalId: EXTERNAL_ID, containment: true },
      ]),
    };
    for (const refused of [
      `arn:aws:sns:us-east-1:${PLATFORM}:agenticai-portal-alarms-nonprod`,
      `arn:aws:sqs:${REGION}:${PLATFORM}:agenticai-portal-alarms-nonprod`,
      "agenticai-portal-alarms-nonprod",
    ]) {
      expect(() =>
        addAgentFactoryPortalStage(new App({ context: { ...base, "agenticai/portalAlarmTopicArn": refused } }), "agent-factory-portal", REGION),
      ).toThrow(/must be an Amazon SNS topic ARN in eu-west-1/);
    }
    const app = new App({ context: { ...base, "agenticai/portalAlarmTopicArn": ALARM_TOPIC_ARN } });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
    const alarms = alarmsOf(app.node.findChild(portalStackName("nonprod")) as Stack);
    expect(alarms).toHaveLength(2);
    for (const [, alarm] of alarms) expect(alarm.Properties.AlarmActions).toEqual([ALARM_TOPIC_ARN]);
  });
});

describe("Phase 29 — example template for the operator's alarm topic", () => {
  const directory = path.join(__dirname, "..", "..", "examples", "agent-factory-portal-alarm-topic");
  const templateFile = path.join(directory, "template.yaml");
  const text = fs.readFileSync(templateFile, "utf8");
  // CloudFormation's own short forms (!Ref, !Sub, !If) are read by the include module.
  // The synthesizer adds nothing of its own, so what is asserted is the file an operator deploys.
  const stack = new Stack(new App(), "AlarmTopicExample", {
    synthesizer: new DefaultStackSynthesizer({ generateBootstrapVersionRule: false }),
  });
  new CfnInclude(stack, "Template", { templateFile });
  const template = Template.fromStack(stack).toJSON() as {
    Parameters: Record<string, Record<string, unknown>>;
    Conditions: Record<string, unknown>;
    Resources: Record<string, Synthesized>;
    Outputs: Record<string, { Value: unknown; Condition?: string }>;
  };
  type TopicStatement = {
    Sid: string;
    Effect: string;
    Principal: unknown;
    Action: string;
    Resource: unknown;
    Condition: Record<string, Record<string, unknown>>;
  };
  const statements = (id: string): TopicStatement[] =>
    (template.Resources[id].Properties.PolicyDocument as { Statement: TopicStatement[] }).Statement;

  it("asks for the environment, an optional key and an optional validation inbox", () => {
    expect(Object.keys(template.Parameters).sort()).toEqual(["Environment", "KmsKeyArn", "ValidationInbox"]);
    expect(template.Parameters.Environment.AllowedValues).toEqual(["nonprod", "prod"]);
    expect(template.Parameters.Environment.Default).toBeUndefined();
    expect(template.Parameters.KmsKeyArn.Default).toBe("");
    expect(template.Parameters.ValidationInbox).toMatchObject({ Default: "false", AllowedValues: ["true", "false"] });
    // The key parameter accepts nothing but an empty value or a key ARN.
    const pattern = new RegExp(String(template.Parameters.KmsKeyArn.AllowedPattern));
    expect(pattern.test("")).toBe(true);
    expect(pattern.test(`arn:aws:kms:${REGION}:${PLATFORM}:key/01234567-89ab-4cde-8f01-23456789abcd`)).toBe(true);
    expect(pattern.test("alias/aws/sns")).toBe(false);
    expect(pattern.test(`arn:aws:kms:${REGION}:${PLATFORM}:alias/aws/sns`)).toBe(false);
    // A multi-Region key is a customer managed key too: `mrk-` and 32 hexadecimal characters.
    const multiRegion = `arn:aws:kms:${REGION}:${PLATFORM}:key/mrk-1234abcd12ab34cd56ef1234567890ab`;
    expect(pattern.test(multiRegion)).toBe(true);
    expect(pattern.test(multiRegion.replace("arn:aws:", "arn:aws-us-gov:"))).toBe(true);
    for (const refused of [
      multiRegion.slice(0, -1),
      `${multiRegion}a`,
      multiRegion.replace("mrk-", "mrk"),
      multiRegion.replace("mrk-", "MRK-"),
      multiRegion.replace("1234abcd", "1234ABCD"),
      `arn:aws:kms:${REGION}:${PLATFORM}:key/------------------------------------`,
      `arn:aws:kms:${REGION}:${PLATFORM}:key/0123456789ab-4cde-8f01-23456789abcd-0123`,
      `${multiRegion}\n`,
    ]) {
      expect(pattern.test(refused)).toBe(false);
    }
    expect(String(template.Parameters.KmsKeyArn.ConstraintDescription)).toContain("multi-Region");
  });

  it("creates one topic, named for the environment, encrypted only with a key the operator gives", () => {
    const topics = ofType(template.Resources, "AWS::SNS::Topic");
    expect(topics.map(([id]) => id)).toEqual(["AlarmTopic"]);
    const [, topic] = topics[0];
    expect(topic.Condition).toBeUndefined();
    expect(topic.Properties.TopicName).toEqual({ "Fn::Sub": "agenticai-portal-alarms-${Environment}" });
    expect(topic.Properties.KmsMasterKeyId).toEqual({ "Fn::If": ["HasKey", { Ref: "KmsKeyArn" }, { Ref: "AWS::NoValue" }] });
    expect(template.Conditions.HasKey).toEqual({ "Fn::Not": [{ "Fn::Equals": [{ Ref: "KmsKeyArn" }, ""] }] });
    // The name is one the portal stage accepts as agenticai/portalAlarmTopicArn (see the suite above).
    expect(ALARM_TOPIC_ARN.endsWith(":agenticai-portal-alarms-nonprod")).toBe(true);
  });

  it("lets only the portal stack's alarms of the same account publish, over TLS", () => {
    expect(template.Resources.AlarmTopicPolicy.Properties.Topics).toEqual([{ Ref: "AlarmTopic" }]);
    const [publish, tls, ...rest] = statements("AlarmTopicPolicy");
    expect(rest).toEqual([]);
    expect(publish).toEqual({
      Sid: "PortalAlarmsPublish",
      Effect: "Allow",
      Principal: { Service: "cloudwatch.amazonaws.com" },
      Action: "sns:Publish",
      Resource: { Ref: "AlarmTopic" },
      Condition: {
        StringEquals: { "aws:SourceAccount": { Ref: "AWS::AccountId" } },
        ArnLike: {
          "aws:SourceArn": {
            "Fn::Sub":
              "arn:${AWS::Partition}:cloudwatch:${AWS::Region}:${AWS::AccountId}:alarm:AgenticAI-AgentFactoryPortal-${Environment}-*",
          },
        },
      },
    });
    expect(tls).toEqual({
      Sid: "PublishOverTlsOnly",
      Effect: "Deny",
      Principal: "*",
      Action: "sns:Publish",
      Resource: { Ref: "AlarmTopic" },
      Condition: { Bool: { "aws:SecureTransport": "false" } },
    });
  });

  it("names the alarms the way the portal stack's alarms are named", () => {
    const sourceArn = (environment: string): RegExp => {
      const pattern = (statements("AlarmTopicPolicy")[0].Condition.ArnLike["aws:SourceArn"] as { "Fn::Sub": string })["Fn::Sub"]
        .replace("${AWS::Partition}", "aws")
        .replace("${AWS::Region}", REGION)
        .replace("${AWS::AccountId}", PLATFORM)
        .replace("${Environment}", environment);
      return new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`);
    };
    const alarmArn = (stackName: string, logicalId: string): string =>
      `arn:aws:cloudwatch:${REGION}:${PLATFORM}:alarm:${stackName}-${logicalId}-ABCDEFGHIJKL`;
    // The portal stack gives its alarms no name, so CloudFormation names them <stack>-<logical id>-<suffix>.
    const alarms = ofType(synthesized(portalWithAlarmTopic(ALARM_TOPIC_ARN)), "AWS::CloudWatch::Alarm");
    expect(alarms).toHaveLength(2);
    for (const [logicalId, alarm] of alarms) {
      expect(alarm.Properties.AlarmName).toBeUndefined();
      for (const environment of ["nonprod", "prod"] as const) {
        expect(sourceArn(environment).test(alarmArn(portalStackName(environment), logicalId))).toBe(true);
      }
      // Refused: the other environment's alarms, the edge stack's, and any other stack's.
      expect(sourceArn("nonprod").test(alarmArn(portalStackName("prod"), logicalId))).toBe(false);
      expect(sourceArn("prod").test(alarmArn(portalStackName("nonprod"), logicalId))).toBe(false);
      expect(sourceArn("nonprod").test(alarmArn("AgenticAI-AgentFactoryPortal-Edge-nonprod", logicalId))).toBe(false);
      expect(sourceArn("nonprod").test(alarmArn("SomeOtherStack", logicalId))).toBe(false);
    }
  });

  it("creates the validation inbox only on request, and only this topic fills it", () => {
    expect(template.Conditions.WithInbox).toEqual({ "Fn::Equals": [{ Ref: "ValidationInbox" }, "true"] });
    const conditional = Object.entries(template.Resources)
      .filter(([, r]) => r.Condition !== undefined)
      .map(([id, r]) => [id, r.Type, r.Condition]);
    expect(conditional).toEqual([
      ["InboxQueue", "AWS::SQS::Queue", "WithInbox"],
      ["InboxQueuePolicy", "AWS::SQS::QueuePolicy", "WithInbox"],
      ["InboxSubscription", "AWS::SNS::Subscription", "WithInbox"],
    ]);
    // Twin: the topic and its policy are created whatever the inbox setting is.
    expect(
      Object.entries(template.Resources)
        .filter(([, r]) => r.Condition === undefined)
        .map(([id]) => id),
    ).toEqual(["AlarmTopic", "AlarmTopicPolicy"]);

    expect(template.Resources.InboxQueue.Properties).toEqual({
      QueueName: { "Fn::Sub": "agenticai-portal-alarm-inbox-${Environment}" },
      SqsManagedSseEnabled: true,
      MessageRetentionPeriod: 86400,
    });
    const queueArn = { "Fn::GetAtt": "InboxQueue.Arn" };
    const bySid = Object.fromEntries(statements("InboxQueuePolicy").map((s) => [s.Sid, s]));
    expect(Object.keys(bySid).sort()).toEqual(["NothingElseSends", "ThisTopicSends", "TlsOnly"]);
    expect(bySid.ThisTopicSends).toEqual({
      Sid: "ThisTopicSends",
      Effect: "Allow",
      Principal: { Service: "sns.amazonaws.com" },
      Action: "sqs:SendMessage",
      Resource: queueArn,
      Condition: { ArnEquals: { "aws:SourceArn": { Ref: "AlarmTopic" } } },
    });
    expect(bySid.NothingElseSends).toEqual({
      Sid: "NothingElseSends",
      Effect: "Deny",
      Principal: "*",
      Action: "sqs:SendMessage",
      Resource: queueArn,
      Condition: { ArnNotEquals: { "aws:SourceArn": { Ref: "AlarmTopic" } } },
    });
    expect(bySid.TlsOnly).toMatchObject({ Effect: "Deny", Action: "sqs:*", Condition: { Bool: { "aws:SecureTransport": "false" } } });
    expect(template.Resources.InboxSubscription.Properties).toEqual({
      TopicArn: { Ref: "AlarmTopic" },
      Protocol: "sqs",
      Endpoint: queueArn,
      RawMessageDelivery: false,
    });
  });

  it("publishes the topic ARN always and the inbox address only with the inbox", () => {
    expect(Object.keys(template.Outputs).sort()).toEqual(["InboxQueueUrl", "TopicArn"]);
    expect(template.Outputs.TopicArn.Value).toEqual({ Ref: "AlarmTopic" });
    expect(template.Outputs.TopicArn.Condition).toBeUndefined();
    expect(template.Outputs.InboxQueueUrl.Value).toEqual({ Ref: "InboxQueue" });
    expect(template.Outputs.InboxQueueUrl.Condition).toBe("WithInbox");
  });

  it("creates nothing else: no role, no key, no subscriber for people, and names no account", () => {
    expect(Object.values(template.Resources).map((r) => r.Type).sort()).toEqual([
      "AWS::SNS::Subscription",
      "AWS::SNS::Topic",
      "AWS::SNS::TopicPolicy",
      "AWS::SQS::Queue",
      "AWS::SQS::QueuePolicy",
    ]);
    for (const file of ["template.yaml", "README.md"]) {
      const content = fs.readFileSync(path.join(directory, file), "utf8");
      expect(content).not.toMatch(/\d{12}(?!\})/);
      expect(content).not.toMatch(/[–—]/);
    }
    expect(text.startsWith("# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.\n# SPDX-License-Identifier: MIT-0\n")).toBe(true);
    // The README tells the operator the two things about encryption that are easy to get wrong.
    const readme = fs.readFileSync(path.join(directory, "README.md"), "utf8");
    expect(readme).toContain("alias/aws/sns");
    expect(readme).toContain("cloudwatch.amazonaws.com");
    expect(readme).toContain("kms:GenerateDataKey*");
    expect(readme).toContain("agenticai/portalAlarmTopicArn");
  });
});
