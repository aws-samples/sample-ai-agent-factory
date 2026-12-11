/**
 * Phase 30 conformance — Agent Factory Portal: the tenant-tag guard of an
 * account that several tenants share.
 *
 * In such an account the portal takes the tenant from a Runtime's own
 * `tenant-id` tag, so the tag is an authority. The management stage can
 * attach SCP-14 to the account (see phase 1 and the SCP bypass-regression
 * suite); the portal reports, and only reports, whether the guard is there.
 * This suite pins the portal's side of that:
 *   - which accounts count as shared: the rule the portal's functions apply
 *     to the same cell configuration;
 *   - the read API's role gets three AWS Organizations reads, and only when
 *     the cells hold a shared account. They name the shared accounts by id
 *     and organizational units, roots and service control policies by type,
 *     never `*`. No other role of the portal gets any of them;
 *   - without a shared account the stack holds no Organizations action;
 *   - the statements the portal looks for are written from the TypeScript
 *     that renders the SCP, to a file beside that TypeScript (what the
 *     portal's build packages) and to the conformance suite's own vector,
 *     so the policy and what the portal looks for cannot drift apart.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";
import { App as CdkApp, Aspects, Stack } from "aws-cdk-lib";
import { Annotations, Match, Template } from "aws-cdk-lib/assertions";
import { AwsSolutionsChecks, NIST80053R5Checks } from "cdk-nag";

import {
  PORTAL_API_GUARD_STATEMENTS_FILE,
  PORTAL_API_ORGANIZATIONS_ACTIONS,
  PortalCell,
  assertPortalReadOnlyAction,
  portalSharedAccounts,
  portalStackName,
} from "@agenticai/agent-factory-portal";
import {
  TENANT_TAG_GUARD_DEFAULT_TAG_KEY,
  TENANT_TAG_GUARD_POLICY_NAME,
  TENANT_TAG_GUARD_PRINCIPAL_SIDS,
  TENANT_TAG_GUARD_RESOURCE_SIDS,
  scp14TenantTagGuard,
  tenantTagGuardStatements,
} from "@agenticai/organizations";
import { OrgStack } from "../../apps/management-account/lib/org-stack";
import { AgentFactoryPortalStack } from "../../apps/platform-account/lib/agent-factory-portal-stack";
import { addAgentFactoryPortalStage } from "../../apps/platform-account/lib/agent-factory-portal-stages";
import { appWritingUnder } from "./fixtures/scratch-app";

const PLATFORM = "222222222222";
const SHARED = "444444444444";
const OTHER_SHARED = "555555555555";
const SINGLE = "666666666666";
const REGION = "eu-west-1";
const WEB_ACL = `arn:aws:wafv2:us-east-1:${PLATFORM}:global/webacl/portal/11111111-2222-4333-8444-555555555555`;
const EXTERNAL_ID = "portal-external-id-0123456789";
const AGENT_REGISTRY = { id: "mnopQRST5678uvwx", arn: `arn:aws:agent-registry:${REGION}:${PLATFORM}:registry/mnopQRST5678uvwx` };
const TENANT_MAP = { "product-teams": ["ws1", "ws2"] };

/** The statements the portal looks for, as the conformance suite writes them from the TypeScript. */
const VECTOR = path.join(__dirname, "fixtures", "tenant-tag-guard.json");
/**
 * The same statements beside the module that renders them: what the infrastructure package
 * exports, and the file the portal API's build puts in its package and its reader looks for first
 * in a checkout (`SOURCE_FILES` of portal_api/tenant_guard.py).
 */
const EXPORTED = path.join(
  __dirname,
  "..",
  "..",
  "packages",
  "organizations",
  "src",
  "scps",
  "scp-14-tenant-tag-guard.statements.json",
);
const VECTOR_SCHEMA = "agenticai.tenant-tag-guard/1.0";
const PORTAL_API = path.join(__dirname, "..", "..", "apps", "agent-factory-portal", "api");

const assets = fs.mkdtempSync(path.join(os.tmpdir(), "portal-guard-conformance-"));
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
// The bundle of a portal that reports on shared accounts carries the guard's statements, as the
// API's build packages them.
fs.mkdirSync(path.join(apiCode, path.dirname(PORTAL_API_GUARD_STATEMENTS_FILE)));
fs.copyFileSync(EXPORTED, path.join(apiCode, PORTAL_API_GUARD_STATEMENTS_FILE));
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
    accountId: SHARED,
    region: REGION,
    externalId: EXTERNAL_ID,
    ...overrides,
  };
}

/** One account and Region, two tenants. */
const SHARED_CELLS: PortalCell[] = [cell(), cell({ tenantId: "ws2", agentId: "claims-agent" })];
/** One account and Region, one tenant with two agents. */
const SINGLE_TENANT_CELLS: PortalCell[] = [cell(), cell({ agentId: "claims-agent" })];

/** The read-only portal: sign-in, the read API and hosting. */
function portal(cells: PortalCell[], governed = false): AgentFactoryPortalStack {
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
    ...(governed ? { governedActions: {}, agentRegistry: AGENT_REGISTRY } : {}),
  });
}

type Statement = { Action: string | string[]; Resource: unknown; Effect: string; Sid?: string; Condition?: unknown };
type Policy = { Properties: { Roles: unknown; PolicyDocument: { Statement: Statement[] } } };

const policiesOf = (template: Template): Record<string, Policy> =>
  template.findResources("AWS::IAM::ManagedPolicy") as Record<string, Policy>;
const allStatements = (template: Template): Statement[] =>
  Object.values(policiesOf(template)).flatMap((policy) => policy.Properties.PolicyDocument.Statement);
const actionsOf = (statements: Statement[]): string[] => statements.flatMap((s) => [s.Action].flat());
const organizationsStatements = (template: Template): Statement[] =>
  allStatements(template).filter((s) => actionsOf([s]).some((action) => action.startsWith("organizations:")));

/** The statements of the managed policies attached to the role of that name. */
function statementsOfRole(template: Template, roleName: string): Statement[] {
  const roles = template.findResources("AWS::IAM::Role", { Properties: { RoleName: roleName } });
  expect(Object.keys(roles)).toHaveLength(1);
  const roleId = Object.keys(roles)[0];
  return Object.values(policiesOf(template))
    .filter((policy) => JSON.stringify(policy.Properties.Roles).includes(roleId))
    .flatMap((policy) => policy.Properties.PolicyDocument.Statement);
}

/** A resource of the template as one string, with the partition reference written as `aws`. */
function arnText(resource: unknown): string {
  if (typeof resource === "string") return resource;
  const join = (resource as { "Fn::Join"?: [string, unknown[]] })["Fn::Join"];
  if (!join) throw new Error(`Unexpected resource form: ${JSON.stringify(resource)}`);
  return join[1]
    .map((part) => {
      if (typeof part === "string") return part;
      expect(part).toEqual({ Ref: "AWS::Partition" });
      return "aws";
    })
    .join(join[0]);
}

/** IAM's resource matching for these patterns: `*` is any run of characters, nothing else is special. */
const covers = (patterns: string[], arn: string): boolean =>
  patterns.some((pattern) =>
    new RegExp(`^${pattern.split("*").map((part) => part.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*")}$`).test(arn),
  );

function readFunctionEnvironment(template: Template): Record<string, unknown> {
  const functions = Object.values(template.findResources("AWS::Lambda::Function"))
    .map((f) => (f as { Properties: Record<string, unknown> }).Properties)
    .filter((f) => f.Handler === "handler.handler");
  expect(functions).toHaveLength(1);
  return (functions[0].Environment as { Variables: Record<string, unknown> }).Variables;
}

describe("Phase 30 — which accounts several tenants share", () => {
  it("is every account and Region for which the cells name more than one tenant", () => {
    expect(portalSharedAccounts(SHARED_CELLS)).toEqual([{ accountId: SHARED, region: REGION, tenants: ["ws1", "ws2"] }]);
    // Three tenants, given in any order, are listed in order.
    expect(
      portalSharedAccounts([cell({ tenantId: "ws3" }), cell({ tenantId: "ws1" }), cell({ tenantId: "ws2" }), cell({ tenantId: "ws1", agentId: "b" })]),
    ).toEqual([{ accountId: SHARED, region: REGION, tenants: ["ws1", "ws2", "ws3"] }]);
    // Several shared places, by account and then Region.
    expect(
      portalSharedAccounts([
        cell({ accountId: OTHER_SHARED, region: "us-west-2" }),
        cell({ accountId: OTHER_SHARED, region: "us-west-2", tenantId: "ws2" }),
        cell({ accountId: OTHER_SHARED, region: "eu-central-1" }),
        cell({ accountId: OTHER_SHARED, region: "eu-central-1", tenantId: "ws9" }),
        ...SHARED_CELLS,
        cell({ accountId: SINGLE }),
      ]).map((shared) => `${shared.accountId}/${shared.region}/${shared.tenants.join("+")}`),
    ).toEqual([`${SHARED}/${REGION}/ws1+ws2`, `${OTHER_SHARED}/eu-central-1/ws1+ws9`, `${OTHER_SHARED}/us-west-2/ws1+ws2`]);
  });

  it("is not an account with one tenant, however many agents or Regions it has", () => {
    expect(portalSharedAccounts([])).toEqual([]);
    expect(portalSharedAccounts([cell()])).toEqual([]);
    expect(portalSharedAccounts(SINGLE_TENANT_CELLS)).toEqual([]);
    // Two tenants in one account but in different Regions: each Region has one tenant.
    expect(portalSharedAccounts([cell(), cell({ tenantId: "ws2", region: "us-west-2" })])).toEqual([]);
    // The same tenants in two accounts share neither.
    expect(portalSharedAccounts([cell(), cell({ tenantId: "ws2", accountId: OTHER_SHARED })])).toEqual([]);
  });

  it("is the place where the portal's functions cannot name the tenant from the account alone", () => {
    // The functions decide with `tenant_for` (portal_api/authorities.py): one tenant among the
    // cells of an account and Region is that tenant; several need the Runtime's own tag. The
    // same cell lists go through that function here, so the two sides cannot disagree on what
    // "shared" means.
    const cases: PortalCell[][] = [
      [cell()],
      SINGLE_TENANT_CELLS,
      SHARED_CELLS,
      [cell(), cell({ tenantId: "ws2", region: "us-west-2" })],
      [cell(), cell({ tenantId: "ws2", accountId: OTHER_SHARED })],
      [...SHARED_CELLS, cell({ accountId: SINGLE }), cell({ accountId: OTHER_SHARED, tenantId: "ws3" }), cell({ accountId: OTHER_SHARED, tenantId: "ws4" })],
    ];
    const program = [
      "import json, sys",
      "sys.path.insert(0, sys.argv[1])",
      "from portal_api import authorities",
      "answers = []",
      "for cells in json.load(sys.stdin):",
      "    places = {}",
      "    for item in cells:",
      "        places.setdefault((item['accountId'], item['region']), []).append(item['tenantId'])",
      "    answers.append(sorted([account, region] for (account, region), tenants in places.items() if authorities.tenant_for(tenants) is None))",
      "print(json.dumps(answers))",
    ].join("\n");
    const result = spawnSync("python3", ["-c", program, PORTAL_API], { input: JSON.stringify(cases), encoding: "utf8" });
    if (result.status !== 0) throw new Error(`The portal API's tenant rule could not be run:\n${result.stderr}`);
    const fromFunctions = JSON.parse(result.stdout) as string[][][];
    expect(fromFunctions).toEqual(
      cases.map((cells) => portalSharedAccounts(cells).map((shared) => [shared.accountId, shared.region])),
    );
    // Not a comparison of two empty answers.
    expect(fromFunctions.filter((places) => places.length > 0)).toHaveLength(2);
  });
});

describe("Phase 30 — the read API reads AWS Organizations only for a shared account", () => {
  const shared = portal(SHARED_CELLS);
  const sharedTemplate = Template.fromStack(shared);
  const single = portal(SINGLE_TENANT_CELLS);
  const singleTemplate = Template.fromStack(single);

  it("holds no Organizations action when every account has one tenant", () => {
    expect(organizationsStatements(singleTemplate)).toEqual([]);
    expect(JSON.stringify(singleTemplate.toJSON())).not.toContain("organizations");
    // Twin: the same stack with a second tenant in the account.
    expect(organizationsStatements(sharedTemplate)).toHaveLength(1);
  });

  it("gives the read API's role three reads, and nothing that changes an organization", () => {
    expect([...PORTAL_API_ORGANIZATIONS_ACTIONS].sort()).toEqual([
      "organizations:DescribePolicy",
      "organizations:ListParents",
      "organizations:ListPoliciesForTarget",
    ]);
    const statements = statementsOfRole(sharedTemplate, "AgenticAI-PortalApi-nonprod");
    const reads = statements.filter((s) => s.Sid === "PortalReadOrganizationPolicies");
    expect(reads).toHaveLength(1);
    expect(reads[0].Effect).toBe("Allow");
    expect(reads[0].Condition).toBeUndefined();
    expect(actionsOf(reads).sort()).toEqual([...PORTAL_API_ORGANIZATIONS_ACTIONS].sort());
    // No other statement of the role names the service.
    expect(actionsOf(statements).filter((action) => action.startsWith("organizations:")).sort()).toEqual(
      [...PORTAL_API_ORGANIZATIONS_ACTIONS].sort(),
    );
    for (const action of PORTAL_API_ORGANIZATIONS_ACTIONS) {
      expect(action).not.toMatch(/[*?]/);
      expect(action).toMatch(/^organizations:(List|Describe)[A-Za-z]+$/);
      expect(() => assertPortalReadOnlyAction(action)).not.toThrow();
    }
  });

  it("names the shared account by id and the rest by type: no `*`, no other account, no other policy type", () => {
    const [reads] = organizationsStatements(sharedTemplate);
    // Sorted: with the application's feature flags the CDK orders a statement's resources itself.
    const resources = (reads.Resource as unknown[]).map(arnText).sort();
    expect(resources).toEqual([
      `arn:aws:organizations::*:account/o-*/${SHARED}`,
      "arn:aws:organizations::*:ou/o-*/ou-*",
      "arn:aws:organizations::*:policy/o-*/service_control_policy/p-*",
      "arn:aws:organizations::*:root/o-*/r-*",
    ]);
    expect(resources).not.toContain("*");
    const management = "111111111111";
    const organization = "o-exampleorg0a";
    const arn = (rest: string): string => `arn:aws:organizations::${management}:${rest}`;
    // What the reader asks for: the account, its parents up to the root, and their SCPs.
    for (const reachable of [
      arn(`account/${organization}/${SHARED}`),
      arn(`ou/${organization}/ou-ab12-cdefghij`),
      arn(`root/${organization}/r-ab12`),
      arn(`policy/${organization}/service_control_policy/p-examplepol`),
    ]) {
      expect(covers(resources, reachable)).toBe(true);
    }
    // What it must not reach.
    for (const unreachable of [
      arn(`account/${organization}/${SINGLE}`),
      arn(`account/${organization}/${PLATFORM}`),
      arn(`policy/${organization}/tag_policy/p-examplepol`),
      arn(`policy/${organization}/backup_policy/p-examplepol`),
      arn(`policy/${organization}/resource_control_policy/p-examplepol`),
      arn(`resourcepolicy/${organization}/rp-example`),
      arn(`handshake/${organization}/invite/h-example`),
      arn(`organization/${organization}`),
      // An AWS managed policy has no organization in its ARN: the reader skips those.
      "arn:aws:organizations::aws:policy/service_control_policy/p-FullAWSAccess",
      `arn:aws:iam::${SHARED}:role/anything`,
    ]) {
      expect(covers(resources, unreachable)).toBe(false);
    }
  });

  it("lists every shared account once, and no account that has one tenant", () => {
    const template = Template.fromStack(
      portal([
        ...SHARED_CELLS,
        cell({ accountId: OTHER_SHARED, tenantId: "ws1" }),
        cell({ accountId: OTHER_SHARED, tenantId: "ws2" }),
        // The same account shared in a second Region is still one account.
        cell({ accountId: OTHER_SHARED, tenantId: "ws1", region: "us-west-2" }),
        cell({ accountId: OTHER_SHARED, tenantId: "ws2", region: "us-west-2" }),
        cell({ accountId: SINGLE, tenantId: "ws1" }),
      ]),
    );
    const [reads] = organizationsStatements(template);
    const accounts = (reads.Resource as unknown[])
      .map(arnText)
      .filter((resource) => resource.includes(":account/"))
      .sort();
    expect(accounts).toEqual([
      `arn:aws:organizations::*:account/o-*/${SHARED}`,
      `arn:aws:organizations::*:account/o-*/${OTHER_SHARED}`,
    ]);
    expect(JSON.stringify(reads.Resource)).not.toContain(SINGLE);
  });

  it("adds the statement to the role's own policy: no new policy, role or function, and no new setting", () => {
    // The scoped CloudFormation execution policy of the portal stage therefore needs no change.
    const count = (template: Template, type: string): number => Object.keys(template.findResources(type)).length;
    for (const type of ["AWS::IAM::ManagedPolicy", "AWS::IAM::Role", "AWS::IAM::Policy", "AWS::Lambda::Function"]) {
      expect(count(sharedTemplate, type)).toBe(count(singleTemplate, type));
    }
    const policies = Object.entries(policiesOf(sharedTemplate)).filter(([, policy]) =>
      policy.Properties.PolicyDocument.Statement.some((s) => s.Sid === "PortalReadOrganizationPolicies"),
    );
    expect(policies).toHaveLength(1);
    // It is the policy that already holds the Registry read.
    expect(policies[0][1].Properties.PolicyDocument.Statement.map((s) => s.Sid)).toContain("PortalReadRegistry");
    // The reader takes the shared accounts from the cells it already has.
    expect(Object.keys(readFunctionEnvironment(sharedTemplate)).sort()).toEqual(
      Object.keys(readFunctionEnvironment(singleTemplate)).sort(),
    );
  });

  it("gives the reads to no other role, with governed actions and containment in the shared account", () => {
    const stack = portal(
      SHARED_CELLS.map((item) => ({ ...item, containment: true })),
      true,
    );
    const template = Template.fromStack(stack);
    const holders = Object.values(policiesOf(template)).filter((policy) =>
      actionsOf(policy.Properties.PolicyDocument.Statement).some((action) => action.startsWith("organizations:")),
    );
    expect(holders).toHaveLength(1);
    const apiRole = Object.keys(
      template.findResources("AWS::IAM::Role", { Properties: { RoleName: "AgenticAI-PortalApi-nonprod" } }),
    );
    expect(apiRole).toHaveLength(1);
    expect(holders[0].Properties.Roles).toEqual([{ Ref: apiRole[0] }]);
    for (const roleName of [
      "AgenticAI-PortalContainment-nonprod",
      "AgenticAI-PortalContainment-Sweeper-nonprod",
      "AgenticAI-RegistryRegistrar-nonprod",
      "AgenticAI-RegistryApprover-nonprod",
    ]) {
      expect(actionsOf(statementsOfRole(template, roleName)).filter((action) => action.startsWith("organizations:"))).toEqual([]);
    }
    expect(nagErrors(stack)).toEqual([]);
  });

  it("is granted from the cell configuration the operator passes, and not without a second tenant", () => {
    const base = {
      "agenticai/portalEnvironment": "nonprod",
      "agenticai/portalAccountId": PLATFORM,
      "agenticai/portalWebAclArn": WEB_ACL,
      "agenticai/portalOriginSecretGeneration": 1,
      "agenticai/portalApiCodePath": apiCode,
      "agenticai/portalWebDistPath": webDist,
      "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
    };
    const staged = (cells: unknown[]): Template => {
      const app = new App({ context: { ...base, "agenticai/portalCells": JSON.stringify(cells) } });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
      return Template.fromStack(app.node.findChild(portalStackName("nonprod")) as Stack);
    };
    const entry = (tenantId: string, agentId: string) => ({ tenantId, agentId, accountId: SHARED, region: REGION, externalId: EXTERNAL_ID });
    const withTwoTenants = organizationsStatements(staged([entry("ws1", "a"), entry("ws2", "b")]));
    expect(withTwoTenants.map((s) => s.Sid)).toEqual(["PortalReadOrganizationPolicies"]);
    expect(organizationsStatements(staged([entry("ws1", "a"), entry("ws1", "b")]))).toEqual([]);
  });

  it("stops the portal stage on an API bundle without the guard's statements, when the cells name a shared account", () => {
    // The read function reads the statements from its own bundle. A bundle built before they
    // were packaged would deploy cleanly and report every shared account as unknown.
    expect(PORTAL_API_GUARD_STATEMENTS_FILE).toBe("guard/tenant-tag-guard.json");
    const older = fs.mkdtempSync(path.join(assets, "older-api-"));
    for (const name of ["handler.py", "authorizer_handler.py"]) {
      fs.writeFileSync(path.join(older, name), "def handler(event, context):\n    return {}\n");
    }
    const entry = (tenantId: string, agentId: string) => ({ tenantId, agentId, accountId: SHARED, region: REGION, externalId: EXTERNAL_ID });
    const staged = (cells: unknown[]) => (): void => {
      const app = new App({
        context: {
          "agenticai/portalEnvironment": "nonprod",
          "agenticai/portalAccountId": PLATFORM,
          "agenticai/portalWebAclArn": WEB_ACL,
          "agenticai/portalOriginSecretGeneration": 1,
          "agenticai/portalApiCodePath": older,
          "agenticai/portalWebDistPath": webDist,
          "agenticai/portalGroupTenantMap": JSON.stringify(TENANT_MAP),
          "agenticai/portalCells": JSON.stringify(cells),
        },
      });
      expect(addAgentFactoryPortalStage(app, "agent-factory-portal", REGION)).toBe(true);
    };
    const shared = [entry("ws1", "a"), entry("ws2", "b")];
    expect(staged(shared)).toThrow(/has no guard\/tenant-tag-guard\.json, which this stack deploys.*Build it again/);
    // Twin: with one tenant in every account nothing reads the file, and the same bundle deploys.
    expect(staged([entry("ws1", "a"), entry("ws1", "b")])).not.toThrow();
    expect(staged([])).not.toThrow();
    // Twin: the bundle as the build makes it today.
    fs.mkdirSync(path.join(older, "guard"));
    fs.copyFileSync(EXPORTED, path.join(older, PORTAL_API_GUARD_STATEMENTS_FILE));
    expect(staged(shared)).not.toThrow();
  });

  it("passes cdk-nag with and without a shared account, and says why the reads are named by type", () => {
    expect(nagErrors(shared)).toEqual([]);
    expect(nagErrors(single)).toEqual([]);
    // The suppression of the wildcard finding carries the reason for these patterns, and only
    // where the statement exists.
    const reasons = (template: Template): string[] =>
      Object.values(template.toJSON().Resources as Record<string, { Type: string; Metadata?: { cdk_nag?: { rules_to_suppress?: { id: string; reason: string }[] } } }>)
        .filter((resource) => resource.Type === "AWS::IAM::ManagedPolicy")
        .flatMap((resource) => resource.Metadata?.cdk_nag?.rules_to_suppress ?? [])
        .filter((rule) => rule.id === "AwsSolutions-IAM5")
        .map((rule) => rule.reason);
    expect(reasons(sharedTemplate).filter((reason) => reason.includes("SEC-055"))).toHaveLength(1);
    expect(reasons(sharedTemplate).find((reason) => reason.includes("SEC-055"))).toContain("AWS Organizations");
    expect(reasons(singleTemplate).length).toBeGreaterThan(0);
    expect(reasons(singleTemplate).filter((reason) => reason.includes("SEC-055"))).toEqual([]);
  });
});

describe("Phase 30 — the guard's statements, as the portal looks for them", () => {
  /** What each file holds: the statements exactly as the SCP carries them, and what they belong to. */
  const expected = {
    schema: VECTOR_SCHEMA,
    description:
      "The statements of the tenant-tag guard (SCP-14), exactly as the management stage attaches them. " +
      "Written from tenantTagGuardStatements() in packages/organizations by the phase 30 conformance suite " +
      "(run it with AGENTICAI_WRITE_VECTORS=1 to rewrite the file after a change); never edited by hand. " +
      "The same content stands in packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json, " +
      "which the build of the portal API packages, and in tests/conformance/fixtures/tenant-tag-guard.json. " +
      "The portal reports a shared account as guarded when every one of them is found in a service control " +
      "policy on the account or on one of its parents.",
    policyName: TENANT_TAG_GUARD_POLICY_NAME,
    tagKey: TENANT_TAG_GUARD_DEFAULT_TAG_KEY,
    statements: tenantTagGuardStatements(),
  };
  const rendered = `${JSON.stringify(expected, null, 2)}\n`;
  const FILES: Array<[string, string]> = [
    ["the file beside the module that renders the policy", EXPORTED],
    ["the conformance suite's vector", VECTOR],
  ];

  it.each(FILES)("%s equals what the TypeScript renders", (_what, file) => {
    if (process.env.AGENTICAI_WRITE_VECTORS === "1") fs.writeFileSync(file, rendered);
    expect(fs.existsSync(file)).toBe(true);
    // Byte for byte, so the order of the statements and of their keys is part of the file.
    expect(fs.readFileSync(file, "utf8")).toBe(rendered);
  });

  it("is one guard in two places: the exported file and the vector are the same bytes", () => {
    expect(fs.readFileSync(EXPORTED, "utf8")).toBe(fs.readFileSync(VECTOR, "utf8"));
    // The exported file is where the portal API's build and its reader look first.
    expect(path.relative(path.join(__dirname, "..", ".."), EXPORTED).split(path.sep).join("/")).toBe(
      "packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json",
    );
  });

  it("is, to the byte, the statements file that was measured live: 6,538 bytes, by its SHA-256", () => {
    // The ten statements were measured on 2026-11-30 as the identity policy of probe roles (the fourth measurement,
    // once it had found what the form before this one let through), from a file written the way this suite writes
    // it: the five keys of `expected`, JSON with two spaces and a final line end. A portal built from another form
    // reports an account that carries the measured one as not found. The SHA-256 is the one `shasum -a 256` prints
    // for either file: it is the digest of the statements file, not of the policy. The unit tests of
    // packages/organizations pin the same statements as one policy document (3,773 characters) by the digest of that
    // document. The file's digest is written in two parts, which `shasum` prints as one: the repository's leak scan
    // takes twelve digits in a row for an account id, and this digest holds such a run.
    const MEASURED_BYTES = 6538;
    const MEASURED_SHA256 = ["a1e5175589", "84838e003e2623bb566c4c87bc111745038f847e78e8157254ae36"].join("");
    const sha256 = (data: string | Buffer): string => createHash("sha256").update(data).digest("hex");
    for (const [, file] of FILES) {
      const bytes = fs.readFileSync(file);
      expect(bytes.length).toBe(MEASURED_BYTES);
      expect(sha256(bytes)).toBe(MEASURED_SHA256);
    }
    expect(Buffer.byteLength(rendered, "utf8")).toBe(MEASURED_BYTES);
    expect(sha256(rendered)).toBe(MEASURED_SHA256);
    // Twins: the same rendering of anything else is another file.
    const other = (statements: unknown): string => sha256(`${JSON.stringify({ ...expected, statements }, null, 2)}\n`);
    expect(other(tenantTagGuardStatements())).toBe(MEASURED_SHA256);
    expect(other(tenantTagGuardStatements({ protectPrincipalTenantTag: false }))).not.toBe(MEASURED_SHA256);
    expect(other([...tenantTagGuardStatements()].reverse())).not.toBe(MEASURED_SHA256);
    expect(sha256(rendered.trimEnd())).not.toBe(MEASURED_SHA256);
  });

  it("holds the ten statements of the policy the management stage attaches", () => {
    const vector = JSON.parse(fs.readFileSync(EXPORTED, "utf8")) as typeof expected;
    expect(vector.schema).toBe("agenticai.tenant-tag-guard/1.0");
    expect(vector.policyName).toBe("AgenticAI-SCP-14-TenantTagGuard");
    expect(vector.tagKey).toBe("tenant-id");
    expect(vector.statements).toHaveLength(10);
    expect((vector.statements as { Sid: string }[]).map((statement) => statement.Sid)).toEqual([
      ...TENANT_TAG_GUARD_RESOURCE_SIDS,
      ...TENANT_TAG_GUARD_PRINCIPAL_SIDS,
    ]);
    expect(vector.statements).toEqual((scp14TenantTagGuard().body as { Statement: unknown[] }).Statement);
    // The same statements reach the organization: the stack's policy carries them unchanged.
    const stack = new OrgStack(new App(), "GuardVector", {
      env: { account: "111111111111", region: "us-west-2" },
      platformGuardrailAdminRoleArn: "arn:aws:iam::111111111111:role/AgenticAI-GuardrailAdmin",
    });
    stack.organization.attachTenantTagGuard([SHARED]);
    const deployed = Object.values(Template.fromStack(stack).findResources("AWS::Organizations::Policy"))
      .map((policy) => (policy as { Properties: { Name: string; Content: { Statement: unknown[] } } }).Properties)
      .filter((policy) => policy.Name === vector.policyName);
    expect(deployed).toHaveLength(1);
    expect(deployed[0].Content.Statement).toEqual(vector.statements);
  });

  it("holds what the portal API's reader accepts as a guard: a schema it knows, Deny statements, and no other structured part", () => {
    // The reader (portal_api/tenant_guard.py, parse_guard) refuses a file it does not wholly
    // understand, and then reports every shared account as unknown. So the file holds the
    // statements and scalars, and nothing else that is structured.
    const vector = JSON.parse(fs.readFileSync(EXPORTED, "utf8")) as Record<string, unknown>;
    expect(Object.keys(vector)).toEqual(["schema", "description", "policyName", "tagKey", "statements"]);
    expect(String(vector.schema).startsWith("agenticai.tenant-tag-guard/1.")).toBe(true);
    for (const [key, value] of Object.entries(vector)) {
      if (key !== "statements") expect(typeof value).toBe("string");
    }
    const statements = vector.statements as Record<string, unknown>[];
    expect(statements.length).toBeLessThanOrEqual(50);
    expect(fs.statSync(EXPORTED).size).toBeLessThan(64 * 1024);
    const elements = ["Sid", "Effect", "Action", "Resource", "Condition"];
    for (const statement of statements) {
      expect(statement.Effect).toBe("Deny");
      expect(Object.keys(statement)).toEqual(elements);
    }
    expect(new Set(statements.map((statement) => statement.Sid)).size).toBe(statements.length);
    expect(new Set(statements.map((statement) => JSON.stringify({ ...statement, Sid: undefined }))).size).toBe(statements.length);
  });

  const reader = path.join(PORTAL_API, "portal_api", "tenant_guard.py");
  (fs.existsSync(reader) ? it : it.skip)("is read by the portal API's own reader, statement for statement", () => {
    // The reader is standard library only, so it runs here as the portal's build runs it.
    const program = [
      "import json, sys",
      "sys.path.insert(0, sys.argv[1])",
      "from portal_api import tenant_guard",
      "guard = tenant_guard.load_file(sys.argv[2])",
      "print(json.dumps({'sids': list(guard.sids), 'statements': list(guard.statements), 'tagKey': guard.tag_key, 'policyName': guard.policy_name}))",
    ].join("\n");
    for (const file of [EXPORTED, VECTOR]) {
      const result = spawnSync("python3", ["-c", program, PORTAL_API, file], { encoding: "utf8" });
      if (result.status !== 0) throw new Error(`The portal API's reader refused ${file}:\n${result.stderr}`);
      const read = JSON.parse(result.stdout) as { sids: string[]; statements: unknown[]; tagKey: string; policyName: string };
      expect(read.sids).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS, ...TENANT_TAG_GUARD_PRINCIPAL_SIDS]);
      expect(read.statements).toEqual(JSON.parse(JSON.stringify(tenantTagGuardStatements())));
      expect(read.tagKey).toBe("tenant-id");
      expect(read.policyName).toBe(TENANT_TAG_GUARD_POLICY_NAME);
    }
  });

  const build = path.join(PORTAL_API, "build.sh");
  (fs.existsSync(reader) && fs.existsSync(build) ? it : it.skip)(
    "is the file the portal API's build packages, and the one its reader takes first in a checkout",
    () => {
      const exported = "packages/organizations/src/scps/scp-14-tenant-tag-guard.statements.json";
      const vector = "tests/conformance/fixtures/tenant-tag-guard.json";
      // The build: the exported file before the vector, copied into the package under one name.
      const script = fs.readFileSync(build, "utf8");
      const first = script.indexOf(`../../../${exported}`);
      const second = script.indexOf(`../../../${vector}`);
      expect(first).toBeGreaterThan(-1);
      expect(second).toBeGreaterThan(first);
      expect(script).toContain('cp "$GUARD_STATEMENTS_FILE" dist/guard/tenant-tag-guard.json');
      // The reader: the same two files in the same order, and in this tree the exported one.
      const program = [
        "import json, sys",
        "sys.path.insert(0, sys.argv[1])",
        "from portal_api import tenant_guard",
        "print(json.dumps({'sources': ['/'.join(parts) for parts in tenant_guard.SOURCE_FILES], 'found': str(tenant_guard.guard_file()), 'packaged': '/'.join(tenant_guard.PACKAGED_FILE)}))",
      ].join("\n");
      const result = spawnSync("python3", ["-c", program, PORTAL_API], { encoding: "utf8" });
      if (result.status !== 0) throw new Error(`The portal API's reader could not be asked where it reads the guard:\n${result.stderr}`);
      const answer = JSON.parse(result.stdout) as { sources: string[]; found: string; packaged: string };
      expect(answer.sources).toEqual([exported, vector]);
      expect(fs.realpathSync(answer.found)).toBe(fs.realpathSync(EXPORTED));
      // In its bundle the reader looks where the portal stage asks for the file.
      expect(answer.packaged).toBe(PORTAL_API_GUARD_STATEMENTS_FILE);
    },
  );

  it("differs from the file as soon as one statement changes", () => {
    // The comparison above is exact: the principal tag statements switched off, or another tag
    // key, is not what the portal looks for.
    const file = fs.readFileSync(EXPORTED, "utf8");
    const withStatements = (statements: unknown): string => `${JSON.stringify({ ...expected, statements }, null, 2)}\n`;
    expect(withStatements(tenantTagGuardStatements())).toBe(file);
    expect(withStatements(tenantTagGuardStatements({ protectPrincipalTenantTag: false }))).not.toBe(file);
    expect(withStatements(tenantTagGuardStatements({ tagKey: "tenant" }))).not.toBe(file);
    expect(withStatements([...tenantTagGuardStatements()].reverse())).not.toBe(file);
    // The statements as they stood before the Gateway and the create were held are not it either.
    const before = JSON.parse(JSON.stringify(tenantTagGuardStatements())) as { Sid: string; Resource: unknown }[];
    expect(withStatements(before.filter((statement) => statement.Sid !== "ATenantPrincipalCreatesOnlyForItsOwnTenant"))).not.toBe(file);
    expect(
      withStatements(
        before.map((statement) =>
          Array.isArray(statement.Resource) ? { ...statement, Resource: statement.Resource.filter((r) => !String(r).includes(":gateway/")) } : statement,
        ),
      ),
    ).not.toBe(file);
    // Nor the three forms that were measured before this one. A portal built from one of them reports an account that
    // carries this one as not found, and the reverse.
    type Loose = { Sid: string; Action: unknown; Resource: unknown; Condition: Record<string, Record<string, unknown>> };
    const sha256 = (data: string): string => createHash("sha256").update(data).digest("hex");
    // The ten statements of the third measurement: these, with the claim statement on the tag request alone. The
    // fourth measurement found that this form lets a principal of another tenant remove a tenant tag that was just
    // assigned, for as long as IAM does not yet see it. Its file was 6,477 bytes; the digest is that file's, again in
    // two parts.
    const ofTheThirdMeasurement = (JSON.parse(JSON.stringify(tenantTagGuardStatements())) as Loose[]).map((statement) =>
      statement.Sid === "NoTenantPrincipalClaimsWhatNamesNoTenant" ? { ...statement, Action: "bedrock-agentcore:TagResource" } : statement,
    );
    expect(ofTheThirdMeasurement).toHaveLength(10);
    expect(JSON.stringify({ Version: "2012-10-17", Statement: ofTheThirdMeasurement }).length).toBe(3737);
    expect(Buffer.byteLength(withStatements(ofTheThirdMeasurement), "utf8")).toBe(6477);
    expect(sha256(withStatements(ofTheThirdMeasurement))).toBe(["5cba90bce580df58bceb4d22e98144c768dc7d117ab930ee7686", "00257499be85"].join(""));
    expect(withStatements(ofTheThirdMeasurement)).not.toBe(file);
    // What differs between the two files is the one action, on three lines more.
    expect(Buffer.byteLength(file, "utf8") - Buffer.byteLength(withStatements(ofTheThirdMeasurement), "utf8")).toBe(61);
    const earlier = (resources: string[]): Loose[] =>
      (JSON.parse(JSON.stringify(ofTheThirdMeasurement)) as Loose[])
        .filter((statement) => statement.Sid !== "TheTenantTagIsSetInOneSpellingOnly")
        .map((statement) => {
          if (!["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"].includes(statement.Sid)) return statement;
          delete statement.Condition.StringNotEquals["aws:RequestTag/tenant-id"];
          if (Object.keys(statement.Condition.StringNotEquals).length === 0) delete statement.Condition.StringNotEquals;
          return { ...statement, Resource: resources };
        });
    // The statements of commit dc8da49, which the deployed portal of that build looks for: nine, the first and the
    // third on ids of two characters or more (`runtime/??*`) and without the condition on the request's tag. They
    // refused a Runtime endpoint that carries the tag for a principal without a tenant tag, and let a request with
    // the tag in two spellings name another tenant.
    const ofDc8da49 = earlier(["arn:aws:bedrock-agentcore:*:*:runtime/??*", "arn:aws:bedrock-agentcore:*:*:gateway/??*"]);
    expect(ofDc8da49).toHaveLength(9);
    expect(JSON.stringify({ Version: "2012-10-17", Statement: ofDc8da49 }).length).toBe(3163);
    expect(withStatements(ofDc8da49)).not.toBe(file);
    // The statements of commit 4b082b8: the same nine with the first and the third on the whole family (`runtime/*`),
    // where they refused the tagged create of a principal without a tenant tag.
    const of4b082b8 = earlier(["arn:aws:bedrock-agentcore:*:*:runtime/*", "arn:aws:bedrock-agentcore:*:*:gateway/*"]);
    expect(JSON.stringify({ Version: "2012-10-17", Statement: of4b082b8 }).length).toBe(3155);
    expect(of4b082b8).not.toEqual(ofDc8da49);
    expect(withStatements(of4b082b8)).not.toBe(file);
    // And the statements as they are with one pattern of the fifth in another case.
    const respelled = JSON.parse(JSON.stringify(tenantTagGuardStatements())) as Loose[];
    (respelled[4].Condition["ForAnyValue:StringLike"]["aws:TagKeys"] as string[])[7] = "tenant-ID";
    expect(withStatements(respelled)).not.toBe(file);
  });

  // The portal API holds no copy of its own. If one appears beside its tests again, it is this file.
  const apiCopy = path.join(PORTAL_API, "tests", "fixtures", "tenant-tag-guard.json");
  (fs.existsSync(apiCopy) ? it : it.skip)("is the file the portal API's tests hold, when they hold a copy", () => {
    expect(fs.readFileSync(apiCopy, "utf8")).toBe(fs.readFileSync(EXPORTED, "utf8"));
  });
});
