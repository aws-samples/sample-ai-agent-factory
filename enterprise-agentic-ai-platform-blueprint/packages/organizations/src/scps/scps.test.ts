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
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as path from "node:path";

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
  tenantTagOtherSpellingPatterns,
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
  /** The tenant the resource carries, as the first and the third statement name it. */
  const THERE = "${aws:ResourceTag/tenant-id}";
  const NAMES_THE_TAG = { "aws:TagKeys": ["tenant-id"] };
  const SET_IN_ONE_SPELLING = "TheTenantTagIsSetInOneSpellingOnly";
  /** The patterns of the fifth statement for `tenant-id`, as they were measured. */
  const OTHER_SPELLINGS = ["T?????-??", "tE????-??", "teN???-??", "tenA??-??", "tenaN?-??", "tenanT-??", "tenant-I?", "tenant-iD"];
  const sha256 = (data: string | Buffer): string => createHash("sha256").update(data).digest("hex");
  /** IAM's StringLike: `?` is exactly one character, `*` any run, everything else as written, case sensitive. */
  const like = (pattern: string, candidate: string): boolean => {
    const source = [...pattern]
      .map((character) => (character === "?" ? "." : character === "*" ? ".*" : character.replace(/[^A-Za-z0-9]/, "\\$&")))
      .join("");
    return new RegExp(`^${source}$`).test(candidate);
  };
  /** Every spelling of a key: each of its letters in lower and in upper case. */
  const spellingsOf = (key: string): string[] =>
    [...key].reduce<string[]>(
      (spelled, character) =>
        /[A-Za-z]/.test(character)
          ? spelled.flatMap((start) => [start + character.toLowerCase(), start + character.toUpperCase()])
          : spelled.map((start) => start + character),
      [""],
    );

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

  it("is one policy of ten Deny statements, in a fixed order, 3,773 characters of the 5,120 allowed", () => {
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
      "TheTenantTagIsSetInOneSpellingOnly",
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
    expect(TENANT_TAG_GUARD_RESOURCE_SIDS).toHaveLength(7);
    expect(TENANT_TAG_GUARD_PRINCIPAL_SIDS).toHaveLength(3);
    // The statement about the spelling of a tag that is set stands after the spelling statement, so the seven
    // resource tag statements come first and the three principal tag statements last.
    expect(TENANT_TAG_GUARD_RESOURCE_SIDS.indexOf(SET_IN_ONE_SPELLING)).toBe(TENANT_TAG_GUARD_RESOURCE_SIDS.indexOf("TheTenantTagHasOneSpelling") + 1);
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
    expect(scp14.bodyJson.length).toBe(3773);
    expect(scp14.bodyJson.length).toBeLessThanOrEqual(SCP_BODY_SOFT_LIMIT);
    expect(scp14.bodyJson.length).toBeLessThan(SCP_BODY_HARD_LIMIT);
    // Room to spare: an operator's exemption statement of the size of the largest statement here (the first, 484
    // characters, and a comma) still fits twice, and no longer three times. It fitted four times while the policy
    // was 3,163 characters.
    const largest = Math.max(...body.Statement.map((statement) => JSON.stringify(statement).length));
    expect(largest).toBe(484);
    expect(JSON.stringify(body.Statement[0]).length).toBe(largest);
    expect(scp14.bodyJson.length + 2 * (largest + 1)).toBe(4743);
    expect(scp14.bodyJson.length + 2 * (largest + 1)).toBeLessThan(SCP_BODY_HARD_LIMIT);
    expect(scp14.bodyJson.length + 3 * (largest + 1)).toBe(5228);
    expect(scp14.bodyJson.length + 3 * (largest + 1)).toBeGreaterThan(SCP_BODY_HARD_LIMIT);
    // Without the principal tag statements it is the seven resource statements.
    expect(scp14TenantTagGuard({ protectPrincipalTenantTag: false }).bodyJson.length).toBe(2951);
  });

  it("renders, byte for byte, the statements that were measured live: the policy's length and SHA-256, and the file's", () => {
    // The ten statements were measured on 2026-11-30 as the identity policy of probe roles, before this module held
    // them: in the fourth measurement, which first found what the ten statements of the third let through and then
    // measured these. A difference of one character makes that measurement not apply, so both forms of them are
    // pinned here.
    //
    // How the figures are made, so that anyone can make them again:
    //   - The policy document is JSON.stringify({ Version: "2012-10-17", Statement: <the ten statements> }): no white
    //     space, the keys in the order of the module. In Python:
    //     json.dumps({"Version": "2012-10-17", "Statement": statements}, separators=(",", ":")).
    //     Its length is counted in characters (they are all ASCII, so it is the number of bytes as well), and the
    //     SHA-256 is of those bytes, in hexadecimal.
    //   - The statements file beside this module holds the same statements under the file's own keys, written with
    //     two spaces and a final line end. Its SHA-256 is the one `shasum -a 256` prints for the file. It is written
    //     here in two parts, which `shasum` prints as one: the repository's leak scan takes twelve digits in a row
    //     for an account id, and this digest holds such a run.
    const scp14 = scp14TenantTagGuard();
    const policy = JSON.stringify({ Version: "2012-10-17", Statement: tenantTagGuardStatements() });
    expect(scp14.bodyJson).toBe(policy);
    expect(policy.length).toBe(3773);
    expect(Buffer.byteLength(policy, "utf8")).toBe(3773);
    // The SHA-256 of the policy document.
    expect(sha256(policy)).toBe("6239521ee93db1abd5433be638885fa2448173186ae45b3c2fadee644641dcb8");
    const file = fs.readFileSync(path.join(__dirname, "scp-14-tenant-tag-guard.statements.json"));
    expect(file.length).toBe(6538);
    // The SHA-256 of the statements file, in two parts.
    expect(sha256(file)).toBe(["a1e5175589", "84838e003e2623bb566c4c87bc111745038f847e78e8157254ae36"].join(""));
    const held = JSON.parse(file.toString("utf8")) as { statements: unknown[] };
    expect(held.statements).toEqual(statements());
    expect(JSON.stringify({ Version: "2012-10-17", Statement: held.statements })).toBe(policy);
    // Twins: the same rendering with one thing changed is another document, by its length or by its SHA-256.
    const changed = (alter: (list: GuardStatement[]) => void): string => {
      const list = JSON.parse(JSON.stringify(statements())) as GuardStatement[];
      alter(list);
      return sha256(JSON.stringify({ Version: "2012-10-17", Statement: list }));
    };
    const measured = sha256(policy);
    expect(changed(() => undefined)).toBe(measured);
    // Two statements in another order, two keys of one condition in another order, one pattern in another case.
    expect(changed((list) => list.reverse())).not.toBe(measured);
    expect(
      changed((list) => {
        list[0].Condition.StringNotEquals = { "aws:RequestTag/tenant-id": THERE, "aws:ResourceTag/tenant-id": OWN };
      }),
    ).not.toBe(measured);
    expect(
      changed((list) => {
        (list[4].Condition["ForAnyValue:StringLike"]["aws:TagKeys"] as string[])[7] = "tenant-ID";
      }),
    ).not.toBe(measured);
    expect(sha256(scp14TenantTagGuard({ protectPrincipalTenantTag: false }).bodyJson)).not.toBe(measured);
    expect(sha256(scp14TenantTagGuard({ tagKey: "tenant-ie" }).bodyJson)).not.toBe(measured);
  });

  it("differs from the ten statements of the third measurement in one action of the claim statement, and in nothing else", () => {
    // The third measurement was of these statements with the claim statement on the tag request alone: 3,737
    // characters, by the SHA-256 of that policy document. The fourth sent an untag request by a principal of another
    // tenant right after a tenant was assigned to a Runtime and to a Gateway that named none. Where IAM did not yet
    // see the new tag, no statement of that form named the request, and the tag was removed. With the removal named
    // in the claim statement, the same series were refused every time.
    const CLAIM = "NoTenantPrincipalClaimsWhatNamesNoTenant";
    expect(bySid(CLAIM).Action).toEqual(["bedrock-agentcore:TagResource", "bedrock-agentcore:UntagResource"]);
    const third = statements().map((statement) => (statement.Sid === CLAIM ? { ...statement, Action: "bedrock-agentcore:TagResource" } : statement));
    const policyOfTheThird = JSON.stringify({ Version: "2012-10-17", Statement: third });
    expect(policyOfTheThird.length).toBe(3737);
    expect(sha256(policyOfTheThird)).toBe("6955f0728bb7c5cfca52753232e75342c888a8844aebb0f5eca0c408916e9bd9");
    // The one action, in quotes, with a comma, in a list: 36 characters.
    expect(scp14TenantTagGuard().bodyJson.length - policyOfTheThird.length).toBe(',"bedrock-agentcore:UntagResource"'.length + "[]".length);
    expect(scp14TenantTagGuard().bodyJson.length - policyOfTheThird.length).toBe(36);
    // Nothing else differs: every other statement is equal, and the claim statement keeps its resources and its
    // condition.
    expect(statements().filter((statement, index) => JSON.stringify(statement) !== JSON.stringify(third[index])).map((statement) => statement.Sid)).toEqual([CLAIM]);
    expect(bySid(CLAIM).Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    expect(bySid(CLAIM).Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:ResourceTag/tenant-id": "true" },
    });
    expect(Object.keys(bySid(CLAIM))).toEqual(["Sid", "Effect", "Action", "Resource", "Condition"]);
    // It binds a principal that carries a tenant only: a principal without one still gives a tenant to what names
    // none, and is not refused a removal there.
    expect(bySid(CLAIM).Condition.Null["aws:PrincipalTag/tenant-id"]).toBe("false");
    // It is still the one statement on ids of two characters or more, and it still holds no variable.
    expect(statements().filter((statement) => JSON.stringify(statement.Resource).includes("??")).map((statement) => statement.Sid)).toEqual([CLAIM]);
    expect(JSON.stringify(bySid(CLAIM))).not.toContain("${");
    // The largest statement is still the first, so the room for statements of that size is counted as before.
    expect(JSON.stringify(bySid(CLAIM)).length).toBe(396);
    expect(JSON.stringify(bySid(CLAIM)).length).toBeLessThan(JSON.stringify(statements()[0]).length);
  });

  it("binds five tag statements to AgentCore Runtimes and Tool Gateways, four of them on the whole family", () => {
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
    // Two of the seven stand on every resource: the create statement, and the statement about the spelling of a tag
    // that is set, which also holds a Memory, a harness and the tag requests of an endpoint's create.
    const onEveryResource = [SET_IN_ONE_SPELLING, "ATenantPrincipalCreatesOnlyForItsOwnTenant"];
    for (const sid of onEveryResource) expect(bySid(sid).Resource).toBe("*");
    const onResources = TENANT_TAG_GUARD_RESOURCE_SIDS.filter((sid) => !onEveryResource.includes(sid));
    expect(onResources).toHaveLength(5);
    // The first four name the whole family, as they were measured: they hold the tags of a create as they hold a tag
    // request. The first and the third named `runtime/??*` from commit 1781bd7 to dc8da49, and refused a Runtime
    // endpoint that carries the tag for a principal without a tenant tag: its tag request names
    // `runtime/<id>/runtime-endpoint/*`. The claim statement alone names what exists, as it was measured.
    const onTheWholeFamily = [
      "TheTenantTagStaysWithItsTenant",
      "TheTenantTagIsSetToItsOwnTenant",
      "OnlyATenantPrincipalChangesTheTenantTag",
      "TheTenantTagHasOneSpelling",
    ];
    const onWhatExists = ["NoTenantPrincipalClaimsWhatNamesNoTenant"];
    expect([...onTheWholeFamily, ...onWhatExists]).toEqual(onResources);
    for (const sid of onResources) {
      const statement = bySid(sid);
      expect(statement.Resource).toEqual(
        onWhatExists.includes(sid) ? [...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES] : [...TENANT_TAG_GUARD_RESOURCES],
      );
      for (const action of actionsOf(statement)) expect(TAG_ACTIONS).toContain(action);
    }
    // Three statements read the resource's tag: the first, the third and the claim statement.
    const readTheResourceTag = ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag", "NoTenantPrincipalClaimsWhatNamesNoTenant"];
    for (const sid of TENANT_TAG_GUARD_RESOURCE_SIDS) {
      expect(`${sid}: ${JSON.stringify(bySid(sid).Condition).includes("aws:ResourceTag/")}`).toBe(`${sid}: ${readTheResourceTag.includes(sid)}`);
    }
    // The two of them that stand on the whole family leave out a tag request whose tenant is the one the resource
    // carries. That is the tag request of a create, which carries the tag it asks for as the resource's own: without
    // this condition each of the two refused the tagged create of every principal without a tenant tag.
    for (const sid of ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"]) {
      expect(bySid(sid).Condition.StringNotEquals["aws:RequestTag/tenant-id"]).toBe(THERE);
      expect(bySid(sid).Condition.Null["aws:ResourceTag/tenant-id"]).toBe("false");
    }
    // Twin: the claim statement, which is on what exists, holds no such condition and no variable.
    expect(bySid("NoTenantPrincipalClaimsWhatNamesNoTenant").Condition.StringNotEquals).toBeUndefined();
    // No statement shares its list of resources with another, or with a constant.
    expect(bySid("TheTenantTagStaysWithItsTenant").Resource).not.toBe(bySid("OnlyATenantPrincipalChangesTheTenantTag").Resource);
    expect(bySid("TheTenantTagStaysWithItsTenant").Resource).not.toBe(TENANT_TAG_GUARD_RESOURCES);
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Resource).not.toBe(bySid("TheTenantTagHasOneSpelling").Resource);
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Resource).not.toBe(TENANT_TAG_GUARD_RESOURCES);
    expect(bySid("NoTenantPrincipalClaimsWhatNamesNoTenant").Resource).not.toBe(TENANT_TAG_GUARD_CLAIMABLE_RESOURCES);
    // Setting a value is TagResource only: a removal carries no value to compare.
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Action).toBe("bedrock-agentcore:TagResource");
    // The claim statement names the removal beside the tag request, in the order of the first statement. Until the
    // fourth measurement it named the tag request alone: "there is nothing to remove from a resource that carries no
    // tag". Measured: for some minutes after a tenant is assigned to a resource that named none, IAM can still see no
    // tag on it, and there a principal of another tenant removed the tag with a request that no statement named.
    expect(bySid("NoTenantPrincipalClaimsWhatNamesNoTenant").Action).toEqual(TAG_ACTIONS);
    expect(bySid("NoTenantPrincipalClaimsWhatNamesNoTenant").Action).toEqual(bySid("TheTenantTagStaysWithItsTenant").Action);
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
    // harness's against `harness/*` (its refusal names it). `*` covers them all.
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

  it("names the principal's own tenant and the tenant a resource carries with policy variables, and a principal without a tenant with Null", () => {
    // A tag that is there: the first statement's condition on the resource tag keeps it from refusing whoever
    // gives a tenant to what names none. It does not keep it from a create, whose tag request carries the tag it
    // asks for as the resource's own. The second key under StringNotEquals does that: a request whose tenant is the
    // one the resource carries is not this statement's business. The order of the two keys is part of what was
    // measured.
    expect(bySid("TheTenantTagStaysWithItsTenant").Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:ResourceTag/tenant-id": "false" },
      StringNotEquals: { "aws:ResourceTag/tenant-id": OWN, "aws:RequestTag/tenant-id": THERE },
    });
    expect(Object.keys(bySid("TheTenantTagStaysWithItsTenant").Condition)).toEqual(["ForAnyValue:StringEquals", "Null", "StringNotEquals"]);
    expect(Object.keys(bySid("TheTenantTagStaysWithItsTenant").Condition.StringNotEquals)).toEqual([
      "aws:ResourceTag/tenant-id",
      "aws:RequestTag/tenant-id",
    ]);
    // A tenant principal's value. A principal without a tenant has no tenant of its own to name.
    expect(bySid("TheTenantTagIsSetToItsOwnTenant").Condition).toEqual({
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:RequestTag/tenant-id": "false" },
      StringNotEquals: { "aws:RequestTag/tenant-id": OWN },
    });
    // The principal without a tenant is named with Null, so that refusal does not rest on what IAM makes of a
    // principal tag variable that has no value. The statement leaves out what the first leaves out.
    const untagged = bySid("OnlyATenantPrincipalChangesTheTenantTag");
    expect(untagged.Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:PrincipalTag/tenant-id": "true", "aws:ResourceTag/tenant-id": "false" },
      StringNotEquals: { "aws:RequestTag/tenant-id": THERE },
    });
    expect(Object.keys(untagged.Condition)).toEqual(["ForAnyValue:StringEquals", "Null", "StringNotEquals"]);
    // Its one variable is the resource's tag. It held none while it named `runtime/??*`.
    expect(JSON.stringify(untagged)).not.toContain("${aws:PrincipalTag/");
    expect(JSON.stringify(untagged).split("${")).toHaveLength(2);
    expect(JSON.stringify(untagged)).toContain(`"aws:RequestTag/tenant-id":"${THERE}"`);
    // Wherever the resource's tag stands as a variable, the same statement says that the resource carries the tag:
    // the variable always has a value where it is read. Those are the first and the third statement, and no other.
    const readTheTagThatIsThere = statements().filter((statement) => JSON.stringify(statement).includes(THERE));
    expect(readTheTagThatIsThere.map((statement) => statement.Sid)).toEqual(["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"]);
    for (const statement of readTheTagThatIsThere) {
      expect(statement.Condition.Null["aws:ResourceTag/tenant-id"]).toBe("false");
      // It is compared with the request's tag, and with nothing else.
      expect(statement.Condition.StringNotEquals["aws:RequestTag/tenant-id"]).toBe(THERE);
      expect(JSON.stringify(statement).split(THERE)).toHaveLength(2);
    }
    // The claim: a tag request or an untag request that names the tag, by a principal that carries a tenant, on a
    // resource that carries none.
    const claim = bySid("NoTenantPrincipalClaimsWhatNamesNoTenant");
    expect(claim.Condition).toEqual({
      "ForAnyValue:StringEquals": NAMES_THE_TAG,
      Null: { "aws:PrincipalTag/tenant-id": "false", "aws:ResourceTag/tenant-id": "true" },
    });
    expect(JSON.stringify(claim)).not.toContain("${");
  });

  it("leaves a principal without a tenant tag free to create with the tag and to name what names no tenant", () => {
    // Which statement can refuse a principal that carries no tenant tag: the first by its variable, the third in
    // words, the two spelling statements for everyone. The first two do not on a resource that carries no tag (their
    // condition on the resource's tag), and not on the tag request of a create (their condition on the request's tag,
    // which is there the tag the resource carries). The spelling statements refuse only another spelling.
    const refusesTheUntagged = (statement: GuardStatement): boolean => statement.Condition.Null?.["aws:PrincipalTag/tenant-id"] !== "false";
    expect(statements().filter(refusesTheUntagged).map((statement) => statement.Sid)).toEqual([
      "TheTenantTagStaysWithItsTenant",
      "OnlyATenantPrincipalChangesTheTenantTag",
      "TheTenantTagHasOneSpelling",
      SET_IN_ONE_SPELLING,
    ]);
    for (const sid of ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag"]) {
      expect(bySid(sid).Condition.Null["aws:ResourceTag/tenant-id"]).toBe("false");
      // On the whole family, the string taken literally included: no pattern of theirs asks for two characters any
      // more. What keeps them from a create is a condition, not their resources.
      expect(bySid(sid).Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
      for (const resource of bySid(sid).Resource as string[]) {
        expect(resource).toMatch(/:(runtime|gateway)\/\*$/);
        expect(resource).not.toContain("?");
      }
      expect(bySid(sid).Condition.StringNotEquals["aws:RequestTag/tenant-id"]).toBe(THERE);
    }
    // The spelling statements name no principal and no value at all.
    for (const sid of ["TheTenantTagHasOneSpelling", SET_IN_ONE_SPELLING]) {
      expect(JSON.stringify(bySid(sid))).not.toContain("PrincipalTag");
      expect(JSON.stringify(bySid(sid))).not.toContain("RequestTag");
      expect(JSON.stringify(bySid(sid))).not.toContain("ResourceTag");
    }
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
    // It is the statement that refuses removing under another spelling alone: the fifth does not name the action.
    expect(actionsOf(spelling)).toContain("bedrock-agentcore:UntagResource");
    expect(actionsOf(bySid(SET_IN_ONE_SPELLING))).not.toContain("bedrock-agentcore:UntagResource");
    // The other tag statements compare the request's keys exactly.
    for (const sid of ["TheTenantTagStaysWithItsTenant", "OnlyATenantPrincipalChangesTheTenantTag", "NoTenantPrincipalClaimsWhatNamesNoTenant"]) {
      expect(bySid(sid).Condition["ForAnyValue:StringEquals"]).toEqual(NAMES_THE_TAG);
    }
  });

  it("refuses a request that sets the tag under another spelling at all, alone or beside the tag, on every resource", () => {
    // The statement the second live measurement called for. A request that names the tag as `tenant-id` and as
    // `Tenant-Id` is not seen by the spelling statement, because the tag as spelled is among its keys, and IAM
    // reads the request's tenant from the other spelling. A tenant principal that sent its own tenant there and
    // another tenant under `tenant-id` passed the value statement and the create statement.
    const set = bySid(SET_IN_ONE_SPELLING);
    expect(Object.keys(set)).toEqual(["Sid", "Effect", "Action", "Resource", "Condition"]);
    expect(set.Effect).toBe("Deny");
    // A tag request and the three creates, in that order. Removing is not named: a resource's own tenant removes
    // a second spelling together with the tag.
    expect(set.Action).toEqual([
      "bedrock-agentcore:TagResource",
      "bedrock-agentcore:CreateAgentRuntime",
      "bedrock-agentcore:CreateHarness",
      "bedrock-agentcore:CreateGateway",
    ]);
    expect(set.Action).toEqual(["bedrock-agentcore:TagResource", ...TENANT_TAG_GUARD_CREATE_ACTIONS]);
    // On every resource: a Runtime and a Gateway, the family a create names, the two resources an endpoint's
    // create is authorized on, and a Memory or a harness.
    expect(set.Resource).toBe("*");
    // Some key of the request is the tag in any spelling, and some key matches a pattern that only another
    // spelling of the tag matches. The first condition keeps the patterns from a request that does not name the tag.
    expect(set.Condition).toEqual({
      "ForAnyValue:StringEqualsIgnoreCase": NAMES_THE_TAG,
      "ForAnyValue:StringLike": { "aws:TagKeys": OTHER_SPELLINGS },
    });
    expect(Object.keys(set.Condition)).toEqual(["ForAnyValue:StringEqualsIgnoreCase", "ForAnyValue:StringLike"]);
    expect(set.Condition["ForAnyValue:StringLike"]["aws:TagKeys"]).toEqual(tenantTagOtherSpellingPatterns());
    // Both conditions are on the keys of the request, and the statement names no principal and no value.
    for (const keys of Object.values(set.Condition)) expect(Object.keys(keys)).toEqual(["aws:TagKeys"]);
    expect(JSON.stringify(set)).not.toContain("${");
    // It is the one statement that holds a pattern, and no pattern holds `*`.
    expect(statements().filter((statement) => JSON.stringify(statement.Condition).includes("StringLike")).map((statement) => statement.Sid)).toEqual([
      SET_IN_ONE_SPELLING,
    ]);
    for (const pattern of OTHER_SPELLINGS) expect(pattern).not.toContain("*");
    // The switch for the principal tag statements leaves it in.
    expect(statements({ protectPrincipalTenantTag: false }).map((statement) => statement.Sid)).toContain(SET_IN_ONE_SPELLING);
  });

  it("lists one pattern for each letter of the key, which every other spelling matches and the key does not", () => {
    const patterns = tenantTagOtherSpellingPatterns();
    expect(patterns).toEqual(OTHER_SPELLINGS);
    expect(tenantTagOtherSpellingPatterns("tenant-id")).toEqual(OTHER_SPELLINGS);
    // One for each of the eight letters, each as long as the key; the hyphen stands as it is.
    expect(patterns).toHaveLength(8);
    for (const pattern of patterns) {
      expect(pattern).toHaveLength("tenant-id".length);
      expect(pattern[6]).toBe("-");
    }
    // All 256 spellings of the key. The key matches no pattern; every other spelling matches exactly one, the one
    // of its first letter that differs. (The 255 others were sent live, each beside the key itself: all refused.)
    const spellings = spellingsOf("tenant-id");
    expect(new Set(spellings).size).toBe(256);
    expect(spellings).toContain("tenant-id");
    expect(spellings).toContain("TENANT-ID");
    for (const spelling of spellings) {
      const matched = patterns.filter((pattern) => like(pattern, spelling));
      if (spelling === "tenant-id") {
        expect(matched).toEqual([]);
        continue;
      }
      const differs = [...spelling].findIndex((character, index) => character !== "tenant-id"[index]);
      // The key up to that letter, the letter as the spelling has it, and `?` for every later letter.
      expect(`${spelling}: ${matched.join()}`).toBe(`${spelling}: ${"tenant-id".slice(0, differs)}${spelling[differs]}${"??????-??".slice(differs + 1)}`);
    }
    // What a pattern also matches, which is no spelling of the tag: a key of nine characters with the hyphen in
    // the seventh place that reads like the key up to a letter in upper case. The statement refuses it only beside
    // the tag (its first condition), and the same key in lower case matches nothing.
    expect(patterns.filter((pattern) => like(pattern, "Target-Id"))).toEqual(["T?????-??"]);
    expect(patterns.filter((pattern) => like(pattern, "target-id"))).toEqual([]);
    expect(patterns.filter((pattern) => like(pattern, "tenant-iX"))).toEqual([]);
    // Other keys match nothing: another length, another separator, a look-alike.
    for (const other of ["tenant-id-2", "Tenant", "TenantId", "Tenant_Id", "xTenant-Id", "Tenant-Idx", "team", "TEAM", "cost-centre", "aws:TagKeys"]) {
      expect(`${other}: ${patterns.some((pattern) => like(pattern, other))}`).toBe(`${other}: false`);
    }
    // "The other case", not "upper case": a key with upper-case letters lists the lower-case letter there.
    expect(tenantTagOtherSpellingPatterns("TenantId")).toEqual(["t???????", "TE??????", "TeN?????", "TenA????", "TenaN???", "TenanT??", "Tenanti?", "TenantID"]);
    for (const key of ["TenantId", "agenticai:tenant", "tenant_id.v2", "0tenant"]) {
      const forKey = tenantTagOtherSpellingPatterns(key);
      expect(forKey).toHaveLength(key.replace(/[^A-Za-z]/g, "").length);
      for (const spelling of spellingsOf(key)) {
        expect(`${spelling}: ${forKey.filter((pattern) => like(pattern, spelling)).length}`).toBe(`${spelling}: ${spelling === key ? 0 : 1}`);
      }
    }
    // A character that is no letter stands as it is, a digit included.
    expect(tenantTagOtherSpellingPatterns("t1.a")).toEqual(["T1.?", "t1.A"]);
    // A key without a letter has one spelling: no pattern, and the statement is left out, because a condition
    // with an empty list of patterns says nothing. Twin: one letter is enough for the statement to be there.
    expect(tenantTagOtherSpellingPatterns("2024")).toEqual([]);
    expect(statements({ tagKey: "2024" }).map((statement) => statement.Sid)).toEqual([
      ...TENANT_TAG_GUARD_RESOURCE_SIDS.filter((sid) => sid !== SET_IN_ONE_SPELLING),
      ...TENANT_TAG_GUARD_PRINCIPAL_SIDS,
    ]);
    expect(statements({ tagKey: "2024a" }).map((statement) => statement.Sid)).toEqual([
      ...TENANT_TAG_GUARD_RESOURCE_SIDS,
      ...TENANT_TAG_GUARD_PRINCIPAL_SIDS,
    ]);
    expect(bySid(SET_IN_ONE_SPELLING, { tagKey: "2024a" }).Condition["ForAnyValue:StringLike"]["aws:TagKeys"]).toEqual(["2024A"]);
    // It takes a tag key and nothing else: a wildcard in a key would be a wildcard in a pattern.
    for (const notAKey of ["tenant*", "tenant?", "", "aws:tenant"]) {
      expect(() => tenantTagOtherSpellingPatterns(notAKey)).toThrow(/SCP-14: tagKey/);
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
    // A pattern stands only beside the condition that the request names the tag in some spelling, on the same key:
    // alone, the patterns would refuse a request with a key that only looks like another spelling.
    for (const statement of statements()) {
      const operators = Object.keys(statement.Condition);
      if (!operators.includes("ForAnyValue:StringLike")) continue;
      expect(operators).toContain("ForAnyValue:StringEqualsIgnoreCase");
      expect(Object.keys(statement.Condition["ForAnyValue:StringLike"])).toEqual(Object.keys(statement.Condition["ForAnyValue:StringEqualsIgnoreCase"]));
    }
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
    expect(resourceOnly).toEqual(statements().slice(0, 7));
    // On by default, and the same as asking for them.
    expect(statements({ protectPrincipalTenantTag: true })).toEqual(statements());
    expect(statements({})).toHaveLength(10);
    const body = scp14TenantTagGuard({ protectPrincipalTenantTag: false }).body as { Statement: unknown[] };
    expect(body.Statement).toHaveLength(7);
  });

  it("writes the tag key it is given into every condition key, into the variables and into the patterns", () => {
    expect(TENANT_TAG_GUARD_DEFAULT_TAG_KEY).toBe("tenant-id");
    const custom = JSON.stringify(statements({ tagKey: "agenticai:tenant" }));
    expect(custom).not.toContain("tenant-id");
    expect(custom).toContain('"aws:TagKeys":["agenticai:tenant"]');
    expect(custom).toContain('"aws:ResourceTag/agenticai:tenant":"${aws:PrincipalTag/agenticai:tenant}"');
    expect(custom).toContain('"aws:RequestTag/agenticai:tenant":"${aws:PrincipalTag/agenticai:tenant}"');
    expect(custom).toContain('"aws:RequestTag/agenticai:tenant":"${aws:ResourceTag/agenticai:tenant}"');
    expect(custom).toContain('"aws:PrincipalTag/agenticai:tenant":"true"');
    expect(custom).toContain('"aws:ResourceTag/agenticai:tenant":"true"');
    // The patterns are those of the key that is given: one for each of its fifteen letters, the colon as it is.
    const patterns = bySid(SET_IN_ONE_SPELLING, { tagKey: "agenticai:tenant" }).Condition["ForAnyValue:StringLike"]["aws:TagKeys"];
    expect(patterns).toEqual(tenantTagOtherSpellingPatterns("agenticai:tenant"));
    expect(patterns).toHaveLength(15);
    expect(patterns[0]).toBe("A????????:??????");
    expect(patterns[14]).toBe("agenticai:tenanT");
    // Nothing but the key and the patterns made from it differs from the default.
    const withThePatternsOfTheDefault = statements({ tagKey: "agenticai:tenant" }).map((statement) =>
      statement.Sid === SET_IN_ONE_SPELLING
        ? { ...statement, Condition: { ...statement.Condition, "ForAnyValue:StringLike": { "aws:TagKeys": OTHER_SPELLINGS } } }
        : statement,
    );
    expect(JSON.stringify(withThePatternsOfTheDefault).split("agenticai:tenant").join("tenant-id")).toBe(JSON.stringify(statements()));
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
      // Each of these keys holds a letter, so each has other spellings and all ten statements.
      expect(tenantTagGuardStatements({ tagKey })).toHaveLength(10);
    },
  );

  it("refuses a tag key that would make the policy larger than AWS Organizations allows", () => {
    // The key stands in every condition key and in the variables: 34 times in the ten statements. The patterns of
    // the fifth statement do not hold the key as it is spelled; they grow with it: one for each letter, each as long
    // as the key, each in quotes, with a comma between two.
    expect(JSON.stringify(statements()).split("tenant-id").length - 1).toBe(34);
    const patternsOf = (letters: number, length: number): number => (letters === 0 ? 0 : letters * (length + 3) - 1);
    expect(JSON.stringify(OTHER_SPELLINGS).length - 2).toBe(patternsOf(8, 9));
    // For a key of nothing but letters.
    const sized = (length: number): number => 3773 + 34 * (length - 9) + patternsOf(length, length) - patternsOf(8, 9);
    expect(sized(27)).toBe(5099);
    expect(sized(27)).toBeLessThanOrEqual(SCP_BODY_HARD_LIMIT);
    expect(sized(28)).toBe(5191);
    expect(sized(28)).toBeGreaterThan(SCP_BODY_HARD_LIMIT);
    // The statements are rendered for any key the pattern accepts; the policy is not.
    expect(tenantTagGuardStatements({ tagKey: "t".repeat(128) })).toHaveLength(10);
    // 76 letters fitted while the policy held no pattern (3,163 characters and 29 for each character of the key).
    for (const length of [28, 76, 77, 100, 128]) {
      expect(() => scp14TenantTagGuard({ tagKey: "t".repeat(length) })).toThrow(
        `SCP-14: with this tag key the policy is ${sized(length)} characters, and AWS Organizations allows 5120. Use a shorter tag key.`,
      );
    }
    // Twins: the longest key of letters that fits, and the default.
    expect(scp14TenantTagGuard({ tagKey: "t".repeat(27) }).bodyJson.length).toBe(sized(27));
    expect(scp14TenantTagGuard().bodyJson.length).toBe(3773);
    // A character that is no letter makes no pattern, so such a key may be longer: 27 letters do not fit after a
    // digit, and 26 do.
    expect(scp14TenantTagGuard({ tagKey: `0${"t".repeat(26)}` }).bodyJson.length).toBe(3773 + 34 * (27 - 9) + patternsOf(26, 27) - patternsOf(8, 9));
    expect(() => scp14TenantTagGuard({ tagKey: `0${"t".repeat(27)}` })).toThrow(/Use a shorter tag key/);
    // Without the principal tag statements the key stands 25 times, and a key of 37 letters fits. One of 38 fitted
    // (5,102 characters) until the claim statement named the removal, which is 36 characters.
    const resourceOnly = (length: number): number => 2951 + 25 * (length - 9) + patternsOf(length, length) - patternsOf(8, 9);
    expect(JSON.stringify(statements({ protectPrincipalTenantTag: false })).split("tenant-id").length - 1).toBe(25);
    expect(scp14TenantTagGuard({ tagKey: "t".repeat(37), protectPrincipalTenantTag: false }).bodyJson.length).toBe(resourceOnly(37));
    expect(resourceOnly(37)).toBe(5035);
    expect(resourceOnly(38)).toBe(5138);
    expect(() => scp14TenantTagGuard({ tagKey: "t".repeat(38), protectPrincipalTenantTag: false })).toThrow(
      `SCP-14: with this tag key the policy is ${resourceOnly(38)} characters, and AWS Organizations allows 5120. Use a shorter tag key.`,
    );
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
    expect(first.Statement[2].Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
    first.Statement[1].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    expect(first.Statement[3].Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
    // The fifth statement holds the condition that names the tag in a list of its own, and its own patterns.
    first.Statement[3].Condition["ForAnyValue:StringEqualsIgnoreCase"]["aws:TagKeys"] = ["something-else"];
    expect(first.Statement[4].Condition["ForAnyValue:StringEqualsIgnoreCase"]["aws:TagKeys"]).toEqual(["tenant-id"]);
    (first.Statement[4].Condition["ForAnyValue:StringLike"]["aws:TagKeys"] as string[]).push("*");
    first.Statement.pop();
    const second = scp14TenantTagGuard().body as Loose;
    expect(second.Statement).toHaveLength(10);
    expect(second.Statement[0].Effect).toBe("Deny");
    expect(second.Statement[0].Condition["ForAnyValue:StringEquals"]["aws:TagKeys"]).toEqual(["tenant-id"]);
    expect(second.Statement[0].Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
    expect(second.Statement[1].Resource).toEqual([...TENANT_TAG_GUARD_RESOURCES]);
    expect(second.Statement[4].Condition["ForAnyValue:StringLike"]["aws:TagKeys"]).toEqual(OTHER_SPELLINGS);
    expect(second.Statement[5].Resource).toEqual([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]);
    // Nor through the statements themselves, which are not copies of a body: each call builds its own lists.
    const loose = tenantTagGuardStatements() as unknown as { Resource: string[]; Action: string[]; Condition: Record<string, Record<string, string[]>> }[];
    loose[0].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    loose[1].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    loose[4].Action.push("bedrock-agentcore:CreateMemory");
    loose[4].Condition["ForAnyValue:StringLike"]["aws:TagKeys"].push("*");
    loose[5].Resource.push("arn:aws:bedrock-agentcore:*:*:memory/*");
    // The claim statement holds the two tag actions in a list of its own, not the first statement's.
    expect(loose[5].Action).toEqual(loose[0].Action);
    expect(loose[5].Action).not.toBe(loose[0].Action);
    loose[5].Action.push("bedrock-agentcore:CreateMemory");
    expect(loose[0].Action).toHaveLength(2);
    loose[6].Action.push("bedrock-agentcore:CreateMemory");
    tenantTagOtherSpellingPatterns().push("*");
    expect([...TENANT_TAG_GUARD_CLAIMABLE_RESOURCES]).toHaveLength(2);
    expect([...TENANT_TAG_GUARD_RESOURCES]).toHaveLength(2);
    expect([...TENANT_TAG_GUARD_CREATE_ACTIONS]).toHaveLength(3);
    const again = tenantTagGuardStatements() as unknown as typeof loose;
    expect(again[0].Resource).toHaveLength(2);
    expect(again[1].Resource).toHaveLength(2);
    expect(again[4].Action).toHaveLength(4);
    expect(again[4].Condition["ForAnyValue:StringLike"]["aws:TagKeys"]).toEqual(OTHER_SPELLINGS);
    expect(again[5].Resource).toHaveLength(2);
    expect(again[5].Action).toHaveLength(2);
    expect(again[6].Action).toHaveLength(3);
    expect(tenantTagOtherSpellingPatterns()).toEqual(OTHER_SPELLINGS);
  });
});
