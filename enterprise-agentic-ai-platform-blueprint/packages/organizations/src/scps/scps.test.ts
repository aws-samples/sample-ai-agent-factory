/**
 * Unit tests for SCP bodies.
 *
 * These guard the five downstream representations of the model allow-list
 * (SCP-01, Bedrock VPCE policy, LiteLLM config, IAM resource scope, SCP-06
 * region list) by pinning the JSON shape produced here.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import {
  buildScpSet,
  scp14TenantTagGuard,
  SCP_BODY_HARD_LIMIT,
  SCP_BODY_SOFT_LIMIT,
  SCP_MAX_ATTACHED_PER_TARGET,
  TENANT_TAG_GUARD_CLAIMABLE_RESOURCES,
  TENANT_TAG_GUARD_CREATE_ACTIONS,
  TENANT_TAG_GUARD_DEFAULT_TAG_KEY,
  TENANT_TAG_GUARD_POLICY_NAME,
  TENANT_TAG_GUARD_PRINCIPAL_SIDS,
  TENANT_TAG_GUARD_RESOURCES,
  TENANT_TAG_GUARD_RESOURCE_SIDS,
  tenantTagGuardStatements,
} from "./index";
import {
  allowedModelArns,
  PLATFORM_APPROVED_REGIONS,
} from "@agenticai/platform-baselines";
import {
  authorityFixture,
  fixtureRoles,
} from "../../../../tests/fixtures/protected-authority";

const PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN =
  "arn:aws:iam::111111111111:role/AgenticAI-GuardrailAdmin";
const PLATFORM_ACCOUNT_ID = "222222222222";
const WORKLOAD_ACCOUNT_IDS = ["333333333333", "444444444444"];
const ALLOWED_TOOL_TARGET_ARNS = [
  "arn:aws:lambda:us-west-2:333333333333:function:tool-search",
  "arn:aws:lambda:us-west-2:333333333333:function:tool-weather",
];
const AGENTCORE_VPCE_IDS = ["vpce-0a1b2c3d4e5f60001", "vpce-0a1b2c3d4e5f60002"];
const BEDROCK_VPCE_IDS = ["vpce-0a1b2c3d4e5f60003"];
const APPROVED_GUARDRAIL =
  "arn:aws:bedrock:us-west-2:111111111111:guardrail/platformdefault";

function renderSet() {
  return buildScpSet({
    allowedModelArns: allowedModelArns("us-west-2"),
    approvedRegions: PLATFORM_APPROVED_REGIONS,
    platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
    approvedAgentCoreVpceIds: AGENTCORE_VPCE_IDS,
    approvedBedrockVpceIds: BEDROCK_VPCE_IDS,
  });
}

function renderFullSet() {
  return buildScpSet({
    allowedModelArns: allowedModelArns("us-west-2"),
    approvedRegions: PLATFORM_APPROVED_REGIONS,
    platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
    approvedAgentCoreVpceIds: AGENTCORE_VPCE_IDS,
    approvedBedrockVpceIds: BEDROCK_VPCE_IDS,
    platformAccountId: PLATFORM_ACCOUNT_ID,
    gatewayAdminWorkloadAccountIds: WORKLOAD_ACCOUNT_IDS,
    allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
    protectedAuthorityManifest: authorityFixture({
      gatewayAdminAccountIds: WORKLOAD_ACCOUNT_IDS,
      registryAccountIds: [PLATFORM_ACCOUNT_ID],
    }),
  });
}

// Silence the SCP-02/09/10 synth-time warnings emitted when the caller omits
// the optional approvedGuardrailIds / platformAccountId / allowedToolTargetArns
// inputs. The warnings themselves are asserted directly in the dedicated
// bypass-regression tests and in the opt-out tests below.
let warnSpy: jest.SpyInstance;
beforeEach(() => {
  warnSpy = jest.spyOn(console, "warn").mockImplementation(() => {});
});
afterEach(() => {
  warnSpy.mockRestore();
});

describe("buildScpSet", () => {
  it("produces SCP-01 through SCP-08 when the VPC-mode endpoint ids are supplied", () => {
    const set = renderSet();
    expect(set).toHaveLength(8);
    const ids = set.map((s) => s.id);
    expect(ids).toEqual([
      "scp-01",
      "scp-02",
      "scp-03",
      "scp-04",
      "scp-05",
      "scp-06",
      "scp-07",
      "scp-08",
    ]);
  });

  it("omits the VPC-mode SCP-03/04 (with warnings) when no endpoint ids are supplied", () => {
    // Live IAM evaluator 2026-09-25: attached to an OU whose Runtimes use
    // PUBLIC networking, SCP-03 denies their own AgentCore calls.
    warnSpy.mockClear();
    const set = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
    });
    expect(set.map((s) => s.id)).toEqual(["scp-01", "scp-02", "scp-05", "scp-06", "scp-08"]);
    expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining("TODO-AGENTCORE-VPCE-IDS"));
    expect(warnSpy).toHaveBeenCalledWith(expect.stringContaining("TODO-BEDROCK-VPCE-IDS"));
  });

  it("the fully enabled set exceeds what one OU can hold (Organizations: 10 incl. FullAWSAccess)", () => {
    const set = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      approvedGuardrailIds: [APPROVED_GUARDRAIL],
      approvedAgentCoreVpceIds: AGENTCORE_VPCE_IDS,
      approvedBedrockVpceIds: BEDROCK_VPCE_IDS,
      platformAccountId: PLATFORM_ACCOUNT_ID,
      gatewayAdminWorkloadAccountIds: WORKLOAD_ACCOUNT_IDS,
      allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
      enableRegistryLockdown: true,
      enableDeveloperPlatformTagDeny: true,
      protectedAuthorityManifest: authorityFixture({
        gatewayAdminAccountIds: WORKLOAD_ACCOUNT_IDS,
        registryAccountIds: [PLATFORM_ACCOUNT_ID],
      }),
    });
    expect(set).toHaveLength(12);
    expect(set.length).toBeGreaterThan(SCP_MAX_ATTACHED_PER_TARGET - 1);
  });

  it("every SCP body is valid JSON and IAM-shaped", () => {
    const set = renderSet();
    for (const scp of set) {
      const parsed = scp.body as {
        Version: string;
        Statement: Array<
          { Sid?: string; Effect: string } & Record<string, unknown>
        >;
      };
      expect(parsed.Version).toBe("2012-10-17");
      expect(Array.isArray(parsed.Statement)).toBe(true);
      expect(parsed.Statement.length).toBeGreaterThan(0);
      for (const stmt of parsed.Statement) {
        expect(stmt.Sid).toBeDefined();
        expect(["Allow", "Deny"]).toContain(stmt.Effect);
      }
    }
  });

  it("every SCP body stays under the 5000-char soft limit (R-SCP-017)", () => {
    const set = renderSet();
    for (const scp of set) {
      expect(scp.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
      expect(scp.bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
    }
  });

  it("every SCP statement uses Effect=Deny (SCPs are deny-list)", () => {
    const set = renderSet();
    for (const scp of set) {
      const parsed = scp.body as {
        Version: string;
        Statement: Array<
          { Sid?: string; Effect: string } & Record<string, unknown>
        >;
      };
      for (const stmt of parsed.Statement) {
        expect(stmt.Effect).toBe("Deny");
      }
    }
  });
});

describe("SCP-01 model allow-list", () => {
  it("allow-lists exactly the platform foundation models and their inference profiles on the resource", () => {
    const parsed = renderSet()[0].body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Condition).toBeUndefined();
    expect(stmt.Resource).toBeUndefined();
    expect(stmt.NotResource).toEqual([
      "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-sonnet-4-5-20250929-v1:0",
      "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0",
      "arn:aws:bedrock:us-west-2:*:inference-profile/*anthropic.claude-sonnet-4-5-20250929-v1:0",
      "arn:aws:bedrock:us-west-2:*:inference-profile/*anthropic.claude-haiku-4-5-20251001-v1:0",
    ]);
  });

  it("never keys on the non-existent bedrock:FoundationModel condition key (live-found lockout)", () => {
    // 2026-09-25: `ForAllValues:StringNotEquals` on an absent key evaluates
    // true, so the old body denied every model, allow-listed ones included.
    expect(renderSet()[0].bodyJson).not.toContain("bedrock:FoundationModel");
    expect(renderSet()[0].bodyJson).not.toContain("ForAllValues");
  });

  it("lists only valid IAM actions (Converse authorizes as InvokeModel*)", () => {
    const parsed = renderSet()[0].body as any;
    expect([...parsed.Statement[0].Action].sort()).toEqual([
      "bedrock:CreateModelInvocationJob",
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
    ]);
  });

  it("rejects wildcard or non-foundation-model allow-list entries", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: ["arn:aws:bedrock:us-west-2::foundation-model/*"],
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      }),
    ).toThrow(/exact foundation-model ARNs/);
  });

  it("rejects an empty allow-list at synth time", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: [],
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      }),
    ).toThrow(/must not be empty/);
  });
});

describe("SCP-02 enforce Guardrail", () => {
  it("denies Bedrock inference when GuardrailIdentifier is Null, on valid IAM actions only", () => {
    const scp02 = renderSet()[1];
    const parsed = scp02.body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Condition.Null["bedrock:GuardrailIdentifier"]).toBe("true");
    expect([...stmt.Action].sort()).toEqual(["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]);
    expect(scp02.bodyJson).not.toContain("Converse");
  });

  it("matches approved guardrails and their numeric versions with ArnNotLike, plus an empty-string twin", () => {
    const scp02 = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      approvedGuardrailIds: [APPROVED_GUARDRAIL],
    })[1];
    const parsed = scp02.body as any;
    const bySid = (sid: string) => parsed.Statement.find((s: any) => s.Sid === sid);
    expect(parsed.Statement).toHaveLength(4);
    expect(bySid("DenyBedrockWithoutApprovedGuardrail").Condition.ArnNotLike["bedrock:GuardrailIdentifier"]).toEqual([
      APPROVED_GUARDRAIL,
      `${APPROVED_GUARDRAIL}:*`,
    ]);
    expect(bySid("DenyBedrockWithEmptyGuardrail").Condition.StringEquals["bedrock:GuardrailIdentifier"]).toBe("");
    expect(scp02.bodyJson).not.toContain("ForAllValues");
  });

  it("denies direct Mantle inference without an approved authority inventory", () => {
    // Mantle has no guardrail condition key; guardrails on that path are
    // enforced only by the Platform Gateway's interceptor (2026-09-25).
    const parsed = renderSet()[1].body as any;
    const mantle = parsed.Statement.find((s: any) => s.Sid.startsWith("DenyDirectMantleInference"));
    expect(mantle.Action).toEqual(["bedrock-mantle:CreateInference"]);
    expect([mantle.Resource].flat()).toEqual(["*"]);
    expect(mantle.Condition.ArnNotLike).toBeUndefined();
    expect(mantle.Condition.ArnNotEquals).toBeUndefined();
    expect(mantle.Condition.BoolIfExists["aws:PrincipalIsAWSService"]).toBe("false");
  });

  it("binds configured Mantle exceptions independently to exact role ARNs and immutable entities", () => {
    const manifest = authorityFixture();
    const scp02 = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      protectedAuthorityManifest: manifest,
    })[1];
    const gates = (scp02.body as any).Statement.filter(
      (statement: any) => statement.Action.includes("bedrock-mantle:CreateInference"),
    );
    expect(gates).toHaveLength(2);
    expect(gates.find((statement: any) => statement.Condition.ArnNotEquals)
      .Condition.ArnNotEquals["aws:PrincipalArn"])
      .toEqual(fixtureRoles("mantle", manifest).map((role) => role.arn).sort());
    expect(gates.find((statement: any) => statement.Condition.StringNotLike)
      .Condition.StringNotLike["aws:userid"])
      .toEqual(fixtureRoles("mantle", manifest).map((role) => `${role.roleId}:*`).sort());
    expect(gates.every((statement: any) =>
      !(statement.Condition.ArnNotEquals && statement.Condition.StringNotLike),
    )).toBe(true);
    expect(scp02.bodyJson).not.toContain("arn:aws:iam::*:role/AgenticAI-InferenceGateway-");
  });

  it("rejects approved guardrail ids that are not unversioned guardrail ARNs", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
        approvedGuardrailIds: ["platform-default"],
      }),
    ).toThrow(/unversioned guardrail ARNs/);
  });
});

describe("SCP-03 AgentCore VPCE enforcement", () => {
  it("renders the explicit approved VPCE ids as a real list (no SSM placeholder)", () => {
    const scp03 = renderSet()[2];
    const parsed = scp03.body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Action).toEqual(["bedrock-agentcore:*"]);
    expect(stmt.Condition.StringNotEquals["aws:SourceVpce"]).toEqual(AGENTCORE_VPCE_IDS);
    // Live-found 2026-09-25: a StringList SSM parameter resolved to one
    // comma-joined string, which never equals a real endpoint id.
    expect(scp03.bodyJson).not.toContain("resolve:ssm");
  });

  it("rejects malformed endpoint ids", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
        approvedAgentCoreVpceIds: ["vpce-a,vpce-b"],
      }),
    ).toThrow(/not a VPC endpoint id/);
  });
});

describe("SCP-04 Bedrock VPCE enforcement", () => {
  it("includes ApplyGuardrail, lists only valid actions, and uses the explicit ids", () => {
    const scp04 = renderSet()[3];
    const parsed = scp04.body as any;
    expect([...parsed.Statement[0].Action].sort()).toEqual([
      "bedrock:ApplyGuardrail",
      "bedrock:InvokeModel",
      "bedrock:InvokeModelWithResponseStream",
    ]);
    expect(parsed.Statement[0].Condition.StringNotEquals["aws:SourceVpce"]).toEqual(BEDROCK_VPCE_IDS);
    expect(scp04.bodyJson).not.toContain("resolve:ssm");
  });
});

describe("SCP-05 Guardrail modification restriction", () => {
  it("pins Guardrail modification to the platform admin role ARN (role + assumed-role forms)", () => {
    const scp05 = renderSet()[4];
    const parsed = scp05.body as any;
    const allow: string[] =
      parsed.Statement[0].Condition.ArnNotLike["aws:PrincipalArn"];
    expect(allow).toContain(PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN);
    expect(allow).toContain(
      "arn:aws:sts::111111111111:assumed-role/AgenticAI-GuardrailAdmin/*",
    );
  });

  it("rejects non-ARN admin role input", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: "not-an-arn",
      }),
    ).toThrow(/full IAM role ARN/);
  });

  it("rejects a wildcard in the configured admin ARN", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn:
          "arn:aws:iam::111111111111:role/AgenticAI-GuardrailAdmin*",
      }),
    ).toThrow(/parseable role ARN/);
  });

  it("refuses a manifest whose exact configured admin lacks guardrail-admin authority", () => {
    const manifest = authorityFixture();
    const roles = manifest.roles.map((role) =>
      role.id === "central-owner"
        ? { ...role, purposes: ["controller" as const] }
        : role,
    );
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
        protectedAuthorityManifest: { ...manifest, roles },
      }),
    ).toThrow(/one exact guardrail-admin identity/);
  });
});

describe("SCP-06 region restriction", () => {
  it("embeds PLATFORM_APPROVED_REGIONS verbatim", () => {
    const scp06 = renderSet()[5];
    const parsed = scp06.body as any;
    expect(
      parsed.Statement[0].Condition.StringNotEquals[
        "aws:RequestedRegion"
      ].sort(),
    ).toEqual([...PLATFORM_APPROVED_REGIONS].sort());
  });

  it("NotAction excludes global services so IAM/STS/Orgs etc. still work", () => {
    const scp06 = renderSet()[5];
    const parsed = scp06.body as any;
    const notAction: string[] = parsed.Statement[0].NotAction;
    expect(notAction).toContain("iam:*");
    expect(notAction).toContain("sts:*");
    expect(notAction).toContain("organizations:*");
    expect(notAction).toContain("support:*");
  });

  it("rejects empty approved-region list", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: [],
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      }),
    ).toThrow(/must not be empty/);
  });
});

describe("SCP-07 deny public AgentCore", () => {
  it("has two statements — one per required parameter (subnets + securityGroups)", () => {
    const scp07 = renderSet()[6];
    const parsed = scp07.body as any;
    expect(parsed.Statement).toHaveLength(2);
    expect(
      parsed.Statement[0].Condition.Null["bedrock-agentcore:subnets"],
    ).toBe("true");
    expect(
      parsed.Statement[1].Condition.Null["bedrock-agentcore:securityGroups"],
    ).toBe("true");
  });

  it("applies to all four Create/Update AgentCore-resource actions", () => {
    const scp07 = renderSet()[6];
    const parsed = scp07.body as any;
    for (const stmt of parsed.Statement) {
      expect(stmt.Action).toEqual(
        expect.arrayContaining([
          "bedrock-agentcore:CreateAgentRuntime",
          "bedrock-agentcore:UpdateAgentRuntime",
          "bedrock-agentcore:CreateBrowser",
          "bedrock-agentcore:CreateCodeInterpreter",
        ]),
      );
    }
  });
});

describe("SCP-08 deny ECR Public", () => {
  it("denies every ecr-public:* action", () => {
    const scp08 = renderSet()[7];
    const parsed = scp08.body as any;
    expect(parsed.Statement[0].Effect).toBe("Deny");
    expect(parsed.Statement[0].Action).toEqual(["ecr-public:*"]);
    expect(parsed.Statement[0].Resource).toBe("*");
  });
});

describe("SCP-09 gateway mutation lockdown", () => {
  function getScp09() {
    const set = renderFullSet();
    const scp09 = set.find((s) => s.id === "scp-09");
    expect(scp09).toBeDefined();
    return scp09!;
  }

  it("emits separate exact ARN and immutable RoleId denies for Gateway mutation", () => {
    const parsed = getScp09().body as any;
    const stmt = parsed.Statement.find((statement: any) =>
      statement.Action.includes("bedrock-agentcore:UpdateGateway") &&
      statement.Condition.ArnNotEquals,
    );
    expect(stmt.Effect).toBe("Deny");
    expect(stmt.Condition.ArnNotLike).toBeUndefined();
    const roles = fixtureRoles("gateway-admin").filter((role) =>
      WORKLOAD_ACCOUNT_IDS.includes(role.arn.split(":")[4]),
    );
    expect(stmt.Condition.ArnNotEquals["aws:PrincipalArn"])
      .toEqual(roles.map((role) => role.arn).sort());
    const entity = parsed.Statement.find((statement: any) =>
      statement.Action.includes("bedrock-agentcore:UpdateGateway") &&
      statement.Condition.StringNotLike,
    );
    expect(entity.Condition.StringNotLike["aws:userid"])
      .toEqual(roles.map((role) => `${role.roleId}:*`).sort());
    expect(stmt.Condition.StringNotLike).toBeUndefined();
    expect(entity.Condition.ArnNotEquals).toBeUndefined();
    expect(getScp09().bodyJson).not.toContain("AgenticAI-D03-*-GatewayAdmin");
    expect(getScp09().bodyJson).not.toContain("arn:aws:sts:");
  });

  it("includes PrincipalIsAWSService=false guard", () => {
    const parsed = getScp09().body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Condition.BoolIfExists["aws:PrincipalIsAWSService"]).toBe(
      "false",
    );
  });

  it("denies CreateGateway (not just Update/Delete) so rogue unmanaged Gateways are blocked", () => {
    const parsed = getScp09().body as any;
    const actions: string[] = parsed.Statement.flatMap((s: any) => s.Action);
    expect(actions).toContain("bedrock-agentcore:CreateGateway");
    expect(actions).toContain("bedrock-agentcore:UpdateGateway");
    expect(actions).toContain("bedrock-agentcore:DeleteGateway");
    expect(actions).toContain("bedrock-agentcore:CreateGatewayTarget");
    expect(actions).toContain("bedrock-agentcore:UpdateGatewayTarget");
    expect(actions).toContain("bedrock-agentcore:DeleteGatewayTarget");
    expect(actions).toContain("bedrock-agentcore:TagResource");
    expect(actions).toContain("bedrock-agentcore:UntagResource");
  });

  it("scopes mutations to arn:aws:bedrock-agentcore:*:*:gateway/* and creation to '*' (creates have no ARN yet)", () => {
    const parsed = getScp09().body as any;
    const mutations = parsed.Statement.filter((statement: any) =>
      statement.Action.includes("bedrock-agentcore:UpdateGateway"),
    );
    const creations = parsed.Statement.filter((statement: any) =>
      statement.Action.includes("bedrock-agentcore:CreateGateway"),
    );
    expect(mutations).toHaveLength(2);
    expect(creations).toHaveLength(2);
    for (const mutation of mutations) {
      expect([mutation.Resource].flat()).toEqual([
        "arn:aws:bedrock-agentcore:*:*:gateway/*",
      ]);
      expect(mutation.Action).not.toContain("bedrock-agentcore:CreateGateway");
    }
    for (const creation of creations) {
      expect(creation.Action).toEqual(["bedrock-agentcore:CreateGateway"]);
      expect([creation.Resource].flat()).toEqual(["*"]);
    }
    expect(creations.map((statement: any) => statement.Condition))
      .toEqual(mutations.map((statement: any) => statement.Condition));
  });

  it("body stays under the 5000-char soft limit", () => {
    expect(getScp09().bodyJson.length).toBeLessThan(SCP_BODY_SOFT_LIMIT);
    expect(getScp09().bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
  });

  it("is skipped with warning when GatewayAdmin Workstream accounts are omitted", () => {
    warnSpy.mockClear();
    const set = renderSet();
    expect(set.find((s) => s.id === "scp-09")).toBeUndefined();
    expect(warnSpy).toHaveBeenCalledWith(
      expect.stringContaining("TODO-WORKSTREAM-GATEWAY-ADMIN-ACCOUNTS"),
    );
  });

  it("rejects invalid GatewayAdmin Workstream account IDs", () => {
    expect(() =>
      buildScpSet({
        allowedModelArns: allowedModelArns("us-west-2"),
        approvedRegions: PLATFORM_APPROVED_REGIONS,
        platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
        gatewayAdminWorkloadAccountIds: ["not-an-account-id"],
      }),
    ).toThrow(/12-digit/);
  });

  it("refuses a requested Gateway exception without protected authority evidence", () => {
    expect(() => buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      gatewayAdminWorkloadAccountIds: WORKLOAD_ACCOUNT_IDS,
    })).toThrow(/protectedAuthorityManifest/i);
  });
});

describe("SCP-10 tool-invoke allow-list", () => {
  function getScp10() {
    const set = renderFullSet();
    const scp10 = set.find((s) => s.id === "scp-10");
    expect(scp10).toBeDefined();
    return scp10!;
  }

  it("emits Deny with NotResource listing exactly the supplied ARNs", () => {
    const parsed = getScp10().body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Effect).toBe("Deny");
    expect(stmt.NotResource).toEqual([...ALLOWED_TOOL_TARGET_ARNS]);
    expect(stmt.Action).toEqual([
      "lambda:InvokeFunction",
      "lambda:InvokeAsync",
    ]);
  });

  it("narrows Condition to runtime-role principals via ArnLike", () => {
    const parsed = getScp10().body as any;
    const stmt = parsed.Statement[0];
    const arnLike: string[] = stmt.Condition.ArnLike["aws:PrincipalArn"];
    expect(arnLike).toEqual([
      "arn:aws:iam::*:role/AgenticAI-D03-*-runtime",
      "arn:aws:sts::*:assumed-role/AgenticAI-D03-*-runtime/*",
    ]);
    expect(stmt.Condition.BoolIfExists["aws:PrincipalIsAWSService"]).toBe(
      "false",
    );
  });

  it("body stays under the 5000-char soft limit", () => {
    expect(getScp10().bodyJson.length).toBeLessThan(SCP_BODY_SOFT_LIMIT);
    expect(getScp10().bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
  });

  it("is a no-op (skipped with warning) when allowedToolTargetArns is empty", () => {
    warnSpy.mockClear();
    const set = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      platformAccountId: PLATFORM_ACCOUNT_ID,
      allowedToolTargetArns: [],
    });
    expect(set.find((s) => s.id === "scp-10")).toBeUndefined();
    expect(warnSpy).toHaveBeenCalledWith(
      expect.stringContaining("TODO-TOOL-CATALOGUE"),
    );
  });

  it("is a no-op (skipped with warning) when allowedToolTargetArns is omitted", () => {
    warnSpy.mockClear();
    const set = renderSet();
    expect(set.find((s) => s.id === "scp-10")).toBeUndefined();
    expect(warnSpy).toHaveBeenCalledWith(
      expect.stringContaining("TODO-TOOL-CATALOGUE"),
    );
  });
});

describe("SCP-11 registry mutation lockdown", () => {
  function getScp11() {
    const set = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      platformAccountId: PLATFORM_ACCOUNT_ID,
      allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
      enableRegistryLockdown: true,
      protectedAuthorityManifest: authorityFixture(),
    });
    const scp11 = set.find((s) => s.id === "scp-11");
    expect(scp11).toBeDefined();
    return scp11!;
  }

  it("emits exact entity-bound Registry authority exceptions", () => {
    const parsed = getScp11().body as any;
    const stmt = parsed.Statement.find((statement: any) =>
      statement.Condition.ArnNotEquals,
    );
    expect(stmt.Effect).toBe("Deny");
    const roles = fixtureRoles("registry").filter((role) =>
      role.arn.split(":")[4] === PLATFORM_ACCOUNT_ID,
    );
    expect(stmt.Condition.ArnNotEquals["aws:PrincipalArn"])
      .toEqual(roles.map((role) => role.arn).sort());
    const entity = parsed.Statement.find((statement: any) =>
      statement.Condition.StringNotLike,
    );
    expect(entity.Condition.StringNotLike["aws:userid"])
      .toEqual(roles.map((role) => `${role.roleId}:*`).sort());
    expect(stmt.Condition.StringNotLike).toBeUndefined();
    expect(entity.Condition.ArnNotEquals).toBeUndefined();
  });

  it("does not emit mutable account or bootstrap-role name patterns", () => {
    expect(getScp11().bodyJson).not.toContain("cdk-*-cfn-exec-role-");
    expect(getScp11().bodyJson).not.toContain("arn:aws:sts:");
  });

  it("denies registry-level mutations in BOTH the GA agent-registry and the AgentCore namespaces", () => {
    // Live-found 2026-09-25: the deployed GA Registry signs as `agent-registry`,
    // so a bedrock-agentcore-only SCP governed nothing that was deployed.
    const parsed = getScp11().body as any;
    const actions: string[] = parsed.Statement.flatMap((s: any) => s.Action);
    expect([...new Set(actions)].sort()).toEqual([
      "agent-registry:CreateRegistry",
      "agent-registry:DeleteRegistry",
      "agent-registry:UpdateRegistry",
      "agent-registry:UpdateRegistryRecordStatus",
      "bedrock-agentcore:CreateRegistry",
      "bedrock-agentcore:DeleteRegistry",
      "bedrock-agentcore:UpdateRegistry",
      "bedrock-agentcore:UpdateRegistryRecordStatus",
    ]);
  });

  it("does NOT deny record publishing or data-plane Search/Invoke", () => {
    const parsed = getScp11().body as any;
    const actions: string[] = parsed.Statement.flatMap((s: any) => s.Action);
    for (const prefix of ["agent-registry", "bedrock-agentcore"]) {
      expect(actions).not.toContain(`${prefix}:CreateRegistryRecord`);
      expect(actions).not.toContain(`${prefix}:UpdateRegistryRecord`);
      expect(actions).not.toContain(`${prefix}:SearchRegistryRecords`);
    }
    expect(actions).not.toContain("bedrock-agentcore:InvokeRegistryMcp");
  });

  it("scopes mutations to both Registry ARN families and creation to '*' (creates have no ARN yet)", () => {
    const parsed = getScp11().body as any;
    const mutation = parsed.Statement.find((statement: any) =>
      statement.Action.includes("agent-registry:UpdateRegistry"),
    );
    const creation = parsed.Statement.find((statement: any) =>
      statement.Action.includes("agent-registry:CreateRegistry"),
    );
    expect(mutation.Resource).toEqual([
      "arn:aws:agent-registry:*:*:registry/*",
      "arn:aws:bedrock-agentcore:*:*:registry/*",
    ]);
    expect(creation.Action).toEqual([
      "agent-registry:CreateRegistry",
      "bedrock-agentcore:CreateRegistry",
    ]);
    expect([creation.Resource].flat()).toEqual(["*"]);
    expect(creation.Condition).toEqual(mutation.Condition);
  });

  it("includes PrincipalIsAWSService=false guard", () => {
    const parsed = getScp11().body as any;
    expect(
      parsed.Statement[0].Condition.BoolIfExists["aws:PrincipalIsAWSService"],
    ).toBe("false");
  });

  it("refuses enabled Registry lockdown when platformAccountId is omitted", () => {
    expect(() => buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      enableRegistryLockdown: true,
    })).toThrow(/platformAccountId/);
  });

  it("not emitted when enableRegistryLockdown is unset", () => {
    const set = renderFullSet();
    expect(set.find((s) => s.id === "scp-11")).toBeUndefined();
  });

  it("body stays under the 5000-char soft limit", () => {
    expect(getScp11().bodyJson.length).toBeLessThan(SCP_BODY_SOFT_LIMIT);
    expect(getScp11().bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
  });
});

describe("SCP-12 developer permission-set platform-tag deny", () => {
  function getScp12() {
    const set = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      platformAccountId: PLATFORM_ACCOUNT_ID,
      allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
      enableDeveloperPlatformTagDeny: true,
    });
    const scp12 = set.find((s) => s.id === "scp-12");
    expect(scp12).toBeDefined();
    return scp12!;
  }

  it("fires only when ResourceTag agenticai:owner=platform", () => {
    const parsed = getScp12().body as any;
    const stmt = parsed.Statement[0];
    expect(stmt.Condition.StringEquals["aws:ResourceTag/agenticai:owner"]).toBe(
      "platform",
    );
  });

  it("narrows Principal to AWSReservedSSO_AgenticAI-WS-Dev-* (role + assumed-role forms)", () => {
    const parsed = getScp12().body as any;
    const arnLike: string[] =
      parsed.Statement[0].Condition.ArnLike["aws:PrincipalArn"];
    expect(arnLike).toContain(
      "arn:aws:iam::*:role/aws-reserved/sso.amazonaws.com/AWSReservedSSO_AgenticAI-WS-Dev-*",
    );
    expect(arnLike).toContain(
      "arn:aws:sts::*:assumed-role/AWSReservedSSO_AgenticAI-WS-Dev-*/*",
    );
  });

  it("includes PrincipalIsAWSService=false guard", () => {
    const parsed = getScp12().body as any;
    expect(
      parsed.Statement[0].Condition.BoolIfExists["aws:PrincipalIsAWSService"],
    ).toBe("false");
  });

  it("denies lifecycle write actions across bedrock-agentcore + iam + lambda + kms", () => {
    const parsed = getScp12().body as any;
    const actions: string[] = parsed.Statement[0].Action;
    for (const expected of [
      "bedrock-agentcore:Update*",
      "bedrock-agentcore:Delete*",
      "iam:Update*",
      "iam:Delete*",
      "lambda:Update*",
      "lambda:Delete*",
      "kms:ScheduleKeyDeletion",
    ]) {
      expect(actions).toContain(expected);
    }
  });

  it("not emitted when enableDeveloperPlatformTagDeny is unset", () => {
    const set = renderFullSet();
    expect(set.find((s) => s.id === "scp-12")).toBeUndefined();
  });

  it("body stays under the 5000-char soft limit", () => {
    expect(getScp12().bodyJson.length).toBeLessThan(SCP_BODY_SOFT_LIMIT);
    expect(getScp12().bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
  });
});


describe("SCP-13 CloudWatch Omni telemetry lockdown (ADR-15)", () => {
  function renderWithOmni(extra: Partial<Parameters<typeof buildScpSet>[0]> = {}) {
    return buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      approvedAgentCoreVpceIds: AGENTCORE_VPCE_IDS,
      approvedBedrockVpceIds: BEDROCK_VPCE_IDS,
      enableOmniTelemetryLockdown: true,
      protectedAuthorityManifest: authorityFixture(),
      ...extra,
    });
  }
  const statementsOf = (set: ReturnType<typeof buildScpSet>) =>
    (set.find((s) => s.id === "scp-13")!.body as any).Statement as any[];

  it("is opt-in and absent by default", () => {
    expect(renderSet().find((s) => s.id === "scp-13")).toBeUndefined();
    const scp13 = renderWithOmni().find((s) => s.id === "scp-13");
    expect(scp13?.name).toBe("AgenticAI-SCP-13-OmniTelemetryLockdown");
    expect(scp13!.bodyJson.length).toBeLessThan(SCP_BODY_SOFT_LIMIT);
  });

  it("denies account-level Omni domains to every cell principal, with no pipeline exemption", () => {
    const domain = statementsOf(renderWithOmni()).find((s) => s.Sid === "DenyAccountLevelOmniDomainInCells");
    expect(domain.Effect).toBe("Deny");
    expect(domain.Action).toEqual(expect.arrayContaining(["cloudwatch:CreateDomain", "cloudwatch:CreateDomainForOrganization"]));
    expect(domain.Condition.ArnNotLike).toBeUndefined();
    expect(domain.Condition.BoolIfExists["aws:PrincipalIsAWSService"]).toBe("false");
  });

  it("binds telemetry authority to exact reviewed ARNs and entities without name-based break glass", () => {
    const set = renderWithOmni();
    for (const sid of [
      "DenyOmniSpaceLifecycleExceptPipeline",
      "DenyTransactionSearchTamperingExceptPipeline",
      "DenyRuntimeDeliveryTamperingExceptPipeline",
    ]) {
      const matches = statementsOf(set).filter((statement) => statement.Sid.startsWith(sid));
      const st = matches.find((statement) => statement.Condition.ArnNotEquals);
      const entity = matches.find((statement) => statement.Condition.StringNotLike);
      expect(st.Effect).toBe("Deny");
      expect(st.Condition.ArnNotEquals["aws:PrincipalArn"])
        .toEqual(fixtureRoles("telemetry").map((role) => role.arn).sort());
      expect(entity.Condition.StringNotLike["aws:userid"])
        .toEqual(fixtureRoles("telemetry").map((role) => `${role.roleId}:*`).sort());
      expect(st.Condition.StringNotLike).toBeUndefined();
      expect(entity.Condition.ArnNotEquals).toBeUndefined();
      expect(st.Condition.BoolIfExists["aws:PrincipalIsAWSService"]).toBe("false");
    }
    expect(JSON.stringify(statementsOf(set))).not.toContain("arn:aws:iam::*:");
  });

  it("closes every switch that starves the hub: space lifecycle, Transaction Search, Runtime deliveries", () => {
    const st = statementsOf(renderWithOmni());
    const actions = (sid: string) => st.find((s) => s.Sid.startsWith(sid)).Action as string[];
    expect(actions("DenyOmniSpaceLifecycleExceptPipeline")).toEqual(
      expect.arrayContaining(["cloudwatch:CreateSpace", "cloudwatch:DeleteSpace", "cloudwatch:CreateAccessGrant", "cloudwatch:DeleteAccessGrant"]),
    );
    expect(actions("DenyTransactionSearchTamperingExceptPipeline")).toEqual(
      expect.arrayContaining(["xray:UpdateTraceSegmentDestination", "xray:UpdateIndexingRule", "logs:DeleteResourcePolicy", "logs:PutResourcePolicy"]),
    );
    expect(actions("DenyRuntimeDeliveryTamperingExceptPipeline")).toEqual(
      expect.arrayContaining(["logs:DeleteDelivery", "logs:DeleteDeliverySource", "logs:DeleteDeliveryDestination", "logs:UpdateDeliveryConfiguration"]),
    );
    // Read paths stay open: a cell can still see its own telemetry and spaces.
    const all = st.flatMap((s) => s.Action as string[]);
    expect(all).not.toContain("cloudwatch:GetSpace");
    expect(all).not.toContain("cloudwatch:ListSpaces");
    expect(all).not.toContain("xray:GetTraceSegmentDestination");
    expect(all).not.toContain("logs:PutLogEvents");
  });

  it("rejects legacy pipeline and break-glass name inputs instead of rendering name exemptions", () => {
    expect(() => renderWithOmni({
      omniPipelineRoleNamePatterns: ["cdk-*-cfn-exec-role-*"],
    })).toThrow(/protectedAuthorityManifest|role.name|pattern/i);
    expect(() => renderWithOmni({
      omniBreakGlassRoleNames: ["AgenticAI-ObservabilityAdmin"],
    })).toThrow(/protectedAuthorityManifest|role.name|break.glass/i);
    expect(() => renderWithOmni({
      omniPipelineRoleNamePatterns: [],
    })).toThrow(/protectedAuthorityManifest|role.name|pattern/i);
  });

  it("refuses telemetry authority without an approved manifest", () => {
    expect(() => renderWithOmni({
      protectedAuthorityManifest: undefined,
    })).toThrow(/protectedAuthorityManifest/i);
  });
});

describe("SCP-14 tenant-tag guard (opt-in, attached to named accounts only)", () => {
  type GuardStatement = {
    Sid: string;
    Effect: string;
    Action: string | string[];
    Resource: string | string[];
    Condition: Record<string, Record<string, string | string[]>>;
  };
  const statements = (opts?: Parameters<typeof tenantTagGuardStatements>[0]) =>
    tenantTagGuardStatements(opts) as unknown as GuardStatement[];
  const bySid = (sid: string, opts?: Parameters<typeof tenantTagGuardStatements>[0]) =>
    statements(opts).find((statement) => statement.Sid === sid)!;
  const actionsOf = (statement: GuardStatement) => [statement.Action].flat();
  const TAG_ACTIONS = ["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"];
  const OWN = "${aws:PrincipalTag/tenant-id}";
  const NAMES_THE_TAG = { "aws:TagKeys": ["tenant-id"] };

  it("is never part of the OU set, whatever else is enabled", () => {
    const everything = buildScpSet({
      allowedModelArns: allowedModelArns("us-west-2"),
      approvedRegions: PLATFORM_APPROVED_REGIONS,
      platformGuardrailAdminRoleArn: PLATFORM_GUARDRAIL_ADMIN_ROLE_ARN,
      approvedGuardrailIds: [APPROVED_GUARDRAIL],
      approvedAgentCoreVpceIds: AGENTCORE_VPCE_IDS,
      approvedBedrockVpceIds: BEDROCK_VPCE_IDS,
      platformAccountId: PLATFORM_ACCOUNT_ID,
      gatewayAdminWorkloadAccountIds: WORKLOAD_ACCOUNT_IDS,
      allowedToolTargetArns: ALLOWED_TOOL_TARGET_ARNS,
      enableRegistryLockdown: true,
      enableDeveloperPlatformTagDeny: true,
      enableOmniTelemetryLockdown: true,
      protectedAuthorityManifest: authorityFixture({
        gatewayAdminAccountIds: WORKLOAD_ACCOUNT_IDS,
        registryAccountIds: [PLATFORM_ACCOUNT_ID],
      }),
    });
    expect(everything.map((scp) => scp.id)).toContain("scp-13");
    expect(everything.map((scp) => scp.id)).not.toContain("scp-14");
    expect(everything.map((scp) => scp.name)).not.toContain(TENANT_TAG_GUARD_POLICY_NAME);
    // It exists only when it is asked for by name.
    expect(scp14TenantTagGuard().id).toBe("scp-14");
  });

  it("is one policy of nine Deny statements, in a fixed order, 3,163 characters of the 5,120 allowed", () => {
    const scp14 = scp14TenantTagGuard();
    expect(scp14.name).toBe("AgenticAI-SCP-14-TenantTagGuard");
    expect(scp14.name).toBe(TENANT_TAG_GUARD_POLICY_NAME);
    // AWS Organizations caps a policy description at 512 characters.
    expect(scp14.description.length).toBeLessThanOrEqual(512);
    const body = scp14.body as { Version: string; Statement: GuardStatement[] };
    expect(body.Version).toBe("2012-10-17");
    expect(body.Statement.map((statement) => statement.Sid)).toEqual([
      "TheTenantTagStaysWithItsTenant",
      "TheTenantTagIsSetToItsOwnTenant",
      "OnlyATenantPrincipalChangesTheTenantTag",
      "TheTenantTagHasOneSpelling",
      "NoTenantPrincipalClaimsWhatNamesNoTenant",
      "ATenantPrincipalCreatesOnlyForItsOwnTenant",
      "ATenantPrincipalNamesOnlyItsOwnTenant",
      "ATenantPrincipalDoesNotRemoveATenant",
      "WhatATenantPrincipalCreatesIsItsTenants",
    ]);
    expect(body.Statement.map((statement) => statement.Sid)).toEqual([
      ...TENANT_TAG_GUARD_RESOURCE_SIDS,
      ...TENANT_TAG_GUARD_PRINCIPAL_SIDS,
    ]);
    expect(TENANT_TAG_GUARD_RESOURCE_SIDS).toHaveLength(6);
    expect(TENANT_TAG_GUARD_PRINCIPAL_SIDS).toHaveLength(3);
    // A Sid of an SCP is letters and digits only.
    for (const statement of body.Statement) {
      expect(statement.Effect).toBe("Deny");
      expect(statement.Sid).toMatch(/^[A-Za-z0-9]+$/);
      expect(Object.keys(statement)).toEqual(["Sid", "Effect", "Action", "Resource", "Condition"]);
    }
    expect(body.Statement).toEqual(statements());
    expect(scp14.bodyJson).toBe(JSON.stringify(scp14.body));
    // The size AWS Organizations counts is that of the document as it is sent: no white space.
    // The number is the one the module and the operator guide state; it moves with the statements.
    expect(scp14.bodyJson.length).toBe(3163);
    expect(scp14.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
    expect(scp14.bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
    // Room to spare: an operator's exemption statement of the size of the largest statement here
    // still fits four times over.
    const largest = Math.max(...body.Statement.map((statement) => JSON.stringify(statement).length));
    expect(scp14.bodyJson.length + 4 * (largest + 1)).toBeLessThan(SCP_BODY_HARD_LIMIT);
    // Without the principal tag statements it is the six resource statements.
    expect(scp14TenantTagGuard({ protectPrincipalTenantTag: false }).bodyJson.length).toBe(2341);
  });

  it("binds the tag statements to AgentCore Runtimes and Tool Gateways and to nothing else", () => {
    // The whole family: every Runtime and Gateway, and the string `runtime/*` taken literally, which is what a
    // create and the tag request for its tags name (measured).
    expect([...TENANT_TAG_GUARD_RESOURCES]).toEqual([
      "arn:aws:bedrock-agentcore:*:*:runtime/*",
      "arn:aws:bedrock-agentcore:*:*:gateway/*",
    ]);
    // What exists: an id of two characters or more. The family taken literally is not such an id.
    expect([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]).toEqual([
      "arn:aws:bedrock-agentcore:*:*:runtime/??*",
      "arn:aws:bedrock-agentcore:*:*:gateway/??*",
    ]);
    const onResources = TENANT_TAG_GUARD_RESOURCE_SIDS.filter((sid) => sid !== "ATenantPrincipalCreatesOnlyForItsOwnTenant");
    expect(onResources).toHaveLength(5);
    // The three statements that ask whether a tag is there name what exists. The tag request of a create carries
    // the tag it asks for as the resource's own, so on the whole family the first and the third refused the tagged
    // create of every principal without a tenant tag. The value and the spelling statement name the whole family:
    // they are what holds the tags of a create.
    const onWhatExists = ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag", "NoTenantPrincipalClaimsWhatNamesNoTenant"];
    const onTheWholeFamily = ["TheTenantTagIsSetToItsOwnTenant", "TheTenantTagHasOneSpelling"];
    expect([...onWhatExists, ...onTheWholeFamily].sort()).toEqual([...onResources].sort());
    for (const sid of onResources) {
      const statement = bySid(sid);
      expect(statement.Resource).toEqual(
        onWhatExists.includes(sid) ? [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES] : [...TENANT_TAG_GUARD_RESOURCES],
      );
      for (const action of actionsOf(statement)) expect(TAG_ACTIONS).toContain(action);
    }
    // Each of the three reads the resource's tag, and neither of the other two does.
    for (const sid of onResources) {
      expect(JSON.stringify(bySid(sid).Condition).includes("aws:ResourceTag/")).toBe(onWhatExists.includes(sid));
    }
    // No statement shares its list of resources with another, or with a constant.
    expect(bySid("TheTenantTagStaysWithItsTenant").Resource).not.toBe(bySid("OnlyATenantPrincipalChangesTheTenantTag").Resource);
    expect(bySid("TheTenantTagStaysWithItsTenant").Resource).not.toBe(TENANT_TAG_GUARD_CLAIMABLE_RESOURCES);
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Resource).not.toBe(bySid("TheTenantTagHasOneSpelling").Resource);
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Resource).not.toBe(TENANT_TAG_GUARD_RESOURCES);
    // Setting a value is TagResource only; a removal carries no value to compare, and there is
    // nothing to remove from a resource that carries no tag.
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Action).toBe("bedrock-agentcore:TagResource");
    expect(bySid("NoTenantPrincipalClaimsWhatNamesNoTenant").Action).toBe("bedrock-agentcore:TagResource");
    for (const sid of ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag", "TheTenantTagHasOneSpelling"]) {
      expect(actionsOf(bySid(sid)).sort()).toEqual(TAG_ACTIONS);
    }
  });

  it("holds a create on every resource, whatever resource the service authorizes it against", () => {
    expect([...TENANT_TAG_GUARD_CREATE_ACTIONS]).toEqual([
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:CreateGateway",
    ]);
    const creation = bySid("ATenantPrincipalCreatesOnlyForItsOwnTenant");
    expect(creation.Action).toEqual([...TENANT_TAG_GUARD_CREATE_ACTIONS]);
    // A Runtime's and a Gateway's create were measured to be authorized against the family taken literally, and a
    // harness's was not measured. `*` covers them all.
    expect(creation.Resource).toBe("*");
    // Only a request that names the tenant, by a principal that carries one. A create without
    // the tag passes: an update of a harness or of a Gateway is checked under these action names
    // with no tag at all.
    expect(creation.Condition).toEqual({
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      StringNotEquals: { "aws:RequestTag/tenant-id": OWN },
    });
    // The switch for the principal tag statements leaves it in.
    expect(statements({ protectPrincipalTenantTag: false }).map((statement) => statement.Sid)).toContain(creation.Sid);
  });

  it("denies no update, delete or invoke of a Runtime or Gateway, and no wildcard action", () => {
    const actions = statements().flatMap(actionsOf);
    expect([...new Set(actions)].sort()).toEqual([
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateGateway",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:TagResource",
      "bedrock-agentcore:UntagResource",
      "iam:CreateRole",
      "iam:CreateUser",
      "iam:TagRole",
      "iam:TagUser",
      "iam:UntagRole",
      "iam:UntagUser",
      "sts:TagSession",
    ]);
    for (const action of actions) expect(action).not.toMatch(/[*?]/);
  });

  it("names the principal's own tenant with a policy variable, and the principal without one without a variable", () => {
    // A tag that is there: the first statement's condition on the resource tag keeps it from refusing whoever
    // gives a tenant to what names none. It does not keep it from a create, whose tag request carries the tag it
    // asks for as the resource's own; the statement's resources do that.
    expect(bySid("TheTenantTagStaysWithItsTenant").Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:ResourceTag/tenant-id": "false" },
      StringNotEquals: { "aws:ResourceTag/tenant-id": OWN },
    });
    // A tenant principal's value. A principal without a tenant has no tenant of its own to name.
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Condition).toEqual({
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      StringNotEquals: { "aws:RequestTag/tenant-id": OWN },
    });
    // No variable: the statement holds whatever IAM makes of a variable that has no value.
    const untagged = bySid("OnlyATenantPrincipalChangesTheTenantTag");
    expect(untagged.Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:PrincipalTag/tenant-id": "true", "aws:ResourceTag/tenant-id": "false" },
    });
    expect(JSON.stringify(untagged)).not.toContain("${");
    // The claim: a tag request, by a principal that carries a tenant, on a resource that carries none.
    const claim = bySid("NoTenantPrincipalClaimsWhatNamesNoTenant");
    expect(claim.Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:ResourceTag/tenant-id": "true" },
    });
    expect(JSON.stringify(claim)).not.toContain("${");
  });

  it("leaves a principal without a tenant tag free to create with the tag and to name what names no tenant", () => {
    // Which statement can refuse a principal that carries no tenant tag: the first by its variable, the third in
    // words, the spelling statement for everyone. The first two do not on a resource that carries no tag (their
    // condition), and not on the tag request of a create (their resources, which leave out the family taken
    // literally). The spelling statement refuses only another spelling.
    const refusesTheUntagged = (statement: GuardStatement): boolean => statement.Condition.Null?.["aws:PrincipalTag/tenant-id"] !== "false";
    expect(statements().filter(refusesTheUntagged).map((statement) => statement.Sid)).toEqual([
      "TheTenantTagStaysWithItsTenant",
      "OnlyATenantPrincipalChangesTheTenantTag",
      "TheTenantTagHasOneSpelling",
    ]);
    for (const sid of ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"]) {
      expect(bySid(sid).Condition.Null["aws:ResourceTag/tenant-id"]).toBe("false");
      expect(bySid(sid).Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
      // No pattern of theirs ends in a bare `/*`, which the family taken literally would match.
      for (const resource of bySid(sid).Resource as string[]) expect(resource).toMatch(/\/\?\?\*$/);
    }
    // The spelling statement names no principal and no value at all.
    expect(JSON.stringify(bySid("TheTenantTagHasOneSpelling"))).not.toContain("PrincipalTag");
  });

  it("binds the principal tag statements only to a principal that carries the tag", () => {
    for (const sid of TENANT_TAG_GUARD_PRINCIPAL_SIDS) {
      const statement = bySid(sid);
      expect(statement.Resource).toBe("*");
      // Without this the account's own administrators could not assign a tenant to a role.
      expect(statement.Condition.Null["aws:PrincipalTag/tenant-id"]).toBe("false");
    }
    expect(bySid("ATenantPrincipalNamesOnlyItsOwnTenant").Condition).toEqual({
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      StringNotEquals: { "aws:RequestTag/tenant-id": OWN },
    });
    // The tag keys of a role or user are not case sensitive, so the request is read in any spelling.
    expect(bySid("ATenantPrincipalDoesNotRemoveATenant").Condition).toEqual({
      "ForAnyValue:StringEqualsIgnoreCase": NAMES_THE_TAG,
      Null: { "aws:PrincipalTag/tenant-id": "false" },
    });
    // No "the request names the tag" condition here: a create without the tag is refused too.
    expect(bySid("WhatATenantPrincipalCreatesIsItsTenants").Condition).toEqual({
      Null: { "aws:PrincipalTag/tenant-id": "false" },
      StringNotEquals: { "aws:RequestTag/tenant-id": OWN },
    });
    // A Runtime or Gateway may be created without the tag (unlike a role): its condition asks for one.
    expect(bySid("ATenantPrincipalCreatesOnlyForItsOwnTenant").Condition.Null["aws:RequestTag/tenant-id"]).toBe("false");
    expect(bySid("WhatATenantPrincipalCreatesIsItsTenants").Condition.Null["aws:RequestTag/tenant-id"]).toBeUndefined();
  });

  it("refuses a request that names the tag only under another spelling, whoever sends it", () => {
    const spelling = bySid("TheTenantTagHasOneSpelling");
    // Some key of the request is the tag in any spelling, and none is the tag as it is spelled.
    expect(spelling.Condition).toEqual({
      "ForAnyValue:StringEqualsIgnoreCase": NAMES_THE_TAG,
      "ForAllValues:StringNotEquals": NAMES_THE_TAG,
    });
    // It names no principal and no value: it holds for every tenant and for a principal without one.
    expect(JSON.stringify(spelling)).not.toContain("PrincipalTag");
    expect(JSON.stringify(spelling)).not.toContain("${");
    // The other tag statements compare the request's keys exactly.
    for (const sid of ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag", "NoTenantPrincipalClaimsWhatNamesNoTenant"]) {
      expect(bySid(sid).Condition["ForAnyValue:StringEquals"]).toEqual(NAMES_THE_TAG);
    }
  });

  it("uses ForAllValues only beside ForAnyValue on the same key, and never IfExists", () => {
    // ForAllValues holds for a request that names no tag at all. Alone it would refuse requests
    // that do not touch the tag; ForAnyValue on the same key holds only when a key is there.
    for (const statement of statements()) {
      const operators = Object.keys(statement.Condition);
      for (const operator of operators.filter((name) => name.startsWith("ForAllValues:"))) {
        const any = operators.filter((name) => name.startsWith("ForAnyValue:"));
        expect(any).toHaveLength(1);
        expect(Object.keys(statement.Condition[any[0]])).toEqual(Object.keys(statement.Condition[operator]));
      }
    }
    expect(statements().filter((statement) => JSON.stringify(statement).includes("ForAllValues"))).toHaveLength(1);
    expect(scp14TenantTagGuard().bodyJson).not.toContain("IfExists");
  });

  it("says in its description what it holds and what it cannot refuse", () => {
    const description = scp14TenantTagGuard().description;
    expect(description).toContain("Runtime or Tool Gateway");
    expect(description).toContain("creates and tags only for its own tenant");
    // "Attached" must not be read as "no tenant can act as another".
    expect(description).toContain("binds requests of the account's own principals");
    expect(description).toContain("cannot refuse a session that was tagged from outside the account");
    expect(description).not.toMatch(/[–—]/);
    // The same text whatever the switch: the description names the policy, not its options.
    expect(scp14TenantTagGuard({ protectPrincipalTenantTag: false }).description).toBe(description);
  });

  it("drops the principal tag statements, and only those, when they are switched off", () => {
    const resourceOnly = statements({ protectPrincipalTenantTag: false });
    expect(resourceOnly.map((statement) => statement.Sid)).toEqual([...TENANT_TAG_GUARD_RESOURCE_SIDS]);
    expect(resourceOnly).toEqual(statements().slice(0, 6));
    // On by default, and the same as asking for them.
    expect(statements({ protectPrincipalTenantTag: true })).toEqual(statements());
    expect(statements({})).toHaveLength(9);
    const body = scp14TenantTagGuard({ protectPrincipalTenantTag: false }).body as { Statement: unknown[] };
    expect(body.Statement).toHaveLength(6);
  });

  it("writes the tag key it is given into every condition key and into the variable", () => {
    expect(TENANT_TAG_GUARD_DEFAULT_TAG_KEY).toBe("tenant-id");
    const custom = JSON.stringify(statements({ tagKey: "agenticai:tenant" }));
    expect(custom).not.toContain("tenant-id");
    expect(custom).toContain('"aws:TagKeys":["agenticai:tenant"]');
    expect(custom).toContain('"aws:ResourceTag/agenticai:tenant":"${aws:PrincipalTag/agenticai:tenant}"');
    expect(custom).toContain('"aws:RequestTag/agenticai:tenant":"${aws:PrincipalTag/agenticai:tenant}"');
    expect(custom).toContain('"aws:PrincipalTag/agenticai:tenant":"true"');
    expect(custom).toContain('"aws:ResourceTag/agenticai:tenant":"true"');
    // Nothing but the key differs from the default.
    expect(custom.split("agenticai:tenant").join("tenant-id")).toBe(JSON.stringify(statements()));
    expect(statements({ tagKey: "tenant-id" })).toEqual(statements());
  });

  it.each([
    [""],
    ["aws:tenant"],
    ["AWS:tenant"],
    ["tenant id"],
    ["tenant/id"],
    ["tenant}id"],
    ["${aws:username}"],
    ["tenant*"],
    ["-tenant"],
    ["t".repeat(129)],
    [42],
    [null],
  ])("refuses the tag key %j", (tagKey) => {
    expect(() => tenantTagGuardStatements({ tagKey: tagKey as string })).toThrow(/SCP-14: tagKey/);
    expect(() => scp14TenantTagGuard({ tagKey: tagKey as string })).toThrow(/SCP-14: tagKey/);
  });

  it.each([["tenant-id"], ["TenantId"], ["agenticai:tenant"], ["tenant_id.v2"], ["t".repeat(128)], ["0tenant"]])(
    "accepts the tag key %j",
    (tagKey) => {
      expect(tenantTagGuardStatements({ tagKey })).toHaveLength(9);
    },
  );

  it("refuses a tag key that would make the policy larger than AWS Organizations allows", () => {
    // The key stands in every condition key and in the variable: 29 times in the nine statements.
    expect(JSON.stringify(statements()).split("tenant-id").length - 1).toBe(29);
    const sized = (length: number): number => 3163 + 29 * (length - "tenant-id".length);
    expect(sized(76)).toBeLessThanOrEqual(SCP_BODY_HARD_LIMIT);
    expect(sized(77)).toBeGreaterThan(SCP_BODY_HARD_LIMIT);
    // The statements are rendered for any key the pattern accepts; the policy is not.
    expect(tenantTagGuardStatements({ tagKey: "t".repeat(128) })).toHaveLength(9);
    for (const length of [77, 100, 128]) {
      expect(() => scp14TenantTagGuard({ tagKey: "t".repeat(length) })).toThrow(
        `SCP-14: with this tag key the policy is ${sized(length)} characters, and AWS Organizations allows 5120. Use a shorter tag key.`,
      );
    }
    // Twins: the longest key that fits, and the default.
    expect(scp14TenantTagGuard({ tagKey: "t".repeat(76) }).bodyJson.length).toBe(sized(76));
    expect(scp14TenantTagGuard().bodyJson.length).toBe(sized("tenant-id".length));
    // Without the principal tag statements the key stands 20 times, and the longest key fits.
    const resourceOnly = scp14TenantTagGuard({ tagKey: "t".repeat(128), protectPrincipalTenantTag: false });
    expect(resourceOnly.bodyJson.length).toBe(2341 + 20 * (128 - "tenant-id".length));
    expect(resourceOnly.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_HARD_LIMIT);
  });

  it("refuses a switch that is not true or false", () => {
    expect(() =>
      tenantTagGuardStatements({ protectPrincipalTenantTag: "false" as unknown as boolean }),
    ).toThrow(/protectPrincipalTenantTag must be a boolean/);
    expect(() => tenantTagGuardStatements({ protectPrincipalTenantTag: false })).not.toThrow();
  });

  it("hands out a fresh body each time, so a caller cannot change what the next one gets", () => {
    type Loose = { Statement: { Effect: string; Resource: string[]; Condition: Record<string, Record<string, unknown>> }[] };
    const first = scp14TenantTagGuard().body as Loose;
    first.Statement[0].Effect = "Allow";
    // Statements of one body share nothing either: the same condition and the same resources
    // stand in several of them.
    first.Statement[0].Condition["ForAnyValue:StringEquals"]["aws:TagKeys"] = ["something-else"];
    first.Statement[0].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    // The third statement holds the same condition and the same resources as the first, in lists of its own.
    expect(first.Statement[2].Condition["ForAnyValue:StringEquals"]["aws:TagKeys"]).toEqual(["tenant-id"]);
    expect(first.Statement[2].Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    first.Statement[1].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    expect(first.Statement[3].Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
    first.Statement.pop();
    const second = scp14TenantTagGuard().body as Loose;
    expect(second.Statement).toHaveLength(9);
    expect(second.Statement[0].Effect).toBe("Deny");
    expect(second.Statement[0].Condition["ForAnyValue:StringEquals"]["aws:TagKeys"]).toEqual(["tenant-id"]);
    expect(second.Statement[0].Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    expect(second.Statement[1].Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
    // Nor through the statements themselves, which are not copies of a body: each call builds its own lists.
    const loose = tenantTagGuardStatements() as unknown as { Resource: string[]; Action: string[] }[];
    loose[0].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    loose[1].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    loose[5].Action.push("bedrock-agentcore:CreateMemory");
    expect([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]).toHaveLength(2);
    expect([...TENANT_TAG_GUARD_RESOURCES]).toHaveLength(2);
    expect([...TENANT_TAG_GUARD_CREATE_ACTIONS]).toHaveLength(3);
    expect((tenantTagGuardStatements() as unknown as { Resource: string[] }[])[0].Resource).toHaveLength(2);
    expect((tenantTagGuardStatements() as unknown as { Resource: string[] }[])[1].Resource).toHaveLength(2);
    expect((tenantTagGuardStatements() as unknown as { Action: string[] }[])[5].Action).toHaveLength(3);
  });
});
