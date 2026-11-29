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
 *   - the statements the portal looks for are one file, written from the
 *     TypeScript that renders the SCP, so the two cannot drift apart.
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
  PORTAL_API_ORGANIZATIONS_ACTIONS,
  PortalCell,
  assertPortalReadOnlyAction,
  portalSharedAccounts,
  portalStackName,
} from "@agenticai/agent-factory-portal";
import {
  TENANT_TAG_GUARD_DEFAULT_TAG_KEY,
  TENANT_TAG_GUARD_POLICY_NAME,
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
  /** What the file holds: the statements exactly as the SCP carries them, and what they belong to. */
  const expected = {
    schema: VECTOR_SCHEMA,
    description:
      "The statements of the tenant-tag guard (SCP-14), exactly as the management stage attaches them. " +
      "Written from tenantTagGuardStatements() in packages/organizations by the phase 30 conformance suite " +
      "(run it with AGENTICAI_WRITE_VECTORS=1 to rewrite the file after a change); never edited by hand. " +
      "The portal reports a shared account as guarded when every one of them is found in a service control " +
      "policy on the account or on one of its parents.",
    policyName: TENANT_TAG_GUARD_POLICY_NAME,
    tagKey: TENANT_TAG_GUARD_DEFAULT_TAG_KEY,
    statements: tenantTagGuardStatements(),
  };
  const rendered = `${JSON.stringify(expected, null, 2)}\n`;

  it("is one file that equals what the TypeScript renders", () => {
    if (process.env.AGENTICAI_WRITE_VECTORS === "1") fs.writeFileSync(VECTOR, rendered);
    expect(fs.existsSync(VECTOR)).toBe(true);
    // Byte for byte, so the order of the statements and of their keys is part of the file.
    expect(fs.readFileSync(VECTOR, "utf8")).toBe(rendered);
  });

  it("holds the seven statements of the policy the management stage attaches", () => {
    const vector = JSON.parse(fs.readFileSync(VECTOR, "utf8")) as typeof expected;
    expect(vector.schema).toBe("agenticai.tenant-tag-guard/1.0");
    expect(vector.policyName).toBe("AgenticAI-SCP-14-TenantTagGuard");
    expect(vector.tagKey).toBe("tenant-id");
    expect(vector.statements).toHaveLength(7);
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

  it("differs from the file as soon as one statement changes", () => {
    // The comparison above is exact: the principal tag statements switched off, or another tag
    // key, is not what the portal looks for.
    const file = fs.readFileSync(VECTOR, "utf8");
    const withStatements = (statements: unknown): string => `${JSON.stringify({ ...expected, statements }, null, 2)}\n`;
    expect(withStatements(tenantTagGuardStatements())).toBe(file);
    expect(withStatements(tenantTagGuardStatements({ protectPrincipalTenantTag: false }))).not.toBe(file);
    expect(withStatements(tenantTagGuardStatements({ tagKey: "tenant" }))).not.toBe(file);
    expect(withStatements([...tenantTagGuardStatements()].reverse())).not.toBe(file);
  });

  // The portal API may keep the statements next to its own tests. When it does, it is this file.
  const apiCopy = path.join(PORTAL_API, "tests", "fixtures", "tenant-tag-guard.json");
  (fs.existsSync(apiCopy) ? it : it.skip)("is the file the portal API's tests hold, when they hold a copy", () => {
    expect(fs.readFileSync(apiCopy, "utf8")).toBe(fs.readFileSync(VECTOR, "utf8"));
  });
});
