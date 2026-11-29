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
 *   - every data route sits behind the portal's authorizer (origin secret,
 *     token, caller header) and only GET exists;
 *   - hosting is private S3 behind CloudFront with the edge web ACL, and the
 *     API is a second origin of the same distribution: its own endpoint is
 *     closed to a request without the origin secret, the web application
 *     calls it on its own origin, and the web ACL limits API requests per
 *     signed-in person and per source address;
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
import { spawnSync } from "node:child_process";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App as CdkApp, Aspects, CfnResource, Stack } from "aws-cdk-lib";
import { Annotations, Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";

import {
  PORTAL_API_BASE_PATH,
  PORTAL_API_CALLER_RATE_LIMIT,
  PORTAL_API_PATH_PATTERN,
  PORTAL_API_PATH_PREFIX,
  PORTAL_API_SOURCE_RATE_LIMIT,
  PORTAL_AUTHORIZER_RESERVED_CONCURRENCY,
  PORTAL_AUTHORIZER_RESULT_TTL_SECONDS,
  PORTAL_AUTHORIZER_TIMEOUT_SECONDS,
  PORTAL_CALLER_HEADER,
  PORTAL_DEFAULT_ROUTE_THROTTLE,
  PORTAL_HEALTH_ROUTE_KEY,
  PORTAL_HEALTH_ROUTE_THROTTLE,
  PORTAL_ORIGIN_VERIFY_HEADER,
  PORTAL_RATE_LIMITED_BODY,
  PORTAL_UNCACHED_ERROR_CODES,
  PortalApi,
  PortalOriginSecrets,
  PortalWebHosting,
  assertPortalApiRateLimits,
  portalOriginSecretName,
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
import { appWritingUnder } from "./fixtures/scratch-app";
import { dependenciesOf, dependencyCycle } from "./fixtures/template-graph";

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
// Every App of this suite writes its cloud assembly under `assets`, which is removed when the
// suite ends (see fixtures/scratch-app.ts for why).
const App = appWritingUnder(assets);
type App = CdkApp;
const apiCode = path.join(assets, "api");
const webDist = path.join(assets, "web");
fs.mkdirSync(apiCode);
fs.mkdirSync(webDist);
for (const name of ["handler.py", "authorizer_handler.py"]) {
  fs.writeFileSync(path.join(apiCode, name), "def handler(event, context):\n    return {}\n");
}
fs.writeFileSync(path.join(webDist, "index.html"), "<!doctype html><title>portal</title>\n");

/** The portal applications' own sources, read where this suite pins what the stack and they must agree on. */
const PORTAL_APPS = path.join(__dirname, "..", "..", "apps", "agent-factory-portal");
const apiSource = (...parts: string[]): string => fs.readFileSync(path.join(PORTAL_APPS, "api", ...parts), "utf8");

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

function edgeStack(
  cidrs: readonly string[] = ["198.51.100.0/24"],
  limits: { apiCallerRateLimit?: number; apiSourceRateLimit?: number } = {},
): AgentFactoryPortalEdgeStack {
  const app = new App();
  withNag(app);
  return new AgentFactoryPortalEdgeStack(app, "Edge", {
    env: { account: PLATFORM, region: "us-east-1" },
    environment: "nonprod",
    allowedIpv4Cidrs: cidrs,
    ...limits,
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

  it("exposes GET routes only, with the caller authorizer on every data route and no route without one", () => {
    const routes = Object.values(template.findResources("AWS::ApiGatewayV2::Route")).map(
      (r) => (r as { Properties: { RouteKey: string; AuthorizationType: string; AuthorizerId: unknown } }).Properties,
    );
    expect(routes.map((r) => r.RouteKey).sort()).toEqual(["GET /api/v1/health", "GET /api/v1/{proxy+}"]);
    const authorizers = authorizerIds(template);
    const data = routes.find((r) => r.RouteKey === "GET /api/v1/{proxy+}")!;
    expect(data.AuthorizationType).toBe("CUSTOM");
    expect(data.AuthorizerId).toEqual({ Ref: authorizers.PortalCaller });
    // The liveness route needs no token, but it is not open: it names the origin secret, and
    // it is the only route that uses that authorizer.
    const health = routes.find((r) => r.RouteKey === "GET /api/v1/health")!;
    expect(health.AuthorizationType).toBe("CUSTOM");
    expect(health.AuthorizerId).toEqual({ Ref: authorizers.PortalOrigin });
    expect(routes.filter((r) => JSON.stringify(r.AuthorizerId) === JSON.stringify(health.AuthorizerId))).toHaveLength(1);
    expect(routes.filter((r) => r.AuthorizationType !== "CUSTOM")).toEqual([]);
    template.hasResourceProperties("AWS::ApiGatewayV2::Stage", {
      AccessLogSettings: Match.objectLike({ DestinationArn: Match.anyValue() }),
    });
  });

  it("has no CORS configuration: the web application calls the API on its own origin", () => {
    const [api] = resourcesOf(template, "AWS::ApiGatewayV2::Api");
    expect(api.CorsConfiguration).toBeUndefined();
    expect(stack.webConfig.apiBaseUrl).toBe("/api/v1");
    // The functions still know the portal origin, for their own checks.
    expect(JSON.stringify(readFunctionEnvironment(template).PORTAL_ALLOWED_ORIGINS)).toContain("DomainName");
  });

  it("hosts the web application privately behind CloudFront with the edge web ACL", () => {
    template.hasResourceProperties("AWS::CloudFront::Distribution", {
      DistributionConfig: Match.objectLike({ WebACLId: WEB_ACL, DefaultRootObject: "index.html" }),
    });
    template.resourceCountIs("AWS::CloudFront::OriginAccessControl", 1);
    // A web ACL block must stay a 403: no error response names a page or another status code,
    // so none can turn it into the application shell. Client-side routes are rewritten at the
    // viewer request instead. What the entries do set is an error caching time of zero, for
    // each status code CloudFront keeps when an origin answers with it (documented: 404, 414 and
    // the 5xx codes always; 400, 403 and 405 when the origin sends a Cache-Control header), so
    // one person's error is never kept for the next. Each entry holds exactly these two settings.
    const distribution = Object.values(template.findResources("AWS::CloudFront::Distribution"))[0] as {
      Properties: { DistributionConfig: { CustomErrorResponses?: Record<string, unknown>[] } };
    };
    const errors = distribution.Properties.DistributionConfig.CustomErrorResponses ?? [];
    expect(errors).toEqual(PORTAL_UNCACHED_ERROR_CODES.map((code) => ({ ErrorCode: code, ErrorCachingMinTTL: 0 })));
    expect([...PORTAL_UNCACHED_ERROR_CODES]).toEqual([400, 403, 404, 405, 414, 500, 501, 502, 503, 504]);
    for (const entry of errors) {
      expect(Object.keys(entry).sort()).toEqual(["ErrorCachingMinTTL", "ErrorCode"]);
    }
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
    const environment = authorizerFunction(template).Environment as { Variables: Record<string, unknown> };
    expect(environment.Variables.PORTAL_IDENTITY_PROVIDER).toBe("entra");
    expect(environment.Variables.PORTAL_JWT_ISSUER).toBe(`https://login.microsoftonline.com/${ENTRA.tenantId}/v2.0`);
    expect(JSON.parse(String(environment.Variables.PORTAL_JWT_AUDIENCE))).toEqual([ENTRA.apiAudience]);
    expect(environment.Variables.PORTAL_JWKS_URL).toBe(
      `https://login.microsoftonline.com/${ENTRA.tenantId}/discovery/v2.0/keys`,
    );
    // The same authorizers as with Amazon Cognito: the provider changes what the function
    // verifies against, not how the gateway is wired.
    expect(Object.keys(authorizerIds(template)).sort()).toEqual(["PortalCaller", "PortalOrigin"]);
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
    // The log keeps no token, no cookie and no value of the origin header (a viewer has no
    // reason to send one; if it is the secret, it is not written down). The caller header is
    // kept: it says which person a limit acted on.
    const [logging] = resourcesOf(template, "AWS::WAFv2::LoggingConfiguration");
    expect(logging.RedactedFields).toEqual([
      { SingleHeader: { Name: "authorization" } },
      { SingleHeader: { Name: "cookie" } },
      { SingleHeader: { Name: "x-origin-verify" } },
    ]);
    expect(JSON.stringify(logging.RedactedFields)).not.toContain("x-portal-caller");
  });

  type Rule = {
    Name: string;
    Priority: number;
    Action?: { Block?: { CustomResponse?: Record<string, unknown> } };
    Statement: {
      RateBasedStatement?: Record<string, unknown>;
      ManagedRuleGroupStatement?: Record<string, unknown>;
    };
  };
  const rulesOf = (stack: Stack): Rule[] => {
    const [acl] = resourcesOf(Template.fromStack(stack), "AWS::WAFv2::WebACL");
    return [...(acl.Rules as Rule[])].sort((a, b) => a.Priority - b.Priority);
  };
  const API_PATH = {
    ByteMatchStatement: {
      FieldToMatch: { UriPath: {} },
      PositionalConstraint: "STARTS_WITH",
      SearchString: "/api/",
      TextTransformations: [{ Priority: 0, Type: "NONE" }],
    },
  };
  const TOO_MANY = {
    Block: {
      CustomResponse: {
        ResponseCode: 429,
        CustomResponseBodyKey: "rate-limited",
        ResponseHeaders: [{ Name: "retry-after", Value: "60" }],
      },
    },
  };

  it("keeps the allow list first and limits API requests per signed-in person, then per source address", () => {
    const rules = rulesOf(edgeStack());
    // The order is part of the contract. A rule counts the requests it evaluates, and a blocked
    // request is evaluated by no later rule. With the person first, the requests of a person
    // over the limit stop there and no longer count against the address, so the other people
    // behind that address keep being served. The allow list stands before both, so an address
    // outside it is never counted for anyone.
    expect(rules.map((r) => r.Name)).toEqual([
      "BlockSourcesOutsideAllowList",
      "ApiRateLimitPerCaller",
      "ApiRateLimitPerSource",
      "RateLimitPerSource",
      "AWSManagedRulesAmazonIpReputationList",
      "AWSManagedRulesCommonRuleSet",
      "AWSManagedRulesKnownBadInputsRuleSet",
    ]);
    expect(rules.map((r) => r.Priority)).toEqual([0, 1, 2, 3, 4, 5, 6]);
    const byName = (name: string): Rule => rules.find((r) => r.Name === name)!;

    // The person is the caller header, never the Authorization header: a signed-in person can
    // mint tokens at will, and the API's authorizer refuses a caller header that is not the
    // token's subject. No path in the scope: a request is counted for the person it names
    // however its path is written (CloudFront normalizes a path before it picks a behaviour;
    // the web ACL sees the path as it was sent).
    const caller = byName("ApiRateLimitPerCaller");
    expect(caller.Statement.RateBasedStatement).toEqual({
      Limit: PORTAL_API_CALLER_RATE_LIMIT,
      AggregateKeyType: "CUSTOM_KEYS",
      CustomKeys: [{ Header: { Name: "x-portal-caller", TextTransformations: [{ Priority: 0, Type: "NONE" }] } }],
      EvaluationWindowSec: 60,
    });
    expect(caller.Action).toEqual(TOO_MANY);
    expect(JSON.stringify(caller.Statement).toLowerCase()).not.toContain("authorization");
    expect([PORTAL_API_CALLER_RATE_LIMIT, PORTAL_API_SOURCE_RATE_LIMIT]).toEqual([300, 900]);

    const source = byName("ApiRateLimitPerSource");
    expect(source.Statement.RateBasedStatement).toEqual({
      Limit: PORTAL_API_SOURCE_RATE_LIMIT,
      AggregateKeyType: "IP",
      EvaluationWindowSec: 60,
      ScopeDownStatement: API_PATH,
    });
    expect(source.Action).toEqual(TOO_MANY);

    // The limit that was there before now counts the web application only, and still answers 403.
    // It and the rule before it divide the requests by one and the same test, so every request
    // that reaches them is counted for its address by exactly one of the two.
    const site = byName("RateLimitPerSource");
    expect(site.Statement.RateBasedStatement).toEqual({
      Limit: 1000,
      AggregateKeyType: "IP",
      ScopeDownStatement: { NotStatement: { Statement: API_PATH } },
    });
    expect(site.Action).toEqual({ Block: {} });
    expect((site.Statement.RateBasedStatement!.ScopeDownStatement as { NotStatement: { Statement: unknown } }).NotStatement.Statement).toEqual(
      source.Statement.RateBasedStatement!.ScopeDownStatement,
    );

    // The answer to a person over a limit is JSON the web application shows, with no em-dash.
    const [acl] = resourcesOf(Template.fromStack(edgeStack()), "AWS::WAFv2::WebACL");
    expect(acl.CustomResponseBodies).toEqual({
      "rate-limited": { ContentType: "APPLICATION_JSON", Content: PORTAL_RATE_LIMITED_BODY },
    });
    expect(JSON.parse(PORTAL_RATE_LIMITED_BODY)).toEqual({ detail: "Too many requests. Wait a minute and try again." });
  });

  it("counts, and does not block, a body over 8 KB, and overrides no other managed rule", () => {
    const rules = rulesOf(edgeStack());
    const common = rules.find((r) => r.Name === "AWSManagedRulesCommonRuleSet")!;
    expect(common.Statement.ManagedRuleGroupStatement).toEqual({
      VendorName: "AWS",
      Name: "AWSManagedRulesCommonRuleSet",
      RuleActionOverrides: [{ Name: "SizeRestrictions_BODY", ActionToUse: { Count: {} } }],
    });
    for (const name of ["AWSManagedRulesAmazonIpReputationList", "AWSManagedRulesKnownBadInputsRuleSet"]) {
      const group = rules.find((r) => r.Name === name)!;
      expect(group.Statement.ManagedRuleGroupStatement).toEqual({ VendorName: "AWS", Name: name });
    }
  });

  it("keeps the API rules, in the same order, when the portal is open to any address", () => {
    const rules = rulesOf(edgeStack([]));
    expect(rules.map((r) => r.Name).slice(0, 3)).toEqual([
      "ApiRateLimitPerCaller",
      "ApiRateLimitPerSource",
      "RateLimitPerSource",
    ]);
    expect(rules.map((r) => r.Priority)).toEqual([0, 1, 2, 3, 4, 5]);
  });

  it("takes the two limits from the operator and refuses ones that would not protect the API", () => {
    const rules = rulesOf(edgeStack(undefined, { apiCallerRateLimit: 120, apiSourceRateLimit: 600 }));
    expect(rules.find((r) => r.Name === "ApiRateLimitPerCaller")!.Statement.RateBasedStatement!.Limit).toBe(120);
    expect(rules.find((r) => r.Name === "ApiRateLimitPerSource")!.Statement.RateBasedStatement!.Limit).toBe(600);
    // Equal limits are accepted: the caller rule may be as wide as the source rule, not wider.
    expect(() => assertPortalApiRateLimits(600, 600)).not.toThrow();
    expect(() => edgeStack(undefined, { apiCallerRateLimit: 601, apiSourceRateLimit: 600 })).toThrow(
      /caller rate limit \(601\) must not be above the API source rate limit \(600\)/,
    );
    // One address must not be able to use the whole shared read budget (25 per second).
    const budget = PORTAL_DEFAULT_ROUTE_THROTTLE.rateLimit * 60;
    expect(budget).toBe(1500);
    expect(() => assertPortalApiRateLimits(300, budget - 1)).not.toThrow();
    expect(() => edgeStack(undefined, { apiSourceRateLimit: budget })).toThrow(/must stay below the API's shared read budget/);
    // A rate-based rule accepts 10 or more.
    expect(() => assertPortalApiRateLimits(10, 10)).not.toThrow();
    expect(() => edgeStack(undefined, { apiCallerRateLimit: 9 })).toThrow(/caller rate limit must be a whole number of 10 or more/);
    expect(() => edgeStack(undefined, { apiSourceRateLimit: 9, apiCallerRateLimit: 9 })).toThrow(/10 or more/);
    expect(() => edgeStack(undefined, { apiCallerRateLimit: 12.5 })).toThrow(/whole number/);
  });

  it("reads the two limits from context", () => {
    const edge = (extra: Record<string, unknown>): Rule[] => {
      const app = new App({
        context: {
          "agenticai/portalEnvironment": "nonprod",
          "agenticai/portalAccountId": PLATFORM,
          "agenticai/portalAllowedCidrs": "198.51.100.0/24",
          ...extra,
        },
      });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal-edge", REGION)).toBe(true);
      return rulesOf(app.node.findChild("AgenticAI-AgentFactoryPortal-Edge-nonprod") as Stack);
    };
    const limit = (rules: Rule[], name: string): unknown =>
      rules.find((r) => r.Name === name)!.Statement.RateBasedStatement!.Limit;
    const defaults = edge({});
    expect(limit(defaults, "ApiRateLimitPerCaller")).toBe(300);
    expect(limit(defaults, "ApiRateLimitPerSource")).toBe(900);
    const set = edge({ "agenticai/portalApiCallerRateLimit": "200", "agenticai/portalApiSourceRateLimit": 1200 });
    expect(limit(set, "ApiRateLimitPerCaller")).toBe(200);
    expect(limit(set, "ApiRateLimitPerSource")).toBe(1200);
    expect(() => edge({ "agenticai/portalApiCallerRateLimit": "many" })).toThrow(
      /agenticai\/portalApiCallerRateLimit must be a whole number/,
    );
    expect(() => edge({ "agenticai/portalApiSourceRateLimit": "1e3" })).toThrow(
      /agenticai\/portalApiSourceRateLimit must be a whole number/,
    );
    expect(() => edge({ "agenticai/portalApiSourceRateLimit": "1500" })).toThrow(/shared read budget/);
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

  it("refuses an API bundle built before the authorizer function existed", () => {
    // Every route waits on the authorizer function. A bundle without its entry point would
    // deploy cleanly and answer every request with an error, so synthesis stops instead.
    const stale = path.join(assets, "stale-api");
    fs.mkdirSync(stale);
    fs.writeFileSync(path.join(stale, "handler.py"), "def handler(event, context):\n    return {}\n");
    const stage = (apiCodePath: string): boolean =>
      addAgentFactoryPortalStage(
        new App({
          context: {
            "agenticai/portalEnvironment": "nonprod",
            "agenticai/portalAccountId": PLATFORM,
            "agenticai/portalWebAclArn": WEB_ACL,
            "agenticai/portalApiCodePath": apiCodePath,
            "agenticai/portalWebDistPath": webDist,
            "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
          },
        }),
        "agent-factory-portal",
        REGION,
      );
    expect(() => stage(stale)).toThrow(/has no authorizer_handler\.py, which this stack deploys.*Build it again/);
    // Twin: the same bundle with the entry point is taken.
    fs.writeFileSync(path.join(stale, "authorizer_handler.py"), "def handler(event, context):\n    return {}\n");
    expect(stage(stale)).toBe(true);
    // The name asked for is the one the function is configured with and the API's build copies.
    expect(apiSource("build.sh")).toMatch(/^cp handler\.py .*\bauthorizer_handler\.py\b/m);
    expect(apiSource("authorizer_handler.py")).toMatch(/^handler = /m);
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

/** The authorizer function (the only function whose handler is authorizer_handler.handler). */
function authorizerFunction(template: Template): Record<string, unknown> {
  const functions = resourcesOf(template, "AWS::Lambda::Function").filter(
    (f) => f.Handler === "authorizer_handler.handler",
  );
  expect(functions).toHaveLength(1);
  return functions[0];
}

/** Logical id of each API Gateway authorizer, by its name. */
function authorizerIds(template: Template): Record<string, string> {
  const found = template.findResources("AWS::ApiGatewayV2::Authorizer") as Record<
    string,
    { Properties: { Name: string } }
  >;
  return Object.fromEntries(Object.entries(found).map(([id, a]) => [a.Properties.Name, id]));
}

type DistributionConfig = {
  Origins: Record<string, unknown>[];
  CacheBehaviors?: Record<string, unknown>[];
  DefaultCacheBehavior: Record<string, unknown>;
};

function distributionConfig(template: Template): DistributionConfig {
  const [distribution] = resourcesOf(template, "AWS::CloudFront::Distribution");
  return distribution.DistributionConfig as DistributionConfig;
}

/** The one behaviour of the distribution besides the default. */
function apiBehaviour(template: Template): Record<string, unknown> {
  const behaviours = distributionConfig(template).CacheBehaviors ?? [];
  expect(behaviours).toHaveLength(1);
  return behaviours[0];
}

/** Logical id of each origin secret, by its name. */
function originSecretIds(template: Template): Record<string, string> {
  const found = template.findResources("AWS::SecretsManager::Secret") as Record<string, { Properties: { Name: string } }>;
  return Object.fromEntries(Object.entries(found).map(([id, s]) => [s.Properties.Name, id]));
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

  it("needs no CORS exposure for the scope header or the download header in either scope", () => {
    // The web application reads both headers from answers on its own origin, which a browser
    // never hides. Neither scope adds a CORS configuration to the API.
    for (const template of [
      Template.fromStack(portalStack("cognito", { readScope: "tenant" })),
      Template.fromStack(portalStack("cognito", { readScope: "fleet", groupTenantMap: undefined })),
    ]) {
      const [api] = resourcesOf(template, "AWS::ApiGatewayV2::Api");
      expect(api.CorsConfiguration).toBeUndefined();
      // Twin: the API behaviour of the distribution is there in both.
      expect(apiBehaviour(template).PathPattern).toBe("/api/*");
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
    // Everything that names the client follows it: the output, what the API's authorizer
    // function verifies a token against, and what the read function does.
    for (const [each, id] of [
      [local, before],
      [template, after],
    ] as const) {
      expect(each.findOutputs("PortalUserPoolClientId").PortalUserPoolClientId.Value).toEqual({ Ref: id });
      const variables = (authorizerFunction(each).Environment as { Variables: Record<string, unknown> }).Variables;
      expect(JSON.stringify(variables.PORTAL_JWT_AUDIENCE)).toContain(id);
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

describe("Phase 27 — the API behind the distribution", () => {
  const stack = portalStack();
  const template = Template.fromStack(stack);
  const secrets = originSecretIds(template);
  const G1 = "agenticai-portal-nonprod/origin-verify/g1";
  const G2 = "agenticai-portal-nonprod/origin-verify/g2";

  it("has exactly two authorizers on one function, with simple responses and the measured identity sources", () => {
    const authorizers = resourcesOf(template, "AWS::ApiGatewayV2::Authorizer");
    expect(authorizers).toHaveLength(2);
    const byName = Object.fromEntries(authorizers.map((a) => [a.Name as string, a]));
    for (const authorizer of authorizers) {
      expect(authorizer.AuthorizerType).toBe("REQUEST");
      expect(authorizer.EnableSimpleResponses).toBe(true);
      expect(authorizer.AuthorizerPayloadFormatVersion).toBe("2.0");
      // Measured: an answer is reused for this long under the same header values, a failure and
      // a denial included. One minute, so a wrong answer cannot stay on a caller for longer.
      expect(authorizer.AuthorizerResultTtlInSeconds).toBe(PORTAL_AUTHORIZER_RESULT_TTL_SECONDS);
      expect(JSON.stringify(authorizer.AuthorizerUri)).toContain("ApiAuthorizerFunction");
      expect(authorizer.JwtConfiguration).toBeUndefined();
    }
    expect(PORTAL_AUTHORIZER_RESULT_TTL_SECONDS).toBe(60);
    // A request missing one of these is answered 401 by API Gateway without invoking anything.
    expect(byName.PortalCaller.IdentitySource).toEqual([
      "$request.header.x-origin-verify",
      "$request.header.Authorization",
      "$request.header.x-portal-caller",
    ]);
    // The liveness route needs no token: the origin secret alone.
    expect(byName.PortalOrigin.IdentitySource).toEqual(["$request.header.x-origin-verify"]);
    // API Gateway may invoke the function for these two authorizers and for nothing else.
    const permissions = resourcesOf(template, "AWS::Lambda::Permission").filter((p) =>
      JSON.stringify(p.FunctionName).includes("ApiAuthorizerFunction"),
    );
    expect(permissions).toHaveLength(2);
    for (const permission of permissions) {
      expect(permission.Principal).toBe("apigateway.amazonaws.com");
      expect(JSON.stringify(permission.SourceArn)).toContain("/authorizers/");
    }
  });

  it("configures the authorizer function with the token settings and the secret ARNs, never a secret value", () => {
    const fn = authorizerFunction(template);
    expect(fn).toMatchObject({
      Runtime: "python3.13",
      Architectures: ["arm64"],
      MemorySize: 512,
      Timeout: PORTAL_AUTHORIZER_TIMEOUT_SECONDS,
      ReservedConcurrentExecutions: PORTAL_AUTHORIZER_RESERVED_CONCURRENCY,
      TracingConfig: { Mode: "Active" },
    });
    // A throttled authorizer is a failure the gateway keeps for the result TTL; a throttled
    // function behind a route fails one request. So the authorizer has more room than the
    // read function, and it is always limited: a flood of distinct header values cannot take
    // more than this from the account.
    const readFunction = resourcesOf(template, "AWS::Lambda::Function").find((f) => f.Handler === "handler.handler")!;
    expect(readFunction.ReservedConcurrentExecutions).toBe(20);
    expect(PORTAL_AUTHORIZER_RESERVED_CONCURRENCY).toBe(50);
    expect(PORTAL_AUTHORIZER_RESERVED_CONCURRENCY).toBeGreaterThan(readFunction.ReservedConcurrentExecutions as number);
    const variables = (fn.Environment as { Variables: Record<string, unknown> }).Variables;
    // Exactly what the function's settings loader reads (with Amazon Cognito there is no key-set address).
    expect(Object.keys(variables).sort()).toEqual([
      "PORTAL_HEALTH_ROUTE_KEY",
      "PORTAL_IDENTITY_PROVIDER",
      "PORTAL_JWT_AUDIENCE",
      "PORTAL_JWT_ISSUER",
      "PORTAL_ORIGIN_SECRET_ARNS",
    ]);
    expect(variables.PORTAL_HEALTH_ROUTE_KEY).toBe("GET /api/v1/health");
    expect(variables.PORTAL_IDENTITY_PROVIDER).toBe("cognito");
    // The same issuer and audience the read function verifies against.
    const read = readFunctionEnvironment(template);
    expect(variables.PORTAL_JWT_ISSUER).toEqual(read.PORTAL_JWT_ISSUER);
    expect(variables.PORTAL_JWT_AUDIENCE).toEqual(read.PORTAL_JWT_AUDIENCE);
    // A JSON list of ARNs (a Ref of a secret is its ARN), oldest generation first.
    expect(variables.PORTAL_ORIGIN_SECRET_ARNS).toEqual({
      "Fn::Join": ["", ['["', { Ref: secrets[G1] }, '","', { Ref: secrets[G2] }, '"]']],
    });
    expect(JSON.stringify(fn)).not.toContain("{{resolve:");
    // No other function is told where the secrets are.
    for (const other of resourcesOf(template, "AWS::Lambda::Function").filter((f) => f !== fn)) {
      expect(JSON.stringify(other)).not.toContain("PORTAL_ORIGIN_SECRET_ARNS");
      expect(JSON.stringify(other)).not.toContain("OriginSecrets");
    }
  });

  it("lets the authorizer role read the origin secret generations and write its own logs and traces, nothing else", () => {
    const functionRole = (authorizerFunction(template).Role as { "Fn::GetAtt": string[] })["Fn::GetAtt"][0];
    const role = (template.toJSON().Resources as Record<string, Resource>)[functionRole];
    // A generated name (it falls under the execution policy's stack-name prefix) and no AWS managed policy.
    expect(role.Properties.RoleName).toBeUndefined();
    expect(role.Properties.ManagedPolicyArns).toBeUndefined();
    expect(role.Properties.Policies).toBeUndefined();
    const policies = Object.values(template.findResources("AWS::IAM::ManagedPolicy"))
      .map((p) => (p as { Properties: { Roles: unknown; PolicyDocument: { Statement: Statement[] } } }).Properties)
      .filter((p) => JSON.stringify(p.Roles) === JSON.stringify([{ Ref: functionRole }]));
    expect(policies).toHaveLength(1);
    const statements = policies[0].PolicyDocument.Statement;
    expect(actionsOf(statements).sort()).toEqual([
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "secretsmanager:GetSecretValue",
      "xray:PutTelemetryRecords",
      "xray:PutTraceSegments",
    ]);
    const read = statements.find((s) => s.Sid === "AuthorizerReadOriginSecrets")!;
    expect(read.Resource).toEqual([{ Ref: secrets[G1] }, { Ref: secrets[G2] }]);
    expect(JSON.stringify(read.Resource)).not.toContain("*");
    // No inline policy anywhere near it, and no other role may read the secrets.
    const others = statementsOf(template).filter((s) => s !== read);
    expect(actionsOf(others).filter((a) => a.startsWith("secretsmanager:"))).toEqual([]);
    // From generation 2 on there are three, each named: the one before, the one in use, the next.
    const later = Template.fromStack(portalStack("cognito", { originSecretGeneration: 2 }));
    const ids = originSecretIds(later);
    const three = statementsOf(later).filter((s) => s.Sid === "AuthorizerReadOriginSecrets");
    expect(three).toHaveLength(1);
    expect(three[0].Resource).toEqual(
      [1, 2, 3].map((g) => ({ Ref: ids[`agenticai-portal-nonprod/origin-verify/g${g}`] })),
    );
    // The function starts only after its policy exists, so its first read of a secret is allowed.
    const resources = template.toJSON().Resources as Record<string, { Type: string; DependsOn?: string[]; Properties: Record<string, unknown> }>;
    const [functionId] = Object.keys(resources).filter(
      (id) => resources[id].Type === "AWS::Lambda::Function" && resources[id].Properties.Handler === "authorizer_handler.handler",
    );
    const [policyId] = Object.keys(resources).filter(
      (id) =>
        resources[id].Type === "AWS::IAM::ManagedPolicy" &&
        JSON.stringify(resources[id].Properties.Roles) === JSON.stringify([{ Ref: functionRole }]),
    );
    expect(resources[functionId].DependsOn).toContain(policyId);
  });

  it("serves /api/* from the API through the distribution: nothing cached, every viewer header but Host, HTTPS only, no function", () => {
    const config = distributionConfig(template);
    const behaviour = apiBehaviour(template);
    expect(behaviour).toEqual({
      PathPattern: "/api/*",
      AllowedMethods: ["GET", "HEAD", "OPTIONS", "PUT", "PATCH", "POST", "DELETE"],
      // The managed CachingDisabled and AllViewerExceptHostHeader policies.
      CachePolicyId: "4135ea2d-6df8-44a3-9df3-4b5a84be39ad",
      OriginRequestPolicyId: "b689b0a8-53d0-40ab-baf2-68738e2966ac",
      Compress: true,
      ResponseHeadersPolicyId: config.DefaultCacheBehavior.ResponseHeadersPolicyId,
      TargetOriginId: behaviour.TargetOriginId,
      // Refused, not redirected: a request in clear text would already have carried the token.
      ViewerProtocolPolicy: "https-only",
    });
    // The rewrite to the application shell stays on the web application's behaviour.
    expect(behaviour.FunctionAssociations).toBeUndefined();
    expect(config.DefaultCacheBehavior.FunctionAssociations).toHaveLength(1);

    expect(config.Origins).toHaveLength(2);
    const origin = config.Origins.find((o) => o.Id === behaviour.TargetOriginId)!;
    // The API's own endpoint; the default stage serves at the root, so no origin path.
    const [apiId] = Object.keys(template.findResources("AWS::ApiGatewayV2::Api"));
    expect(origin.DomainName).toEqual({
      "Fn::Join": ["", [{ Ref: apiId }, `.execute-api.${REGION}.`, { Ref: "AWS::URLSuffix" }]],
    });
    expect(origin.OriginPath).toBeUndefined();
    expect(origin.CustomOriginConfig).toEqual({
      OriginProtocolPolicy: "https-only",
      OriginSSLProtocols: ["TLSv1.2"],
      OriginReadTimeout: 30,
    });
  });

  it("sends the current origin secret as a dynamic reference: no value in the template", () => {
    const config = distributionConfig(template);
    const origin = config.Origins.find((o) => o.Id === apiBehaviour(template).TargetOriginId)!;
    expect(origin.OriginCustomHeaders).toEqual([
      {
        HeaderName: "x-origin-verify",
        HeaderValue: { "Fn::Join": ["", ["{{resolve:secretsmanager:", { Ref: secrets[G1] }, ":SecretString:::}}"]] },
      },
    ]);
    // The web application's origin carries no such header.
    const site = config.Origins.find((o) => o.Id !== origin.Id)!;
    expect(site.OriginCustomHeaders).toBeUndefined();
    // Each secret is generated by the service: the template holds a length, not a value.
    for (const secret of resourcesOf(template, "AWS::SecretsManager::Secret")) {
      expect(secret.SecretString).toBeUndefined();
      expect(secret.GenerateSecretString).toEqual({ PasswordLength: 64, ExcludePunctuation: true });
      expect(secret.KmsKeyId).toBeUndefined();
    }
  });

  it("keeps the generation before, the one in use and the next one, and rotation never replaces a kept one", () => {
    // Generation 1 has no generation before it.
    expect(Object.keys(secrets).sort()).toEqual([G1, G2]);
    const at = (generation: number): Template => Template.fromStack(portalStack("cognito", { originSecretGeneration: generation }));
    const two = originSecretIds(at(2));
    const three = originSecretIds(at(3));
    const name = (g: number): string => `agenticai-portal-nonprod/origin-verify/g${g}`;
    expect(Object.keys(two).sort()).toEqual([name(1), name(2), name(3)]);
    expect(Object.keys(three).sort()).toEqual([name(2), name(3), name(4)]);
    // A generation keeps its logical id from one deployment to the next, so CloudFormation
    // keeps the secret and its value: what the old authorizer accepts, the new header is.
    expect(two[name(1)]).toBe(secrets[G1]);
    expect(two[name(2)]).toBe(secrets[G2]);
    expect(three[name(2)]).toBe(two[name(2)]);
    expect(three[name(3)]).toBe(two[name(3)]);
    // CloudFront sends the generation in use, and the authorizer accepts all that are kept.
    const sent = (t: Template): unknown =>
      (distributionConfig(t).Origins.find((o) => o.OriginCustomHeaders)!.OriginCustomHeaders as { HeaderValue: unknown }[])[0]
        .HeaderValue;
    expect(JSON.stringify(sent(at(2)))).toContain(two[name(2)]);
    expect(JSON.stringify(sent(at(3)))).toContain(three[name(3)]);
    const accepted = (t: Template): string =>
      JSON.stringify((authorizerFunction(t).Environment as { Variables: Record<string, unknown> }).Variables.PORTAL_ORIGIN_SECRET_ARNS);
    for (const id of Object.values(three)) expect(accepted(at(3))).toContain(id);
    // Across a rotation from 2 to 3 the header on its way is accepted by both authorizers:
    // the old one (1, 2, 3) accepts the new header (3), the new one (2, 3, 4) the old header (2).
    expect(accepted(at(2))).toContain(three[name(3)]);
    expect(accepted(at(3))).toContain(two[name(2)]);
    // A deleted secret leaves no recovery window to block a redeployment (measured).
    const resources = at(2).toJSON().Resources as Record<string, { DeletionPolicy?: string }>;
    for (const id of Object.values(two)) expect(resources[id].DeletionPolicy).toBe("Delete");
    expect(at(3).findOutputs("PortalOriginSecretGeneration").PortalOriginSecretGeneration.Value).toBe("3");
  });

  it("refuses a generation that is not a whole number of 1 or more", () => {
    for (const bad of [0, -1, 1.5, Number.NaN, 100001]) {
      expect(() => new PortalOriginSecrets(new Stack(new App(), `Bad${String(bad).replace(/\W/g, "x")}`), "S", { environment: "nonprod", generation: bad })).toThrow(
        /generation must be a whole number from 1 to 100000/,
      );
    }
    const map = { "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) };
    for (const bad of ["0", "two", "2.0", "-1", ""]) {
      expect(() => portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": bad })).toThrow(
        /agenticai\/portalOriginSecretGeneration must be a whole number, 1 or more/,
      );
    }
    // Twin: a number, as text or not, is taken; no value means generation 1.
    const name = (g: number): string => `agenticai-portal-nonprod/origin-verify/g${g}`;
    expect(Object.keys(originSecretIds(portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": "2" }))).sort()).toEqual([
      name(1),
      name(2),
      name(3),
    ]);
    expect(Object.keys(originSecretIds(portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": 5 }))).sort()).toEqual([
      name(4),
      name(5),
      name(6),
    ]);
    expect(Object.keys(originSecretIds(portalFromContext(map))).sort()).toEqual([name(1), name(2)]);
  });

  it("tells every client to call the API through the distribution, and names the origin for the tests that prove it closed", () => {
    expect(stack.webConfig.apiBaseUrl).toBe("/api/v1");
    const value = (name: string): unknown => (template.findOutputs(name)[name] as { Value: unknown }).Value;
    const [distributionId] = Object.keys(template.findResources("AWS::CloudFront::Distribution"));
    const [apiId] = Object.keys(template.findResources("AWS::ApiGatewayV2::Api"));
    const domain = { "Fn::GetAtt": [distributionId, "DomainName"] };
    expect(value("PortalUrl")).toEqual({ "Fn::Join": ["", ["https://", domain]] });
    expect(value("PortalApiBaseUrl")).toEqual({ "Fn::Join": ["", ["https://", domain, "/api/v1"]] });
    expect(value("PortalApiOriginUrl")).toEqual({
      "Fn::Join": ["", [{ "Fn::GetAtt": [apiId, "ApiEndpoint"] }, "/api/v1"]],
    });
  });

  it("keeps the route budgets and logs who the authorizer verified", () => {
    const [stage] = resourcesOf(template, "AWS::ApiGatewayV2::Stage");
    expect(stage.DefaultRouteSettings).toMatchObject({ ThrottlingRateLimit: 25, ThrottlingBurstLimit: 50 });
    expect(PORTAL_DEFAULT_ROUTE_THROTTLE).toEqual({ rateLimit: 25, burstLimit: 50 });
    expect((stage.RouteSettings as Record<string, unknown>)["GET /api/v1/health"]).toMatchObject({
      ThrottlingRateLimit: PORTAL_HEALTH_ROUTE_THROTTLE.rateLimit,
      ThrottlingBurstLimit: PORTAL_HEALTH_ROUTE_THROTTLE.burstLimit,
    });
    const format = JSON.parse(String((stage.AccessLogSettings as { Format: string }).Format)) as Record<string, string>;
    // Measured: a stage refuses an access log format without the request id.
    expect(format.requestId).toBe("$context.requestId");
    expect(format.subject).toBe("$context.authorizer.subject");
    expect(format.authorizerError).toBe("$context.authorizer.error");
    expect(JSON.stringify(format)).not.toContain("claims");
  });

  it("creates the secrets and the API before the distribution needs them, with no circle of dependencies", () => {
    // The distribution now names the API (its origin) and a secret (the header), while the
    // functions and sign-in name the distribution. CloudFormation refuses a circle of such
    // references at deployment, and synthesis does not look, so the graph is walked here.
    for (const each of [
      template,
      Template.fromStack(portalStack("entra")),
      Template.fromStack(portalStack("cognito", { originSecretGeneration: 2, samlMetadataUrl: SAML_METADATA_URL })),
    ]) {
      expect(dependencyCycle(each.toJSON())).toBeUndefined();
    }
    // The references that could close a circle are there: the distribution names the API and
    // the secret in use, and the functions (and the authorizer, through sign-in) name the distribution.
    const resources = template.toJSON().Resources as Record<string, Resource>;
    const ids = new Set(Object.keys(resources));
    const idOf = (type: string, handler?: string): string => {
      const found = Object.keys(resources).filter(
        (id) => resources[id].Type === type && (handler === undefined || resources[id].Properties.Handler === handler),
      );
      expect(found).toHaveLength(1);
      return found[0];
    };
    const distributionId = idOf("AWS::CloudFront::Distribution");
    const apiId = idOf("AWS::ApiGatewayV2::Api");
    expect([...dependenciesOf(resources[distributionId], ids)]).toEqual(expect.arrayContaining([apiId, secrets[G1]]));
    expect(dependenciesOf(resources[idOf("AWS::Lambda::Function", "handler.handler")], ids).has(distributionId)).toBe(true);
    expect(dependenciesOf(resources[idOf("AWS::Cognito::UserPoolClient")], ids).has(distributionId)).toBe(true);
    // Why there is no circle: the API resource itself names nothing, and no secret names anything.
    const [api] = resourcesOf(template, "AWS::ApiGatewayV2::Api");
    expect(JSON.stringify(api)).not.toMatch(/"Ref"|"Fn::GetAtt"|"Fn::Sub"/);
    for (const secret of resourcesOf(template, "AWS::SecretsManager::Secret")) {
      expect(JSON.stringify(secret)).not.toMatch(/"Ref"|"Fn::GetAtt"|"Fn::Sub"/);
    }
    // Twin: the walk does find a circle, through each kind of reference a template can hold.
    expect(
      dependencyCycle({
        Resources: {
          Api: { Type: "T", Properties: { Origins: [{ "Fn::GetAtt": ["Distribution", "DomainName"] }] } },
          Distribution: { Type: "T", Properties: { Origin: { "Fn::Sub": "${Function}.example" } } },
          Function: { Type: "T", DependsOn: ["Policy"], Properties: {} },
          Policy: { Type: "T", Properties: { Roles: [{ Ref: "Api" }] } },
          Apart: { Type: "T", Properties: { Value: { "Fn::Sub": ["${Name}-${!Literal}-${AWS::Region}", { Name: "x" }] } } },
        },
      }),
    ).toEqual(["Api", "Distribution", "Function", "Policy", "Api"]);
    expect(dependencyCycle({ Resources: { Self: { Type: "T", Properties: { Value: { Ref: "Self" } } } } })).toEqual(["Self", "Self"]);
    expect(dependencyCycle({ Resources: { A: { Type: "T", Properties: { B: { Ref: "B" } } }, B: { Type: "T" } } })).toBeUndefined();
  });

  it("means the same thing by an API path in the web ACL, the distribution, the routes and the web application", () => {
    expect(PORTAL_API_PATH_PREFIX).toBe("/api/");
    expect(PORTAL_API_PATH_PATTERN).toBe(`${PORTAL_API_PATH_PREFIX}*`);
    expect(PORTAL_API_BASE_PATH).toBe("/api/v1");
    expect(`${PORTAL_API_BASE_PATH}/`.startsWith(PORTAL_API_PATH_PREFIX)).toBe(true);
    expect(apiBehaviour(template).PathPattern).toBe(PORTAL_API_PATH_PATTERN);
    // Every route of the API, the write routes included, is under the path the web ACL counts
    // and the distribution forwards.
    const all = Template.fromStack(
      portalStack("cognito", {
        governedActions: {},
        agentRegistry: { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` },
      }),
    );
    const routeKeys = resourcesOf(all, "AWS::ApiGatewayV2::Route").map((r) => String(r.RouteKey));
    expect(routeKeys.length).toBeGreaterThan(2);
    for (const key of routeKeys) expect(key.split(" ")[1].startsWith(`${PORTAL_API_BASE_PATH}/`)).toBe(true);
    expect(routeKeys).toContain(PORTAL_HEALTH_ROUTE_KEY);
  });

  it("gives the authorizer function the names, the route key and the time its own code expects", () => {
    // Three areas must agree: the stack, the authorizer function (the API's source) and the web
    // application. What they agree on is read from their sources, so a change there fails here.
    const authorizer = apiSource("portal_api", "identity", "gateway_authorizer.py");
    const verify = apiSource("portal_api", "identity", "verify.py");
    const config = apiSource("portal_api", "config.py");
    const constant = (source: string, name: string): string => {
      const found = new RegExp(`^${name} = (.+)$`, "m").exec(source);
      expect(found).not.toBeNull();
      return found![1].trim();
    };
    // The header CloudFront adds, and the header the web ACL counts a person on.
    expect(constant(authorizer, "ORIGIN_HEADER")).toBe(`"${PORTAL_ORIGIN_VERIFY_HEADER}"`);
    expect(constant(verify, "CALLER_HEADER")).toBe(`"${PORTAL_CALLER_HEADER}"`);
    expect(constant(authorizer, "CALLER_HEADER")).toBe("tokens.CALLER_HEADER");
    const web = fs.readFileSync(path.join(PORTAL_APPS, "web", "src", "auth", "callerSubject.ts"), "utf8");
    const sent = /^export const CALLER_HEADER = '([^']+)';$/m.exec(web);
    expect(sent).not.toBeNull();
    // Header names do not differ by case, on the wire or in the web ACL's key.
    expect(sent![1].toLowerCase()).toBe(PORTAL_CALLER_HEADER);
    // The route that needs the origin secret and no token.
    expect(constant(config, "DEFAULT_HEALTH_ROUTE_KEY")).toBe(`"${PORTAL_HEALTH_ROUTE_KEY}"`);
    // Every variable the stack sets is one the function's settings loader reads, with either provider.
    const names = new Set<string>();
    for (const each of [template, Template.fromStack(portalStack("entra"))]) {
      const variables = (authorizerFunction(each).Environment as { Variables: Record<string, unknown> }).Variables;
      Object.keys(variables).forEach((name) => names.add(name));
    }
    expect([...names].sort()).toEqual([
      "PORTAL_HEALTH_ROUTE_KEY",
      "PORTAL_IDENTITY_PROVIDER",
      "PORTAL_JWKS_URL",
      "PORTAL_JWT_AUDIENCE",
      "PORTAL_JWT_ISSUER",
      "PORTAL_ORIGIN_SECRET_ARNS",
    ]);
    // The body of one top-level Python function: from its `def` to the next line that is not indented.
    const body = (name: string): string => {
      const found = new RegExp(`^def ${name}\\(.*\\n(?:(?:[ \\t].*)?\\n)*`, "m").exec(config);
      expect(found).not.toBeNull();
      return found![0];
    };
    // The loader, and the two functions it reads the token settings with.
    const read = [body("load_authorizer_settings"), body("_parse_token_settings"), body("_key_set_address")].join("\n");
    expect(body("load_authorizer_settings")).toContain("_parse_token_settings(env, provider)");
    for (const name of names) expect(read).toContain(`"${name}"`);
    // Twin: a variable of the functions behind it is not one the authorizer's loader reads.
    expect(read).not.toContain('"PORTAL_GROUP_ROLE_MAP"');
    expect(read).not.toContain('"PORTAL_ENV"');
    // The stack hands over at most three generations, each a generated value of 64 characters
    // without punctuation, which is a value the function accepts.
    expect(Number(constant(config, "MAX_ORIGIN_SECRETS"))).toBeGreaterThanOrEqual(3);
    expect(Number(constant(authorizer, "MIN_SECRET_CHARACTERS"))).toBeLessThanOrEqual(64);
    expect(Number(constant(authorizer, "MAX_SECRET_CHARACTERS"))).toBeGreaterThanOrEqual(64);
    // A timeout is a failure the gateway keeps for the result TTL. The function's longest request
    // is one more pass over the secrets and one fetch of the signing keys; the timeout is above
    // that and below the 10 seconds API Gateway waits for an authorizer.
    const seconds = (source: string, name: string): number => Number(constant(source, name));
    const longest =
      seconds(authorizer, "RELOAD_SECONDS") +
      seconds(authorizer, "CONNECT_TIMEOUT_SECONDS") +
      seconds(authorizer, "READ_TIMEOUT_SECONDS") +
      seconds(verify, "FETCH_TIMEOUT_SECONDS");
    expect(longest).toBe(6.5);
    expect(PORTAL_AUTHORIZER_TIMEOUT_SECONDS).toBe(8);
    expect(PORTAL_AUTHORIZER_TIMEOUT_SECONDS).toBeGreaterThan(longest);
    expect(PORTAL_AUTHORIZER_TIMEOUT_SECONDS).toBeLessThan(10);
  });

  it("names its secrets so that the execution role's second policy document covers them, and only them", () => {
    // The portal stage is deployed by a CloudFormation role holding the rendered `portal`
    // document, which has no room left, and `portal-extension`, which holds what came after.
    const renderer = path.join(__dirname, "..", "..", "pipelines", "bootstrap", "render-cfn-execution-policy.py");
    type Document = { Statement: Array<{ Sid: string; Action: string | string[]; Resource: string | string[] }> };
    const render = (role: string): Document => {
      const result = spawnSync("python3", [renderer, role, "--account-id", PLATFORM, "--region", REGION], { encoding: "utf8" });
      expect(result.status).toBe(0);
      return JSON.parse(result.stdout) as Document;
    };
    const extension = render("portal-extension");
    const pattern = extension.Statement.find((s) => s.Sid === "PortalOriginSecrets")!.Resource;
    expect(typeof pattern).toBe("string");
    /** IAM's resource matching for this pattern: `*` is any run of characters, nothing else is special. */
    const covers = (arn: string): boolean =>
      new RegExp(`^${String(pattern).split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn);
    // AWS Secrets Manager appends a hyphen and six characters to the name in the ARN.
    const arnOf = (name: string, region = REGION, account = PLATFORM): string =>
      `arn:aws:secretsmanager:${region}:${account}:secret:${name}-AbCdEf`;
    const names = [1, 2, 41].flatMap((generation) =>
      Object.keys(originSecretIds(Template.fromStack(portalStack("cognito", { originSecretGeneration: generation })))),
    );
    expect(names.length).toBeGreaterThanOrEqual(8);
    for (const name of names) expect(covers(arnOf(name))).toBe(true);
    expect(covers(arnOf(portalOriginSecretName("prod", 7)))).toBe(true);
    // Twins: another project's secret, and the portal's own name in another Region or account.
    expect(covers(arnOf("agenticai-inference-nonprod/m2m"))).toBe(false);
    expect(covers(arnOf(names[0], "us-east-1"))).toBe(false);
    expect(covers(arnOf(names[0], REGION, CELL))).toBe(false);
    // What the role may do with them is to create, read, tag and delete: the template's own needs.
    const actions = extension.Statement.flatMap((s) => (Array.isArray(s.Action) ? s.Action : [s.Action]));
    expect(actions.sort()).toEqual([
      "secretsmanager:CreateSecret",
      "secretsmanager:DeleteSecret",
      "secretsmanager:DescribeSecret",
      "secretsmanager:GetRandomPassword",
      "secretsmanager:GetSecretValue",
      "secretsmanager:TagResource",
      "secretsmanager:UntagResource",
    ]);
    // The first document holds nothing for secrets, so the stage needs both.
    expect(JSON.stringify(render("portal"))).not.toContain("secretsmanager");
  });

  it("attaches the API to the distribution once, and the API cannot be built without an origin secret", () => {
    const stackOf = (id: string): Stack => new Stack(new App(), id, { env: { account: PLATFORM, region: REGION } });
    const hosting = stackOf("Hosting");
    const web = new PortalWebHosting(hosting, "Web", { environment: "nonprod", webAclArn: WEB_ACL });
    const generations = new PortalOriginSecrets(hosting, "OriginSecrets", { environment: "nonprod", generation: 1 });
    const origin = { apiDomainName: `abcdefghij.execute-api.${REGION}.amazonaws.com`, originSecret: generations.current };
    expect(() => web.attachApi(origin)).not.toThrow();
    expect(() => web.attachApi(origin)).toThrow(/the API is already attached/);
    expect(distributionConfig(Template.fromStack(hosting)).CacheBehaviors).toHaveLength(1);

    const api = (scope: Stack, secrets: PortalOriginSecrets | undefined): PortalApi =>
      new PortalApi(scope, "Api", {
        environment: "nonprod",
        codePath: apiCode,
        identityProvider: "entra",
        jwtIssuer: `https://login.microsoftonline.com/${ENTRA.tenantId}/v2.0`,
        jwtAudience: [ENTRA.apiAudience],
        jwksUrl: `https://login.microsoftonline.com/${ENTRA.tenantId}/discovery/v2.0/keys`,
        groupRoleMap: ENTRA.groupRoleMap,
        registryId: "abcdEFGH1234ijkl",
        registryArn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/abcdEFGH1234ijkl`,
        cells: [],
        allowedOrigins: ["https://portal.example"],
        originSecrets: secrets ? secrets.accepted : [],
      });
    expect(() => api(stackOf("NoSecret"), undefined)).toThrow(/at least one origin secret is required/);
    // Twin: the same API with the generations is built, and its authorizer is told where they are.
    const withSecret = stackOf("WithSecret");
    const built = api(withSecret, new PortalOriginSecrets(withSecret, "OriginSecrets", { environment: "nonprod", generation: 1 }));
    expect(built.originDomainName).toBeDefined();
    expect(Object.keys(originSecretIds(Template.fromStack(withSecret)))).toHaveLength(2);
  });
});
