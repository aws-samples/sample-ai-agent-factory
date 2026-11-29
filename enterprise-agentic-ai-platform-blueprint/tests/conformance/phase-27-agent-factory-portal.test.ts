/**
 * Phase 27 conformance — Agent Factory Portal (read-only milestone).
 *
 * Pins the contract that lets the portal exist without weakening the
 * operating model:
 *   - opt-in: three dedicated stages, nothing else references the portal;
 *   - "central visibility must not become central write access": the API role
 *     and the cell fleet reader role hold read actions only;
 *   - the fleet reader role trusts exactly the portal API role, with an
 *     external id;
 *   - every data route sits behind the JWT authorizer and only GET exists;
 *   - hosting is private S3 behind CloudFront with the edge web ACL;
 *   - cdk-nag AwsSolutions and NIST 800-53 R5 report no unsuppressed error;
 *   - reads are scoped by tenant unless a deployment opts out, and synthesis
 *     stops when they are scoped and no tenant map is given;
 *   - the user pool defines the `groups` attribute the SAML provider maps to,
 *     in both sign-in modes; Microsoft Entra ID sign-in creates no user pool;
 *   - no app client lets a signed-in user write the attribute roles come from:
 *     the local and the workforce client are two resources, never one updated
 *     in place;
 *   - synthesis refuses a tenant map the portal's functions would refuse.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App, Aspects, CfnResource, Stack } from "aws-cdk-lib";
import { Annotations, Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";

import {
  PORTAL_GROUPS_ATTRIBUTE_MAX_LENGTH,
  PORTAL_LOCAL_CLIENT_ID,
  PORTAL_LOCAL_CLIENT_WRITE_ATTRIBUTES,
  PORTAL_SAML_GROUPS_LIMIT_NOTE,
  PORTAL_WORKFORCE_CLIENT_ID,
  PORTAL_WORKFORCE_CLIENT_WRITE_ATTRIBUTES,
  PORTAL_API_GUARDRAIL_ACTIONS,
  PORTAL_API_PIPELINE_ACTIONS,
  PORTAL_API_REGISTRY_ACTIONS,
  PORTAL_COGNITO_GROUPS,
  PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
  PORTAL_FLEET_READER_ALARM_ACTIONS,
  PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
  PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
  PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
  assertPortalReadOnlyAction,
} from "@agenticai/agent-factory-portal";
import {
  AgentFactoryPortalEdgeStack,
  AgentFactoryPortalStack,
  type AgentFactoryPortalStackProps,
  PORTAL_ALL_TENANTS,
  PORTAL_ALL_TENANTS_ROLES,
  PORTAL_TENANT_ID_PATTERN,
  assertPortalTenantMap,
} from "../../apps/platform-account/lib/agent-factory-portal-stack";
import {
  AGENT_FACTORY_PORTAL_STAGES,
  addAgentFactoryPortalStage,
} from "../../apps/platform-account/lib/agent-factory-portal-stages";
import { AgentFactoryPortalFleetReaderStack } from "../../apps/workload-account/lib/agent-factory-portal-fleet-reader-stack";

const PLATFORM = "222222222222";
const CELL = "444444444444";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-fleet-reader-0123456789";
const ENTRA = {
  tenantId: "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
  spaClientId: "11111111-2222-4333-8444-555555555555",
  apiAudience: "api://agent-factory-portal",
  apiScope: "api://agent-factory-portal/access_as_user",
  groupRoleMap: { "Portal.Platform": "platform" as const, "Portal.Reader": "readonly" as const },
};

// Created at module load: the describe blocks synthesize stacks immediately.
const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-conformance-"));
const apiCode = path.join(assets, "api");
const webDist = path.join(assets, "web");
fs.mkdirSync(apiCode);
fs.mkdirSync(webDist);
fs.writeFileSync(path.join(apiCode, "handler.py"), "def handler(event, context):\n    return {}\n");
fs.writeFileSync(path.join(webDist, "index.html"), "<!doctype html><title>portal</title>\n");

afterAll(() => {
  fs.rmSync(assets, { recursive: true, force: true });
});

function withNag(app: App): void {
  Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
  Aspects.of(app).add(new NIST80053R5Checks({ verbose: true }));
}

function nagErrors(stack: Stack): string[] {
  return Annotations.fromStack(stack)
    .findError("*", Match.stringLikeRegexp("(AwsSolutions|NIST\\.800\\.53\\.R5)-.*"))
    .map((entry) => `${entry.id}: ${String(entry.entry.data).split("\n")[0]}`);
}

const TENANT_MAP = { "product-teams": ["shared"] };
const SAML_METADATA_URL = "https://portal.awsapps.example/saml/metadata/0123456789abcdef";

function portalStack(
  identityProvider: "cognito" | "entra" = "cognito",
  overrides: Partial<AgentFactoryPortalStackProps> = {},
): AgentFactoryPortalStack {
  const app = new App();
  withNag(app);
  return new AgentFactoryPortalStack(app, "Portal", {
    env: { account: PLATFORM, region: REGION },
    environment: "nonprod",
    identityProvider,
    entra: identityProvider === "entra" ? ENTRA : undefined,
    webAclArn: WEB_ACL,
    cells: [
      {
        tenantId: "shared",
        agentId: "shared",
        environment: "nonprod",
        accountId: CELL,
        region: REGION,
        externalId: EXTERNAL_ID,
        alarmNamePrefix: "agenticai-shared-shared-nonprod",
        pipelineName: "agenticai-workload-shared-shared",
      },
    ],
    apiCodePath: apiCode,
    webDistPath: webDist,
    // Reads are scoped by tenant unless a deployment says otherwise, and that needs the map.
    groupTenantMap: TENANT_MAP,
    ...overrides,
  });
}

function readerStack(): AgentFactoryPortalFleetReaderStack {
  const app = new App();
  withNag(app);
  return new AgentFactoryPortalFleetReaderStack(app, "Reader", {
    env: { account: CELL, region: REGION },
    environment: "nonprod",
    platformAccountId: PLATFORM,
    externalId: EXTERNAL_ID,
  });
}

function edgeStack(cidrs: readonly string[] = ["198.51.100.0/24"]): AgentFactoryPortalEdgeStack {
  const app = new App();
  withNag(app);
  return new AgentFactoryPortalEdgeStack(app, "Edge", {
    env: { account: PLATFORM, region: "us-east-1" },
    environment: "nonprod",
    allowedIpv4Cidrs: cidrs,
  });
}

type Statement = { Action: string | string[]; Resource: unknown; Effect: string; Sid?: string };

function statementsOf(template: Template): Statement[] {
  const policies = template.findResources("AWS::IAM::ManagedPolicy");
  return Object.values(policies).flatMap(
    (p) => (p as { Properties: { PolicyDocument: { Statement: Statement[] } } }).Properties.PolicyDocument.Statement,
  );
}

function actionsOf(statements: Statement[]): string[] {
  return statements.flatMap((s) => (Array.isArray(s.Action) ? s.Action : [s.Action]));
}

describe("Phase 27 — fleet reader role (Workstream cell)", () => {
  const stack = readerStack();
  const template = Template.fromStack(stack);

  it("holds read-only actions and nothing else", () => {
    const actions = actionsOf(statementsOf(template));
    const expected = [
      ...PORTAL_FLEET_READER_AGENTCORE_ACTIONS,
      ...PORTAL_FLEET_READER_ALARM_ACTIONS,
      ...PORTAL_FLEET_READER_CLOUDWATCH_ACTIONS,
      ...PORTAL_FLEET_READER_LOGS_QUERY_ACTIONS,
      ...PORTAL_FLEET_READER_LOGS_RESULT_ACTIONS,
    ];
    expect([...actions].sort()).toEqual([...expected].sort());
    for (const action of actions) expect(() => assertPortalReadOnlyAction(action)).not.toThrow();
  });

  it("rejects a mutating action at synthesis", () => {
    for (const action of [
      "bedrock-agentcore:UpdateGateway",
      "bedrock-agentcore:CreatePolicy",
      "bedrock-agentcore:InvokeAgentRuntime",
      "logs:DeleteLogGroup",
      "cloudwatch:PutMetricAlarm",
    ]) {
      expect(() => assertPortalReadOnlyAction(action)).toThrow(/not a read-only operation/);
    }
  });

  it("trusts only the portal API role of the Platform account, with the external id", () => {
    template.hasResourceProperties("AWS::IAM::Role", {
      RoleName: "AgenticAI-PortalFleetReader-nonprod",
      AssumeRolePolicyDocument: {
        Statement: [
          Match.objectLike({
            Action: "sts:AssumeRole",
            Effect: "Allow",
            Condition: {
              ArnEquals: {
                "aws:PrincipalArn": {
                  "Fn::Join": ["", Match.arrayWith([`:iam::${PLATFORM}:role/AgenticAI-PortalApi-nonprod`])],
                },
              },
              StringEquals: { "sts:ExternalId": EXTERNAL_ID },
            },
          }),
        ],
      },
    });
  });

  it("scopes AgentCore reads to the cell account and Region", () => {
    const agentcore = statementsOf(template).find((s) => s.Sid === "PortalReadAgentCore")!;
    expect(JSON.stringify(agentcore.Resource)).toContain(`:bedrock-agentcore:${REGION}:${CELL}:runtime/*`);
    expect(JSON.stringify(agentcore.Resource)).not.toContain('"*"');
  });

  it("requires a real external id and account", () => {
    const app = new App();
    expect(
      () =>
        new AgentFactoryPortalFleetReaderStack(app, "Bad", {
          env: { account: CELL, region: REGION },
          environment: "nonprod",
          platformAccountId: PLATFORM,
          externalId: "short",
        }),
    ).toThrow(/externalId/);
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 27 — portal stack (Platform account)", () => {
  const stack = portalStack();
  const template = Template.fromStack(stack);

  it("API role holds read actions, its own telemetry writes, and AssumeRole on the cell reader only", () => {
    const role = template.findResources("AWS::IAM::Role", {
      Properties: { RoleName: "AgenticAI-PortalApi-nonprod" },
    });
    expect(Object.keys(role)).toHaveLength(1);
    const roleId = Object.keys(role)[0];
    const policies = template.findResources("AWS::IAM::ManagedPolicy");
    const statements = Object.values(policies)
      .filter((p) =>
        JSON.stringify((p as { Properties: { Roles: unknown } }).Properties.Roles).includes(roleId),
      )
      .flatMap(
        (p) =>
          (p as { Properties: { PolicyDocument: { Statement: Statement[] } } }).Properties.PolicyDocument
            .Statement,
      );
    const actions = actionsOf(statements);
    const allowed = new Set([
      ...PORTAL_API_REGISTRY_ACTIONS,
      ...PORTAL_API_PIPELINE_ACTIONS,
      ...PORTAL_API_GUARDRAIL_ACTIONS,
      "sts:AssumeRole",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "xray:PutTraceSegments",
      "xray:PutTelemetryRecords",
    ]);
    for (const action of actions) expect(allowed.has(action)).toBe(true);
    const assume = statements.find((s) => s.Sid === "PortalAssumeFleetReader")!;
    expect(JSON.stringify(assume.Resource)).toContain(
      `:iam::${CELL}:role/AgenticAI-PortalFleetReader-nonprod`,
    );
    expect(JSON.stringify(assume.Resource)).not.toContain('"*"');
    const ownTelemetry = new Set(["logs:CreateLogStream", "logs:PutLogEvents", "xray:PutTraceSegments", "xray:PutTelemetryRecords"]);
    for (const action of actions.filter((a) => !ownTelemetry.has(a))) {
      expect(action).not.toMatch(/:(Create|Update|Delete|Put|Tag|Untag|Invoke|Approve|Submit|Associate)/);
    }
  });

  it("exposes GET routes only, with the JWT authorizer on every data route", () => {
    const routes = Object.values(template.findResources("AWS::ApiGatewayV2::Route")).map(
      (r) => (r as { Properties: { RouteKey: string; AuthorizationType: string } }).Properties,
    );
    expect(routes.map((r) => r.RouteKey).sort()).toEqual(["GET /api/v1/health", "GET /api/v1/{proxy+}"]);
    expect(routes.find((r) => r.RouteKey === "GET /api/v1/{proxy+}")!.AuthorizationType).toBe("JWT");
    expect(routes.find((r) => r.RouteKey === "GET /api/v1/health")!.AuthorizationType).toBe("NONE");
    template.resourceCountIs("AWS::ApiGatewayV2::Authorizer", 1);
    template.hasResourceProperties("AWS::ApiGatewayV2::Stage", {
      AccessLogSettings: Match.objectLike({ DestinationArn: Match.anyValue() }),
    });
  });

  it("limits browser access to the portal origin and GET", () => {
    template.hasResourceProperties("AWS::ApiGatewayV2::Api", {
      CorsConfiguration: Match.objectLike({
        AllowMethods: ["GET", "OPTIONS"],
        AllowHeaders: ["authorization", "content-type"],
        // A download's file name is read by the web application: API Gateway drops a
        // function's own CORS headers when CORS is configured on the API. The same holds for
        // the header that says how an answer was scoped.
        ExposeHeaders: ["content-disposition", "x-portal-read-scope"],
      }),
    });
  });

  it("hosts the web application privately behind CloudFront with the edge web ACL", () => {
    template.hasResourceProperties("AWS::CloudFront::Distribution", {
      DistributionConfig: Match.objectLike({ WebACLId: WEB_ACL, DefaultRootObject: "index.html" }),
    });
    template.resourceCountIs("AWS::CloudFront::OriginAccessControl", 1);
    // A web ACL block must stay a 403: no custom error response may turn it
    // into the application shell. Client-side routes are rewritten at the
    // viewer request instead.
    const distribution = Object.values(template.findResources("AWS::CloudFront::Distribution"))[0] as {
      Properties: { DistributionConfig: { CustomErrorResponses?: unknown[] } };
    };
    expect(distribution.Properties.DistributionConfig.CustomErrorResponses ?? []).toEqual([]);
    template.resourceCountIs("AWS::CloudFront::Function", 1);
    const buckets = template.findResources("AWS::S3::Bucket");
    for (const bucket of Object.values(buckets)) {
      expect((bucket as { Properties: Record<string, unknown> }).Properties.PublicAccessBlockConfiguration).toEqual({
        BlockPublicAcls: true,
        BlockPublicPolicy: true,
        IgnorePublicAcls: true,
        RestrictPublicBuckets: true,
      });
    }
  });

  it("creates the Cognito user pool with MFA, no self sign-up, PKCE code flow and one group per persona", () => {
    template.hasResourceProperties("AWS::Cognito::UserPool", {
      MfaConfiguration: "ON",
      AdminCreateUserConfig: { AllowAdminCreateUserOnly: true },
    });
    template.hasResourceProperties("AWS::Cognito::UserPoolClient", {
      GenerateSecret: false,
      AllowedOAuthFlows: ["code"],
      // A signed-in user cannot change the email the portal shows them by.
      WriteAttributes: ["locale"],
    });
    template.resourceCountIs("AWS::Cognito::UserPoolGroup", Object.keys(PORTAL_COGNITO_GROUPS).length);
  });

  it("creates no resource that can change a Workstream cell", () => {
    const types = new Set(
      Object.values(template.toJSON().Resources as Record<string, { Type: string }>).map((r) => r.Type),
    );
    for (const type of types) {
      expect(type).not.toMatch(/^AWS::(BedrockAgentCore|AgentRegistry|Organizations|CodePipeline)::/);
    }
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 27 — Microsoft Entra ID sign-in", () => {
  const stack = portalStack("entra");
  const template = Template.fromStack(stack);

  it("creates no user pool and validates tokens against the tenant issuer", () => {
    template.resourceCountIs("AWS::Cognito::UserPool", 0);
    template.hasResourceProperties("AWS::ApiGatewayV2::Authorizer", {
      AuthorizerType: "JWT",
      JwtConfiguration: {
        Audience: [ENTRA.apiAudience],
        Issuer: `https://login.microsoftonline.com/${ENTRA.tenantId}/v2.0`,
      },
    });
  });

  it("refuses incomplete Entra settings", () => {
    const app = new App();
    expect(
      () =>
        new AgentFactoryPortalStack(app, "BadEntra", {
          env: { account: PLATFORM, region: REGION },
          environment: "nonprod",
          identityProvider: "entra",
          entra: { ...ENTRA, tenantId: "not-a-guid" },
          webAclArn: WEB_ACL,
          cells: [],
          apiCodePath: apiCode,
          webDistPath: webDist,
        }),
    ).toThrow(/tenantId must be a GUID/);
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 27 — edge web ACL", () => {
  it("blocks sources outside the allow list and adds rate limiting and managed rules", () => {
    const template = Template.fromStack(edgeStack());
    template.hasResourceProperties("AWS::WAFv2::WebACL", {
      Scope: "CLOUDFRONT",
      Rules: Match.arrayWith([
        Match.objectLike({ Name: "BlockSourcesOutsideAllowList", Action: { Block: {} } }),
        Match.objectLike({ Name: "RateLimitPerSource" }),
        Match.objectLike({ Name: "AWSManagedRulesCommonRuleSet" }),
      ]),
    });
    template.resourceCountIs("AWS::WAFv2::IPSet", 1);
    template.hasResourceProperties("AWS::WAFv2::LoggingConfiguration", {
      RedactedFields: Match.arrayWith([{ SingleHeader: { Name: "authorization" } }]),
    });
  });

  it("must live in us-east-1 and rejects malformed CIDRs", () => {
    const app = new App();
    expect(
      () =>
        new AgentFactoryPortalEdgeStack(app, "WrongRegion", {
          env: { account: PLATFORM, region: REGION },
          environment: "nonprod",
          allowedIpv4Cidrs: ["198.51.100.0/24"],
        }),
    ).toThrow(/us-east-1/);
    expect(() => edgeStack(["not-a-cidr"])).toThrow(/not an IPv4 CIDR/);
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(edgeStack())).toEqual([]);
  });
});

describe("Phase 27 — stage routing is opt-in", () => {
  it("handles only the portal stages", () => {
    expect([...AGENT_FACTORY_PORTAL_STAGES]).toEqual([
      "agent-factory-portal-agent-registry",
      "agent-factory-portal-discovery-registry",
      "agent-factory-portal-edge",
      "agent-factory-portal",
      "agent-factory-portal-fleet-reader",
      "agent-factory-portal-containment",
      "agent-factory-portal-external-reader",
    ]);
    expect(addAgentFactoryPortalStage(new App(), "platform", REGION)).toBe(false);
  });

  it("requires an allow list unless exposure is explicitly public", () => {
    const app = new App({
      context: {
        "agenticai/portalEnvironment": "nonprod",
        "agenticai/portalAccountId": PLATFORM,
      },
    });
    expect(() => addAgentFactoryPortalStage(app, "agent-factory-portal-edge", REGION)).toThrow(
      /portalAllowedCidrs/,
    );
  });

  it("fails with a build hint when the application bundles are missing", () => {
    const app = new App({
      context: {
        "agenticai/portalEnvironment": "nonprod",
        "agenticai/portalAccountId": PLATFORM,
        "agenticai/portalWebAclArn": WEB_ACL,
        "agenticai/portalApiCodePath": path.join(assets, "missing"),
        "agenticai/portalWebDistPath": webDist,
      },
    });
    expect(() => addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toThrow(
      /Build it first/,
    );
  });

  it("builds the portal from context", () => {
    const app = new App({
      context: {
        "agenticai/portalEnvironment": "nonprod",
        "agenticai/portalAccountId": PLATFORM,
        "agenticai/portalWebAclArn": WEB_ACL,
        "agenticai/portalApiCodePath": apiCode,
        "agenticai/portalWebDistPath": webDist,
        "agenticai/portalCells": JSON.stringify([
          { tenantId: "shared", agentId: "shared", accountId: CELL, region: REGION, externalId: EXTERNAL_ID },
        ]),
        "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
      },
    });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
    const stack = app.node.findChild("AgenticAI-AgentFactoryPortal-nonprod") as Stack;
    Template.fromStack(stack).hasResourceProperties("AWS::Lambda::Function", {
      Handler: "handler.handler",
      Tags: Match.arrayWith([{ Key: "application-id", Value: "agent-factory-portal" }]),
    });
  });
});

type Resource = { Type: string; Properties: Record<string, unknown> };

function resourcesOf(template: Template, type: string): Record<string, unknown>[] {
  return Object.values(template.toJSON().Resources as Record<string, Resource>)
    .filter((r) => r.Type === type)
    .map((r) => r.Properties);
}

/** Environment of the read function (the only function whose handler is handler.handler). */
function readFunctionEnvironment(template: Template): Record<string, unknown> {
  const functions = resourcesOf(template, "AWS::Lambda::Function").filter((f) => f.Handler === "handler.handler");
  expect(functions).toHaveLength(1);
  return (functions[0].Environment as { Variables: Record<string, unknown> }).Variables;
}

/** The managed policy documents attached to one named role. */
function policyDocumentsOfRole(template: Template, roleName: string): unknown[] {
  const role = template.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } });
  expect(Object.keys(role)).toHaveLength(1);
  const roleId = Object.keys(role)[0];
  return Object.values(template.findResources("AWS::IAM::ManagedPolicy"))
    .map((p) => (p as { Properties: { Roles: unknown; PolicyDocument: unknown } }).Properties)
    .filter((p) => JSON.stringify(p.Roles).includes(roleId))
    .map((p) => p.PolicyDocument);
}

const PORTAL_CONTEXT = {
  "agenticai/portalEnvironment": "nonprod",
  "agenticai/portalAccountId": PLATFORM,
  "agenticai/portalWebAclArn": WEB_ACL,
  "agenticai/portalApiCodePath": apiCode,
  "agenticai/portalWebDistPath": webDist,
  "agenticai/portalCells": JSON.stringify([
    { tenantId: "shared", agentId: "shared", accountId: CELL, region: REGION, externalId: EXTERNAL_ID },
  ]),
};

function portalFromContext(extra: Record<string, unknown>): Template {
  const app = new App({ context: { ...PORTAL_CONTEXT, ...extra } });
  expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
  return Template.fromStack(app.node.findChild("AgenticAI-AgentFactoryPortal-nonprod") as Stack);
}

const TENANT_MAP_REQUIRED =
  "agenticai/portalGroupTenantMap is required while reads are scoped by tenant; pass it, or set agenticai/portalReadScope=fleet";

describe("Phase 27 — reads scoped by tenant", () => {
  it("scopes reads by tenant by default and hands the tenant map to the read function without governed actions", () => {
    const template = portalFromContext({ "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) });
    const environment = readFunctionEnvironment(template);
    expect(environment.PORTAL_READ_SCOPE).toBe("tenant");
    expect(JSON.parse(String(environment.PORTAL_GROUP_TENANT_MAP))).toEqual(TENANT_MAP);
    // Governed actions stay off: the map alone creates no write route, role or table.
    template.resourceCountIs("AWS::DynamoDB::Table", 0);
    expect(resourcesOf(template, "AWS::ApiGatewayV2::Route").map((r) => r.RouteKey).sort()).toEqual([
      "GET /api/v1/health",
      "GET /api/v1/{proxy+}",
    ]);
    expect(environment.PORTAL_AUDIT_TABLE).toBeUndefined();
  });

  it("stops synthesis when reads are scoped by tenant and no tenant map is given", () => {
    // Default scope, from context and from the stack's own properties.
    expect(() => portalFromContext({})).toThrow(TENANT_MAP_REQUIRED);
    expect(() => portalFromContext({ "agenticai/portalReadScope": "tenant" })).toThrow(TENANT_MAP_REQUIRED);
    expect(() => portalStack("cognito", { groupTenantMap: undefined })).toThrow(TENANT_MAP_REQUIRED);
    expect(() => portalStack("entra", { groupTenantMap: undefined, readScope: "tenant" })).toThrow(TENANT_MAP_REQUIRED);
    // Governed actions do not stand in for the map.
    expect(() =>
      portalFromContext({
        "agenticai/portalGovernedActions": "true",
        "agenticai/portalAgentRegistryId": "mnopQRST5678uvwx",
        "agenticai/portalAgentRegistryArn": `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx`,
      }),
    ).toThrow(TENANT_MAP_REQUIRED);
    // Twin: the same deployments synthesize once the map is given.
    expect(() => portalFromContext({ "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) })).not.toThrow();
    expect(() => portalStack("cognito", { groupTenantMap: TENANT_MAP })).not.toThrow();
    expect(() => portalStack("entra", { groupTenantMap: TENANT_MAP, readScope: "tenant" })).not.toThrow();
  });

  it("synthesizes without a tenant map when the deployment opts out, and says fleet", () => {
    const template = portalFromContext({ "agenticai/portalReadScope": "fleet" });
    const environment = readFunctionEnvironment(template);
    expect(environment.PORTAL_READ_SCOPE).toBe("fleet");
    expect(environment.PORTAL_GROUP_TENANT_MAP).toBeUndefined();
    // Twin: with the opt-out a map that is given still reaches the function (it names the
    // tenants a person may register for), and the scope stays fleet.
    const withMap = readFunctionEnvironment(
      portalFromContext({
        "agenticai/portalReadScope": "fleet",
        "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
      }),
    );
    expect(withMap.PORTAL_READ_SCOPE).toBe("fleet");
    expect(JSON.parse(String(withMap.PORTAL_GROUP_TENANT_MAP))).toEqual(TENANT_MAP);
  });

  it("refuses a scope it does not know and a malformed tenant map", () => {
    const map = { "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) };
    for (const value of ["all", "tenants", "", "Fleet", true]) {
      expect(() => portalFromContext({ ...map, "agenticai/portalReadScope": value })).toThrow(
        /agenticai\/portalReadScope must be 'tenant' or 'fleet'/,
      );
    }
    for (const value of ['["ws1"]', '"ws1"', "null"]) {
      expect(() => portalFromContext({ "agenticai/portalGroupTenantMap": value })).toThrow(
        /portalGroupTenantMap must be a JSON object/,
      );
    }
    for (const value of ['{"product-teams":"ws1"}', '{"product-teams":[""]}', '{"product-teams":[1]}']) {
      expect(() => portalFromContext({ "agenticai/portalGroupTenantMap": value })).toThrow(
        /must map to a list of tenant ids/,
      );
    }
    // An opt-out does not excuse a malformed map.
    expect(() =>
      portalFromContext({ "agenticai/portalReadScope": "fleet", "agenticai/portalGroupTenantMap": '{"g":"ws1"}' }),
    ).toThrow(/must map to a list of tenant ids/);
    // Twins: both accepted values, and a map that gives a group every tenant.
    for (const value of ["tenant", "fleet"]) {
      expect(readFunctionEnvironment(portalFromContext({ ...map, "agenticai/portalReadScope": value })).PORTAL_READ_SCOPE).toBe(value);
    }
    expect(() => portalFromContext({ "agenticai/portalGroupTenantMap": '{"portal-readonly":["*"]}' })).not.toThrow();
  });

  it("refuses at synthesis a tenant map the portal's functions would refuse when they start", () => {
    const fromContext = (map: unknown, extra: Record<string, unknown> = {}): Template =>
      portalFromContext({ "agenticai/portalGroupTenantMap": JSON.stringify(map), ...extra });
    // A tenant id is lowercase letters, digits and hyphens, starts with a letter or digit, 63 at most.
    for (const tenant of ["Payments", "-payments", "pay_ments", "pay ments", "ws1/ws2", "a".repeat(64), "**", "ws*"]) {
      expect(() => fromContext({ "product-teams": [tenant] })).toThrow(/portalGroupTenantMap: 'product-teams' holds '.*', which is not a tenant id/);
    }
    // Twins: ids of that shape, at both ends of the length, and an empty list.
    for (const tenant of ["payments", "0", "ws1", "pay-ments-eu", "a".repeat(63), "a-"]) {
      expect(() => fromContext({ "product-teams": [tenant] })).not.toThrow();
    }
    expect(() => fromContext({ "product-teams": [] })).not.toThrow();

    // "*" only for a group whose role is platform or readonly.
    const refusedForAll = /maps to '\*', which is accepted only for a group whose role is platform or readonly/;
    for (const group of ["security-and-risk", "platform-sre", "finops", "human-approvers", "product-teams"]) {
      expect(() => fromContext({ [group]: ["*"] })).toThrow(refusedForAll);
      // Twin: the same group with tenant ids.
      expect(() => fromContext({ [group]: ["ws1", "ws2"] })).not.toThrow();
    }
    for (const group of ["platform-engineering", "portal-readonly"]) {
      expect(() => fromContext({ [group]: ["*"] })).not.toThrow();
      expect(() => fromContext({ [group]: ["*", "ws1"] })).not.toThrow();
    }
    // One bad entry is not excused by a good one beside it.
    expect(() => fromContext({ "portal-readonly": ["*"], "product-teams": ["ws1", "*"] })).toThrow(refusedForAll);
    expect(() => fromContext({ "product-teams": ["ws1", "WS2"] })).toThrow(/not a tenant id/);

    // A group the role map does not hold has no role: tenant ids are fine, "*" is not.
    expect(() => fromContext({ auditors: ["*"] })).toThrow(/'auditors' is not in the role map/);
    expect(() => fromContext({ toString: ["*"] })).toThrow(/'toString' is not in the role map/);
    expect(() => fromContext({ auditors: ["ws1"] })).not.toThrow();
    // Twin: the same group once the operator's role map gives it a role that may read every tenant.
    const roles = (role: string): Record<string, unknown> => ({ "agenticai/portalGroupRoleMap": JSON.stringify({ auditors: role }) });
    expect(() => fromContext({ auditors: ["*"] }, roles("readonly"))).not.toThrow();
    expect(() => fromContext({ auditors: ["*"] }, roles("platform"))).not.toThrow();
    expect(() => fromContext({ auditors: ["*"] }, roles("security"))).toThrow(/'auditors' is security/);

    // The opt-out does not excuse it: the functions parse the map whenever they are given one.
    expect(() => fromContext({ "security-and-risk": ["*"] }, { "agenticai/portalReadScope": "fleet" })).toThrow(refusedForAll);
    expect(() => fromContext({ "product-teams": ["Payments"] }, { "agenticai/portalReadScope": "fleet" })).toThrow(/not a tenant id/);
    expect(() => fromContext({ "portal-readonly": ["*"] }, { "agenticai/portalReadScope": "fleet" })).not.toThrow();

    // The stack applies it for every caller, with either identity provider and in either place the map is passed.
    expect(() => portalStack("cognito", { groupTenantMap: { "product-teams": ["Payments"] } })).toThrow(/not a tenant id/);
    expect(() => portalStack("entra", { groupTenantMap: { "Portal.Platform": ["Payments"] } })).toThrow(/not a tenant id/);
    expect(() => portalStack("entra", { groupTenantMap: { "platform-engineering": ["*"] } })).toThrow(/is not in the role map/);
    expect(() => portalStack("entra", { groupTenantMap: { "Portal.Platform": ["*"], "Portal.Reader": ["*"] } })).not.toThrow();
    const registry = { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` };
    expect(() =>
      portalStack("cognito", { groupTenantMap: undefined, governedActions: { groupTenantMap: { "security-and-risk": ["*"] } }, agentRegistry: registry }),
    ).toThrow(refusedForAll);
    expect(() =>
      portalStack("cognito", { groupTenantMap: undefined, governedActions: { groupTenantMap: { "platform-engineering": ["*"] } }, agentRegistry: registry }),
    ).not.toThrow();

    // The function itself, for a caller that builds the map in code.
    expect(() => assertPortalTenantMap({ g: ["ws1"] }, {})).not.toThrow();
    expect(() => assertPortalTenantMap({ "": ["ws1"] }, {})).toThrow(/must be a group name that maps to a list/);
    expect(() => assertPortalTenantMap({ g: "ws1" as unknown as string[] }, {})).toThrow(/must be a group name that maps to a list/);
    expect(() => assertPortalTenantMap({ g: [7 as unknown as string] }, {})).toThrow(/not a tenant id/);
  });

  it("keeps the synthesis rules for the tenant map the same as the read API's", () => {
    // The API's parser is the authority (apps/agent-factory-portal/api/portal_api/config.py,
    // _parse_tenant_map). Its two rules are read from the source, so a change there fails here.
    const config = fs.readFileSync(
      path.join(__dirname, "..", "..", "apps", "agent-factory-portal", "api", "portal_api", "config.py"),
      "utf8",
    );
    const tenant = /^_TENANT = re\.compile\(r"([^"]+)", re\.ASCII\)$/m.exec(config);
    expect(tenant).not.toBeNull();
    // The API matches the whole string (fullmatch); the synthesis pattern is anchored.
    expect(PORTAL_TENANT_ID_PATTERN.source).toBe(`^${tenant![1]}$`);
    expect(PORTAL_TENANT_ID_PATTERN.flags).toBe("");
    const all = /^ALL_TENANTS = "([^"]+)"/m.exec(config);
    expect(all![1]).toBe(PORTAL_ALL_TENANTS);
    const roles = /^ALL_TENANTS_ROLES = \(([^)]*)\)$/m.exec(config);
    expect(roles).not.toBeNull();
    expect(roles![1].split(",").map((r) => r.trim().replace(/"/g, "")).filter(Boolean)).toEqual([...PORTAL_ALL_TENANTS_ROLES]);
    // The parser applies them in the order the synthesis check does: "*" first, then the id's shape.
    const body = config.slice(config.indexOf("def _parse_tenant_map("), config.indexOf("def load_action_settings("));
    expect(body).toContain("if tenant == ALL_TENANTS:");
    expect(body).toContain("if role_map.get(group) not in ALL_TENANTS_ROLES:");
    expect(body).toContain("elif not isinstance(tenant, str) or not _TENANT.fullmatch(tenant):");
  });

  it("accepts a multi-Region key for the log groups, and nothing that is not a key of the Region", () => {
    const map = { "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) };
    const key = (id: string, region = REGION): string => `arn:aws:kms:${region}:${PLATFORM}:key/${id}`;
    for (const accepted of [key("01234567-89ab-4cde-8f01-23456789abcd"), key("mrk-1234abcd12ab34cd56ef1234567890ab")]) {
      const template = portalFromContext({ ...map, "agenticai/portalLogsKeyArn": accepted });
      const groups = resourcesOf(template, "AWS::Logs::LogGroup");
      expect(groups.length).toBeGreaterThan(0);
      expect(groups.filter((group) => group.KmsKeyId === accepted).length).toBeGreaterThan(0);
    }
    for (const refused of [
      key("mrk-1234abcd12ab34cd56ef1234567890a"),
      key("mrk-1234abcd12ab34cd56ef1234567890abc"),
      key("mrk-1234ABCD12ab34cd56ef1234567890ab"),
      key("------------------------------------"),
      key("mrk-1234abcd12ab34cd56ef1234567890ab", "us-east-1"),
      `arn:aws:kms:${REGION}:${PLATFORM}:alias/portal-logs`,
    ]) {
      expect(() => portalFromContext({ ...map, "agenticai/portalLogsKeyArn": refused })).toThrow(
        /portalLogsKeyArn must be a KMS key ARN in eu-west-1/,
      );
    }
  });

  it("accepts the tenant map in one place only", () => {
    expect(() =>
      portalStack("cognito", {
        groupTenantMap: TENANT_MAP,
        governedActions: { groupTenantMap: TENANT_MAP },
        agentRegistry: { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` },
      }),
    ).toThrow(/tenant map was passed twice/);
    // Twin: a caller that still passes the map with the governed actions gets the same function settings.
    const legacy = readFunctionEnvironment(
      Template.fromStack(
        portalStack("cognito", {
          groupTenantMap: undefined,
          governedActions: { groupTenantMap: TENANT_MAP },
          agentRegistry: { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` },
        }),
      ),
    );
    expect(legacy.PORTAL_READ_SCOPE).toBe("tenant");
    expect(JSON.parse(String(legacy.PORTAL_GROUP_TENANT_MAP))).toEqual(TENANT_MAP);
  });

  it("changes no permission: the read role and the fleet reader role hold the same policies in either scope", () => {
    const scoped = Template.fromStack(portalStack("cognito", { readScope: "tenant" }));
    const fleet = Template.fromStack(portalStack("cognito", { readScope: "fleet", groupTenantMap: undefined }));
    const scopedDocuments = policyDocumentsOfRole(scoped, "AgenticAI-PortalApi-nonprod");
    expect(scopedDocuments).toHaveLength(1);
    expect(scopedDocuments).toEqual(policyDocumentsOfRole(fleet, "AgenticAI-PortalApi-nonprod"));
    const sids = (scopedDocuments[0] as { Statement: Statement[] }).Statement.map((s) => s.Sid);
    expect(sids).toEqual([
      "PortalWriteOwnLogs",
      "PortalTracing",
      "PortalReadRegistry",
      "PortalListGuardrails",
      "PortalReadGuardrails",
      "PortalReadReleaseEvidence",
      "PortalAssumeFleetReader",
    ]);
    // Scoping adds no resource of any kind to the stack: one variable and one CORS header.
    const types = (t: Template): string[] =>
      Object.values(t.toJSON().Resources as Record<string, Resource>).map((r) => r.Type).sort();
    expect(types(scoped)).toEqual(types(fleet));
    // The cell's fleet reader stage ignores the scope and the tenant map: nothing to redeploy there.
    const reader = (extra: Record<string, unknown>): unknown => {
      const app = new App({
        context: {
          "agenticai/portalEnvironment": "nonprod",
          "agenticai/portalAccountId": PLATFORM,
          "agenticai/portalCellAccountId": CELL,
          "agenticai/portalExternalId": EXTERNAL_ID,
          ...extra,
        },
      });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal-fleet-reader", REGION)).toBe(true);
      return Template.fromStack(app.node.findChild("AgenticAI-AgentFactoryPortal-FleetReader-nonprod") as Stack).toJSON();
    };
    expect(reader({ "agenticai/portalReadScope": "fleet" })).toEqual(reader({}));
    expect(reader({ "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) })).toEqual(reader({}));
  });

  it("exposes the scope header and the download header to the browser in both scopes", () => {
    for (const template of [
      Template.fromStack(portalStack("cognito", { readScope: "tenant" })),
      Template.fromStack(portalStack("cognito", { readScope: "fleet", groupTenantMap: undefined })),
    ]) {
      template.hasResourceProperties("AWS::ApiGatewayV2::Api", {
        CorsConfiguration: Match.objectLike({ ExposeHeaders: ["content-disposition", "x-portal-read-scope"] }),
      });
    }
  });

  it("passes cdk-nag with the opt-out", () => {
    expect(nagErrors(portalStack("cognito", { readScope: "fleet", groupTenantMap: undefined }))).toEqual([]);
  });
});

function userPoolSchema(template: Template): Record<string, unknown>[] {
  const pools = resourcesOf(template, "AWS::Cognito::UserPool");
  expect(pools).toHaveLength(1);
  return (pools[0].Schema as Record<string, unknown>[] | undefined) ?? [];
}

function webClient(template: Template): Record<string, unknown> {
  const clients = resourcesOf(template, "AWS::Cognito::UserPoolClient");
  expect(clients).toHaveLength(1);
  return clients[0];
}

/** A stack output whose value is a string or a join of strings and references. */
function outputText(template: Template, name: string): string {
  const output = template.findOutputs(name)[name] as { Value: unknown } | undefined;
  expect(output).toBeDefined();
  return JSON.stringify(output!.Value);
}

/** Logical id of the one app client of a template. */
function webClientId(template: Template): string {
  const ids = Object.keys(template.findResources("AWS::Cognito::UserPoolClient"));
  expect(ids).toHaveLength(1);
  return ids[0];
}

/** Construct ids of the app clients under the stack's user pool. */
function webClientConstructIds(stack: Stack): string[] {
  return stack.node
    .findAll()
    .filter((child) => CfnResource.isCfnResource(child) && child.cfnResourceType === "AWS::Cognito::UserPoolClient")
    .map((child) => child.node.scope!.node.id);
}

/** The flows through which a client hands out a token that can call UpdateUserAttributes. */
const SELF_SERVICE_FLOWS = [
  "ALLOW_USER_SRP_AUTH",
  "ALLOW_USER_PASSWORD_AUTH",
  "ALLOW_ADMIN_USER_PASSWORD_AUTH",
  "ALLOW_CUSTOM_AUTH",
  "ALLOW_USER_AUTH",
];

describe("Phase 27 — SAML workforce sign-in", () => {
  const stack = portalStack("cognito", { samlMetadataUrl: SAML_METADATA_URL });
  const template = Template.fromStack(stack);
  const localStack = portalStack();
  const local = Template.fromStack(localStack);

  it("defines the groups attribute the identity provider maps to, in both sign-in modes", () => {
    const groups = {
      Name: "groups",
      AttributeDataType: "String",
      Mutable: true,
      StringAttributeConstraints: { MaxLength: "2048" },
    };
    expect(userPoolSchema(template)).toEqual([groups]);
    // Twin: a pool with local users holds the same schema, so turning SAML on or off never
    // asks CloudFormation to change it (a schema attribute cannot be removed or altered).
    expect(userPoolSchema(local)).toEqual(userPoolSchema(template));
  });

  it("maps email and the groups to attributes that exist", () => {
    const providers = resourcesOf(template, "AWS::Cognito::UserPoolIdentityProvider");
    expect(providers).toHaveLength(1);
    expect(providers[0]).toMatchObject({
      ProviderName: "workforce",
      ProviderType: "SAML",
      ProviderDetails: { MetadataURL: SAML_METADATA_URL },
    });
    expect(providers[0].AttributeMapping).toEqual({ email: "email", "custom:groups": "groups" });
    // Every custom attribute the provider maps to is in the schema.
    const defined = new Set(userPoolSchema(template).map((a) => `custom:${String(a.Name)}`));
    const mapped = Object.keys(providers[0].AttributeMapping as Record<string, string>).filter((k) => k.startsWith("custom:"));
    expect(mapped).toEqual(["custom:groups"]);
    for (const attribute of mapped) expect(defined.has(attribute)).toBe(true);
    // Twin: local mode creates no identity provider.
    expect(resourcesOf(local, "AWS::Cognito::UserPoolIdentityProvider")).toHaveLength(0);
  });

  it("reads the groups from the SAML attribute the operator names", () => {
    const named = portalFromContext({
      "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
      "agenticai/portalSamlMetadataUrl": SAML_METADATA_URL,
      "agenticai/portalSamlGroupsAttribute": "memberOf",
    });
    expect(resourcesOf(named, "AWS::Cognito::UserPoolIdentityProvider")[0].AttributeMapping).toEqual({
      email: "email",
      "custom:groups": "memberOf",
    });
    // Twin: from context without the SAML values the pool keeps local users.
    const plain = portalFromContext({ "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) });
    expect(resourcesOf(plain, "AWS::Cognito::UserPoolIdentityProvider")).toHaveLength(0);
    expect(webClient(plain).SupportedIdentityProviders).toEqual(["COGNITO"]);
  });

  it("signs in through the workforce provider only: no password sign-in and no self-service attribute scope", () => {
    const client = webClient(template);
    expect(client.SupportedIdentityProviders).toEqual(["workforce"]);
    expect(client.ExplicitAuthFlows).toEqual(["ALLOW_REFRESH_TOKEN_AUTH"]);
    expect(client.AllowedOAuthFlows).toEqual(["code"]);
    expect(client.AllowedOAuthScopes).toEqual(["openid", "email", "profile"]);
    expect(client.AllowedOAuthScopes).not.toContain("aws.cognito.signin.user.admin");
    expect(client.GenerateSecret).toBe(false);
    // Amazon Cognito stores a mapped attribute only when the client may write it, so the client
    // may write exactly the mapped attributes. The list is never absent: absent means every
    // standard and custom attribute.
    const [provider] = resourcesOf(template, "AWS::Cognito::UserPoolIdentityProvider");
    expect([...(client.WriteAttributes as string[])].sort()).toEqual(
      Object.keys(provider.AttributeMapping as Record<string, string>).sort(),
    );
    expect([...(client.WriteAttributes as string[])].sort()).toEqual(["custom:groups", "email"]);
    expect([...(client.WriteAttributes as string[])].sort()).toEqual([...PORTAL_WORKFORCE_CLIENT_WRITE_ATTRIBUTES].sort());
    // The client is created after the provider it names.
    const providerId = Object.keys(template.findResources("AWS::Cognito::UserPoolIdentityProvider"))[0];
    const clientResource = Object.values(template.findResources("AWS::Cognito::UserPoolClient"))[0] as { DependsOn?: string[] };
    expect(clientResource.DependsOn).toContain(providerId);
  });

  it("keeps password sign-in for local users, who cannot write their own groups", () => {
    const client = webClient(local);
    expect(client.SupportedIdentityProviders).toEqual(["COGNITO"]);
    expect(client.ExplicitAuthFlows).toEqual(["ALLOW_USER_SRP_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]);
    expect(client.WriteAttributes).toEqual(["locale"]);
    expect(client.WriteAttributes).not.toContain("custom:groups");
    expect(client.AllowedOAuthScopes).not.toContain("aws.cognito.signin.user.admin");
  });

  it("lets no signed-in user write the attribute roles come from, with either client", () => {
    // Local: the client's tokens can call UpdateUserAttributes (SRP sign-in), so its write list
    // names one attribute the portal never reads and is never absent.
    const localClient = webClient(local);
    expect(localClient.WriteAttributes).toEqual(["locale"]);
    expect(localClient.WriteAttributes).toEqual([...PORTAL_LOCAL_CLIENT_WRITE_ATTRIBUTES]);
    for (const attribute of ["custom:groups", "email", "email_verified"]) {
      expect(localClient.WriteAttributes).not.toContain(attribute);
    }
    // Workforce: the client must be able to write the groups for the mapping to store them, so
    // it hands out no token that can use that. No password, SRP, custom or choice-based flow:
    const workforce = webClient(template);
    expect(workforce.WriteAttributes).toContain("custom:groups");
    for (const flow of SELF_SERVICE_FLOWS) expect(workforce.ExplicitAuthFlows).not.toContain(flow);
    expect(workforce.ExplicitAuthFlows).toEqual(["ALLOW_REFRESH_TOKEN_AUTH"]);
    // hosted sign-in offers the provider only, never the pool's own users:
    expect(workforce.SupportedIdentityProviders).not.toContain("COGNITO");
    // the code grant cannot ask for the scope that authorizes UpdateUserAttributes, and no other grant exists:
    expect(workforce.AllowedOAuthScopes).not.toContain("aws.cognito.signin.user.admin");
    expect(workforce.AllowedOAuthFlows).toEqual(["code"]);
    // Twin: the local client is the one with a flow that hands out such a token, which is why
    // its write list is what it is.
    expect(localClient.ExplicitAuthFlows).toContain("ALLOW_USER_SRP_AUTH");
    // Neither mode has a second client, through which the attribute could be written instead.
    for (const each of [local, template]) each.resourceCountIs("AWS::Cognito::UserPoolClient", 1);
  });

  it("replaces the app client when SAML is turned on or off, and never updates one in place", () => {
    // One client updated in place would keep its id, and a token a local user obtained before
    // the switch would gain write access to custom:groups with the client's new settings.
    const before = webClientId(local);
    const after = webClientId(template);
    expect(webClientConstructIds(localStack)).toEqual([PORTAL_LOCAL_CLIENT_ID]);
    expect(webClientConstructIds(stack)).toEqual([PORTAL_WORKFORCE_CLIENT_ID]);
    expect(PORTAL_LOCAL_CLIENT_ID).not.toBe(PORTAL_WORKFORCE_CLIENT_ID);
    expect(before).not.toBe(after);
    // The local client keeps the id it had before there were two, so a deployment that stays
    // local is not asked to replace its client.
    expect(before).toBe("IdentityUserPoolWebClient274C53C4");
    // Neither template holds the other's client: the switch deletes the earlier one.
    expect(Object.keys(local.toJSON().Resources)).not.toContain(after);
    expect(Object.keys(template.toJSON().Resources)).not.toContain(before);
    expect(webClient(local).ClientName).toBe("agenticai-portal-web-nonprod");
    expect(webClient(template).ClientName).toBe("agenticai-portal-web-workforce-nonprod");
    // Everything that names the client follows it: the output, the API's authorizer audience,
    // and what the read function verifies a token against.
    for (const [each, id] of [
      [local, before],
      [template, after],
    ] as const) {
      expect(each.findOutputs("PortalUserPoolClientId").PortalUserPoolClientId.Value).toEqual({ Ref: id });
      const [authorizer] = resourcesOf(each, "AWS::ApiGatewayV2::Authorizer");
      expect((authorizer.JwtConfiguration as { Audience: unknown[] }).Audience).toEqual([{ Ref: id }]);
      expect(JSON.stringify(readFunctionEnvironment(each).PORTAL_JWT_AUDIENCE)).toContain(id);
    }
    // The same from context, which is how an operator turns it on.
    const map = { "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) };
    expect(webClientId(portalFromContext({ ...map, "agenticai/portalSamlMetadataUrl": SAML_METADATA_URL }))).toBe(after);
    expect(webClientId(portalFromContext(map))).toBe(before);
  });

  it("says at synthesis that a group list over 2,048 characters refuses the sign-in", () => {
    expect(PORTAL_GROUPS_ATTRIBUTE_MAX_LENGTH).toBe(2048);
    const notes = (of: Stack): string[] =>
      Annotations.fromStack(of)
        .findInfo("*", Match.stringLikeRegexp("Portal identity: Amazon Cognito stores all the groups"))
        .map((entry) => String(entry.entry.data));
    expect(notes(stack)).toEqual([PORTAL_SAML_GROUPS_LIMIT_NOTE]);
    expect(PORTAL_SAML_GROUPS_LIMIT_NOTE).toContain("at most 2048 characters");
    expect(PORTAL_SAML_GROUPS_LIMIT_NOTE).toContain("cannot sign in");
    expect(PORTAL_SAML_GROUPS_LIMIT_NOTE).toContain("send only the groups the portal maps to a role");
    // A note, not a warning: `cdk synth --strict` still passes.
    expect(Annotations.fromStack(stack).findWarning("*", Match.stringLikeRegexp("Portal identity"))).toEqual([]);
    expect(Annotations.fromStack(stack).findError("*", Match.stringLikeRegexp("Portal identity"))).toEqual([]);
    // Twins: nothing is said while the pool holds local users, or with Microsoft Entra ID sign-in.
    expect(notes(localStack)).toEqual([]);
    expect(notes(portalStack("entra", { samlMetadataUrl: SAML_METADATA_URL }))).toEqual([]);
  });

  it("publishes what the SAML application is created with, before and after SAML is on", () => {
    for (const each of [local, template]) {
      const pool = Object.keys(each.findResources("AWS::Cognito::UserPool"))[0];
      // The hosted sign-in domain of this pool, then the path Amazon Cognito receives assertions on.
      const domain = each.findResources("AWS::Cognito::UserPoolDomain");
      expect(Object.values(domain).map((d) => (d as { Properties: { Domain: string } }).Properties.Domain)).toEqual([
        `agenticai-portal-nonprod-${PLATFORM}`,
      ]);
      expect(JSON.parse(outputText(each, "PortalSamlAcsUrl"))).toEqual({
        "Fn::Join": ["", ["https://", { Ref: Object.keys(domain)[0] }, `.auth.${REGION}.amazoncognito.com/saml2/idpresponse`]],
      });
      const audience = outputText(each, "PortalSamlAudience");
      expect(JSON.parse(audience)).toEqual({ "Fn::Join": ["", ["urn:amazon:cognito:sp:", { Ref: pool }]] });
    }
  });

  it("refuses a metadata URL that is not https", () => {
    expect(() => portalStack("cognito", { samlMetadataUrl: "http://idp.example/metadata" })).toThrow(
      /samlMetadataUrl must be an https URL/,
    );
    expect(() => portalStack("cognito", { samlMetadataUrl: SAML_METADATA_URL })).not.toThrow();
  });

  it("passes cdk-nag", () => {
    expect(nagErrors(stack)).toEqual([]);
  });
});

describe("Phase 27 — OIDC sign-in with Microsoft Entra ID creates nothing in Amazon Cognito", () => {
  const stack = portalStack("entra");
  const template = Template.fromStack(stack);

  it("has no user pool, client, group, identity provider or SAML output", () => {
    for (const type of [
      "AWS::Cognito::UserPool",
      "AWS::Cognito::UserPoolClient",
      "AWS::Cognito::UserPoolGroup",
      "AWS::Cognito::UserPoolDomain",
      "AWS::Cognito::UserPoolIdentityProvider",
    ]) {
      template.resourceCountIs(type, 0);
    }
    for (const name of ["PortalSamlAcsUrl", "PortalSamlAudience", "PortalUserPoolId", "PortalUserPoolClientId"]) {
      expect(Object.keys(template.findOutputs(name))).toHaveLength(0);
    }
    // Twin: the Cognito variants publish all four.
    const cognito = Template.fromStack(portalStack());
    for (const name of ["PortalSamlAcsUrl", "PortalSamlAudience", "PortalUserPoolId", "PortalUserPoolClientId"]) {
      expect(Object.keys(cognito.findOutputs(name))).toHaveLength(1);
    }
  });

  it("gives the read function the tenant's issuer, audience, key set and role map, and the same read scope", () => {
    const environment = readFunctionEnvironment(template);
    expect(environment.PORTAL_IDENTITY_PROVIDER).toBe("entra");
    expect(environment.PORTAL_JWT_ISSUER).toBe(`https://login.microsoftonline.com/${ENTRA.tenantId}/v2.0`);
    expect(JSON.parse(String(environment.PORTAL_JWT_AUDIENCE))).toEqual([ENTRA.apiAudience]);
    expect(environment.PORTAL_JWKS_URL).toBe(`https://login.microsoftonline.com/${ENTRA.tenantId}/discovery/v2.0/keys`);
    expect(JSON.parse(String(environment.PORTAL_GROUP_ROLE_MAP))).toEqual(ENTRA.groupRoleMap);
    expect(environment.PORTAL_READ_SCOPE).toBe("tenant");
    expect(JSON.parse(String(environment.PORTAL_GROUP_TENANT_MAP))).toEqual(TENANT_MAP);
    // Twin: the Cognito variant names its own pool as issuer and has no separate key set address.
    const cognito = readFunctionEnvironment(Template.fromStack(portalStack()));
    expect(cognito.PORTAL_IDENTITY_PROVIDER).toBe("cognito");
    expect(cognito.PORTAL_JWKS_URL).toBeUndefined();
    expect(JSON.stringify(cognito.PORTAL_JWT_ISSUER)).toContain("cognito-idp.");
  });

  it("tells the web application to sign in with the tenant, and ignores SAML settings", () => {
    expect(stack.webConfig).toMatchObject({
      authProvider: "entra",
      entra: { tenantId: ENTRA.tenantId, clientId: ENTRA.spaClientId, apiScope: ENTRA.apiScope },
    });
    expect(stack.webConfig.cognito).toBeUndefined();
    const withSaml = Template.fromStack(portalStack("entra", { samlMetadataUrl: SAML_METADATA_URL }));
    withSaml.resourceCountIs("AWS::Cognito::UserPoolIdentityProvider", 0);
    // Twin: the Cognito variant points the web application at the pool's hosted sign-in.
    expect(portalStack().webConfig).toMatchObject({ authProvider: "cognito" });
  });

  it("requires a role map and a known provider from context", () => {
    const map = { "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) };
    const entra = {
      tenantId: ENTRA.tenantId,
      spaClientId: ENTRA.spaClientId,
      apiAudience: ENTRA.apiAudience,
      apiScope: ENTRA.apiScope,
    };
    expect(() => portalFromContext({ ...map, "agenticai/portalIdentityProvider": "saml" })).toThrow(
      /portalIdentityProvider must be 'cognito' or 'entra'/,
    );
    expect(() =>
      portalFromContext({ ...map, "agenticai/portalIdentityProvider": "entra", "agenticai/portalEntra": JSON.stringify(entra) }),
    ).toThrow(/requires context 'agenticai\/portalEntra'/);
    const template = portalFromContext({
      ...map,
      "agenticai/portalIdentityProvider": "entra",
      "agenticai/portalEntra": JSON.stringify(entra),
      "agenticai/portalGroupRoleMap": JSON.stringify(ENTRA.groupRoleMap),
    });
    template.resourceCountIs("AWS::Cognito::UserPool", 0);
    expect(readFunctionEnvironment(template).PORTAL_IDENTITY_PROVIDER).toBe("entra");
  });
});
