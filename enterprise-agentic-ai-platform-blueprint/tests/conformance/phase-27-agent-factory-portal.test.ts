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
 *     token, caller key) and only GET exists; the profile route, which hands
 *     a person their caller key, has an authorizer and a budget of its own;
 *   - hosting is private S3 behind CloudFront with the edge web ACL, and the
 *     API is a second origin of the same distribution: its own endpoint is
 *     closed to a request without the origin secret, the web application
 *     calls it on its own origin, and the web ACL limits API requests per
 *     signed-in person and per source address;
 *   - an address that is no file of the bundle is a page of the web
 *     application: the distribution's viewer-request function, run here on a
 *     table of paths, answers it with the application shell, a proposal's
 *     address with its dots included, leaves the files of the bundle to the
 *     bucket and never answers a path of the API with the shell;
 *   - the web ACL stores no bearer token, cookie, origin secret or caller
 *     key: it samples no request and protects those headers in everything
 *     it hands on;
 *   - a deployment always says which generation of the origin secret it
 *     means: there is no default;
 *   - the stack holds four generations of the origin secret and hands them to
 *     the authorizer in an order that makes caller keys with a generation
 *     both sides of a rotation hold and the distribution does not send; a
 *     generation keeps its logical id, also from a stack that held three;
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
import { isDeepStrictEqual } from "node:util";
import * as vm from "node:vm";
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
  PORTAL_CONFIG_FILE,
  PORTAL_SHELL_PATH,
  PORTAL_STATIC_FILE_EXTENSION_PATTERN,
  PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT,
  portalFileExtension,
  portalShellRewriteCode,
  portalStaticFiles,
  portalUnaddressableFilesNote,
  PORTAL_AUTHORIZER_RESERVED_CONCURRENCY,
  PORTAL_AUTHORIZER_RESULT_TTL_SECONDS,
  PORTAL_AUTHORIZER_TIMEOUT_SECONDS,
  PORTAL_CALLER_HEADER,
  PORTAL_DEFAULT_ROUTE_THROTTLE,
  PORTAL_EDGE_HASHED_HEADERS,
  PORTAL_EDGE_SUBSTITUTED_HEADERS,
  PORTAL_HEALTH_ROUTE_KEY,
  PORTAL_HEALTH_ROUTE_THROTTLE,
  PORTAL_ORIGIN_VERIFY_HEADER,
  PORTAL_OVERSIZE_BODY_LABEL,
  PORTAL_PROFILE_ROUTE_THROTTLE,
  PORTAL_RATE_LIMITED_BODY,
  PORTAL_SESSION_ROUTE_KEY,
  PORTAL_UNCACHED_ERROR_CODES,
  PortalApi,
  PortalOriginSecrets,
  PortalWebHosting,
  assertPortalApiRateLimits,
  portalOriginSecretGenerations,
  portalOriginSecretName,
  PORTAL_GROUPS_ATTRIBUTE_MAX_LENGTH,
  PORTAL_LOCAL_CLIENT_ID,
  PORTAL_LOCAL_CLIENT_WRITE_ATTRIBUTES,
  PORTAL_SAML_GROUPS_LIMIT_NOTE,
  PORTAL_SAML_GROUP_VALUES_NOTE,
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
  PORTAL_FEDERATED_SIGN_IN_KEY,
  PORTAL_TENANT_ID_PATTERN,
  assertPortalTenantMap,
} from "../../apps/platform-account/lib/agent-factory-portal-stack";
import {
  AGENT_FACTORY_PORTAL_STAGES,
  PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED,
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
for (const name of ["handler.py", "authorizer_handler.py", "registry_cache_handler.py"]) {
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
/** A group as AWS IAM Identity Center sends one in `${user:groups}`: its id, not its name. */
const GROUP_ID = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";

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
    // A deployment always says which generation of the origin secret it means; this is a first one.
    originSecretGeneration: 1,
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
    expect(routes.map((r) => r.RouteKey).sort()).toEqual([
      "GET /api/v1/health",
      "GET /api/v1/users/me",
      "GET /api/v1/{proxy+}",
    ]);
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
    // The profile route needs the token and no caller key, and it is the only route that uses
    // that authorizer: an answer kept without a caller key opens no other route.
    const profile = routes.find((r) => r.RouteKey === "GET /api/v1/users/me")!;
    expect(profile.AuthorizationType).toBe("CUSTOM");
    expect(profile.AuthorizerId).toEqual({ Ref: authorizers.PortalSession });
    expect(routes.filter((r) => JSON.stringify(r.AuthorizerId) === JSON.stringify(profile.AuthorizerId))).toHaveLength(1);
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
    expect(Object.keys(authorizerIds(template)).sort()).toEqual(["PortalCaller", "PortalOrigin", "PortalSession"]);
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
          originSecretGeneration: 1,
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

  type Visibility = { SampledRequestsEnabled: boolean; CloudWatchMetricsEnabled: boolean; MetricName: string };
  type Protection = {
    Action: string;
    Field: { FieldType: string; FieldKeys?: string[] };
    ExcludeRuleMatchDetails?: boolean;
    ExcludeRateBasedDetails?: boolean;
  };
  /** The headers a web ACL protects in what it stores, by how it protects them. */
  const protectedHeaders = (acl: Record<string, unknown>): Record<string, string[]> => {
    const protections = ((acl.DataProtectionConfig as { DataProtections?: Protection[] } | undefined)?.DataProtections ?? []).filter(
      (p) => p.Field.FieldType === "SINGLE_HEADER",
    );
    return Object.fromEntries(protections.map((p) => [p.Action, [...(p.Field.FieldKeys ?? [])].sort()]));
  };

  it("samples no request: a sample would keep the bearer token of every API request where a read-only call returns it", () => {
    // Since the API is behind the distribution, every API request passes the web ACL with
    // `Authorization: Bearer <token>`. Documented: a sample holds the headers of up to 100
    // requests that matched a rule and 100 more that got the default action, from the last
    // three hours; GetSampledRequests returns each header's value; and the redaction of the
    // log has no effect on a sample. So sampling is off for the web ACL (its flag governs the
    // requests that got the default action, which is every request that is served) and for
    // every rule, in both exposures.
    for (const cidrs of [["198.51.100.0/24"], []]) {
      const [acl] = resourcesOf(Template.fromStack(edgeStack(cidrs)), "AWS::WAFv2::WebACL");
      const rules = acl.Rules as { Name: string; VisibilityConfig: Visibility }[];
      const settings = [acl.VisibilityConfig as Visibility, ...rules.map((r) => r.VisibilityConfig)];
      expect(settings).toHaveLength(rules.length + 1);
      expect(settings.filter((v) => v.SampledRequestsEnabled !== false)).toEqual([]);
      // Twin: what is switched off is the sample, not the metrics. Every rule and the web ACL
      // still count, each under a name of its own.
      expect(settings.filter((v) => v.CloudWatchMetricsEnabled !== true)).toEqual([]);
      expect(new Set(settings.map((v) => v.MetricName)).size).toBe(settings.length);
    }
    // Nothing else in the edge stack turns it on again.
    expect(JSON.stringify(Template.fromStack(edgeStack()).toJSON())).not.toContain('"SampledRequestsEnabled":true');
  });

  it("protects the token, cookies, the origin header and the caller key in everything the web ACL hands on", () => {
    // Documented: data protection of a web ACL applies to all of its outputs (the log, a
    // sample, what Amazon Security Lake collects); the log's own redaction reaches the log
    // only. So the protection is on the web ACL, and it holds even if someone turns sampling
    // on again or the account's logs are collected centrally.
    const template = Template.fromStack(edgeStack());
    const [acl] = resourcesOf(template, "AWS::WAFv2::WebACL");
    expect(protectedHeaders(acl)).toEqual({
      // Replaced with a fixed word. A viewer has no reason to send the origin header; if one
      // does, it could be the secret.
      SUBSTITUTION: ["authorization", "cookie", "x-origin-verify"],
      // The caller key is hashed, not replaced: the log still tells one person's requests
      // from another's and which key a limit acted on, and holds no value that could be sent
      // to count against that person.
      HASH: ["x-portal-caller"],
    });
    expect([...PORTAL_EDGE_SUBSTITUTED_HEADERS].sort()).toEqual(["authorization", "cookie", PORTAL_ORIGIN_VERIFY_HEADER]);
    expect([...PORTAL_EDGE_HASHED_HEADERS]).toEqual([PORTAL_CALLER_HEADER]);
    const protections = (acl.DataProtectionConfig as { DataProtections: Protection[] }).DataProtections;
    expect(protections).toHaveLength(2);
    for (const protection of protections) {
      // By name, never a whole component, and with no exception: the rule match details and
      // the rate-based rule details are protected too. With an exception for the latter the
      // per-person rule would write the caller key it acted on into the log.
      expect(protection.Field.FieldType).toBe("SINGLE_HEADER");
      expect(protection.ExcludeRuleMatchDetails).toBe(false);
      expect(protection.ExcludeRateBasedDetails).toBe(false);
      expect(["SUBSTITUTION", "HASH"]).toContain(protection.Action);
    }
    // The header the per-person rule counts on is one of the protected ones, under the same name.
    const perCaller = (acl.Rules as { Name: string; Statement: Record<string, unknown> }[]).find((r) => r.Name === "ApiRateLimitPerCaller")!;
    expect(JSON.stringify(perCaller.Statement)).toContain(`"Name":"${protectedHeaders(acl).HASH[0]}"`);
    // The same in a portal open to any address.
    expect(protectedHeaders(resourcesOf(Template.fromStack(edgeStack([])), "AWS::WAFv2::WebACL")[0])).toEqual(protectedHeaders(acl));

    // The log redacts the three replaced headers once more. The caller key is not redacted
    // there: data protection has already put the hash in its place, and the log keeps the hash.
    const [logging] = resourcesOf(template, "AWS::WAFv2::LoggingConfiguration");
    expect(logging.RedactedFields).toEqual([
      { SingleHeader: { Name: "authorization" } },
      { SingleHeader: { Name: "cookie" } },
      { SingleHeader: { Name: "x-origin-verify" } },
    ]);
    expect(JSON.stringify(logging.RedactedFields)).not.toContain("x-portal-caller");
    // Twin: nothing else is hidden. The address, the path and the other headers stay in the
    // log, which is what an investigation reads now that there is no sample.
    expect(JSON.stringify(acl.DataProtectionConfig)).not.toMatch(/QUERY_STRING|BODY|SINGLE_COOKIE|SINGLE_QUERY_ARGUMENT/);
    expect(logging.LoggingFilter).toBeUndefined();
    expect(logging.LogDestinationConfigs).toHaveLength(1);
  });

  type Rule = {
    Name: string;
    Priority: number;
    Action?: { Block?: { CustomResponse?: Record<string, unknown> } };
    Statement: {
      RateBasedStatement?: Record<string, unknown>;
      ManagedRuleGroupStatement?: Record<string, unknown>;
      AndStatement?: { Statements: Record<string, unknown>[] };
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
      "BlockOversizeBodyOutsideApi",
      "AWSManagedRulesKnownBadInputsRuleSet",
    ]);
    expect(rules.map((r) => r.Priority)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
    const byName = (name: string): Rule => rules.find((r) => r.Name === name)!;

    // The person is the caller header, never the Authorization header: a signed-in person can
    // mint tokens at will. The header carries the person's caller key, a keyed hash of the
    // token's subject that only that person is given, and the API's authorizer refuses a
    // header that is not that key. The value is counted as it was sent, with no text
    // transformation, because the authorizer compares it byte for byte. No path in the scope:
    // a request is counted for the key it carries however its path is written (CloudFront
    // normalizes a path before it picks a behaviour; the web ACL sees the path as it was sent).
    // A request without the header, such as the profile read that hands the key out, is not
    // counted by this rule (documented for a header key) and is counted by the next one.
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

  it("lets a body over 8 KB through for the API only, and overrides no other managed rule", () => {
    const rules = rulesOf(edgeStack());
    // The managed rule itself only counts, for every request: a rule of a managed group cannot
    // be given a scope of its own. Counting still labels the request (documented).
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
    // The limit is put back for everything that is not an API request: a request that carries
    // the managed rule's label and whose path does not start with /api/ is blocked, with the
    // plain 403 the managed rule would have answered. An API request with the label matches
    // neither this rule nor any other for its size, so a registration over 8 KB is served.
    const oversize = rules.find((r) => r.Name === "BlockOversizeBodyOutsideApi")!;
    expect(oversize.Action).toEqual({ Block: {} });
    expect(oversize.Statement).toEqual({
      AndStatement: {
        Statements: [
          { LabelMatchStatement: { Scope: "LABEL", Key: "awswaf:managed:aws:core-rule-set:SizeRestrictions_Body" } },
          { NotStatement: { Statement: API_PATH } },
        ],
      },
    });
    // The label as AWS documents it for SizeRestrictions_BODY. A label is matched as written:
    // the rule's name ends in BODY and its label in Body.
    expect(PORTAL_OVERSIZE_BODY_LABEL).toBe("awswaf:managed:aws:core-rule-set:SizeRestrictions_Body");
    // A label exists only for the rules that run after the one that set it.
    expect(oversize.Priority).toBe(common.Priority + 1);
    // The exempt requests are told apart by the same test as the two per-address rules use,
    // so "an API request" means one thing in the web ACL.
    const exempt = (oversize.Statement.AndStatement!.Statements[1] as { NotStatement: { Statement: unknown } }).NotStatement.Statement;
    expect(exempt).toEqual(rules.find((r) => r.Name === "ApiRateLimitPerSource")!.Statement.RateBasedStatement!.ScopeDownStatement);
    // Twin: no other rule of the web ACL matches that label, and no other label is matched.
    const labelled = rules.filter((r) => JSON.stringify(r.Statement).includes("LabelMatchStatement"));
    expect(labelled.map((r) => r.Name)).toEqual(["BlockOversizeBodyOutsideApi"]);
  });

  it("keeps the API rules, in the same order, when the portal is open to any address", () => {
    const rules = rulesOf(edgeStack([]));
    expect(rules.map((r) => r.Name).slice(0, 3)).toEqual([
      "ApiRateLimitPerCaller",
      "ApiRateLimitPerSource",
      "RateLimitPerSource",
    ]);
    expect(rules.map((r) => r.Priority)).toEqual([0, 1, 2, 3, 4, 5, 6]);
    // The body limit outside the API does not depend on the allow list.
    const names = rules.map((r) => r.Name);
    expect(names.indexOf("BlockOversizeBodyOutsideApi")).toBe(names.indexOf("AWSManagedRulesCommonRuleSet") + 1);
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
    // Nor the whole budget of the profile route. That route is under no other limit of the web
    // ACL: a request for it carries no caller key, so the per-person rule does not count it.
    // With the stack's budgets the read budget is the tighter of the two, so every source
    // limit that is accepted is below both.
    expect(PORTAL_PROFILE_ROUTE_THROTTLE).toEqual({ rateLimit: 30, burstLimit: 60 });
    expect(PORTAL_PROFILE_ROUTE_THROTTLE.rateLimit * 60).toBeGreaterThan(budget);
    expect(PORTAL_PROFILE_ROUTE_THROTTLE.rateLimit * 60).toBeGreaterThan(PORTAL_API_SOURCE_RATE_LIMIT);
    // The check holds the source limit against each budget on its own, so it still acts
    // should the two ever be set the other way round.
    const tight = { read: PORTAL_DEFAULT_ROUTE_THROTTLE, profile: { rateLimit: 10, burstLimit: 20 } };
    expect(() => assertPortalApiRateLimits(300, 600, tight)).toThrow(
      /source rate limit \(600 per 60 seconds\) must stay below the API's budget of the profile route \(10 per second, 600 per 60 seconds\)/,
    );
    expect(() => assertPortalApiRateLimits(300, 599, tight)).not.toThrow();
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
      // Billed cost (phase 33): the role an account deploys for the portal's cost collector,
      // and the optional role of the management account.
      "agent-factory-portal-cost-reader",
      "agent-factory-portal-billing-reader",
    ]);
    expect(addAgentFactoryPortalStage(new App(), "platform", REGION)).toBe(false);
    // The entry point names every one of them, and its two messages list them.
    const entry = fs.readFileSync(path.join(__dirname, "..", "..", "bin", "agentic-ai-platform.ts"), "utf8");
    for (const stage of AGENT_FACTORY_PORTAL_STAGES) {
      expect(entry).toContain(`case "${stage}":`);
      expect(entry).toContain(`|${stage}`);
      expect(entry).toContain(`| ${stage}`);
    }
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
        "agenticai/portalOriginSecretGeneration": 1,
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
            "agenticai/portalOriginSecretGeneration": 1,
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
        "agenticai/portalOriginSecretGeneration": 1,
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

  it("stops synthesis when a deployment does not say which generation of the origin secret it means", () => {
    // Synthesis cannot see the generation that is deployed. With a default of 1, a routine
    // deployment of a portal at generation 4 that left the value out would hold generations 1,
    // 2 and 3 while CloudFront still sends 4, and every API request would be refused until the
    // distribution had caught up; from generation 2 it would quietly go back to the secret the
    // rotation moved away from. So there is no default, and the error names the output to read.
    const complete = {
      "agenticai/portalEnvironment": "nonprod",
      "agenticai/portalAccountId": PLATFORM,
      "agenticai/portalWebAclArn": WEB_ACL,
      "agenticai/portalApiCodePath": apiCode,
      "agenticai/portalWebDistPath": webDist,
      "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
    };
    const stage = (extra: Record<string, unknown>): Template => {
      const app = new App({ context: { ...complete, ...extra } });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
      return Template.fromStack(app.node.findChild("AgenticAI-AgentFactoryPortal-nonprod") as Stack);
    };
    expect(() => stage({})).toThrow(PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED);
    // What the error says: the key, the output that holds the deployed value, what to pass to
    // keep, to rotate and to deploy for the first time, and that nothing is assumed.
    for (const part of [
      "context 'agenticai/portalOriginSecretGeneration'",
      "PortalOriginSecretGeneration output",
      "pass that value to keep the origin secret",
      "that value plus one to rotate it",
      "For a first deployment, or a stack that has no such output yet, pass 1",
      "There is no default",
    ]) {
      expect(PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED).toContain(part);
    }
    expect(PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED).not.toMatch(/\u2014/);
    // It is asked for with the other values a deployment must give, before a bundle is looked
    // for: a deployer learns of it at once.
    expect(() => stage({ "agenticai/portalApiCodePath": path.join(assets, "missing") })).toThrow(
      PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED,
    );
    // Twin: the same context with the value is built. A first deployment passes 1, and the
    // output the error names then holds what was passed.
    const generationOf = (template: Template): unknown =>
      template.findOutputs("PortalOriginSecretGeneration").PortalOriginSecretGeneration.Value;
    const name = (g: number): string => `agenticai-portal-nonprod/origin-verify/g${g}`;
    const first = stage({ "agenticai/portalOriginSecretGeneration": 1 });
    expect(generationOf(first)).toBe("1");
    expect(Object.keys(originSecretIds(first)).sort()).toEqual([name(1), name(2), name(3)]);
    // The case the default broke: a portal at generation 4 deployed again with its own value
    // keeps 3, 4, 5 and 6. A default of 1 would hold neither the generation CloudFront sends
    // (4), nor would the deployed authorizer hold the one CloudFront would be told to send (1).
    const again = stage({ "agenticai/portalOriginSecretGeneration": String(generationOf(stage({ "agenticai/portalOriginSecretGeneration": 4 }))) });
    expect(generationOf(again)).toBe("4");
    expect(Object.keys(originSecretIds(again)).sort()).toEqual([name(3), name(4), name(5), name(6)]);
    expect(Object.keys(originSecretIds(first))).not.toContain(name(4));
    expect(Object.keys(originSecretIds(again))).not.toContain(name(1));

    // The stack has no default either. Leaving the value out does not compile: were the
    // property optional again, the directive below would be unused, which the repository's
    // type check (`tsc --noEmit`) reports. And a caller that gets past the compiler is refused
    // by the construct, not handed generation 1.
    const props: Omit<AgentFactoryPortalStackProps, "originSecretGeneration"> = {
      env: { account: PLATFORM, region: REGION },
      environment: "nonprod",
      identityProvider: "cognito",
      webAclArn: WEB_ACL,
      cells: [],
      apiCodePath: apiCode,
      webDistPath: webDist,
      groupTenantMap: TENANT_MAP,
    };
    // @ts-expect-error originSecretGeneration is required
    const incomplete: AgentFactoryPortalStackProps = props;
    expect(() => new AgentFactoryPortalStack(new App(), "NoGeneration", incomplete)).toThrow(
      /generation must be a whole number from 1 to 100000/,
    );
    expect(Object.keys(originSecretIds(Template.fromStack(new AgentFactoryPortalStack(new App(), "First", { ...props, originSecretGeneration: 1 })))).sort()).toEqual([
      name(1),
      name(2),
      name(3),
    ]);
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

/** The generation in the name of an origin secret (`.../origin-verify/g<generation>`). */
function generationOfSecretName(secretName: string): number {
  const found = /\/origin-verify\/g(\d+)$/.exec(secretName);
  expect(found).not.toBeNull();
  return Number(found![1]);
}

/** Generation of each origin secret of a template, by its logical id. */
function originSecretGenerationById(template: Template): Record<string, number> {
  return Object.fromEntries(
    Object.entries(originSecretIds(template)).map(([secretName, id]) => [id, generationOfSecretName(secretName)]),
  );
}

/**
 * The generations the authorizer function is handed, in the order it is handed them, read
 * from `PORTAL_ORIGIN_SECRET_ARNS` in the template: the function makes caller keys with the
 * first of them it has read.
 */
function handedGenerations(template: Template): number[] {
  const generationOf = originSecretGenerationById(template);
  const value = (authorizerFunction(template).Environment as { Variables: Record<string, { "Fn::Join": [string, unknown[]] }> }).Variables
    .PORTAL_ORIGIN_SECRET_ARNS;
  const refs = value["Fn::Join"][1].filter((part): part is { Ref: string } => typeof part === "object" && part !== null);
  // Every part that is not a secret is JSON punctuation: the value is a JSON list of ARNs.
  expect(value["Fn::Join"][0]).toBe("");
  expect(value["Fn::Join"][1].filter((part) => typeof part === "string").join("")).toBe(`["${'","'.repeat(refs.length - 1)}"]`);
  for (const ref of refs) expect(generationOf[ref.Ref]).toBeDefined();
  return refs.map((ref) => generationOf[ref.Ref]);
}

/** The generation CloudFront sends to the API, read from the header of the distribution's API origin. */
function sentGeneration(template: Template): number {
  const origin = distributionConfig(template).Origins.find((o) => o.OriginCustomHeaders)!;
  const [header] = origin.OriginCustomHeaders as { HeaderName: string; HeaderValue: { "Fn::Join": [string, unknown[]] } }[];
  expect(header.HeaderName).toBe(PORTAL_ORIGIN_VERIFY_HEADER);
  const refs = header.HeaderValue["Fn::Join"][1].filter((part): part is { Ref: string } => typeof part === "object" && part !== null);
  expect(refs).toHaveLength(1);
  const generation = originSecretGenerationById(template)[refs[0].Ref];
  expect(generation).toBeDefined();
  return generation;
}

type SecretResources = Record<string, Record<string, unknown>>;

/** The origin secrets of a template by logical id, each as the template defines it in full. */
function originSecretResources(template: Template): SecretResources {
  const resources = template.toJSON().Resources as SecretResources;
  return Object.fromEntries(Object.entries(resources).filter(([, resource]) => resource.Type === "AWS::SecretsManager::Secret"));
}

/** The same without the cdk-nag metadata, which is no part of the secret itself. */
function withoutMetadata(resources: SecretResources): SecretResources {
  return Object.fromEntries(
    Object.entries(resources).map(([id, resource]) => {
      const definition = { ...resource };
      delete definition.Metadata;
      return [id, definition];
    }),
  );
}

/**
 * What an update does to the origin secrets, as a CloudFormation change set shows it, by
 * generation. CloudFormation knows a resource by its logical id: an id only in the new
 * template is created, one only in the deployed template is deleted, and one in both is kept
 * when its definition is the same and changed when it is not.
 */
function originSecretChange(
  deployed: SecretResources,
  next: SecretResources,
): { created: number[]; kept: number[]; changed: number[]; deleted: number[] } {
  const generations = (ids: string[], from: SecretResources): number[] =>
    ids.map((id) => generationOfSecretName(String((from[id].Properties as { Name: string }).Name))).sort((a, b) => a - b);
  const shared = Object.keys(next).filter((id) => id in deployed);
  const same = (id: string): boolean => isDeepStrictEqual(deployed[id], next[id]);
  return {
    created: generations(Object.keys(next).filter((id) => !(id in deployed)), next),
    kept: generations(shared.filter(same), next),
    changed: generations(shared.filter((id) => !same(id)), next),
    deleted: generations(Object.keys(deployed).filter((id) => !(id in next)), deployed),
  };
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
  // Required: a deployment says which generation of the origin secret it means. A first one says 1.
  "agenticai/portalOriginSecretGeneration": 1,
  "agenticai/portalApiCodePath": apiCode,
  "agenticai/portalWebDistPath": webDist,
  "agenticai/portalCells": JSON.stringify([
    { tenantId: "shared", agentId: "shared", accountId: CELL, region: REGION, externalId: EXTERNAL_ID },
  ]),
};

function portalFromContext(extra: Record<string, unknown>): Template {
  const app = new App({ context: { ...PORTAL_CONTEXT, ...extra } });
  expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
  return Template.fromStack(app.node.findChild(`AgenticAI-AgentFactoryPortal-${app.node.tryGetContext("agenticai/portalEnvironment")}`) as Stack);
}

describe("Fleet Registry descriptor cache", () => {
  it("separates scheduled refresh from read-only requests and expires old revisions", () => {
    const stack = portalStack("cognito", { registryCache: true });
    const template = Template.fromStack(stack);
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      TableName: "AgenticAI-AgentFactoryPortal-nonprod-RegistryCacheDescriptors",
      KeySchema: [{ AttributeName: "recordKey", KeyType: "HASH" }],
      TimeToLiveSpecification: { AttributeName: "expiresAt", Enabled: true },
      BillingMode: "PAY_PER_REQUEST",
    });
    template.hasResourceProperties("AWS::Lambda::Function", {
      Handler: "registry_cache_handler.handler", Timeout: 900, ReservedConcurrentExecutions: 1,
    });
    template.hasResourceProperties("AWS::Events::Rule", { ScheduleExpression: "rate(15 minutes)" });
    template.hasResourceProperties("AWS::Logs::MetricFilter", {
      FilterPattern: '"PORTAL_REGISTRY_CACHE_REFRESH_COMPLETE"',
    });
    template.hasResourceProperties("AWS::CloudWatch::Alarm", {
      MetricName: "CompleteRefreshes", DatapointsToAlarm: 4, EvaluationPeriods: 4,
      Period: 900, TreatMissingData: "breaching",
    });
    const roles = template.findResources("AWS::IAM::Role");
    const reader = Object.keys(roles).find(id => id.startsWith("ApiRole"))!;
    const writer = Object.keys(roles).find(id => id.startsWith("RegistryCacheRole"))!;
    expect(reader).toBeTruthy();
    expect(writer).toBeTruthy();
    const documents = (roleId: string) => Object.values(template.findResources("AWS::IAM::ManagedPolicy"))
      .filter(resource => JSON.stringify(resource.Properties.Roles).includes(roleId))
      .map(resource => JSON.stringify(resource.Properties.PolicyDocument)).join();
    expect(documents(reader)).toContain("dynamodb:BatchGetItem");
    expect(documents(reader)).not.toContain("dynamodb:PutItem");
    expect(documents(writer)).toContain("dynamodb:PutItem");
    expect(documents(writer)).not.toContain("sts:AssumeRole");
    expect(nagErrors(stack)).toEqual([]);
  });

  it("passes the cache table only when enabled through the stage", () => {
    const basic = { "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP) };
    expect(readFunctionEnvironment(portalFromContext(basic)).PORTAL_REGISTRY_CACHE_TABLE).toBeUndefined();
    expect(readFunctionEnvironment(portalFromContext({ ...basic, "agenticai/portalRegistryCache": true }))
      .PORTAL_REGISTRY_CACHE_TABLE).toBeDefined();
    const prod = { ...basic, "agenticai/portalEnvironment": "prod" };
    expect(readFunctionEnvironment(portalFromContext(prod)).PORTAL_REGISTRY_CACHE_TABLE).toBeDefined();
    expect(readFunctionEnvironment(portalFromContext({ ...prod, "agenticai/portalRegistryCache": false }))
      .PORTAL_REGISTRY_CACHE_TABLE).toBeUndefined();
  });
});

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
      "GET /api/v1/users/me",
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

  it("adds GetRegistryRecord pacing only when the deployment opts in", () => {
    const fromContext = (extra: Record<string, unknown>) =>
      readFunctionEnvironment(portalFromContext({ "agenticai/portalReadScope": "fleet", ...extra }));
    const key = "agenticai/portalRegistryGetIntervalMs";
    for (const extra of [{}, { [key]: 0 }]) expect(fromContext(extra).PORTAL_REGISTRY_GET_INTERVAL_MS).toBeUndefined();
    expect(fromContext({ [key]: "667" }).PORTAL_REGISTRY_GET_INTERVAL_MS).toBe("667");
    for (const invalid of [-1, 1001, "0.5", true]) {
      expect(() => fromContext({ [key]: invalid })).toThrow(/registryGetIntervalMs/);
    }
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
    expect(() => assertPortalTenantMap({ "": ["ws1"] }, {})).toThrow(/must be a group that maps to a list of tenant ids/);
    expect(() => assertPortalTenantMap({ g: "ws1" as unknown as string[] }, {})).toThrow(/must be a group that maps to a list of tenant ids/);
    // The message says what a group is named by, and does not say "name" for what may be an id.
    expect(() => assertPortalTenantMap({ g: "ws1" as unknown as string[] }, {})).toThrow(
      /its name, or its id where the provider sends ids, as AWS IAM Identity Center does/,
    );
    // Twin: a group keyed by an id, as AWS IAM Identity Center sends one, is a group like any other.
    expect(() => assertPortalTenantMap({ [GROUP_ID]: ["ws1"] }, {})).not.toThrow();
    expect(() => assertPortalTenantMap({ [GROUP_ID]: ["*"] }, { [GROUP_ID]: "readonly" })).not.toThrow();
    expect(() => assertPortalTenantMap({ [GROUP_ID]: ["*"] }, { [GROUP_ID]: "developer" })).toThrow(/accepted only for a group whose role is/);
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

  it("says at synthesis that a federated person's groups are the values the SAML application sends, ids with IAM Identity Center", () => {
    const notes = (of: Stack): string[] =>
      Annotations.fromStack(of)
        .findInfo("*", Match.stringLikeRegexp("Portal identity: with the SAML option on"))
        .map((entry) => String(entry.entry.data));
    expect(notes(stack)).toEqual([PORTAL_SAML_GROUP_VALUES_NOTE]);
    expect(PORTAL_SAML_GROUP_VALUES_NOTE).toContain("AWS IAM Identity Center sends the id of each group in ${user:groups}, not its name");
    expect(PORTAL_SAML_GROUP_VALUES_NOTE).toContain("maps keyed by group names give nobody a role");
    // Neither note tells an operator that the SAML application sends group names.
    for (const note of [PORTAL_SAML_GROUP_VALUES_NOTE, PORTAL_SAML_GROUPS_LIMIT_NOTE]) {
      expect(note).not.toMatch(/sends? (?:the |a )?(?:user's |person's )?group names/i);
    }
    // A note, not a warning: `cdk synth --strict` still passes.
    expect(Annotations.fromStack(stack).findWarning("*", Match.stringLikeRegexp("Portal identity"))).toEqual([]);
    // Twins: nothing is said while the pool holds local users, or with Microsoft Entra ID sign-in.
    expect(notes(localStack)).toEqual([]);
    expect(notes(portalStack("entra", { samlMetadataUrl: SAML_METADATA_URL }))).toEqual([]);
  });

  it("maps a group by its id, as AWS IAM Identity Center sends it, to a role and to tenants", () => {
    // What an operator passes with the SAML option: both maps keyed by the group's id.
    const byId = portalFromContext({
      "agenticai/portalSamlMetadataUrl": SAML_METADATA_URL,
      "agenticai/portalGroupRoleMap": JSON.stringify({ [GROUP_ID]: "security" }),
      "agenticai/portalGroupTenantMap": JSON.stringify({ ...TENANT_MAP, [GROUP_ID]: ["shared"] }),
    });
    const environment = readFunctionEnvironment(byId);
    expect(JSON.parse(String(environment.PORTAL_GROUP_ROLE_MAP))[GROUP_ID]).toBe("security");
    expect(JSON.parse(String(environment.PORTAL_GROUP_TENANT_MAP))[GROUP_ID]).toEqual(["shared"]);
    // The user pool's own persona groups stay beside it, by name.
    expect(JSON.parse(String(environment.PORTAL_GROUP_ROLE_MAP))).toMatchObject(PORTAL_COGNITO_GROUPS);
    // Twin: a role the portal does not have is refused for an id as for a name.
    expect(() =>
      portalFromContext({
        "agenticai/portalSamlMetadataUrl": SAML_METADATA_URL,
        "agenticai/portalGroupRoleMap": JSON.stringify({ [GROUP_ID]: "admin" }),
        "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
      }),
    ).toThrow(new RegExp(`'${GROUP_ID}' maps to 'admin', which is not a portal role`));
  });

  it("tells the web application that people sign in at the organization's identity source, and only when they do", () => {
    expect(PORTAL_FEDERATED_SIGN_IN_KEY).toBe("federatedSignIn");
    // The boolean true, at the top of config.json, beside the provider it qualifies.
    expect(stack.webConfig.federatedSignIn).toBe(true);
    expect(stack.webConfig.authProvider).toBe("cognito");
    expect(Object.keys(stack.webConfig)).toEqual(["apiBaseUrl", "environment", "features", "authProvider", "cognito", "federatedSignIn"]);
    // Twins: the key is absent, not false, wherever the user pool signs people in itself or
    // sign-in is not the user pool's. Microsoft Entra ID sign-in ignores the SAML settings.
    expect(PORTAL_FEDERATED_SIGN_IN_KEY in localStack.webConfig).toBe(false);
    expect(Object.keys(localStack.webConfig)).toEqual(["apiBaseUrl", "environment", "features", "authProvider", "cognito"]);
    for (const entra of [portalStack("entra"), portalStack("entra", { samlMetadataUrl: SAML_METADATA_URL })]) {
      expect(PORTAL_FEDERATED_SIGN_IN_KEY in entra.webConfig).toBe(false);
      expect(entra.webConfig.authProvider).toBe("entra");
    }
    // Nothing else of the file changes with the option: the hosted sign-in is addressed as before.
    const { federatedSignIn: _flag, ...rest } = stack.webConfig;
    expect(Object.keys(rest)).toEqual(Object.keys(localStack.webConfig));
    expect(Object.keys(stack.webConfig.cognito as object)).toEqual(Object.keys(localStack.webConfig.cognito as object));
    // The same from context, which is how an operator turns the option on.
    const fromContext = (extra: Record<string, unknown>): AgentFactoryPortalStack => {
      const app = new App({
        context: { ...PORTAL_CONTEXT, "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP), ...extra },
      });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
      return app.node.findChild("AgenticAI-AgentFactoryPortal-nonprod") as AgentFactoryPortalStack;
    };
    expect(fromContext({ "agenticai/portalSamlMetadataUrl": SAML_METADATA_URL }).webConfig.federatedSignIn).toBe(true);
    expect(PORTAL_FEDERATED_SIGN_IN_KEY in fromContext({}).webConfig).toBe(false);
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
  const G3 = "agenticai-portal-nonprod/origin-verify/g3";
  /** The portal stack at a generation. Synthesized once each: the tests below read several of them. */
  const synthesized = new Map<number, Template>([[1, template]]);
  const portalAt = (generation: number): Template => {
    let found = synthesized.get(generation);
    if (found === undefined) {
      found = Template.fromStack(portalStack("cognito", { originSecretGeneration: generation }));
      synthesized.set(generation, found);
    }
    return found;
  };

  it("has exactly three authorizers on one function, with simple responses and the measured identity sources", () => {
    const authorizers = resourcesOf(template, "AWS::ApiGatewayV2::Authorizer");
    expect(authorizers).toHaveLength(3);
    const byName = Object.fromEntries(authorizers.map((a) => [a.Name as string, a]));
    expect(Object.keys(byName).sort()).toEqual(["PortalCaller", "PortalOrigin", "PortalSession"]);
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
    // The profile route needs the token and no caller key: it is where a person is given the
    // key. The caller header is not an identity source there, so a request without it is not
    // answered 401 by the gateway, and an answer is kept under the origin secret and the token.
    expect(byName.PortalSession.IdentitySource).toEqual(["$request.header.x-origin-verify", "$request.header.Authorization"]);
    expect(JSON.stringify(byName.PortalSession.IdentitySource)).not.toContain(PORTAL_CALLER_HEADER);
    // Three authorizers, not three modes of one: API Gateway reuses a kept answer on every
    // route of the same authorizer. Each has its own set of identity sources, and the one that
    // asks for the caller key asks for everything the other two ask for.
    const sources = authorizers.map((a) => JSON.stringify(a.IdentitySource));
    expect(new Set(sources).size).toBe(3);
    for (const other of [byName.PortalOrigin, byName.PortalSession]) {
      for (const source of other.IdentitySource as string[]) expect(byName.PortalCaller.IdentitySource).toContain(source);
    }
    // API Gateway may invoke the function for these three authorizers and for nothing else.
    const permissions = resourcesOf(template, "AWS::Lambda::Permission").filter((p) =>
      JSON.stringify(p.FunctionName).includes("ApiAuthorizerFunction"),
    );
    expect(permissions).toHaveLength(3);
    for (const permission of permissions) {
      expect(permission.Principal).toBe("apigateway.amazonaws.com");
      expect(JSON.stringify(permission.SourceArn)).toContain("/authorizers/");
    }
    // One per authorizer: each names a different one.
    expect(new Set(permissions.map((p) => JSON.stringify(p.SourceArn))).size).toBe(3);
  });

  it("gives the profile route its own authorizer, route key and budget, and tells the function that key", () => {
    // The authorizer function decides what to ask for by the route key of the request. The
    // profile route is a route of its own (API Gateway picks a route that matches in full
    // before the greedy one, documented), and the key the function is told is the key of the
    // route the stack made. Were they to differ, the function would ask the profile route for
    // the caller key it is there to hand out, and nobody could sign in.
    expect(PORTAL_SESSION_ROUTE_KEY).toBe("GET /api/v1/users/me");
    const resources = template.toJSON().Resources as Record<string, Resource>;
    const routes = Object.values(resources).filter((r) => r.Type === "AWS::ApiGatewayV2::Route").map((r) => r.Properties);
    const authorizers = authorizerIds(template);
    const routeOf = (authorizer: string): string[] =>
      routes.filter((r) => JSON.stringify(r.AuthorizerId) === JSON.stringify({ Ref: authorizers[authorizer] })).map((r) => String(r.RouteKey));
    const variables = (authorizerFunction(template).Environment as { Variables: Record<string, unknown> }).Variables;
    expect(routeOf("PortalSession")).toEqual([variables.PORTAL_SESSION_ROUTE_KEY]);
    expect(variables.PORTAL_SESSION_ROUTE_KEY).toBe(PORTAL_SESSION_ROUTE_KEY);
    // The same holds for the liveness route, and the two keys differ.
    expect(routeOf("PortalOrigin")).toEqual([variables.PORTAL_HEALTH_ROUTE_KEY]);
    expect(variables.PORTAL_HEALTH_ROUTE_KEY).toBe(PORTAL_HEALTH_ROUTE_KEY);
    expect(PORTAL_SESSION_ROUTE_KEY).not.toBe(PORTAL_HEALTH_ROUTE_KEY);
    // It is served by the read function, like every other read: the same integration as the
    // greedy route.
    const target = (key: string): unknown => routes.find((r) => r.RouteKey === key)!.Target;
    expect(target(PORTAL_SESSION_ROUTE_KEY)).toEqual(target("GET /api/v1/{proxy+}"));
    // A budget of its own: a flood of profile reads, which the web ACL counts per address
    // only, does not take the budget the other reads share.
    const [stage] = resourcesOf(template, "AWS::ApiGatewayV2::Stage");
    const settings = stage.RouteSettings as Record<string, Record<string, unknown>>;
    expect(settings[PORTAL_SESSION_ROUTE_KEY]).toEqual({
      ThrottlingRateLimit: 30,
      ThrottlingBurstLimit: 60,
      DetailedMetricsEnabled: true,
    });
    expect(PORTAL_PROFILE_ROUTE_THROTTLE).toEqual({ rateLimit: 30, burstLimit: 60 });
    // The stage can name the route only once the route exists.
    const [stageId] = Object.keys(resources).filter((id) => resources[id].Type === "AWS::ApiGatewayV2::Stage");
    const [routeId] = Object.keys(resources).filter(
      (id) => resources[id].Type === "AWS::ApiGatewayV2::Route" && resources[id].Properties.RouteKey === PORTAL_SESSION_ROUTE_KEY,
    );
    expect((resources[stageId] as unknown as { DependsOn: string[] }).DependsOn).toContain(routeId);
    // Twin: the reads that are not the profile read keep sharing the default budget, and no
    // write route is given the session authorizer when governed actions are on.
    expect(settings["GET /api/v1/{proxy+}"]).toBeUndefined();
    const all = Template.fromStack(
      portalStack("cognito", {
        governedActions: {},
        agentRegistry: { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` },
      }),
    );
    const allAuthorizers = authorizerIds(all);
    const allRoutes = resourcesOf(all, "AWS::ApiGatewayV2::Route");
    expect(allRoutes.length).toBeGreaterThan(3);
    expect(
      allRoutes.filter((r) => JSON.stringify(r.AuthorizerId) === JSON.stringify({ Ref: allAuthorizers.PortalSession })).map((r) => r.RouteKey),
    ).toEqual([PORTAL_SESSION_ROUTE_KEY]);
    for (const route of allRoutes.filter((r) => !String(r.RouteKey).startsWith("GET "))) {
      expect(route.AuthorizerId).toEqual({ Ref: allAuthorizers.PortalCaller });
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
      "PORTAL_SESSION_ROUTE_KEY",
    ]);
    expect(variables.PORTAL_HEALTH_ROUTE_KEY).toBe("GET /api/v1/health");
    expect(variables.PORTAL_SESSION_ROUTE_KEY).toBe("GET /api/v1/users/me");
    expect(variables.PORTAL_IDENTITY_PROVIDER).toBe("cognito");
    // The same issuer and audience the read function verifies against.
    const read = readFunctionEnvironment(template);
    expect(variables.PORTAL_JWT_ISSUER).toEqual(read.PORTAL_JWT_ISSUER);
    expect(variables.PORTAL_JWT_AUDIENCE).toEqual(read.PORTAL_JWT_AUDIENCE);
    // A JSON list of ARNs (a Ref of a secret is its ARN), in the order the function makes
    // caller keys by. At generation 1 that is the next one, the one after it, then the one
    // CloudFront sends.
    expect(variables.PORTAL_ORIGIN_SECRET_ARNS).toEqual({
      "Fn::Join": ["", ['["', { Ref: secrets[G2] }, '","', { Ref: secrets[G3] }, '","', { Ref: secrets[G1] }, '"]']],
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
    // Each generation by name, in the order the function is handed them (the order means
    // nothing to a policy). At generation 1 there are three: no generation comes before it.
    expect(read.Resource).toEqual([{ Ref: secrets[G2] }, { Ref: secrets[G3] }, { Ref: secrets[G1] }]);
    expect(JSON.stringify(read.Resource)).not.toContain("*");
    // No inline policy anywhere near it, and no other role may read the secrets.
    const others = statementsOf(template).filter((s) => s !== read);
    expect(actionsOf(others).filter((a) => a.startsWith("secretsmanager:"))).toEqual([]);
    // From generation 2 on there are four, each named: the next, the one after it, the one in
    // use, the one before. The statement names every secret the stack holds, which is every
    // secret the function is handed, and no other. A generation the function is told of and
    // may not read stays unread there, and while one is unread the function cannot be
    // certain of a refusal: it answers with an error where it should refuse.
    for (const generation of [2, 3]) {
      const later = portalAt(generation);
      const ids = originSecretIds(later);
      const four = statementsOf(later).filter((s) => s.Sid === "AuthorizerReadOriginSecrets");
      expect(four).toHaveLength(1);
      expect(four[0].Action).toBe("secretsmanager:GetSecretValue");
      expect(four[0].Resource).toEqual(
        [generation + 1, generation + 2, generation, generation - 1].map((g) => ({
          Ref: ids[`agenticai-portal-nonprod/origin-verify/g${g}`],
        })),
      );
      expect(four[0].Resource).toHaveLength(4);
      expect((four[0].Resource as { Ref: string }[]).map((r) => r.Ref).sort()).toEqual(Object.values(ids).sort());
      const generationOf = originSecretGenerationById(later);
      expect((four[0].Resource as { Ref: string }[]).map((r) => generationOf[r.Ref])).toEqual(handedGenerations(later));
      expect(JSON.stringify(four[0].Resource)).not.toContain("*");
    }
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

  it("keeps the generation before, the one in use and the two after it, and a rotation never replaces a kept one", () => {
    // Generation 1 has no generation before it.
    expect(Object.keys(secrets).sort()).toEqual([G1, G2, G3]);
    const at = portalAt;
    const two = originSecretIds(at(2));
    const three = originSecretIds(at(3));
    const name = (g: number): string => `agenticai-portal-nonprod/origin-verify/g${g}`;
    expect(Object.keys(two).sort()).toEqual([name(1), name(2), name(3), name(4)]);
    expect(Object.keys(three).sort()).toEqual([name(2), name(3), name(4), name(5)]);
    // A generation keeps its logical id from one deployment to the next, so CloudFormation
    // keeps the secret and its value: what the old authorizer accepts, the new header is.
    expect(two[name(1)]).toBe(secrets[G1]);
    expect(two[name(2)]).toBe(secrets[G2]);
    expect(two[name(3)]).toBe(secrets[G3]);
    expect(three[name(2)]).toBe(two[name(2)]);
    expect(three[name(3)]).toBe(two[name(3)]);
    expect(three[name(4)]).toBe(two[name(4)]);
    // What a rotation does to the secrets, as a change set shows it: it creates one (the
    // generation after next of the new generation), deletes one (the generation before the
    // old one, when there is one) and leaves the others exactly as they are defined.
    const change = (from: number, to: number): ReturnType<typeof originSecretChange> =>
      originSecretChange(originSecretResources(at(from)), originSecretResources(at(to)));
    expect(change(1, 2)).toEqual({ created: [4], kept: [1, 2, 3], changed: [], deleted: [] });
    expect(change(2, 3)).toEqual({ created: [5], kept: [2, 3, 4], changed: [], deleted: [1] });
    expect(change(3, 4)).toEqual({ created: [6], kept: [3, 4, 5], changed: [], deleted: [2] });
    // Twin: a deployment that passes the generation it already has touches no secret.
    expect(
      originSecretChange(
        originSecretResources(at(2)),
        originSecretResources(Template.fromStack(portalStack("cognito", { originSecretGeneration: 2 }))),
      ),
    ).toEqual({ created: [], kept: [1, 2, 3, 4], changed: [], deleted: [] });
    // CloudFront sends the generation in use, and the authorizer accepts all that are kept.
    expect(sentGeneration(at(2))).toBe(2);
    expect(sentGeneration(at(3))).toBe(3);
    const sent = (t: Template): unknown =>
      (distributionConfig(t).Origins.find((o) => o.OriginCustomHeaders)!.OriginCustomHeaders as { HeaderValue: unknown }[])[0]
        .HeaderValue;
    expect(JSON.stringify(sent(at(2)))).toContain(two[name(2)]);
    expect(JSON.stringify(sent(at(3)))).toContain(three[name(3)]);
    const accepted = (t: Template): string =>
      JSON.stringify((authorizerFunction(t).Environment as { Variables: Record<string, unknown> }).Variables.PORTAL_ORIGIN_SECRET_ARNS);
    for (const id of Object.values(three)) expect(accepted(at(3))).toContain(id);
    expect([...handedGenerations(at(3))].sort((a, b) => a - b)).toEqual([2, 3, 4, 5]);
    // Across a rotation from 2 to 3 the header on its way is accepted by both authorizers:
    // the old one (1, 2, 3, 4) accepts the new header (3), the new one (2, 3, 4, 5) the old
    // header (2).
    expect(accepted(at(2))).toContain(three[name(3)]);
    expect(accepted(at(3))).toContain(two[name(2)]);
    // A deleted secret leaves no recovery window to block a redeployment (measured).
    const resources = at(2).toJSON().Resources as Record<string, { DeletionPolicy?: string }>;
    for (const id of Object.values(two)) expect(resources[id].DeletionPolicy).toBe("Delete");
    expect(at(3).findOutputs("PortalOriginSecretGeneration").PortalOriginSecretGeneration.Value).toBe("3");
  });

  it("adds the fourth generation to a stack deployed with three without touching a secret that is in use", () => {
    // Before the generation after next was kept, a stack held N-1, N and N+1. These are the
    // logical ids CloudFormation knows those secrets by in a stack deployed that way, read
    // from templates of that layout. A logical id is made from the construct ids on the way
    // from the stack to the secret (OriginSecrets, G<generation>) and from nothing else, so
    // they are the same for every environment, account and Region.
    const DEPLOYED_WITH_THREE: Record<number, string> = {
      1: "OriginSecretsG165B7FF5F",
      2: "OriginSecretsG22291532A",
      3: "OriginSecretsG3DCC7777E",
      4: "OriginSecretsG4B4A0D649",
      5: "OriginSecretsG50EAEF620",
    };
    /** A generation as that layout defined it. Its metadata is left out: it is no part of the secret. */
    const definedWithThree = (generation: number): Record<string, unknown> => ({
      Type: "AWS::SecretsManager::Secret",
      Properties: {
        Description: `Agent Factory Portal (nonprod): value CloudFront sends to the portal API, generation ${generation}.`,
        GenerateSecretString: { ExcludePunctuation: true, PasswordLength: 64 },
        Name: `agenticai-portal-nonprod/origin-verify/g${generation}`,
      },
      UpdateReplacePolicy: "Delete",
      DeletionPolicy: "Delete",
    });
    /** The secrets of a stack deployed with three generations at generation N. */
    const deployedWithThree = (n: number): SecretResources =>
      Object.fromEntries([n - 1, n, n + 1].filter((g) => g > 0).map((g) => [DEPLOYED_WITH_THREE[g], definedWithThree(g)]));
    const now = (n: number): SecretResources => withoutMetadata(originSecretResources(portalAt(n)));
    // Deployed again with the generation it has, such a stack is given one new secret: the
    // generation after next. The secrets it has are neither replaced nor changed. A changed
    // name would replace a secret, and a change to how the value is generated would give it
    // a new value (both documented), so the definition is compared whole.
    expect(originSecretChange(deployedWithThree(1), now(1))).toEqual({ created: [3], kept: [1, 2], changed: [], deleted: [] });
    expect(originSecretChange(deployedWithThree(2), now(2))).toEqual({ created: [4], kept: [1, 2, 3], changed: [], deleted: [] });
    expect(originSecretChange(deployedWithThree(3), now(3))).toEqual({ created: [5], kept: [2, 3, 4], changed: [], deleted: [] });
    // The secret CloudFront sends is one of the kept ones, under the id it was deployed with.
    for (const n of [1, 2, 3]) {
      const header = JSON.stringify(distributionConfig(portalAt(n)).Origins.find((o) => o.OriginCustomHeaders)!.OriginCustomHeaders);
      expect(header).toContain(`{"Ref":"${DEPLOYED_WITH_THREE[n]}"}`);
    }
    // Why the fourth is added in a deployment of its own, before the next rotation. With the
    // generation unchanged the new authorizer makes keys with N+1, which a stack deployed
    // with three already held, so the authorizer still at work accepts them. One generation
    // higher it would make them with N+2, which such a stack never held.
    for (const n of [1, 2, 3]) {
      const heldWithThree = [n - 1, n, n + 1].filter((g) => g > 0);
      expect(heldWithThree).toContain(handedGenerations(portalAt(n))[0]);
      expect(heldWithThree).not.toContain(handedGenerations(portalAt(n + 1))[0]);
    }
    // Rotated in that same deployment it would be given two secrets, and lose the generation
    // before, as every rotation does. No secret that stays is replaced then either.
    expect(originSecretChange(deployedWithThree(2), now(3))).toEqual({ created: [4, 5], kept: [2, 3], changed: [], deleted: [1] });
    // Twin: the comparison does tell a secret that would be made anew. Under another
    // construct id the same four secrets are four new resources and the three that are in use
    // are deleted, which is what must never happen to the ids above.
    const moved = new Stack(new App(), "Moved", { env: { account: PLATFORM, region: REGION } });
    new PortalOriginSecrets(moved, "Secrets", { environment: "nonprod", generation: 2 });
    expect(originSecretChange(deployedWithThree(2), withoutMetadata(originSecretResources(Template.fromStack(moved))))).toEqual({
      created: [1, 2, 3, 4],
      kept: [],
      changed: [],
      deleted: [1, 2, 3],
    });
    // And one whose definition differs under the same id is reported as changed, not as kept.
    const altered = now(2);
    altered[DEPLOYED_WITH_THREE[2]] = {
      ...altered[DEPLOYED_WITH_THREE[2]],
      Properties: { ...(altered[DEPLOYED_WITH_THREE[2]].Properties as object), GenerateSecretString: { ExcludePunctuation: true, PasswordLength: 65 } },
    };
    expect(originSecretChange(deployedWithThree(2), altered)).toEqual({ created: [4], kept: [1, 3], changed: [2], deleted: [] });
  });

  it("hands the authorizer the generations as next, after next, in use, before", () => {
    // The authorizer function makes a person's caller key with the first generation in this
    // list that it has read, and accepts a key made with any generation it holds. Which
    // generation keys are made with is decided by this order and by nothing else, so the
    // order is part of the contract.
    const handed = (generation: number): number[] => handedGenerations(portalAt(generation));
    // Generation N: N+1, N+2, N and N-1 (when there is one). Read from the function's environment.
    expect(handed(1)).toEqual([2, 3, 1]);
    expect(handed(2)).toEqual([3, 4, 2, 1]);
    expect(handed(3)).toEqual([4, 5, 3, 2]);
    expect(handed(4)).toEqual([5, 6, 4, 3]);
    // The construct says the same of itself and of the generation CloudFront sends. By number,
    // not as text: 10 comes after 9, and 100 after 99.
    const construct = (generation: number): { accepted: number[]; current: number } => {
      const scope = new Stack(new App(), `Order${generation}`, { env: { account: PLATFORM, region: REGION } });
      const generations = new PortalOriginSecrets(scope, "OriginSecrets", { environment: "nonprod", generation });
      const generationOf = originSecretGenerationById(Template.fromStack(scope));
      const of = (secret: unknown): number => generationOf[(scope.resolve((secret as { secretArn: string }).secretArn) as { Ref: string }).Ref];
      expect(generations.generation).toBe(generation);
      return { accepted: generations.accepted.map(of), current: of(generations.current) };
    };
    const orders: [number, number[]][] = [
      [1, [2, 3, 1]],
      [2, [3, 4, 2, 1]],
      [8, [9, 10, 8, 7]],
      [9, [10, 11, 9, 8]],
      [10, [11, 12, 10, 9]],
      [98, [99, 100, 98, 97]],
      [99, [100, 101, 99, 98]],
      [100000, [100001, 100002, 100000, 99999]],
    ];
    for (const [generation, order] of orders) {
      expect(portalOriginSecretGenerations(generation)).toEqual(order);
      expect(construct(generation)).toEqual({ accepted: order, current: generation });
    }
    for (const generation of [1, 2, 3, 4]) expect(handed(generation)).toEqual(portalOriginSecretGenerations(generation));
    // No generation twice, and never more than four: that is also the most keys of one
    // person the authorizer can accept at one time.
    for (let generation = 1; generation <= 50; generation++) {
      const order = portalOriginSecretGenerations(generation);
      expect(new Set(order).size).toBe(order.length);
      expect(order).toHaveLength(generation === 1 ? 3 : 4);
    }
    for (const bad of [0, -1, 1.5, Number.NaN, 100001]) {
      expect(() => portalOriginSecretGenerations(bad)).toThrow(/generation must be a whole number from 1 to 100000/);
    }
  });

  it("makes caller keys with a generation that both sides of a rotation hold and the distribution does not send", () => {
    const handed = (generation: number): number[] => handedGenerations(portalAt(generation));
    // A rotation raises the generation by one. `before` is what the authorizer at work is
    // handed when it begins, `after` what the deployment hands the new one. AWS documents that
    // after a function update both configurations can serve requests for a short time
    // (typically under a minute), so each must accept what the other hands out.
    for (const n of [1, 2, 3]) {
      const before = handed(n);
      const after = handed(n + 1);
      // CloudFront sends N before the rotation and N+1 after it, read from the distribution.
      expect(sentGeneration(portalAt(n))).toBe(n);
      expect(sentGeneration(portalAt(n + 1))).toBe(n + 1);
      // The generation the new authorizer makes keys with is one the old authorizer already
      // holds, so a key handed out during the rotation is accepted by both. It holds it
      // because the stack created it one rotation ahead: it is the old authorizer's second.
      expect(before).toContain(after[0]);
      expect(after[0]).toBe(before[1]);
      // It is not the generation the distribution sends, before the rotation or after it:
      // that one stands in the distribution's configuration, where a read-only call returns
      // it, and whoever reads a generation can work out the keys made with it.
      expect(after[0]).not.toBe(sentGeneration(portalAt(n)));
      expect(after[0]).not.toBe(sentGeneration(portalAt(n + 1)));
      // The same in secrets, not numbers: the header's secret is not the first one handed.
      const header = JSON.stringify(distributionConfig(portalAt(n + 1)).Origins.find((o) => o.OriginCustomHeaders)!.OriginCustomHeaders);
      const first = JSON.stringify(
        ((authorizerFunction(portalAt(n + 1)).Environment as { Variables: Record<string, { "Fn::Join": [string, unknown[]] }> }).Variables
          .PORTAL_ORIGIN_SECRET_ARNS)["Fn::Join"][1][1],
      );
      expect(first).toMatch(/^\{"Ref":"OriginSecretsG\d+[0-9A-F]{8}"\}$/);
      expect(header).not.toContain(first);
      // Nor is the second, which is what the function makes keys with while the first is unread.
      expect(after[1]).not.toBe(sentGeneration(portalAt(n)));
      expect(after[1]).not.toBe(sentGeneration(portalAt(n + 1)));
      // A key a person already has keeps working: the new authorizer holds the generation
      // the old one made keys with.
      expect(after).toContain(before[0]);
      // And the origin header on its way is accepted by both, whichever is updated first.
      expect(before).toContain(sentGeneration(portalAt(n + 1)));
      expect(after).toContain(sentGeneration(portalAt(n)));
    }
    // Before any rotation the same holds: at every generation the first one handed is the
    // next generation, never the one in use.
    for (const n of [1, 2, 3, 4]) {
      expect(handed(n)[0]).toBe(n + 1);
      expect(handed(n)[0]).not.toBe(sentGeneration(portalAt(n)));
    }
    // A key is accepted for as long as the authorizer holds the generation it was made with:
    // through the two rotations after it was handed out, and no longer after the third.
    const made = handed(1)[0];
    expect(handed(2)).toContain(made);
    expect(handed(3)).toContain(made);
    expect(handed(4)).not.toContain(made);
    // What does not hold, stated so that a change to it is seen. A step of two (here from 1
    // to 3, and from 2 to 4): the new authorizer does not hold the generation CloudFront was
    // sending, and it makes keys with a generation the old authorizer does not hold. That
    // the old authorizer does hold the generation CloudFront is told to send makes half of
    // such a step work, not the step.
    for (const n of [1, 2]) {
      expect(handed(n + 2)).not.toContain(sentGeneration(portalAt(n)));
      expect(handed(n)).not.toContain(handed(n + 2)[0]);
      expect(handed(n)).toContain(sentGeneration(portalAt(n + 2)));
    }
    // A step of three (from 1 to 4): neither authorizer holds the generation the other
    // side of the update sends.
    expect(handed(4)).not.toContain(sentGeneration(portalAt(1)));
    expect(handed(1)).not.toContain(sentGeneration(portalAt(4)));
    // Twin: a step of one, the rotation, has neither gap (the loop above), and a deployment
    // with the generation unchanged hands over the same list in the same order.
    expect(handedGenerations(Template.fromStack(portalStack("cognito", { originSecretGeneration: 2 })))).toEqual(handed(2));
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
    // Twin: a number, as text or not, is taken. No value is not generation 1: it stops
    // synthesis (see "stops synthesis when a deployment does not say which generation ...").
    const name = (g: number): string => `agenticai-portal-nonprod/origin-verify/g${g}`;
    expect(Object.keys(originSecretIds(portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": "2" }))).sort()).toEqual([
      name(1),
      name(2),
      name(3),
      name(4),
    ]);
    expect(Object.keys(originSecretIds(portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": 5 }))).sort()).toEqual([
      name(4),
      name(5),
      name(6),
      name(7),
    ]);
    expect(Object.keys(originSecretIds(portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": "1" }))).sort()).toEqual([
      name(1),
      name(2),
      name(3),
    ]);
    expect(() => portalFromContext({ ...map, "agenticai/portalOriginSecretGeneration": undefined })).toThrow(
      PORTAL_ORIGIN_SECRET_GENERATION_REQUIRED,
    );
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
    // On the profile route the authorizer's context also holds the person's caller key
    // (`callerKey`), for the read function to hand on. The access log takes the subject and
    // the error from that context and nothing else, and no request header, so it holds no
    // caller key, no token and no origin secret.
    const fromAuthorizer = Object.values(format).filter((value) => value.includes("$context.authorizer"));
    expect(fromAuthorizer.sort()).toEqual(["$context.authorizer.error", "$context.authorizer.subject"]);
    expect(JSON.stringify(format).toLowerCase()).not.toContain("callerkey");
    expect(JSON.stringify(format).toLowerCase()).not.toMatch(/header|authorization|x-portal-caller|x-origin-verify/);
    // Twin: what an investigation needs is still there.
    expect(Object.keys(format).sort()).toEqual([
      "authorizerError",
      "integrationError",
      "requestId",
      "requestTime",
      "responseLength",
      "routeKey",
      "sourceIp",
      "status",
      "subject",
    ]);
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
    // The route that needs the token and no caller key, because it hands the key out. The
    // function's own default is the key of the route the stack makes, and the stack hands the
    // key over as well, so neither side's default decides.
    expect(constant(config, "DEFAULT_SESSION_ROUTE_KEY")).toBe(`"${PORTAL_SESSION_ROUTE_KEY}"`);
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
      "PORTAL_SESSION_ROUTE_KEY",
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
    // The stack hands over four generations (three at generation 1), which is a list the
    // function's loader takes: it refuses a longer one than its limit, and every request
    // with it. Each is a generated value of 64 characters without punctuation, which is a
    // value the function accepts.
    const mostHanded = Math.max(...[1, 2, 3].map((generation) => handedGenerations(portalAt(generation)).length));
    expect(mostHanded).toBe(4);
    expect(handedGenerations(template)).toHaveLength(3);
    const loaderLimit = Number(constant(config, "MAX_ORIGIN_SECRETS"));
    expect(Number.isInteger(loaderLimit)).toBe(true);
    expect(loaderLimit).toBeGreaterThanOrEqual(mostHanded);
    // That limit is the one the loader holds the list against. (That the function keeps the
    // list in the order it is handed, and makes keys with the first generation it has read,
    // is held by the API's own tests.)
    expect(body("load_authorizer_settings")).toMatch(/len\(arns\)\s*<=\s*MAX_ORIGIN_SECRETS\b/);
    expect(Number(constant(authorizer, "MIN_VALUE_CHARACTERS"))).toBeLessThanOrEqual(64);
    expect(Number(constant(authorizer, "MAX_VALUE_CHARACTERS"))).toBeGreaterThanOrEqual(64);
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
    // Every secret the stack creates: three at generation 1, four from generation 2 on, the
    // one a rotation creates among them (the generation after next).
    const names = [1, 2, 41].flatMap((generation) => Object.keys(originSecretIds(portalAt(generation))));
    expect([...names].sort()).toEqual(
      [1, 2, 3, 1, 2, 3, 4, 40, 41, 42, 43].map((generation) => portalOriginSecretName("nonprod", generation)).sort(),
    );
    for (const name of names) expect(covers(arnOf(name))).toBe(true);
    // The highest generation the stack accepts, and the two it then creates ahead.
    for (const generation of [100000, 100001, 100002]) expect(covers(arnOf(portalOriginSecretName("nonprod", generation)))).toBe(true);
    expect(covers(arnOf(portalOriginSecretName("prod", 7)))).toBe(true);
    // Twins: another project's secret, and the portal's own name in another Region or account.
    expect(covers(arnOf("agenticai-inference-nonprod/m2m"))).toBe(false);
    expect(covers(arnOf(names[0], "us-east-1"))).toBe(false);
    expect(covers(arnOf(names[0], REGION, CELL))).toBe(false);
    // What the role may do with them is to create, read, tag and delete: the template's own needs.
    // The document also holds the schedule of the cost collector (phase 33) and the roles of
    // the governed decisions (phase 34), which are no secret's.
    const every = extension.Statement.flatMap((s) => (Array.isArray(s.Action) ? s.Action : [s.Action]));
    expect(every.filter((action) => !action.startsWith("secretsmanager:")).every(
      (action) => action === "dynamodb:UpdateTimeToLive" || /^(events|iam):/.test(action),
    )).toBe(true);
    const actions = every.filter((action) => action.startsWith("secretsmanager:"));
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
    expect(Object.keys(originSecretIds(Template.fromStack(withSecret)))).toHaveLength(3);
    expect(handedGenerations(Template.fromStack(withSecret))).toEqual([2, 3, 1]);
  });
});

/** The distribution's viewer-request function, read from a synthesized template. */
type ShellRule = {
  code: string;
  comment: string;
  /** The file extensions the code takes for a file's. */
  files: string[];
  /** The path the function hands on for a path a viewer asked for. */
  handsOn: (uri: string) => string;
};

/**
 * Runs the code of a viewer-request function as CloudFront Functions does: `handler(event)` is
 * called with the request, and the request it returns is what the distribution goes on with.
 */
function runsOn(code: string): (uri: string) => string {
  const sandbox: { handler?: (event: unknown) => unknown } = {};
  vm.runInNewContext(code, sandbox);
  expect(typeof sandbox.handler).toBe("function");
  return (uri) => {
    const request = {
      method: "GET",
      uri,
      querystring: { tab: { value: "cost" } },
      headers: { host: { value: "portal.example" } },
      cookies: {},
    };
    const others = (): string => JSON.stringify({ ...request, uri: "" });
    const before = others();
    const handed = sandbox.handler!({
      version: "1.0",
      context: { eventType: "viewer-request" },
      viewer: { ip: "198.51.100.11" },
      request,
    });
    // It hands on the request it was given, with nothing changed but the path.
    expect(handed).toBe(request);
    expect(others()).toBe(before);
    return request.uri;
  };
}

function shellRule(template: Template): ShellRule {
  const functions = resourcesOf(template, "AWS::CloudFront::Function");
  expect(functions).toHaveLength(1);
  const code = functions[0].FunctionCode as string;
  expect(typeof code).toBe("string");
  const list = /^var FILES = (\[[^\]]*\]);$/m.exec(code);
  expect(list).not.toBeNull();
  return {
    code,
    comment: (functions[0].FunctionConfig as { Comment: string }).Comment,
    files: JSON.parse(list![1]) as string[],
    handsOn: runsOn(code),
  };
}

describe("Phase 27 — an address that is no file of the bundle is a page of the web application", () => {
  const write = (directory: string, names: readonly string[]): string => {
    for (const name of names) {
      fs.mkdirSync(path.dirname(path.join(directory, name)), { recursive: true });
      fs.writeFileSync(path.join(directory, name), "\n");
    }
    return directory;
  };
  // A bundle as the web application's build makes one: the shell and an icon at the root,
  // scripts and style sheets under assets/. The suite's other stacks publish the shell alone.
  const bundle = write(path.join(assets, "web-bundle"), [
    "index.html",
    "favicon.svg",
    "assets/index-BiwO2f1O.js",
    "assets/index-YY99mBAP.css",
  ]);
  const stack = portalStack("cognito", { webDistPath: bundle });
  const template = Template.fromStack(stack);
  const rule = shellRule(template);

  // A proposal's id as the API makes one: `<tenant>.<agent id>.<serial>`.
  const PROPOSAL = "ws1.alpha-agent.20261130T080213Z-7f9358b110df";
  const AGENT = "agenticai_ws1_travel-Ab12Cd34Ef";

  /** Addresses of pages. None is a file, so each is answered with the application shell. */
  const PAGES = [
    "/",
    "/agents",
    // An agent's address: its id holds no dot.
    `/agents/${AGENT}`,
    "/tool-gateways/agenticai-ws1-gateway-ab12cd34ef",
    "/registrations/new",
    "/release-evidence/travel-agent",
    "/catalog/agents",
    "/auth/callback",
    "/proposals",
    "/proposals/new",
    // A proposal's address holds two dots, and what follows the last one is its serial.
    `/proposals/${PROPOSAL}`,
    // The same address with its dots encoded, as a link may be written.
    `/proposals/${PROPOSAL.replace(/\./g, "%2E")}`,
    // A path that ends in a slash, at any depth.
    "/proposals/",
    `/proposals/${PROPOSAL}/`,
    `/agents/${AGENT}/`,
    "/assets/",
    // Dots that end no kind of file.
    "/agents/v1.2",
    "/agents/travel.agent",
    "/agents/agent.",
    "/agents/.hidden",
    // A dot in a segment that is not the last one.
    "/proposals/ws1.alpha-agent/history",
    // Not under the API prefix, whatever they begin with.
    "/api",
    "/apis/v1/agents",
    "/API/v1/agents",
  ];

  /** Addresses of files, by the kinds the bundle holds. Each is left as it is, for the bucket to answer. */
  const FILES = [
    "/index.html",
    "/config.json",
    "/favicon.svg",
    "/assets/x.js",
    "/assets/index-BiwO2f1O.js",
    "/assets/index-YY99mBAP.css",
    // A name whose hash ends in a hyphen, and one with a dot before its extension.
    "/assets/GovernedActions-BL2DoAL-.js",
    "/assets/vendor.min.js",
    // A file that is not there is still a file: the bucket answers 403, and a browser that asks
    // for a script is not handed a page.
    "/assets/does-not-exist.js",
    // The web application's second configuration file, which a deployed site does not have.
    "/config.local.json",
  ];

  /** Paths of the API. Its behaviour runs no function; were one to reach this function, it is left alone. */
  const API_PATHS = [
    "/api/",
    "/api/v1/x",
    "/api/v1/health",
    "/api/v1/agents",
    `/api/v1/proposals/${PROPOSAL}`,
    `/api/v1/agents/${AGENT}/evidence.json`,
  ];

  /** Addresses that look like a file's and address no file of this bundle. */
  const NOT_FILES = [
    // An encoded dot is no dot: the path is read as the viewer sent it.
    "/assets/index-BiwO2f1O%2Ejs",
    "/config%2Ejson",
    // Another spelling is another extension: a file is asked for by its own name.
    "/assets/index-BiwO2f1O.JS",
    // Kinds of file this bundle does not hold.
    "/favicon.ico",
    "/robots.txt",
    "/assets/logo.png",
    "/.env",
    "/.git/config",
  ];

  it("answers a proposal's address with the application shell, although it holds dots", () => {
    // The defect this pins: a rule that took any dot in the last segment for a file left this
    // address to the bucket, which holds no such object and answers 403. A reload of a
    // proposal's page, a bookmark and a link sent to the second person all ended there.
    expect(rule.handsOn(`/proposals/${PROPOSAL}`)).toBe("/index.html");
    expect(PORTAL_SHELL_PATH).toBe("/index.html");
    // The web application writes the id into the address as it is: a dot is not encoded.
    expect(encodeURIComponent(PROPOSAL)).toBe(PROPOSAL);
    // The shell is a file of the bundle and the distribution's root object.
    expect(rule.handsOn(PORTAL_SHELL_PATH)).toBe(PORTAL_SHELL_PATH);
    const [distribution] = resourcesOf(template, "AWS::CloudFront::Distribution");
    expect(`/${(distribution.DistributionConfig as { DefaultRootObject: string }).DefaultRootObject}`).toBe(PORTAL_SHELL_PATH);
  });

  const proposals = path.join(PORTAL_APPS, "api", "portal_api", "proposals.py");
  (fs.existsSync(proposals) ? it : it.skip)("means by a proposal's address what the API makes a proposal's id of", () => {
    const source = fs.readFileSync(proposals, "utf8");
    expect(source).toContain('return f"{tenant_id}.{agent_id}.{serial}"');
    const serial = /^SERIAL_PATTERN = r"([^"]+)"$/m.exec(source);
    expect(serial).not.toBeNull();
    const parts = PROPOSAL.split(".");
    expect(parts).toHaveLength(3);
    expect(new RegExp(`^${serial![1]}$`).test(parts[2])).toBe(true);
    // What follows the last dot of an id is its serial, which is no file extension: it holds a
    // hyphen and is longer than one.
    expect(serial![1]).toContain("Z-");
    expect(PORTAL_STATIC_FILE_EXTENSION_PATTERN.test(parts[2])).toBe(false);
    expect(portalFileExtension(PROPOSAL)).toBeUndefined();
  });

  it("answers every page address with the application shell", () => {
    for (const page of PAGES) expect([page, rule.handsOn(page)]).toEqual([page, PORTAL_SHELL_PATH]);
  });

  it("leaves a file of the bundle, and a file that is not there, to the bucket", () => {
    for (const file of FILES) expect(rule.handsOn(file)).toBe(file);
    // Twin: the same names as the last segment of a page address are files too. A page is told
    // from a file by what its address ends in, and no page of the application ends so.
    expect(rule.handsOn("/agents/index.html")).toBe("/agents/index.html");
  });

  it("answers an address that only looks like a file's with the shell: an encoded dot, another spelling, a kind the bundle does not hold", () => {
    for (const address of NOT_FILES) expect([address, rule.handsOn(address)]).toEqual([address, PORTAL_SHELL_PATH]);
    // Twins: the same files as they are named.
    expect(rule.handsOn("/assets/index-BiwO2f1O.js")).toBe("/assets/index-BiwO2f1O.js");
    expect(rule.handsOn("/config.json")).toBe("/config.json");
  });

  it("never answers a path of the API with the shell", () => {
    for (const apiPath of API_PATHS) expect(rule.handsOn(apiPath)).toBe(apiPath);
    // The prefix is the one the API's behaviour takes, so the two cannot drift apart.
    expect(rule.code).toContain(`uri.indexOf(${JSON.stringify(PORTAL_API_PATH_PREFIX)}) === 0`);
    expect(apiBehaviour(template).PathPattern).toBe(`${PORTAL_API_PATH_PREFIX}*`);
    // Twin: the same path without the prefix is a page.
    expect(rule.handsOn("/v1/agents")).toBe(PORTAL_SHELL_PATH);
  });

  it("takes the kinds of file from the bundle it publishes, and the configuration file beside it", () => {
    expect(rule.files).toEqual(["css", "html", "js", "json", "svg"]);
    expect(portalStaticFiles(bundle)).toEqual({ extensions: ["css", "html", "js", "json", "svg"], unaddressable: [] });
    expect(PORTAL_CONFIG_FILE).toBe("config.json");
    expect(portalFileExtension(PORTAL_CONFIG_FILE)).toBe("json");
    // A build that starts to ship a font is served it, with no change to the construct.
    const font = "/assets/inter-latin-Dx4kXJAl.woff2";
    const withFont = write(path.join(assets, "web-bundle-font"), ["index.html", "assets/index-BiwO2f1O.js", font.slice(1)]);
    const fontRule = shellRule(Template.fromStack(portalStack("cognito", { webDistPath: withFont })));
    expect(fontRule.files).toEqual(["html", "js", "json", "woff2"]);
    expect(fontRule.handsOn(font)).toBe(font);
    // Twin: a bundle without a font is asked for none, so the same address is a page there.
    expect(rule.handsOn(font)).toBe(PORTAL_SHELL_PATH);
    // The suite's other stacks publish the shell alone, and their function knows that.
    expect(shellRule(Template.fromStack(portalStack())).files).toEqual(["html", "json"]);
  });

  it("does the same for a portal built from context", () => {
    const fromContext = shellRule(
      portalFromContext({
        "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
        "agenticai/portalWebDistPath": bundle,
      }),
    );
    expect(fromContext.code).toBe(rule.code);
    expect(fromContext.handsOn(`/proposals/${PROPOSAL}`)).toBe(PORTAL_SHELL_PATH);
  });

  it("goes by the kinds of file a build can hold while no bundle is published", () => {
    const hosting = new Stack(new App(), "HostingOnly", { env: { account: PLATFORM, region: REGION } });
    new PortalWebHosting(hosting, "Web", { environment: "nonprod", webAclArn: WEB_ACL });
    const unpublished = shellRule(Template.fromStack(hosting));
    expect(unpublished.files).toEqual([...PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT].sort());
    expect(unpublished.code).toBe(portalShellRewriteCode(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT));
    for (const page of PAGES) expect(unpublished.handsOn(page)).toBe(PORTAL_SHELL_PATH);
    for (const file of [...FILES, "/favicon.ico", "/assets/logo.png", "/assets/inter-latin-Dx4kXJAl.woff2"]) {
      expect(unpublished.handsOn(file)).toBe(file);
    }
    for (const apiPath of API_PATHS) expect(unpublished.handsOn(apiPath)).toBe(apiPath);
    // The list names each kind once, each as a file extension, and holds every kind of the bundle above.
    expect(new Set(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT).size).toBe(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT.length);
    for (const extension of PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT) {
      expect(PORTAL_STATIC_FILE_EXTENSION_PATTERN.test(extension)).toBe(true);
    }
    for (const extension of rule.files) expect(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT).toContain(extension);
  });

  /** File names and last segments of paths, each with the extension the distribution knows it by, if any. */
  const NAMES: Array<[string, string | undefined]> = [
    ["index.html", "html"],
    ["index-BiwO2f1O.js", "js"],
    ["vendor.min.js", "js"],
    [".eslintrc.json", "json"],
    ["archive.tar.gz", "gz"],
    ["photo.JPG", "JPG"],
    ["site.webmanifest", "webmanifest"],
    ["v1.2", "2"],
    // No dot, a name that begins with its only dot, and a dot with nothing after it.
    ["LICENSE", undefined],
    [".env", undefined],
    [".DS_Store", undefined],
    ["trailing.", undefined],
    // What follows the last dot is not letters and digits, or is longer than an extension.
    ["notes.txt~", undefined],
    ["a.b-c", undefined],
    ["a.b_c", undefined],
    ["a.abcdefghijklmnopq", undefined],
    ["report%2Ejson", undefined],
    [PROPOSAL, undefined],
  ];

  it("reads the extension of a file name as the function reads the last segment of a path", () => {
    for (const [name, extension] of NAMES) {
      expect([name, portalFileExtension(name)]).toEqual([name, extension]);
      const suffix = name.slice(name.lastIndexOf(".") + 1);
      if (extension !== undefined) {
        // The function that knows the extension takes the name for a file, and one that does not, for a page.
        expect(runsOn(portalShellRewriteCode([extension]))(`/assets/${name}`)).toBe(`/assets/${name}`);
        expect(runsOn(portalShellRewriteCode(["zzz"]))(`/assets/${name}`)).toBe(PORTAL_SHELL_PATH);
      } else if (PORTAL_STATIC_FILE_EXTENSION_PATTERN.test(suffix)) {
        // Told the suffix, the function still takes the name for a page.
        expect(runsOn(portalShellRewriteCode([suffix]))(`/assets/${name}`)).toBe(PORTAL_SHELL_PATH);
      } else {
        // No function can be told such a suffix.
        expect(() => portalShellRewriteCode([suffix])).toThrow(/is not a file extension the distribution can know a file by/);
      }
    }
    for (const refused of ["", "j s", "../x", "js\"];FILES=[\"", "a/b"]) {
      expect(() => portalShellRewriteCode(["js", refused])).toThrow(/is not a file extension/);
    }
    // Twin: a list is written once each and in order, whatever order and however often it is given.
    expect(portalShellRewriteCode(["js", "css", "js"])).toBe(portalShellRewriteCode(["css", "js"]));
  });

  it("says at synthesis which files of a bundle it cannot tell from a page", () => {
    const odd = write(path.join(assets, "web-bundle-odd"), [
      "index.html",
      "LICENSE",
      ".well-known/security",
      "assets/notes.txt~",
      "assets/index-BiwO2f1O.js",
    ]);
    const unaddressable = [".well-known/security", "LICENSE", "assets/notes.txt~"];
    expect(portalStaticFiles(odd)).toEqual({ extensions: ["html", "js", "json"], unaddressable });
    const oddStack = portalStack("cognito", { webDistPath: odd });
    const notes = (of: Stack): string[] =>
      Annotations.fromStack(of)
        .findInfo("*", Match.stringLikeRegexp("Portal web hosting: the web bundle holds"))
        .map((entry) => String(entry.entry.data));
    expect(notes(oddStack)).toEqual([portalUnaddressableFilesNote(unaddressable)]);
    expect(portalUnaddressableFilesNote(unaddressable)).toContain("holds 3 files whose name has no file extension");
    expect(portalUnaddressableFilesNote(unaddressable)).toContain("(.well-known/security, LICENSE, assets/notes.txt~)");
    expect(portalUnaddressableFilesNote(unaddressable)).toContain("answers the address of such a file with the application shell");
    // And that is what the function does with them.
    const oddRule = shellRule(Template.fromStack(oddStack));
    for (const name of unaddressable) expect(oddRule.handsOn(`/${name}`)).toBe(PORTAL_SHELL_PATH);
    // A note, not a warning: `cdk synth --strict` still passes.
    expect(Annotations.fromStack(oddStack).findWarning("*", Match.stringLikeRegexp("Portal web hosting"))).toEqual([]);
    expect(Annotations.fromStack(oddStack).findError("*", Match.stringLikeRegexp("Portal web hosting"))).toEqual([]);
    // It names at most five files, and says how many more there are.
    expect(portalUnaddressableFilesNote(["a", "b", "c", "d", "e", "f", "g"])).toContain("holds 7 files");
    expect(portalUnaddressableFilesNote(["a", "b", "c", "d", "e", "f", "g"])).toContain("(a, b, c, d, e and 2 more)");
    expect(portalUnaddressableFilesNote(["LICENSE"])).toContain("holds 1 file whose name");
    // Twin: nothing is said of a bundle whose files all have an extension.
    expect(notes(stack)).toEqual([]);
  });

  it("decides every path by the one rule: under the API prefix, a file by its extension, or a page", () => {
    // Paths made of the pieces that matter, in an order a fixed sequence chooses: the same
    // 4,000 paths at every run.
    const pieces = ["/", "/", ".", ".", "%2E", "api", "assets", "index", "config", "js", "json", "html", "css", "svg", "JS", "a", "7", "-", "_", "~"];
    const endings = ["js", "json", "html", "css", "svg", "JS", "png", "2", "20261130T080213Z-7f9358b110df"];
    let state = 20261130;
    const next = (below: number): number => {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      return Math.floor((state / 4294967296) * below);
    };
    const kinds = rule.files;
    let files = 0;
    let pages = 0;
    let api = 0;
    for (let count = 0; count < 4000; count += 1) {
      // One path in eight begins as a path of the API does.
      let uri = next(8) === 0 ? PORTAL_API_PATH_PREFIX : "/";
      for (let length = 1 + next(8); length > 0; length -= 1) uri += pieces[next(pieces.length)];
      // And one in four ends as a file name does, in a kind the bundle holds or in another.
      if (next(4) === 0) uri += `.${endings[next(endings.length)]}`;
      const extension = portalFileExtension(uri.slice(uri.lastIndexOf("/") + 1));
      const underApi = uri.startsWith(PORTAL_API_PATH_PREFIX);
      const file = extension !== undefined && kinds.includes(extension);
      expect([uri, rule.handsOn(uri)]).toEqual([uri, underApi || file ? uri : PORTAL_SHELL_PATH]);
      if (underApi) api += 1;
      else if (file) files += 1;
      else pages += 1;
    }
    // The sequence reaches all three answers, so none of them goes unchecked.
    expect([files, pages, api]).toEqual([447, 3025, 528]);
  });

  const PAGE_PATHS = path.join(PORTAL_APPS, "web", "src", "components", "shared", "pagePaths.ts");
  (fs.existsSync(PAGE_PATHS) ? it : it.skip)("means by a file name what the web application takes for one when it writes an id into an address", () => {
    // The web application writes an id into the last segment of a page address. It encodes no
    // dot: a browser built on Chromium sends `%2E` in a path as a dot. Where the id holds a
    // dot, it ends the address in a slash instead, so that the last segment of the path is
    // empty. It relies on two things of this function: what a file name is, and that a path
    // which ends in a slash is a page.
    const source = fs.readFileSync(PAGE_PATHS, "utf8");
    const written = /^const FILE_NAME = \/(.+)\/;$/m.exec(source);
    expect(written).not.toBeNull();
    const fileName = new RegExp(written![1]);
    for (const [name, extension] of NAMES) expect([name, fileName.test(name)]).toEqual([name, extension !== undefined]);
    // The line with which it ends such an address in a slash, as the web application's own
    // test pins it. `/proposals/<id>/` and `/agents/<id>/` are among the page addresses above.
    expect(source).toContain("return segment.includes('.') ? `${segment}/` : segment;");
    // Ids that end like a file of the bundle, with every dot encoded, as a link written by hand
    // may hold them: a page, whichever kinds of file the function knows. The web application
    // writes no such address.
    const everyKind = runsOn(portalShellRewriteCode(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT));
    for (const id of ["report.json", "bundle.min.js", "index.html", "a.b.css", "v1.2"]) {
      const segment = encodeURIComponent(id).replace(/\./g, "%2E");
      expect(fileName.test(segment)).toBe(false);
      for (const handsOn of [rule.handsOn, everyKind]) expect(handsOn(`/agents/${segment}`)).toBe(PORTAL_SHELL_PATH);
    }
    // Twin: the same ids written with their dots and no slash after them are files to a function
    // that knows the kind, which is why the web application ends such an address in a slash.
    expect(everyKind("/agents/report.json")).toBe("/agents/report.json");
    expect(rule.handsOn("/agents/index.html")).toBe("/agents/index.html");
    // A proposal's id is written as it is, and is a page as it is.
    expect(fileName.test(PROPOSAL)).toBe(false);
    for (const handsOn of [rule.handsOn, everyKind]) expect(handsOn(`/proposals/${PROPOSAL}`)).toBe(PORTAL_SHELL_PATH);
  });

  it("reads a link in a bundle as what it leads to, a directory once, and a link that leads nowhere as nothing", () => {
    const linked = write(path.join(assets, "web-bundle-links"), ["index.html", "assets/index-BiwO2f1O.js", "fonts/inter-latin.woff2"]);
    // A directory reached a second time, the bundle inside itself, a file under a second name,
    // and a link to a file that is not there.
    fs.symlinkSync(path.join(linked, "fonts"), path.join(linked, "assets", "fonts"));
    fs.symlinkSync(linked, path.join(linked, "assets", "bundle"));
    fs.symlinkSync(path.join(linked, "fonts", "inter-latin.woff2"), path.join(linked, "inter-latin.ttf"));
    fs.symlinkSync(path.join(linked, "no-such-file.png"), path.join(linked, "logo.png"));
    expect(portalStaticFiles(linked)).toEqual({ extensions: ["html", "js", "json", "ttf", "woff2"], unaddressable: [] });
    // Twin: the same bundle without the links.
    expect(portalStaticFiles(write(path.join(assets, "web-bundle-plain"), ["index.html", "assets/index-BiwO2f1O.js", "fonts/inter-latin.woff2"]))).toEqual({
      extensions: ["html", "js", "json", "woff2"],
      unaddressable: [],
    });
  });

  it("keeps to what the CloudFront Functions runtime runs, and to the service's limits", () => {
    // One function, on the web application's behaviour, at the viewer request.
    const associations = distributionConfig(template).DefaultCacheBehavior.FunctionAssociations as Record<string, unknown>[];
    expect(associations).toHaveLength(1);
    const [functionId] = Object.keys(template.findResources("AWS::CloudFront::Function"));
    expect(associations[0]).toEqual({ EventType: "viewer-request", FunctionARN: { "Fn::GetAtt": [functionId, "FunctionARN"] } });
    const [fn] = resourcesOf(template, "AWS::CloudFront::Function");
    expect((fn.FunctionConfig as { Runtime: string }).Runtime).toBe("cloudfront-js-2.0");
    expect(fn.AutoPublish).toBe(true);
    // ECMAScript 5.1 and three string and array methods of it: nothing a version of the runtime lacks.
    const longest = portalShellRewriteCode(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT);
    for (const code of [rule.code, longest]) {
      expect(code).not.toMatch(/=>|\b(?:const|let|class|async|await|import|require)\b|`|\.\.\./);
      const methods = [...new Set([...code.matchAll(/\.([A-Za-z]+)\(/g)].map((match) => match[1]))].sort();
      expect(methods).toEqual(["indexOf", "lastIndexOf", "substring"]);
      // Documented: the code of a function is at most 10 KB.
      expect(Buffer.byteLength(code, "utf8")).toBeLessThan(10 * 1024);
    }
    // Documented: the comment is at most 128 characters. `nonprod` is the longer of the two names.
    expect(rule.comment).toBe(
      "Agent Factory Portal nonprod: serve the application shell for every path that is not a file of the bundle",
    );
    expect(rule.comment.length).toBeLessThanOrEqual(128);
  });

  const BUILT = path.join(PORTAL_APPS, "web", "dist");
  (fs.existsSync(path.join(BUILT, "index.html")) ? it : it.skip)(
    "serves every file of the web application's own build, and takes none of the page addresses for one",
    () => {
      const built = portalStaticFiles(BUILT);
      expect(built.unaddressable).toEqual([]);
      const handsOn = runsOn(portalShellRewriteCode(built.extensions));
      const files: string[] = [];
      const walk = (directory: string, prefix: string): void => {
        for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
          if (entry.isDirectory()) walk(path.join(directory, entry.name), `${prefix}${entry.name}/`);
          else files.push(`${prefix}${entry.name}`);
        }
      };
      walk(BUILT, "/");
      expect(files).toContain(PORTAL_SHELL_PATH);
      for (const file of files) expect(handsOn(file)).toBe(file);
      expect(handsOn(`/${PORTAL_CONFIG_FILE}`)).toBe(`/${PORTAL_CONFIG_FILE}`);
      for (const page of PAGES) expect([page, handsOn(page)]).toEqual([page, PORTAL_SHELL_PATH]);
      for (const apiPath of API_PATHS) expect(handsOn(apiPath)).toBe(apiPath);
      // Every kind the build holds is one the list for an unread bundle names.
      for (const extension of built.extensions) expect(PORTAL_STATIC_FILE_EXTENSIONS_DEFAULT).toContain(extension);
    },
  );
});
