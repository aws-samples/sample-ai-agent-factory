/**
 * Phase 28 conformance — Agent Factory Portal governed registration and
 * approval (opt-in).
 *
 * Pins separation of duties in IAM, not only in the authorization core:
 *   - the registrar function can create, change, submit and delete records
 *     and cannot decide an approval;
 *   - the approver function can decide an approval and cannot create or
 *     change a record;
 *   - the audit trail is append-only for both (PutItem and Query, nothing
 *     that rewrites or deletes), and the read API can only query it;
 *   - the read API role gains no mutating action;
 *   - every write route requires the portal's caller authorizer (origin
 *     secret, token, caller key) and goes to the function whose role holds
 *     that authority;
 *   - without the opt-in, none of this exists.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App as CdkApp, Aspects, Stack } from "aws-cdk-lib";
import { Annotations, Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";

import {
  PORTAL_APPROVER_AUDIT_KEYS,
  PORTAL_APPROVER_REGISTRY_ACTIONS,
  PORTAL_REGISTRAR_AUDIT_KEYS,
  PORTAL_REGISTRAR_REGISTRY_ACTIONS,
} from "@agenticai/agent-factory-portal";
import { AgentFactoryPortalStack } from "../../apps/platform-account/lib/agent-factory-portal-stack";
import { addAgentFactoryPortalStage } from "../../apps/platform-account/lib/agent-factory-portal-stages";
import { appWritingUnder } from "./fixtures/scratch-app";
import { dependencyCycle } from "./fixtures/template-graph";

const PLATFORM = "222222222222";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const REGISTRY_ID = "abcdEFGH1234ijkl";
const REGISTRY_ARN = `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/${REGISTRY_ID}`;
const AGENT_REGISTRY_ID = "mnopQRST5678uvwx";
const AGENT_REGISTRY_ARN = `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/${AGENT_REGISTRY_ID}`;

const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-actions-conformance-"));
// Every App of this suite writes its cloud assembly under `assets`, which is removed when the
// suite ends (see fixtures/scratch-app.ts for why).
const App = appWritingUnder(assets);
type App = CdkApp;
const apiCode = path.join(assets, "api");
const webDist = path.join(assets, "web");
fs.mkdirSync(apiCode);
fs.mkdirSync(webDist);
for (const name of ["handler.py", "authorizer_handler.py", "registrar_handler.py", "approver_handler.py"]) {
  fs.writeFileSync(path.join(apiCode, name), "def handler(event, context):\n    return {}\n");
}
fs.writeFileSync(path.join(webDist, "index.html"), "<!doctype html><title>portal</title>\n");

afterAll(() => {
  fs.rmSync(assets, { recursive: true, force: true });
});

function portal(governed: boolean): AgentFactoryPortalStack {
  const app = new App();
  Aspects.of(app).add(new AwsSolutionsChecks({ verbose: true }));
  Aspects.of(app).add(new NIST80053R5Checks({ verbose: true }));
  return new AgentFactoryPortalStack(app, "Portal", {
    env: { account: PLATFORM, region: REGION },
    environment: "nonprod",
    identityProvider: "cognito",
    webAclArn: WEB_ACL,
    cells: [],
    apiCodePath: apiCode,
    webDistPath: webDist,
    registry: { id: REGISTRY_ID, arn: REGISTRY_ARN },
    governedActions: governed ? { groupTenantMap: { "product-teams": ["ws1"] } } : undefined,
    // Without governed actions the map is still needed: reads are scoped by tenant by default.
    groupTenantMap: governed ? undefined : { "product-teams": ["ws1"] },
    agentRegistry: governed ? { id: AGENT_REGISTRY_ID, arn: AGENT_REGISTRY_ARN } : undefined,
    // A deployment always says which generation of the origin secret it means; this is a first one.
    originSecretGeneration: 1,
  });
}

type Statement = { Action: string | string[]; Resource: unknown; Sid?: string };
type Policy = { Properties: { Roles: unknown; PolicyDocument: { Statement: Statement[] } } };

function actionsOfRole(template: Template, roleName: string): string[] {
  const roles = template.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } });
  expect(Object.keys(roles)).toHaveLength(1);
  const roleId = Object.keys(roles)[0];
  return Object.values(template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>)
    .filter((p) => JSON.stringify(p.Properties.Roles).includes(roleId))
    .flatMap((p) => p.Properties.PolicyDocument.Statement)
    .flatMap((s) => (Array.isArray(s.Action) ? s.Action : [s.Action]));
}

const OWN_TELEMETRY = ["logs:CreateLogStream", "logs:PutLogEvents", "xray:PutTraceSegments", "xray:PutTelemetryRecords"];

describe("Phase 28 — separation of duties in IAM", () => {
  const stack = portal(true);
  const template = Template.fromStack(stack);
  const registrar = actionsOfRole(template, "AgenticAI-RegistryRegistrar-nonprod");
  const approver = actionsOfRole(template, "AgenticAI-RegistryApprover-nonprod");
  const reader = actionsOfRole(template, "AgenticAI-PortalApi-nonprod");

  it("registrar can create, change, submit and delete records, and cannot decide an approval", () => {
    expect([...registrar].sort()).toEqual(
      [...PORTAL_REGISTRAR_REGISTRY_ACTIONS, "dynamodb:PutItem", ...OWN_TELEMETRY].sort(),
    );
    expect(registrar).not.toContain("agent-registry:UpdateRegistryRecordStatus");
  });

  it("approver can decide an approval, and cannot create, change or delete a record", () => {
    expect([...approver].sort()).toEqual(
      [...PORTAL_APPROVER_REGISTRY_ACTIONS, "dynamodb:PutItem", "dynamodb:Query", ...OWN_TELEMETRY].sort(),
    );
    for (const forbidden of [
      "agent-registry:CreateRegistryRecord",
      "agent-registry:UpdateRegistryRecord",
      "agent-registry:DeleteRegistryRecord",
      "agent-registry:SubmitRegistryRecordForApproval",
    ]) {
      expect(approver).not.toContain(forbidden);
    }
  });

  it("no function can rewrite or delete the audit trail", () => {
    for (const actions of [registrar, approver, reader]) {
      for (const action of actions.filter((a) => a.startsWith("dynamodb:"))) {
        expect(["dynamodb:PutItem", "dynamodb:Query"]).toContain(action);
      }
    }
    expect(reader.filter((a) => a.startsWith("dynamodb:"))).toEqual(["dynamodb:Query"]);
  });

  it("each function can write only its own kind of entry in the audit trail", () => {
    type Conditioned = { Sid?: string; Condition?: Record<string, Record<string, string[]>> };
    const keysOf = (roleName: string): string[] => {
      const roles = template.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } });
      const roleId = Object.keys(roles)[0];
      const audit = Object.values(template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>)
        .filter((p) => JSON.stringify(p.Properties.Roles).includes(roleId))
        .flatMap((p) => p.Properties.PolicyDocument.Statement as Conditioned[])
        .filter((s) => s.Sid === "AuditTrail");
      expect(audit).toHaveLength(1);
      expect(Object.keys(audit[0].Condition!)).toEqual(["ForAllValues:StringLike"]);
      return audit[0].Condition!["ForAllValues:StringLike"]["dynamodb:LeadingKeys"];
    };
    // The registrar writes the history of a registration. It cannot attest a review, which is
    // the approver's decision, and neither can write into a containment history.
    expect(keysOf("AgenticAI-RegistryRegistrar-nonprod")).toEqual([...PORTAL_REGISTRAR_AUDIT_KEYS]);
    expect(keysOf("AgenticAI-RegistryApprover-nonprod")).toEqual([...PORTAL_APPROVER_AUDIT_KEYS]);
    expect(PORTAL_REGISTRAR_AUDIT_KEYS).toEqual(["RECORD#*"]);
    expect(PORTAL_APPROVER_AUDIT_KEYS).toEqual(["RECORD#*", "REVIEWS"]);
  });

  it("the read API role still holds no mutating Registry action", () => {
    for (const action of reader.filter((a) => a.startsWith("agent-registry:"))) {
      expect(action).toMatch(/:(Get|List)/);
    }
  });

  it("Registry permissions are scoped to the one Registry and its records", () => {
    const statements = Object.values(template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>)
      .flatMap((p) => p.Properties.PolicyDocument.Statement)
      .filter((s) => s.Sid === "RegistryRecords");
    expect(statements).toHaveLength(2);
    // The action functions write agent records to the agent Registry only,
    // never to the Platform Registry that holds the tool records.
    for (const statement of statements) {
      expect(statement.Resource).toEqual([AGENT_REGISTRY_ARN, `${AGENT_REGISTRY_ARN}/record/*`]);
    }
  });

  it("the read API reads both Registries and the action functions never touch the Platform Registry", () => {
    const read = Object.values(template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>)
      .flatMap((p) => p.Properties.PolicyDocument.Statement)
      .find((s) => s.Sid === "PortalReadRegistry")!;
    expect(read.Resource).toEqual([
      REGISTRY_ARN,
      `${REGISTRY_ARN}/record/*`,
      AGENT_REGISTRY_ARN,
      `${AGENT_REGISTRY_ARN}/record/*`,
    ]);
  });

  it("refuses governed actions without the agent Registry", () => {
    expect(
      () =>
        new AgentFactoryPortalStack(new App(), "NoAgentRegistry", {
          env: { account: PLATFORM, region: REGION },
          environment: "nonprod",
          identityProvider: "cognito",
          webAclArn: WEB_ACL,
          cells: [],
          apiCodePath: apiCode,
          webDistPath: webDist,
          governedActions: { groupTenantMap: {} },
          originSecretGeneration: 1,
        }),
    ).toThrow(/governed actions need the agent Registry/);
  });

  it("keeps the audit trail recoverable", () => {
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
      KeySchema: [
        { AttributeName: "pk", KeyType: "HASH" },
        { AttributeName: "sk", KeyType: "RANGE" },
      ],
    });
  });

  it("passes cdk-nag", () => {
    const errors = Annotations.fromStack(stack)
      .findError("*", Match.stringLikeRegexp("(AwsSolutions|NIST\\.800\\.53\\.R5)-.*"))
      .map((entry) => `${entry.id}: ${String(entry.entry.data).split("\n")[0]}`);
    expect(errors).toEqual([]);
  });
});

describe("Phase 28 — write routes", () => {
  const template = Template.fromStack(portal(true));
  const json = template.toJSON() as { Resources: Record<string, { Type: string; Properties: Record<string, unknown> }> };

  // The authorizer of the read API's data routes: origin secret, token and caller key.
  const [callerAuthorizerId] = Object.entries(json.Resources)
    .filter(([, r]) => r.Type === "AWS::ApiGatewayV2::Authorizer" && r.Properties.Name === "PortalCaller")
    .map(([id]) => id);

  it("adds no authorizer of its own: the write routes use the one of the data routes", () => {
    expect(callerAuthorizerId).toBeDefined();
    const authorizers = Object.values(json.Resources).filter((r) => r.Type === "AWS::ApiGatewayV2::Authorizer");
    // The three of the read API, with or without governed actions.
    expect(authorizers.map((a) => a.Properties.Name).sort()).toEqual(["PortalCaller", "PortalOrigin", "PortalSession"]);
    expect(json.Resources[callerAuthorizerId].Properties.IdentitySource).toEqual([
      "$request.header.x-origin-verify",
      "$request.header.Authorization",
      "$request.header.x-portal-caller",
    ]);
    const routesOf = (authorizerName: string): unknown[] => {
      const id = Object.entries(json.Resources).find(
        ([, r]) => r.Type === "AWS::ApiGatewayV2::Authorizer" && r.Properties.Name === authorizerName,
      )![0];
      return Object.values(json.Resources)
        .filter((r) => r.Type === "AWS::ApiGatewayV2::Route" && JSON.stringify(r.Properties.AuthorizerId) === JSON.stringify({ Ref: id }))
        .map((r) => r.Properties.RouteKey);
    };
    // Only the liveness route may do without a token.
    expect(routesOf("PortalOrigin")).toEqual(["GET /api/v1/health"]);
    // Only the profile read may do without a caller key: it is where a person is given it.
    expect(routesOf("PortalSession")).toEqual(["GET /api/v1/users/me"]);
    // Every other route, read or write, names the caller authorizer: none is open and none
    // is left on an authorizer that verifies less.
    const routes = Object.values(json.Resources).filter((r) => r.Type === "AWS::ApiGatewayV2::Route");
    expect(routes.length).toBeGreaterThan(3);
    for (const route of routes) {
      expect(route.Properties.AuthorizationType).toBe("CUSTOM");
      if (!["GET /api/v1/health", "GET /api/v1/users/me"].includes(String(route.Properties.RouteKey))) {
        expect(route.Properties.AuthorizerId).toEqual({ Ref: callerAuthorizerId });
      }
    }
    // No route that changes anything is among the exceptions.
    const writes = routes.filter((r) => !String(r.Properties.RouteKey).startsWith("GET "));
    expect(writes.length).toBeGreaterThan(0);
    for (const route of writes) expect(route.Properties.AuthorizerId).toEqual({ Ref: callerAuthorizerId });
    // The authorizer function serves no route: no integration names it.
    const [authorizerFunctionId] = Object.entries(json.Resources)
      .filter(([, r]) => r.Type === "AWS::Lambda::Function" && r.Properties.Handler === "authorizer_handler.handler")
      .map(([id]) => id);
    expect(authorizerFunctionId).toBeDefined();
    const integrations = Object.values(json.Resources).filter((r) => r.Type === "AWS::ApiGatewayV2::Integration");
    expect(integrations.length).toBeGreaterThan(0);
    for (const integration of integrations) {
      expect(JSON.stringify(integration.Properties.IntegrationUri)).not.toContain(authorizerFunctionId);
    }
  });

  it("has no circle of dependencies with the write routes, their functions and the audit table", () => {
    // CloudFormation refuses one at deployment and synthesis does not look.
    expect(dependencyCycle(json)).toBeUndefined();
  });

  function functionOfRoute(routeKey: string): string {
    const route = Object.values(json.Resources).find(
      (r) => r.Type === "AWS::ApiGatewayV2::Route" && r.Properties.RouteKey === routeKey,
    );
    expect(route).toBeDefined();
    expect(route!.Properties.AuthorizationType).toBe("CUSTOM");
    expect(route!.Properties.AuthorizerId).toEqual({ Ref: callerAuthorizerId });
    const integrationId = JSON.stringify(route!.Properties.Target).match(/"Ref":"([^"]+)"/)![1];
    const functionId = JSON.stringify(json.Resources[integrationId].Properties.IntegrationUri).match(
      /"Fn::GetAtt":\["([^"]+)"/,
    )![1];
    return String(json.Resources[functionId].Properties.Handler);
  }

  it.each([
    ["POST /api/v1/registrations", "registrar_handler.handler"],
    ["PUT /api/v1/registrations/{record_id}", "registrar_handler.handler"],
    ["DELETE /api/v1/registrations/{record_id}", "registrar_handler.handler"],
    ["POST /api/v1/registrations/{record_id}/submit", "registrar_handler.handler"],
    ["POST /api/v1/registrations/{record_id}/approve", "approver_handler.handler"],
    ["POST /api/v1/registrations/{record_id}/reject", "approver_handler.handler"],
    // Life after approval: retiring a registration and attesting its review are decisions.
    ["POST /api/v1/registrations/{record_id}/retire", "approver_handler.handler"],
    ["POST /api/v1/registrations/{record_id}/review", "approver_handler.handler"],
  ])("%s is authorized and served by %s", (routeKey, handler) => {
    expect(functionOfRoute(routeKey)).toBe(handler);
  });

  it("gives every function a caller reaches what it needs to verify the caller's token, and the action functions the cells", () => {
    const functions = Object.values(json.Resources)
      .filter((r) => r.Type === "AWS::Lambda::Function")
      .map((r) => r.Properties as { Handler: string; Environment?: { Variables: Record<string, unknown> } });
    // The read function too: no function takes a person's role from the invocation event.
    for (const handler of ["registrar_handler.handler", "approver_handler.handler", "handler.handler"]) {
      const variables = functions.find((f) => f.Handler === handler)!.Environment!.Variables;
      // The same issuer and audience the API's authorizer function checks: the function verifies the
      // bearer token itself, so claims handed to it directly carry no weight.
      expect(JSON.stringify(variables.PORTAL_JWT_ISSUER)).toContain("cognito-idp.");
      expect(JSON.stringify(variables.PORTAL_JWT_AUDIENCE)).toMatch(/Ref|Fn::/);
      // With the built-in user pool the key set address follows from the issuer.
      expect(variables.PORTAL_JWKS_URL).toBeUndefined();
      // Configuration only: a registration's Runtime must run in a cell of its own tenant.
      expect(variables.PORTAL_CELLS).toBeDefined();
    }
  });

  it("no decision route reaches the registrar function, and every write route is one of the known ones", () => {
    const writes = Object.values(json.Resources)
      .filter((r) => r.Type === "AWS::ApiGatewayV2::Route")
      .map((r) => String(r.Properties.RouteKey))
      .filter((key) => !key.startsWith("GET "));
    expect(writes.sort()).toEqual(
      [
        "DELETE /api/v1/registrations/{record_id}",
        "POST /api/v1/registrations",
        "POST /api/v1/registrations/{record_id}/approve",
        "POST /api/v1/registrations/{record_id}/reject",
        "POST /api/v1/registrations/{record_id}/retire",
        "POST /api/v1/registrations/{record_id}/review",
        "POST /api/v1/registrations/{record_id}/submit",
        "PUT /api/v1/registrations/{record_id}",
      ].sort(),
    );
    for (const decision of ["approve", "reject", "retire", "review"]) {
      expect(functionOfRoute(`POST /api/v1/registrations/{record_id}/${decision}`)).not.toBe("registrar_handler.handler");
    }
  });

  it("the read function serves GET only", () => {
    const readRoutes = Object.values(json.Resources)
      .filter((r) => r.Type === "AWS::ApiGatewayV2::Route")
      .map((r) => String(r.Properties.RouteKey))
      .filter((key) => functionOfRouteOrUndefined(key) === "handler.handler");
    // The profile read has a route of its own (its authorizer asks for no caller key) and is
    // served by the read function like every other read.
    expect(readRoutes.sort()).toEqual(["GET /api/v1/health", "GET /api/v1/users/me", "GET /api/v1/{proxy+}"]);
  });

  function functionOfRouteOrUndefined(routeKey: string): string | undefined {
    const route = Object.values(json.Resources).find(
      (r) => r.Type === "AWS::ApiGatewayV2::Route" && r.Properties.RouteKey === routeKey,
    )!;
    const integrationId = JSON.stringify(route.Properties.Target).match(/"Ref":"([^"]+)"/)![1];
    const functionId = JSON.stringify(json.Resources[integrationId].Properties.IntegrationUri).match(
      /"Fn::GetAtt":\["([^"]+)"/,
    )![1];
    return String(json.Resources[functionId].Properties.Handler);
  }

  it("tells the web application whether the actions are on", () => {
    expect(portal(true).webConfig.features).toEqual({ readOnly: false, governedActions: true });
    expect(portal(false).webConfig.features).toEqual({ readOnly: true, governedActions: false });
  });
});

describe("Phase 28 — opt-in", () => {
  it("creates no write route, role or table without the opt-in", () => {
    const template = Template.fromStack(portal(false));
    template.resourceCountIs("AWS::DynamoDB::Table", 0);
    expect(
      Object.keys(
        template.findResources("AWS::IAM::Role", {
          Properties: { RoleName: Match.stringLikeRegexp("AgenticAI-Registry(Registrar|Approver)-.*") },
        }),
      ),
    ).toHaveLength(0);
    const routes = Object.values(template.findResources("AWS::ApiGatewayV2::Route")).map(
      (r) => (r as { Properties: { RouteKey: string } }).Properties.RouteKey,
    );
    expect(routes.every((key) => key.startsWith("GET "))).toBe(true);
    // With or without the opt-in the API has no CORS configuration: it is called on the web
    // application's own origin, through the distribution, whose API behaviour allows every method.
    for (const each of [template, Template.fromStack(portal(true))]) {
      const [api] = Object.values(each.findResources("AWS::ApiGatewayV2::Api")) as { Properties: Record<string, unknown> }[];
      expect(api.Properties.CorsConfiguration).toBeUndefined();
    }
  });

  it("validates the tenant map and the Registry override from context", () => {
    const base = {
      "agenticai/portalEnvironment": "nonprod",
      "agenticai/portalAccountId": PLATFORM,
      "agenticai/portalWebAclArn": WEB_ACL,
      "agenticai/portalOriginSecretGeneration": 1,
      "agenticai/portalApiCodePath": apiCode,
      "agenticai/portalWebDistPath": webDist,
      "agenticai/portalGovernedActions": "true",
    };
    expect(() =>
      addAgentFactoryPortalStage(
        new App({ context: { ...base, "agenticai/portalGroupTenantMap": '{"product-teams":"ws1"}' } }),
        "agent-factory-portal",
        REGION,
      ),
    ).toThrow(/must map to a list of tenant ids/);
    expect(() =>
      addAgentFactoryPortalStage(
        new App({
          context: {
            ...base,
            "agenticai/portalRegistryId": REGISTRY_ID,
            "agenticai/portalRegistryArn": `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/otherRegistry0001`,
          },
        }),
        "agent-factory-portal",
        REGION,
      ),
    ).toThrow(/must be the ARN of the Registry named by/);
    const app = new App({
      context: {
        ...base,
        "agenticai/portalGroupTenantMap": '{"product-teams":["ws1"]}',
        "agenticai/portalRegistryId": REGISTRY_ID,
        "agenticai/portalRegistryArn": REGISTRY_ARN,
        "agenticai/portalAgentRegistryId": AGENT_REGISTRY_ID,
        "agenticai/portalAgentRegistryArn": AGENT_REGISTRY_ARN,
      },
    });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
    const stack = app.node.findChild("AgenticAI-AgentFactoryPortal-nonprod") as Stack;
    Template.fromStack(stack).resourceCountIs("AWS::DynamoDB::Table", 1);
  });
});

describe("Phase 28 — agent Registry stage (operator-deployed)", () => {
  it("creates a Registry with no auto-approval rule and publishes its id and ARN", () => {
    const app = new App({
      context: { "agenticai/portalEnvironment": "nonprod", "agenticai/portalAccountId": PLATFORM },
    });
    expect(addAgentFactoryPortalStage(app, "agent-factory-portal-agent-registry", REGION)).toBe(true);
    const template = Template.fromStack(
      app.node.findChild("AgenticAI-AgentFactoryPortal-AgentRegistry-nonprod") as Stack,
    );
    const registries = template.findResources("AWS::AgentRegistry::Registry");
    expect(Object.keys(registries)).toHaveLength(1);
    const properties = (Object.values(registries)[0] as { Properties: Record<string, unknown> }).Properties;
    expect(properties.Name).toBe("agenticai-agents-nonprod-v1");
    expect(properties.ApprovalConfiguration).toBeUndefined();
    template.hasResourceProperties("AWS::SSM::Parameter", { Name: "/agenticai/registry/agents/v1/nonprod/id" });
    template.hasResourceProperties("AWS::SSM::Parameter", { Name: "/agenticai/registry/agents/v1/nonprod/arn" });
  });
});
